"""Tests of the call inventory on real disk: the guarded read with an expected stdout, and `inventory.json` kept once."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests/by_value"))

from test_shell_shuttle import a_call, copy_set  # noqa: E402
from treadle.core import pick_inventory as inv  # noqa: E402
from treadle.core import shuttle as core  # noqa: E402
from treadle.shell import pick_inventory as keep  # noqa: E402
from treadle.shell import shuttle as shell  # noqa: E402
from treadle.shell import state_folder  # noqa: E402


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Case(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        for name in ("records", "documents", "run"):
            (self.root / name).mkdir()

    def folder(self, name):
        folder = state_folder.open_state(self.root / name)
        self.addCleanup(folder.close)
        return folder

    def put(self, name="plain-exit-3", stdout=None, state=None):
        """A saved set in the records folder; `stdout` replaces the kept standard output (and its hash in the record)."""
        record = copy_set(name, self.root / "records")
        data = json.loads(record.read_text())
        group = data["receipt"]["execution"]["standard_output_kept"]
        if stdout is not None:
            kept = Path(group["value"]["kept_at"])
            kept.write_bytes(stdout)
            group["value"]["hash"] = sha(stdout)
        if state is not None:
            group["state"], group["value"] = state, None
            (self.root / "records/plain-r01.standard-output.kept").unlink()
        record.write_text(json.dumps(data))
        return record

    def call(self):
        return a_call(self.root, request_id="plain-r01")

    def read(self, expected):
        return shell.read_pick_record(self.call(), self.folder("records"), False, 90.0, "", inv.expected_stdout_bytes(expected))

    def names(self, verdict):
        return sorted(k.name for k in verdict.verified)


class Compare(Case):
    def met(self, expected, **put):
        self.put(**put)
        verdict = self.read(expected)
        self.assertEqual(verdict.decision, core.ACCEPTED, verdict.message)
        return inv.compare_stdout(inv.expected_stdout_bytes(expected), verdict.result.standard_output_state, verdict.stdout)

    def test_pick_call_inventory_the_same_bytes_met(self):
        self.assertIs(self.met("out-text\n"), True)

    def test_pick_call_inventory_nothing_trimmed(self):
        self.assertIs(self.met("out-text"), False)
        self.assertIs(self.met(" out-text\n"), False)

    def test_pick_call_inventory_no_expectation_is_skipped(self):
        self.assertIsNone(self.met(None))

    def test_pick_call_inventory_stderr_alone_does_not_meet(self):
        self.assertIs(self.met("err-text\n"), False)
        self.assertIs(self.met("err-text\nout-text\n"), False)  # the combined tail is not what is compared

    def test_pick_call_inventory_long_stdout_differs_from_a_different_prefix_with_the_same_tail(self):
        text = b"p" * 300000 + b"tail\n"
        self.assertIs(self.met(text.decode(), stdout=text), True)
        self.assertIs(self.met(("q" + text.decode()[1:]), stdout=text), False)
        self.assertIs(self.met(text.decode() + "more", stdout=text), False)
        self.assertIs(self.met(text.decode()[:-1], stdout=text), False)

    def test_pick_call_inventory_empty_expected_with_an_explicit_none_is_met_and_with_cannot_tell_is_not(self):
        self.assertIs(self.met("", state="none"), True)
        self.assertIs(self.met("x", state="none"), False)
        self.assertIs(self.met("", state="cannot tell"), False)
        self.assertIs(self.met("x", state="cannot tell"), False)
        self.assertIsNone(self.met(None, state="cannot tell"))

    def test_pick_call_inventory_empty_stdout_that_was_kept_matches_empty(self):
        self.assertIs(self.met("", stdout=b""), True)
        self.assertIs(self.met("a", stdout=b""), False)

    def test_pick_call_inventory_a_bad_hash_supplies_no_comparison_and_the_record_stays_refused(self):
        self.put()
        (self.root / "records/plain-r01.standard-output.kept").write_bytes(b"out-text\n!")
        for expected in ("out-text\n", None):
            verdict = self.read(expected)
            self.assertEqual((verdict.decision, verdict.kind, verdict.exit_code), (core.RECORD_REFUSED, core.EVIDENCE_HASH_DIFFERS, 1))
            self.assertIsNone(verdict.stdout)


class Inventory(Case):
    def keep(self, verdict, expected=None, documents_at="run1/documents", records_at="run1/records"):
        return keep.keep_call(verdict, self.folder("run"), "run1", documents_at, records_at, expected)

    def written(self):
        return json.loads((self.root / "run/inventory.json").read_text())

    def test_pick_call_inventory_lists_what_verified_and_gives_one_pointer(self):
        self.put()
        decision = self.keep(self.read("out-text\n"), "out-text\n")
        data = (self.root / "run/inventory.json").read_bytes()
        self.assertEqual((decision.decision, decision.exit_code, decision.ledger_write, decision.met), (core.ACCEPTED, None, inv.LEDGER_POINTER, True))
        self.assertEqual(decision.pointer, {"path": "run1/inventory.json", "sha256": sha(data)})
        self.assertEqual([f["path"] for f in json.loads(data)["files"]], [
            "run1/records/plain-r01.outcome.json", "run1/records/plain-r01.standard-error.kept", "run1/records/plain-r01.standard-output.kept"])
        self.assertEqual(json.loads(data)["files"][0]["sha256"], sha((self.root / "records/plain-r01.outcome.json").read_bytes()))

    def test_pick_call_inventory_a_differing_stdout_ends_with_facts_not_met_and_still_has_the_pointer(self):
        self.put()
        decision = self.keep(self.read("other"), "other")
        self.assertEqual((decision.decision, decision.exit_code, decision.ending, decision.ledger_write), (inv.FACTS_NOT_MET, 1, inv.FACTS_NOT_MET, inv.LEDGER_POINTER_AND_ENDING))
        self.assertIsNotNone(decision.pointer)

    def test_pick_call_inventory_nonempty_expectation_with_state_none_and_unknown_are_unmet(self):
        for state in ("none", "cannot tell"):
            (self.root / "run/inventory.json").unlink(missing_ok=True)
            for child in (self.root / "records").iterdir():
                child.unlink()
            self.put(state=state)
            decision = self.keep(self.read("x"), "x")
            self.assertEqual((decision.decision, decision.exit_code), (inv.FACTS_NOT_MET, 1), state)

    def test_pick_call_inventory_a_refused_file_leaves_the_verified_ones(self):
        self.put()
        (self.root / "records/plain-r01.standard-output.kept").write_bytes(b"changed")
        decision = self.keep(self.read("out-text\n"), "out-text\n")
        self.assertEqual((decision.decision, decision.exit_code, decision.ending, decision.kind), (core.RECORD_REFUSED, 1, core.RECORD_REFUSED, core.EVIDENCE_HASH_DIFFERS))
        self.assertEqual([f["path"] for f in self.written()["files"]], ["run1/records/plain-r01.outcome.json", "run1/records/plain-r01.standard-error.kept"])

    def test_pick_call_inventory_stdout_hash_bad_with_a_null_expectation_still_refuses(self):
        self.put()
        (self.root / "records/plain-r01.standard-output.kept").write_bytes(b"changed")
        decision = self.keep(self.read(None), None)
        self.assertEqual((decision.decision, decision.exit_code), (core.RECORD_REFUSED, 1))

    def test_pick_call_inventory_no_record_still_lists_the_request_document(self):
        (self.root / "documents/plain-r01.json").write_bytes(b"{}\n")
        call = self.call()
        written = b"{}\n"
        verdict = shell.read_pick_record(call, self.folder("records"), False, 90.0, "")
        doc = inv.request_document_kept("plain-r01.json", written, shell.read_record_file(self.folder("documents"), "plain-r01.json", 1000))
        verdict = core.with_evidence(verdict, [doc], None)
        decision = self.keep(verdict, "x")
        self.assertEqual((decision.decision, decision.exit_code, decision.ending), (core.REFUSED, 1, core.REFUSED))
        self.assertEqual(self.written()["files"], [{"path": "run1/documents/plain-r01.json", "sha256": sha(written)}])

    def test_pick_call_inventory_the_request_record_is_listed_only_with_this_calls_identity(self):
        self.put()
        header = json.loads((self.root / "records/plain-r01.outcome.json").read_text())["header"]
        header = {**header, "record_type": "request"}
        good = json.dumps({"header": header, "input": json.dumps({})}).encode()
        (self.root / "records/plain-r01.request.json").write_bytes(good)
        self.assertIn("plain-r01.request.json", self.names(self.read(None)))
        for change in ({"record_version": 0}, {"record_version": 1}, {"record_version": 11}, {"record_version": 12}, {"record_version": 13}, {"record_version": 14}, {"record_version": 15}, {"record_version": 16}, {"record_version": 18}, {"record_version": "17"}, {"record_version": 17.0}, {"record_version": True}, {"record_version": None}, {"record_version": [17]},
                        {"request_id": "other"}, {"round": 9}, {"record_type": "outcome"}):
            (self.root / "records/plain-r01.request.json").write_bytes(json.dumps({"header": {**header, **change}, "input": "{}"}).encode())
            self.assertNotIn("plain-r01.request.json", self.names(self.read(None)), change)

    def test_pick_call_inventory_a_call_that_was_not_made_keeps_none(self):
        local = core.local_failure(core.REQUEST_OCCUPIED, "x")
        decision = self.keep(local)
        self.assertEqual((decision.decision, decision.exit_code), (core.LOCAL_FAILURE, 4))
        self.assertFalse((self.root / "run/inventory.json").exists())

    def test_pick_call_inventory_an_occupied_inventory_is_refused_and_untouched(self):
        self.put()
        (self.root / "run/inventory.json").write_text("mine")
        decision = self.keep(self.read(None))
        self.assertEqual((decision.decision, decision.exit_code, decision.kind, decision.ledger_write), (core.LOCAL_FAILURE, 4, inv.INVENTORY_NOT_WRITTEN, inv.LEDGER_PRIOR_STATE))
        self.assertIsNone(decision.pointer)
        self.assertEqual((self.root / "run/inventory.json").read_text(), "mine")

    def test_pick_call_inventory_a_link_at_the_name_is_not_followed(self):
        self.put()
        outside = self.root / "outside"
        (self.root / "run/inventory.json").symlink_to(outside)
        decision = self.keep(self.read(None))
        self.assertEqual((decision.exit_code, decision.kind), (4, inv.INVENTORY_NOT_WRITTEN))
        self.assertFalse(outside.exists())

    def test_pick_call_inventory_a_folder_that_cannot_be_used_is_a_local_failure(self):
        self.put()
        verdict = self.read(None)
        run = self.folder("run")
        run.close()
        decision = keep.keep_call(verdict, run, "run1", "d", "r")
        self.assertEqual((decision.exit_code, decision.kind), (4, inv.INVENTORY_NOT_WRITTEN))

    def test_pick_call_inventory_a_request_id_the_checkpoint_would_refuse_writes_nothing(self):
        self.put()
        decision = keep.keep_call(self.read(None), self.folder("run"), "Run_1", "d", "r")
        self.assertEqual((decision.exit_code, decision.kind), (4, inv.INVENTORY_POINTER_REFUSED))
        self.assertFalse((self.root / "run/inventory.json").exists())

    def test_pick_call_inventory_a_path_of_another_form_writes_nothing(self):
        self.put()
        decision = self.keep(self.read(None), records_at="../x")
        self.assertEqual((decision.exit_code, decision.kind), (4, inv.INVENTORY_NOT_WRITTEN))
        self.assertFalse((self.root / "run/inventory.json").exists())

    def test_pick_call_inventory_the_file_read_back_must_be_the_one_written(self):
        self.put()
        real = shell.read_record_file
        with mock.patch.object(keep, "read_record_file", lambda folder, name, limit: b"swapped"):
            decision = self.keep(self.read(None))
        self.assertEqual((decision.exit_code, decision.kind), (4, inv.INVENTORY_NOT_WRITTEN))
        self.assertIs(keep.read_record_file, real)

    def test_pick_call_inventory_run_pick_call_lists_the_request_document_and_compares(self):
        def fake_wait(document, shuttle_path, cap, grace):
            copy_set("plain-exit-3", self.root / "records")
            return False, ""

        records, documents = self.folder("records"), self.folder("documents")
        with mock.patch.object(shell, "_wait", fake_wait):
            verdict = shell.run_pick_call(self.call(), self.root / "none", records, documents, expected_stdout="out-text\n")
        self.assertEqual(verdict.decision, core.ACCEPTED, verdict.message)
        self.assertEqual(self.names(verdict), ["plain-r01.json", "plain-r01.outcome.json", "plain-r01.standard-error.kept", "plain-r01.standard-output.kept"])
        self.assertEqual(verdict.stdout, core.StdoutFacts(9, True))
        document = (self.root / "documents/plain-r01.json").read_bytes()
        self.assertIn(core.Kept(core.DOCUMENTS, "plain-r01.json", sha(document)), verdict.verified)

    def test_pick_call_inventory_a_request_document_swapped_after_the_run_is_not_listed(self):
        def fake_wait(document, shuttle_path, cap, grace):
            copy_set("plain-exit-3", self.root / "records")
            document.write_bytes(b"swapped")
            return False, ""

        records, documents = self.folder("records"), self.folder("documents")
        with mock.patch.object(shell, "_wait", fake_wait):
            verdict = shell.run_pick_call(self.call(), self.root / "none", records, documents)
        self.assertNotIn("plain-r01.json", self.names(verdict))


if __name__ == "__main__":
    unittest.main()
