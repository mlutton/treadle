"""Tests of treadle.shell.shuttle: the effects, on real disk and with processes.

The decisions are tested by value in test_core_shuttle.py. Here: a record and its kept files read
from a real folder (a link, a pipe, a file swapped after it was opened), and `run` against a
stand-in `shuttle` package that hands back one of the saved records (see the core tests for how
those were made), including the stop at the cap. One test, skipped unless SHUTTLE_CHECKOUT names a
Shuttle checkout, runs a plain command through the real one, and one stops a real run at the cap.
"""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "tests/data/shuttle"
sys.path.insert(0, str(ROOT))

from treadle.core import ledger as ledger_core  # noqa: E402
from treadle.core import shuttle as core  # noqa: E402
from treadle.shell import shuttle as shell  # noqa: E402
from treadle.shell import state_folder  # noqa: E402


def copy_set(name: str, into: Path) -> Path:
    """Copy one saved set into `into`, with the records folder put back. Returns the outcome record."""
    into.mkdir(parents=True, exist_ok=True)
    record = None
    for source in sorted((DATA / name).iterdir()):
        target = into / source.name
        if source.name.endswith(".outcome.json"):
            target.write_text(source.read_text().replace("{records}", str(into)))
            record = target
        else:
            shutil.copy(source, target)
    return record


class TempCase(unittest.TestCase):
    def setUp(self):
        self._scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self._scratch.cleanup)
        self.root = Path(self._scratch.name)

    def refused(self, kind: str, record: Path):
        with self.assertRaises(core.RecordRefused) as caught:
            shell.read_record(record)
        self.assertEqual(caught.exception.kind, kind)


class ReadFromDisk(TempCase):
    def test_a_record_and_its_kept_files(self):
        result = shell.read_record(copy_set("role-done", self.root))
        self.assertEqual((result.ending, result.statement["claim"]), ("ended_by_itself", "done"))
        self.assertEqual(result.record_sha256, hashlib.sha256((self.root / "slugify-r04.outcome.json").read_bytes()).hexdigest())
        self.assertEqual(result.record_path, str(self.root / "slugify-r04.outcome.json"))
        self.assertEqual(shell.read_record(copy_set("plain-exit-3", self.root / "b")).output_tail, "err-text\nout-text\n")

    def test_record_file_missing(self):
        self.refused(core.RECORD_MISSING, self.root / "nothing.outcome.json")

    def test_kept_file_changed_on_disk(self):
        record = copy_set("role-done", self.root)
        (self.root / "slugify-r04.statement.kept").write_text('{"claim": "done"}')
        self.refused(core.HASH_MISMATCH, record)

    def test_kept_file_missing_on_disk(self):
        record = copy_set("role-done", self.root)
        (self.root / "slugify-r04.statement.kept").unlink()
        self.refused(core.KEPT_FILE_UNUSABLE, record)

    def test_kept_file_that_is_a_link(self):
        record = copy_set("role-done", self.root)
        kept = self.root / "slugify-r04.statement.kept"
        real = self.root / "elsewhere"
        shutil.move(kept, real)
        kept.symlink_to(real)
        self.refused(core.KEPT_FILE_UNUSABLE, record)

    def test_kept_file_that_is_a_pipe_does_not_block(self):
        record = copy_set("plain-exit-3", self.root)
        kept = self.root / "plain-r01.standard-output.kept"
        kept.unlink()
        os.mkfifo(kept)
        self.refused(core.KEPT_FILE_UNUSABLE, record)

    def test_a_file_is_read_once_and_the_bytes_hashed_are_the_bytes_used(self):
        record = copy_set("plain-exit-3", self.root)
        output = self.root / "plain-r01.standard-output.kept"
        real_open = os.open
        swapped_after_open = []

        def open_then_replace(path, flags, *more):
            descriptor = real_open(path, flags, *more)
            if Path(path) == output and not swapped_after_open:
                swapped = self.root / "swapped"
                swapped.write_text("swapped after the check\n")
                os.replace(swapped, output)
                swapped_after_open.append(True)
            return descriptor

        with mock.patch.object(os, "open", open_then_replace):
            result = shell.read_record(record)
        self.assertEqual(swapped_after_open, [True])
        self.assertEqual(result.output_tail, "err-text\nout-text\n")

    def test_a_kept_file_over_its_limit_is_not_read_to_the_end(self):
        big = self.root / "big"
        big.write_bytes(b"x" * 100000)
        reading = shell.read_kept(str(big), limit=10)
        self.assertTrue(reading.too_large)

    def test_make_reference_reads_the_file(self):
        file = self.root / "role.md"
        file.write_text("the role\n")
        reference = shell.make_reference("role", file)
        self.assertEqual((reference.sha256, reference.size, reference.path), (hashlib.sha256(b"the role\n").hexdigest(), 9, str(file)))


def a_call(root: Path, purpose: str = "command", **more) -> core.Call:
    fields = dict(
        request_id="item-r01",
        purpose=purpose,
        thread="slugify",
        round=1,
        place=root / "place",
        argv=["/usr/bin/tool", "one", "two"],
        time_limit_seconds=30,
        changes_to_place=False,
        records=root / "records",
    )
    fields.update(more)
    return core.Call(**fields)


# A stand-in `shuttle` package: `python3 -m shuttle run <document>` reads the document and either
# copies one of the saved sets into its records folder or does what the case says.
FAKE = '''
import json, os, shutil, signal, sys, time
from pathlib import Path

document = json.loads(Path(sys.argv[2]).read_text())
case = {case!r}
records = Path(document["records_location"])
source = Path({source!r})


def write_record():
    for file in source.iterdir():
        target = records / file.name.replace({old!r}, document["request_id"])
        if file.name.endswith(".outcome.json"):
            target.write_text(file.read_text().replace("{{records}}", str(records)).replace({old!r}, document["request_id"]))
        else:
            shutil.copy(file, target)


if case == "sleep":
    Path({marker!r}).write_text(str(os.getpid()))
    time.sleep(60)
if case == "term-writes-record":
    def on_term(number, frame):
        write_record()
        Path({marker!r}).with_suffix(".stopped").write_text("asked to stop")
        sys.exit(0)
    signal.signal(signal.SIGTERM, on_term)
    Path({marker!r}).write_text(str(os.getpid()))
    time.sleep(60)
if case == "ignores-term":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    Path({marker!r}).write_text(str(os.getpid()))
    time.sleep(60)
if case == "refuse":
    print("shuttle: refused for a reason\\nmore", file=sys.stderr)
    sys.exit(2)
write_record()
if case == "copy-then-tamper":
    (records / (document["request_id"] + ".statement.kept")).write_text("{{}}")
Path({seen!r}).write_text(json.dumps(document))
'''


class Running(TempCase):
    def fake(self, case: str, saved: str | None = None, old: str = "") -> Path:
        shuttle_folder = self.root / "checkout"
        (shuttle_folder / "shuttle").mkdir(parents=True)
        (shuttle_folder / "shuttle/__init__.py").write_text("")
        (shuttle_folder / "shuttle/__main__.py").write_text(
            FAKE.format(
                case=case,
                marker=str(self.root / "pid"),
                source=str(DATA / saved) if saved else "",
                old=old,
                seen=str(self.root / "seen.json"),
            )
        )
        (self.root / "records").mkdir(exist_ok=True)
        (self.root / "documents").mkdir(exist_ok=True)
        return shuttle_folder

    def pick(self, call: core.Call, checkout: Path, **more) -> core.PickVerdict:
        with state_folder.open_state(self.root / "records") as records, state_folder.open_state(self.root / "documents") as documents:
            return shell.run_pick_call(call, checkout, records, documents, **more)

    def test_run_sends_the_document_and_reads_the_record(self):
        checkout = self.fake("copy", "plain-exit-3", "plain-r01")
        verdict = self.pick(a_call(self.root), checkout)
        result = verdict.result
        self.assertEqual((verdict.decision, verdict.exit_code, verdict.ledger_write), (core.ACCEPTED, None, core.LEDGER_CHECKPOINT))
        self.assertEqual((result.ending, result.exit_code), ("ended_by_itself", 3))
        self.assertEqual(result.output_tail, "err-text\nout-text\n")
        seen = json.loads((self.root / "seen.json").read_text())
        self.assertEqual(seen, json.loads((self.root / "documents/item-r01.json").read_text()))
        self.assertEqual(seen, core.build_document(a_call(self.root)))

    def test_no_record_when_shuttle_refuses(self):
        verdict = self.pick(a_call(self.root), self.fake("refuse"))
        self.assertEqual((verdict.decision, verdict.exit_code, verdict.ledger_write), (core.REFUSED, 1, core.LEDGER_ENDING_AND_OUTCOME))
        self.assertEqual((verdict.result.ending, verdict.result.reason_text), ("no_record", "shuttle: refused for a reason"))

    def gone(self, pid: int) -> bool:
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.1)
        return False

    def test_the_cap_stops_a_call_that_does_not_return(self):
        checkout = self.fake("sleep")
        started = time.monotonic()
        verdict = self.pick(a_call(self.root), checkout, cap_seconds=3)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual((verdict.decision, verdict.exit_code, verdict.kind), (core.STOPPED, 1, core.CAP_EXPIRED))
        self.assertEqual((verdict.result.ending, verdict.result.stopped_by_cap), ("no_record", True))
        self.assertIn("did not return within 3 seconds", verdict.result.reason_text)
        self.assertTrue(self.gone(int((self.root / "pid").read_text())))

    def test_past_the_cap_shuttle_is_asked_to_stop_and_its_record_is_read(self):
        checkout = self.fake("term-writes-record", "plain-exit-3", "plain-r01")
        verdict = self.pick(a_call(self.root), checkout, cap_seconds=3)
        self.assertTrue((self.root / "pid.stopped").exists())
        self.assertEqual((verdict.decision, verdict.exit_code), (core.ACCEPTED, None))
        result = verdict.result
        self.assertEqual((result.ending, result.exit_code, result.stopped_by_cap), ("ended_by_itself", 3, True))

    def test_shuttle_that_ignores_the_request_is_forced_after_the_grace(self):
        checkout = self.fake("ignores-term")
        started = time.monotonic()
        verdict = self.pick(a_call(self.root), checkout, cap_seconds=3, grace_seconds=1)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual((verdict.decision, verdict.result.ending, verdict.result.stopped_by_cap), (core.STOPPED, "no_record", True))
        self.assertTrue(self.gone(int((self.root / "pid").read_text())))

    def test_the_cap_follows_the_calls_own_limit(self):
        checkout = self.fake("sleep")
        started = time.monotonic()
        with mock.patch.object(core, "CALL_MARGIN_SECONDS", 1):
            verdict = self.pick(a_call(self.root, time_limit_seconds=2), checkout)
        self.assertTrue(2.5 < time.monotonic() - started < 20)
        self.assertIn("did not return within 3 seconds", verdict.result.reason_text)

    def real_place(self) -> None:
        import subprocess

        place = self.root / "place"
        place.mkdir()
        env = ledger_core.git_environment(os.environ, os.devnull)
        env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@invalid")
        (place / "a.txt").write_text("hi\n")
        for args in (["init", "-q", "."], ["add", "-A"], ["commit", "-qm", "base"]):
            subprocess.run(["git", *args], cwd=place, env=env, check=True)
        (self.root / "records").mkdir()
        (self.root / "documents").mkdir()

    @unittest.skipUnless(os.environ.get("SHUTTLE_CHECKOUT"), "SHUTTLE_CHECKOUT is not set")
    def test_a_plain_command_through_the_real_shuttle(self):
        self.real_place()
        call = a_call(self.root, argv=["/usr/bin/sh", "-c", "echo out; exit 3"], time_limit_seconds=30)
        result = self.pick(call, Path(os.environ["SHUTTLE_CHECKOUT"])).result
        self.assertEqual((result.ending, result.exit_code, result.output_tail), ("ended_by_itself", 3, "out\n"))

    @unittest.skipUnless(os.environ.get("SHUTTLE_CHECKOUT"), "SHUTTLE_CHECKOUT is not set")
    def test_a_capped_run_through_the_real_shuttle_leaves_a_record_and_no_run_area(self):
        self.real_place()
        temporary = self.root / "tmp"
        temporary.mkdir()
        call = a_call(self.root, argv=["/usr/bin/sleep", "90"], time_limit_seconds=60)
        with mock.patch.dict(os.environ, {"TMPDIR": str(temporary)}):
            result = self.pick(call, Path(os.environ["SHUTTLE_CHECKOUT"]), cap_seconds=5).result
        self.assertTrue(result.stopped_by_cap)
        self.assertNotEqual(result.ending, "no_record")
        self.assertTrue((self.root / "records/item-r01.outcome.json").is_file())
        self.assertEqual([p.name for p in temporary.glob("shuttle-run-area-*")], [])


HAND_OFF = json.loads((ROOT / "tests/data/shuttle-contract/samples/shapes/hand-off.json").read_text())["shape"]
VERDICT = json.loads((ROOT / "tests/data/shuttle-contract/samples/shapes/verdict.json").read_text())["shape"]


class PickCall(TempCase):
    """The guard of one pick's call, on real disk: each row of the table in `core.PICK_ROWS` and the rows before launch."""

    def setUp(self):
        super().setUp()
        for name in ("records", "documents"):
            (self.root / name).mkdir()
        self.opened = []

    def folder(self, name: str):
        folder = state_folder.open_state(self.root / name)
        self.opened.append(folder)
        self.addCleanup(folder.close)
        return folder

    def role_call(self, **more) -> core.Call:
        fields = dict(
            request_id="slugify-r04", instruction="do", statement_path=self.root / "documents/statement.json",
            statement_shape=HAND_OFF,
        )
        fields.update(more)
        return a_call(self.root, "role", **fields)

    def put(self, name: str = "role-done", edit=None) -> Path:
        """A saved set in the records folder, its record edited by `edit` (a function on the parsed record) if given."""
        record = copy_set(name, self.root / "records")
        if edit is not None:
            data = json.loads(record.read_text())
            edit(data)
            record.write_text(json.dumps(data))
        return record

    def read(self, call: core.Call, capped: bool = False) -> core.PickVerdict:
        return shell.read_pick_record(call, self.folder("records"), capped, 90.0, "")

    def assertRefused(self, verdict: core.PickVerdict, kind: str):
        self.assertEqual((verdict.decision, verdict.exit_code, verdict.ledger_write, verdict.kind), (core.RECORD_REFUSED, 1, core.LEDGER_ENDING_AND_OUTCOME, kind), verdict.message)
        self.assertIsNone(verdict.result)

    # Before the launch

    def start(self, call: core.Call, checkout: Path | None = None, closed: str | None = None) -> core.PickVerdict:
        records, documents = self.folder("records"), self.folder("documents")
        {"records": records, "documents": documents}.get(closed, state_folder.open_state(self.root)).close()
        return shell.run_pick_call(call, checkout or self.root / "no-shuttle", records, documents)

    def assertLocal(self, verdict: core.PickVerdict, kind: str, ledger: str = core.LEDGER_RUNNING_ONLY):
        self.assertEqual((verdict.decision, verdict.exit_code, verdict.ledger_write, verdict.kind), (core.LOCAL_FAILURE, 4, ledger, kind), verdict.message)

    def test_pick_call_record_start_request_document_occupied_is_not_replaced(self):
        (self.root / "documents/slugify-r04.json").write_text("mine")
        self.assertLocal(self.start(self.role_call()), core.REQUEST_OCCUPIED)
        self.assertEqual((self.root / "documents/slugify-r04.json").read_text(), "mine")

    def test_pick_call_record_start_request_document_that_is_a_link_is_occupied_and_not_followed(self):
        outside = self.root / "outside"
        (self.root / "documents/slugify-r04.json").symlink_to(outside)
        self.assertLocal(self.start(self.role_call()), core.REQUEST_OCCUPIED)
        self.assertFalse(outside.exists())

    def test_pick_call_record_start_outcome_record_occupied(self):
        (self.root / "records/slugify-r04.outcome.json").write_text("{}")
        self.assertLocal(self.start(self.role_call()), core.OUTCOME_OCCUPIED)
        self.assertEqual(list((self.root / "documents").iterdir()), [])

    def test_pick_call_record_start_statement_copy_destination_occupied(self):
        (self.root / "documents/statement.json").write_text("{}")
        self.assertLocal(self.start(self.role_call()), core.STATEMENT_COPY_OCCUPIED)
        self.assertEqual([p.name for p in (self.root / "documents").iterdir()], ["statement.json"])

    def test_pick_call_record_start_a_folder_that_cannot_be_used(self):
        self.assertLocal(self.start(a_call(self.root), closed="documents"), core.FOLDER_UNUSABLE)
        self.assertLocal(self.start(a_call(self.root), closed="records"), core.FOLDER_UNUSABLE)

    def test_pick_call_record_start_a_statement_copy_that_is_not_in_the_documents_folder_cannot_be_checked(self):
        self.assertLocal(self.start(self.role_call(statement_path=self.root / "elsewhere/statement.json")), core.FOLDER_UNUSABLE)

    def test_pick_call_record_start_records_folder_that_is_not_the_calls(self):
        (self.root / "other").mkdir()
        call = a_call(self.root, records=self.root / "other")
        self.assertLocal(self.start(call), core.FOLDER_UNUSABLE)

    def test_pick_call_record_start_occupied_comes_before_unusable(self):
        (self.root / "records/item-r01.outcome.json").write_text("{}")
        self.assertLocal(self.start(a_call(self.root), closed="documents"), core.OUTCOME_OCCUPIED)

    def test_pick_call_record_start_process_that_cannot_start_is_a_local_failure_with_the_request_left(self):
        with mock.patch.object(shell.subprocess, "Popen", side_effect=OSError("no")):
            verdict = self.start(a_call(self.root))
        self.assertLocal(verdict, core.PROCESS_NOT_STARTED, core.LEDGER_PRIOR_RUNNING_ONLY)
        self.assertTrue((self.root / "documents/item-r01.json").is_file())

    def test_pick_call_record_start_a_call_that_cannot_be_made_is_raised(self):
        with self.assertRaises(ValueError):
            self.start(a_call(self.root, "judge"))

    # What was left

    def test_pick_call_record_kept_files_and_statement_are_read(self):
        self.put()
        verdict = self.read(self.role_call())
        self.assertEqual((verdict.decision, verdict.exit_code, verdict.ledger_write), (core.ACCEPTED, None, core.LEDGER_CHECKPOINT))
        self.assertEqual(verdict.result.statement["claim"], "done")

    def test_pick_call_record_none_returned_and_none_before_the_cap(self):
        verdict = self.read(self.role_call())
        self.assertEqual((verdict.decision, verdict.exit_code, verdict.kind), (core.REFUSED, 1, core.NO_RECORD))
        capped = self.read(self.role_call(), capped=True)
        self.assertEqual((capped.decision, capped.exit_code, capped.kind), (core.STOPPED, 1, core.CAP_EXPIRED))

    def test_pick_call_record_a_stopped_call_with_valid_evidence_is_accepted_and_with_a_refused_record_is_refused(self):
        self.put("plain-exit-3")
        verdict = self.read(a_call(self.root, request_id="plain-r01"), capped=True)
        self.assertEqual((verdict.decision, verdict.result.stopped_by_cap), (core.ACCEPTED, True))
        (self.root / "records/plain-r01.standard-output.kept").write_text("changed")
        self.assertRefused(self.read(a_call(self.root, request_id="plain-r01"), capped=True), core.EVIDENCE_HASH_DIFFERS)

    def test_pick_call_record_exceeding_the_read_cap(self):
        self.put()
        with mock.patch.object(core, "RECORD_CAP", 100):
            self.assertRefused(self.read(self.role_call()), core.RECORD_TOO_LARGE)

    def test_pick_call_record_that_cannot_be_read(self):
        (self.root / "records/slugify-r04.outcome.json").mkdir()
        self.assertRefused(self.read(self.role_call()), core.RECORD_MISSING)

    def test_pick_call_record_that_is_a_link_is_not_followed(self):
        real = self.put().with_name("real")
        (self.root / "records/slugify-r04.outcome.json").rename(real)
        (self.root / "records/slugify-r04.outcome.json").symlink_to(real)
        self.assertRefused(self.read(self.role_call()), core.RECORD_MISSING)

    def test_pick_call_record_not_json(self):
        (self.root / "records/slugify-r04.outcome.json").write_text("not json")
        self.assertRefused(self.read(self.role_call()), core.NOT_JSON)

    def test_pick_call_record_version_unknown_is_refused_before_the_receipt_and_the_kept_files(self):
        self.put(edit=lambda r: (r["header"].update(record_version=12), r.update(receipt=5)))
        self.assertRefused(self.read(self.role_call()), core.UNKNOWN_VERSION)

    def test_pick_call_record_malformed(self):
        self.put(edit=lambda r: r["receipt"].pop("execution"))
        self.assertRefused(self.read(self.role_call()), core.MALFORMED)

    def test_pick_call_record_identity_swap_with_a_valid_shape_hash(self):
        record = self.put()
        record.rename(record.with_name("slugify-r05.outcome.json"))
        self.assertRefused(self.read(self.role_call(request_id="slugify-r05")), core.REQUEST_ID_DIFFERS)

    def test_pick_call_record_kind_thread_and_round_differ(self):
        self.put()
        self.assertRefused(self.read(a_call(self.root, "judge", request_id="slugify-r04", instruction="do", statement_path=self.root / "documents/s.json", statement_shape=VERDICT)), core.KIND_DIFFERS)
        self.assertRefused(self.read(self.role_call(thread="other")), core.THREAD_DIFFERS)
        self.assertRefused(self.read(self.role_call(round=2)), core.ROUND_DIFFERS)

    def test_pick_call_record_round_that_is_a_bool_is_not_a_number(self):
        self.put(edit=lambda r: r["header"].update(round=True))
        self.assertRefused(self.read(self.role_call()), core.ROUND_DIFFERS)

    def test_pick_call_record_request_record_naming_another_statement_copy(self):
        self.put()
        copy = {"header": self.request_header(), "input": json.dumps({"statement_location": "/elsewhere/statement.json"})}
        (self.root / "records/slugify-r04.request.json").write_text(json.dumps(copy))
        self.assertRefused(self.read(self.role_call()), core.REQUEST_RECORD_DIFFERS)
        copy["input"] = json.dumps({"statement_location": str(self.root / "documents/statement.json")})
        (self.root / "records/slugify-r04.request.json").write_text(json.dumps(copy))
        self.assertEqual(self.read(self.role_call()).decision, core.ACCEPTED)

    def request_header(self, **change) -> dict:
        header = {"record_type": "request", "record_version": core.ACCEPTED_RECORD_VERSION, "request_id": "slugify-r04", "kind": "statement_in_closing_call", "thread": "slugify", "round": 1}
        header.update(change)
        return header

    def test_pick_call_record_request_copy_whose_header_names_another_identity_or_version_is_refused(self):
        self.put()
        copy = self.root / "records/slugify-r04.request.json"
        document = json.dumps({"statement_location": str(self.root / "documents/statement.json")})
        for change in ({"request_id": "slugify-r05"}, {"kind": "plain"}, {"thread": "other"}, {"round": 2}, {"record_version": 0}, {"record_version": 1}, {"record_version": 11}, {"record_version": 12}, {"record_version": 13}, {"record_version": 14}, {"record_version": 15}, {"record_version": 16}, {"record_version": 18}, {"record_version": "17"}, {"record_version": 17.0}, {"record_version": True}, {"record_version": None}, {"record_version": [17]},
                        {"record_type": "outcome"}):
            copy.write_text(json.dumps({"header": self.request_header(**change), "input": document}))
            self.assertRefused(self.read(self.role_call()), core.REQUEST_RECORD_DIFFERS)

    def test_pick_call_record_request_copy_that_is_a_link_or_a_folder_is_refused(self):
        self.put()
        copy = self.root / "records/slugify-r04.request.json"
        copy.mkdir()
        self.assertRefused(self.read(self.role_call()), core.REQUEST_RECORD_DIFFERS)
        copy.rmdir()
        copy.symlink_to(self.root / "nothing")
        self.assertRefused(self.read(self.role_call()), core.REQUEST_RECORD_DIFFERS)

    def named(self, old: str, new: str):
        """Edit the record text: every place it names `old` names `new` instead."""
        record = self.root / "records/slugify-r04.outcome.json"
        record.write_text(record.read_text().replace(old, new))

    def test_pick_call_record_evidence_path_escapes_the_records_folder(self):
        self.put()
        for where in ("/elsewhere/slugify-r04.statement.kept", f"{self.root}/records/../slugify-r04.statement.kept", f"{self.root}/records/sub/slugify-r04.statement.kept", f"{self.root}/records/other.kept", f"{self.root}//records/slugify-r04.statement.kept", "slugify-r04.statement.kept"):
            self.put()
            self.named(f"{self.root}/records/slugify-r04.statement.kept", where)
            self.assertRefused(self.read(self.role_call()), core.EVIDENCE_ESCAPES)

    def test_pick_call_record_evidence_that_is_a_link_is_not_followed(self):
        self.put()
        kept = self.root / "records/slugify-r04.statement.kept"
        real = self.root / "real"
        kept.rename(real)
        kept.symlink_to(real)
        self.assertRefused(self.read(self.role_call()), core.EVIDENCE_LINKED)

    def test_pick_call_record_evidence_that_is_a_link_in_the_records_folder_path_is_not_the_folder_handed_in(self):
        self.put()
        (self.root / "alias").symlink_to(self.root / "records")
        self.named(f"{self.root}/records/slugify-r04.statement.kept", f"{self.root}/alias/slugify-r04.statement.kept")
        self.assertRefused(self.read(self.role_call()), core.EVIDENCE_ESCAPES)

    def test_pick_call_record_evidence_that_is_not_a_regular_file(self):
        self.put("plain-exit-3")
        kept = self.root / "records/plain-r01.standard-output.kept"
        kept.unlink()
        os.mkfifo(kept)
        self.assertRefused(self.read(a_call(self.root, request_id="plain-r01")), core.EVIDENCE_NONREGULAR)

    def test_pick_call_record_evidence_missing(self):
        self.put()
        (self.root / "records/slugify-r04.statement.kept").unlink()
        self.assertRefused(self.read(self.role_call()), core.EVIDENCE_MISSING)

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_pick_call_record_evidence_unreadable(self):
        self.put()
        kept = self.root / "records/slugify-r04.statement.kept"
        kept.chmod(0)
        self.addCleanup(kept.chmod, 0o600)
        self.assertRefused(self.read(self.role_call()), core.EVIDENCE_UNREADABLE)

    def test_pick_call_record_evidence_over_its_cap(self):
        self.put()
        with mock.patch.object(core, "STATEMENT_CAP", 5):
            self.assertRefused(self.read(self.role_call()), core.EVIDENCE_TOO_LARGE)

    def test_pick_call_record_evidence_hash_differs(self):
        self.put()
        (self.root / "records/slugify-r04.statement.kept").write_text('{"claim": "done"}')
        self.assertRefused(self.read(self.role_call()), core.EVIDENCE_HASH_DIFFERS)

    def test_pick_call_record_evidence_rows_are_taken_in_the_tables_order(self):
        self.put()
        (self.root / "records/slugify-r04.statement.kept").write_text("changed")
        (self.root / "records/slugify-r04.standard-output.kept").unlink()
        self.assertRefused(self.read(self.role_call()), core.EVIDENCE_MISSING)

    def test_pick_call_record_right_shape_without_a_kept_file_is_malformed(self):
        self.put(edit=lambda r: r["receipt"]["executor"]["statement_location"].update(state="none", value=None))
        self.assertRefused(self.read(self.role_call()), core.MALFORMED)

    def test_pick_call_record_a_named_statement_without_a_hash_is_refused(self):
        self.put(edit=lambda r: (r["receipt"]["executor"]["statement_state"].update(value="wrong_shape"), r["receipt"]["executor"]["statement_hash"].update(state="none", value=None)))
        self.assertRefused(self.read(self.role_call()), core.MALFORMED)

    def ends(self, word: str):
        return lambda r: r["receipt"]["ending"]["ending"].update(value=word)

    def test_pick_call_record_shaped_call_with_another_ending_that_leaves_a_statement(self):
        self.put(edit=self.ends("time_limit"))
        self.assertRefused(self.read(self.role_call()), core.STATEMENT_ON_OTHER_ENDING)

    def test_pick_call_record_a_wrong_shape_statement_on_another_ending_is_left_too(self):
        def edit(record):
            self.ends("time_limit")(record)
            executor = record["receipt"]["executor"]
            executor["statement_state"].update(value="wrong_shape")
        self.put(edit=edit)
        self.assertRefused(self.read(self.role_call()), core.STATEMENT_ON_OTHER_ENDING)

    def test_pick_call_record_shape_hash_differs_for_any_ending(self):
        self.put("judge-done")
        other = {"fields": [{"name": "other", "kind": "text", "about": "Something else."}]}
        call = a_call(self.root, "judge", request_id="slugify-r07", instruction="do", statement_path=self.root / "documents/s.json", statement_shape=other)
        self.assertRefused(self.read(call), core.SHAPE_HASH_DIFFERS)
        self.put("plain-exit-3", edit=lambda r: r["receipt"]["executor"]["statement_shape_hash"].update(state="value", value="0" * 64))
        self.assertRefused(self.read(a_call(self.root, request_id="plain-r01")), core.SHAPE_HASH_DIFFERS)

    def test_pick_call_record_shaped_call_that_ended_by_itself_without_a_shape_hash(self):
        def edit(record):
            executor = record["receipt"]["executor"]
            executor["statement_shape_hash"].update(state="none", value=None)
            executor["statement_state"].update(state="none", value=None)
            executor["statement_location"].update(state="none", value=None)
            executor["statement_hash"].update(state="none", value=None)
        self.put(edit=edit)
        self.assertRefused(self.read(self.role_call()), core.SHAPE_HASH_MISSING)

    def test_pick_call_record_shaped_call_with_another_ending_and_no_statement_is_accepted(self):
        def edit(record):
            executor = record["receipt"]["executor"]
            self.ends("time_limit")(record)
            for name in ("statement_shape_hash", "statement_state", "statement_location", "statement_hash"):
                executor[name].update(state="none", value=None)
        self.put(edit=edit)
        verdict = self.read(self.role_call())
        self.assertEqual((verdict.decision, verdict.exit_code, verdict.result.ending, verdict.result.statement), (core.ACCEPTED, None, "time_limit", None))

    def test_pick_call_record_malformed_statement_facts_are_refused(self):
        def clear(executor, *names):
            for name in names:
                executor[name].update(state="none", value=None)

        def bogus_state(record):
            executor = record["receipt"]["executor"]
            executor["statement_state"].update(value="bogus")
            clear(executor, "statement_location", "statement_hash")

        def file_without_state(record):
            clear(record["receipt"]["executor"], "statement_state")

        self.put(edit=bogus_state)
        self.assertRefused(self.read(self.role_call()), core.MALFORMED)
        self.put(edit=file_without_state)
        self.assertRefused(self.read(self.role_call()), core.MALFORMED)

    def test_pick_call_record_a_statement_for_a_call_that_sent_no_shape_is_refused(self):
        self.put("plain-exit-3", edit=lambda r: r["receipt"]["executor"]["statement_state"].update(state="value", value="wrong_shape"))
        self.assertRefused(self.read(a_call(self.root, request_id="plain-r01")), core.MALFORMED)

    def test_pick_call_record_an_ending_that_is_not_shuttles_is_refused(self):
        def edit(record):
            self.ends("weird")(record)
            for name in ("statement_shape_hash", "statement_state", "statement_location", "statement_hash"):
                record["receipt"]["executor"][name].update(state="none", value=None)
        self.put(edit=edit)
        self.assertRefused(self.read(self.role_call()), core.MALFORMED)

    def test_pick_call_start_a_shape_that_cannot_be_hashed_is_raised_before_shuttle_runs(self):
        with self.assertRaises(ValueError):
            self.start(self.role_call(statement_shape={"fields": ["\ud800"]}))
        self.assertEqual(list((self.root / "documents").iterdir()), [])

    def test_pick_call_record_read_record_has_no_live_identity_check(self):
        record = self.put()
        self.assertEqual(shell.read_record(record).statement["claim"], "done")
        record.rename(record.with_name("another-r09.outcome.json"))
        self.assertEqual(shell.read_record(record.with_name("another-r09.outcome.json")).statement["claim"], "done")
        self.assertRefused(self.read(self.role_call(request_id="another-r09")), core.REQUEST_ID_DIFFERS)

    def test_pick_call_record_the_records_are_read_from_the_folder_handed_in_not_from_the_text(self):
        self.put()
        (self.root / "outside").mkdir()
        shutil.copy(self.root / "records/slugify-r04.statement.kept", self.root / "outside/slugify-r04.statement.kept")
        (self.root / "records/slugify-r04.statement.kept").unlink()
        self.named(f"{self.root}/records/slugify-r04.statement.kept", f"{self.root}/outside/slugify-r04.statement.kept")
        self.assertRefused(self.read(self.role_call()), core.EVIDENCE_ESCAPES)

    def test_pick_call_record_a_whole_call_through_the_stand_in(self):
        running = Running()
        running.root = self.root
        checkout = running.fake("copy", "role-done", "slugify-r04")
        verdict = self.start(self.role_call(), checkout)
        self.assertEqual((verdict.decision, verdict.result.statement["claim"]), (core.ACCEPTED, "done"))
        self.assertTrue((self.root / "documents/slugify-r04.json").is_file())

    def test_pick_call_record_a_whole_call_that_leaves_a_changed_kept_file(self):
        running = Running()
        running.root = self.root
        checkout = running.fake("copy-then-tamper", "role-done", "slugify-r04")
        verdict = self.start(self.role_call(), checkout)
        self.assertRefused(verdict, core.EVIDENCE_HASH_DIFFERS)


class OnlyThisModuleTalksToShuttle(unittest.TestCase):
    WORDS = re.compile(
        r"format_version|record_version|records_location|fingerprint_|statement_hash|statement_location"
        r"|standard_output_kept|ended_by_itself|could_not_start|\"-m\", \"shuttle\"|refs/shuttle|\.outcome\.json"
    )

    def test_no_other_module_names_a_shuttle_field_or_starts_it(self):
        ours = {ROOT / "treadle/core/shuttle.py", ROOT / "treadle/shell/shuttle.py"}
        for path in sorted((ROOT / "treadle").rglob("*.py")):
            if path not in ours:
                self.assertIsNone(self.WORDS.search(path.read_text()), str(path.relative_to(ROOT)))


if __name__ == "__main__":
    unittest.main()
