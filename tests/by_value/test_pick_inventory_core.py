"""Tests of treadle.core.pick_inventory, by value: the stdout comparison, the inventory bytes and pointer, the decision."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import pick_checkpoint  # noqa: E402
from treadle.core import pick_inventory as inv  # noqa: E402
from treadle.core import shuttle as core  # noqa: E402

H1, H2 = "a" * 64, "b" * 64
FACTS = core.StdoutFacts


def feed(expected: bytes, blocks):
    offset, matches = 0, True
    for block in blocks:
        offset, matches = inv.compare_stdout_block(expected, offset, matches, block)
    return offset, matches


def verdict(decision=core.ACCEPTED, exit_code=None, ledger=core.LEDGER_CHECKPOINT, kind=None):
    return core.PickVerdict(decision, exit_code, ledger, kind, "m")


class Stdout(unittest.TestCase):
    def test_pick_call_inventory_long_stdout_equal_in_any_blocking(self):
        text = ("line é\n" * 30000).encode()
        for size in (1, 7, 65536, len(text)):
            blocks = [text[i : i + size] for i in range(0, len(text), size)]
            self.assertEqual(feed(text, blocks), (len(text), True))

    def test_pick_call_inventory_a_different_prefix_with_the_same_tail_differs(self):
        text = b"x" * 100000 + b"tail\n"
        other = b"y" + text[1:]
        self.assertEqual(feed(text, [other[:70000], other[70000:]]), (len(text), False))

    def test_pick_call_inventory_trailing_extra_bytes_and_a_short_output_differ(self):
        self.assertEqual(feed(b"abc", [b"abc", b"d"]), (4, False))
        self.assertEqual(feed(b"abc", [b"ab"]), (2, True))  # equal so far; the length decides
        self.assertFalse(inv.compare_stdout(b"abc", "value", FACTS(2, True)))
        self.assertTrue(inv.compare_stdout(b"abc", "value", FACTS(3, True)))

    def test_pick_call_inventory_a_mismatch_is_never_restored_by_a_later_block(self):
        self.assertEqual(feed(b"abcdef", [b"abX", b"def"]), (6, False))

    def test_pick_call_inventory_no_trimming(self):
        self.assertEqual(feed(b"a\n", [b"a"]), (1, True))
        self.assertFalse(inv.compare_stdout(b"a\n", "value", FACTS(1, True)))
        self.assertEqual(inv.expected_stdout_bytes(" a \n"), b" a \n")
        self.assertEqual(inv.expected_stdout_bytes("é"), "é".encode())

    def test_pick_call_inventory_table_of_the_comparison(self):
        rows = [
            (None, "value", FACTS(3, True), None),
            (None, "cannot tell", None, None),
            (b"abc", "value", FACTS(3, True), True),
            (b"abc", "value", FACTS(3, False), False),
            (b"", "value", FACTS(0, True), True),
            (b"", "value", FACTS(2, False), False),
            (b"", "none", None, True),
            (b"abc", "none", None, False),
            (b"abc", "cannot tell", None, False),
            (b"", "cannot tell", None, False),
            (b"abc", "not built", None, False),
            (b"abc", "value", None, False),
            (b"abc", None, None, False),
        ]
        for expected, state, facts, answer in rows:
            self.assertIs(inv.compare_stdout(expected, state, facts), answer, (expected, state, facts))

    def test_pick_call_inventory_an_expectation_that_cannot_be_utf8_or_is_not_text_is_raised(self):
        for bad in ("\ud800", 3, b"x"):
            with self.assertRaises(ValueError):
                inv.expected_stdout_bytes(bad)
        self.assertIsNone(inv.expected_stdout_bytes(None))

    def test_pick_call_inventory_facts_only_for_a_file_shown_to_be_the_records(self):
        want = core.Wanted("standard output", "/r/x", core.sha256_bytes(b"hi"), keep=4)
        good = core.Reading(4, None)
        good.add(b"hi")
        self.assertEqual(inv.stdout_facts(want, good, 2, True), FACTS(2, True))
        bad = core.Reading(4, None)
        bad.add(b"ho")
        for reading in (bad, core.Unreadable("absent"), None):
            self.assertIsNone(inv.stdout_facts(want, reading, 2, True))
        self.assertIsNone(inv.stdout_facts(None, good, 2, True))


class Document(unittest.TestCase):
    def test_pick_call_inventory_exact_format_and_order(self):
        entries = [{"sha256": H2, "path": "r1/records/b.kept"}, {"path": "r1/documents/a.json", "sha256": H1}]
        data = inv.inventory_document(entries)
        self.assertEqual(
            data,
            ('{"files":[{"path":"r1/documents/a.json","sha256":"%s"},{"path":"r1/records/b.kept","sha256":"%s"}],"version":1}' % (H1, H2)).encode(),
        )
        self.assertEqual(inv.inventory_document(list(reversed(entries))), data)
        self.assertIs(json.loads(data)["version"], 1)
        self.assertEqual(json.loads(inv.inventory_document([]))["files"], [])

    def test_pick_call_inventory_refused_entries(self):
        good = {"path": "r1/a", "sha256": H1}
        for bad in (
            "x", [1], [{"path": "r1/a"}], [{**good, "extra": 1}], [{"path": "/r1/a", "sha256": H1}], [{"path": "r1/../a", "sha256": H1}],
            [{"path": "r1/./a", "sha256": H1}], [{"path": "r1//a", "sha256": H1}], [{"path": "", "sha256": H1}],
            [{"path": "a/" * 10 + "a", "sha256": H1}], [{"path": "r1/a b", "sha256": H1}], [{"path": "r1/" + "a" * 101, "sha256": H1}],
            [{"path": "r1/a", "sha256": "A" * 64}], [{"path": "r1/a", "sha256": "a" * 63}], [{"path": "r1/a", "sha256": 5}],
            [good, good], [good, {**good, "sha256": H2}],
        ):
            result = inv.inventory_document(bad)
            self.assertIsInstance(result, inv.Refusal, bad)
            self.assertEqual(result.kind, inv.INVENTORY_NOT_WRITTEN)
        self.assertIsInstance(inv.inventory_document([{"path": "a/" * 9 + "a", "sha256": H1}]), bytes)

    def test_pick_call_inventory_path_form_is_the_outcome_shapes(self):
        shape = json.loads((ROOT / "treadle/data/outcome-1.json").read_text())
        self.assertEqual(shape["defs"]["relative_path"]["pattern"] if "defs" in shape else self.find(shape, "relative_path"), inv.RELATIVE_PATH.pattern)

    @staticmethod
    def find(shape, name):
        for key in ("$defs", "definitions", "types", "refs"):
            if key in shape and name in shape[key]:
                return shape[key][name]["pattern"]
        stack = [shape]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                if name in item and isinstance(item[name], dict) and "pattern" in item[name]:
                    return item[name]["pattern"]
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
        raise AssertionError("no relative_path definition")

    def test_pick_call_inventory_entries_of_the_verified_files(self):
        kept = [core.Kept(core.RECORDS, "x.outcome.json", H1), core.Kept(core.DOCUMENTS, "x.json", H2), core.Kept(core.RECORDS, "x.outcome.json", H1)]
        self.assertEqual(
            inv.entries_of(kept, "x/documents", "x/records"),
            [{"path": "x/documents/x.json", "sha256": H2}, {"path": "x/records/x.outcome.json", "sha256": H1}],
        )
        conflict = inv.entries_of([core.Kept(core.RECORDS, "a", H1), core.Kept(core.RECORDS, "a", H2)], "d", "r")
        self.assertIsInstance(conflict, inv.Refusal)
        self.assertEqual(inv.entries_of([], "d", "r"), [])
        self.assertIsInstance(inv.inventory_document(inv.entries_of([core.Kept(core.RECORDS, "a", H1)], "/d", "../r")), inv.Refusal)


class Pointer(unittest.TestCase):
    def test_pick_call_inventory_pointer_is_what_the_checkpoint_accepts(self):
        pointer = inv.inventory_pointer("run-1", H1)
        self.assertEqual(pointer, {"path": "run-1/inventory.json", "sha256": H1})
        started = [{"state": "started", "seq": 1}]
        running = pick_checkpoint.running_line(started, "fact", "run-1")
        previous = [*started, {**running, "state": "running", "seq": 2}]
        line = pick_checkpoint.settled_line(previous, "fact", "run-1", pointer, None, False, True)
        self.assertEqual(line["evidence"], pointer)

    def test_pick_call_inventory_pointer_refused(self):
        for request_id, digest in (("Run-1", H1), ("run_1", H1), ("", H1), ("-a", H1), ("a" * 65, H1), (5, H1), ("run-1", "A" * 64), ("run-1", "a" * 63), ("run-1", None)):
            result = inv.inventory_pointer(request_id, digest)
            self.assertIsInstance(result, inv.Refusal, (request_id, digest))
            self.assertEqual(result.kind, inv.INVENTORY_POINTER_REFUSED)


class Settle(unittest.TestCase):
    POINTER = {"path": "r/inventory.json", "sha256": H1}

    def test_pick_call_inventory_the_rows(self):
        accepted = verdict()
        POINTER = self.POINTER
        rows = [
            # verdict, equal, kept, decision, exit, ending, ledger
            (verdict(core.LOCAL_FAILURE, 4, core.LEDGER_RUNNING_ONLY, core.REQUEST_OCCUPIED), None, None, core.LOCAL_FAILURE, 4, None, core.LEDGER_RUNNING_ONLY),
            (verdict(core.LOCAL_FAILURE, 4, core.LEDGER_PRIOR_RUNNING_ONLY, core.PROCESS_NOT_STARTED), False, None, core.LOCAL_FAILURE, 4, None, core.LEDGER_PRIOR_RUNNING_ONLY),
            (accepted, True, inv.Refusal(inv.INVENTORY_NOT_WRITTEN, "x"), core.LOCAL_FAILURE, 4, None, inv.LEDGER_PRIOR_STATE),
            (accepted, False, inv.Refusal(inv.INVENTORY_POINTER_REFUSED, "x"), core.LOCAL_FAILURE, 4, None, inv.LEDGER_PRIOR_STATE),
            (verdict(core.RECORD_REFUSED, 1, core.LEDGER_ENDING_AND_OUTCOME, core.EVIDENCE_HASH_DIFFERS), None, inv.Refusal(inv.INVENTORY_NOT_WRITTEN, "x"), core.LOCAL_FAILURE, 4, None, inv.LEDGER_PRIOR_STATE),
            (verdict(core.RECORD_REFUSED, 1, core.LEDGER_ENDING_AND_OUTCOME, core.EVIDENCE_HASH_DIFFERS), None, POINTER, core.RECORD_REFUSED, 1, core.RECORD_REFUSED, inv.LEDGER_POINTER_AND_ENDING),
            (verdict(core.REFUSED, 1, core.LEDGER_ENDING_AND_OUTCOME, core.NO_RECORD), None, POINTER, core.REFUSED, 1, core.REFUSED, inv.LEDGER_POINTER_AND_ENDING),
            (verdict(core.STOPPED, 1, core.LEDGER_ENDING_AND_OUTCOME, core.CAP_EXPIRED), None, POINTER, core.STOPPED, 1, core.STOPPED, inv.LEDGER_POINTER_AND_ENDING),
            (accepted, False, POINTER, inv.FACTS_NOT_MET, 1, inv.FACTS_NOT_MET, inv.LEDGER_POINTER_AND_ENDING),
            (accepted, True, POINTER, core.ACCEPTED, None, None, inv.LEDGER_POINTER),
            (accepted, None, POINTER, core.ACCEPTED, None, None, inv.LEDGER_POINTER),
        ]
        for given, equal, kept, decision, exit_code, ending, ledger in rows:
            got = inv.settle(given, equal, kept)
            self.assertEqual((got.decision, got.exit_code, got.ending, got.ledger_write), (decision, exit_code, ending, ledger), (given.decision, equal, kept))
            self.assertEqual(got.pointer, kept if isinstance(kept, dict) else None)

    def test_pick_call_inventory_a_refused_record_stays_refused_whatever_the_expectation(self):
        refused = verdict(core.RECORD_REFUSED, 1, core.LEDGER_ENDING_AND_OUTCOME, core.EVIDENCE_HASH_DIFFERS)
        for equal in (None, True, False):
            got = inv.settle(refused, equal, self.POINTER)
            self.assertEqual((got.decision, got.kind, got.exit_code), (core.RECORD_REFUSED, core.EVIDENCE_HASH_DIFFERS, 1))

    def test_pick_call_inventory_met_is_carried(self):
        self.assertIs(inv.settle(verdict(), True, self.POINTER).met, True)
        self.assertIs(inv.settle(verdict(), None, self.POINTER).met, None)
        self.assertIs(inv.settle(verdict(), False, self.POINTER).met, False)


class Evidence(unittest.TestCase):
    REQUEST = core.Call("item-r01", "command", "slugify", 1, "/p", ["/x"], 5, False, "/records")

    def test_pick_call_inventory_the_request_document_must_read_back_as_written(self):
        self.assertEqual(inv.request_document_kept("a.json", b"doc", b"doc"), core.Kept(core.DOCUMENTS, "a.json", core.sha256_bytes(b"doc")))
        for found in (b"other", core.Unreadable("absent")):
            self.assertIsNone(inv.request_document_kept("a.json", b"doc", found))

    def header(self, **change):
        header = {"record_id": "0" * 32, "record_type": "request", "time": "t", "request_id": "item-r01", "thread": "slugify", "round": 1,
                  "parent_session": "none", "asked_by": "none", "kind": "plain", "executor_name": "command", "record_version": 17}
        header.update(change)
        return header

    def record(self, header, document=None):
        return json.dumps({"header": header, "input": json.dumps(document or {})}).encode()

    def test_pick_call_inventory_a_request_record_needs_its_identity_and_version(self):
        self.assertIsNotNone(inv.request_record_kept("n", self.record(self.header()), self.REQUEST))
        for change in (
            {"record_type": "outcome"}, {"request_id": "other"}, {"kind": "statement_in_notice"}, {"thread": "t2"}, {"round": 2},
            {"round": True}, {"record_version": 0}, {"record_version": 1}, {"record_version": 11}, {"record_version": 12}, {"record_version": 13}, {"record_version": 14},
            {"record_version": 15}, {"record_version": 16}, {"record_version": 18}, {"record_version": "17"}, {"record_version": 17.0}, {"record_version": True},
            {"record_version": None}, {"record_version": [17]},
        ):
            self.assertIsNone(inv.request_record_kept("n", self.record(self.header(**change)), self.REQUEST), change)
        for found in (b"not json", core.Unreadable("absent"), json.dumps({"input": "{}"}).encode(), json.dumps({"header": 1, "input": "{}"}).encode()):
            self.assertIsNone(inv.request_record_kept("n", found, self.REQUEST))

    def test_pick_call_inventory_a_request_record_must_name_the_statement_copy_the_call_asked_for(self):
        self.assertIsNone(inv.request_record_kept("n", self.record(self.header(), {"statement_location": "/elsewhere"}), self.REQUEST))

    def test_pick_call_inventory_the_outcome_record_entry(self):
        self.assertEqual(inv.outcome_record_kept("o", b"rec"), core.Kept(core.RECORDS, "o", core.sha256_bytes(b"rec")))


if __name__ == "__main__":
    unittest.main()
