"""Tests of treadle.core.shuttle, by value: no temporary folder, no process, no clock.

The records under tests/data/shuttle were left by Shuttle's command driver on a stand-in program
(record version 17): a plain command that ends with exit code 0, a plain command that ends with
exit code 3 and writes to both output streams, a role call that changed one file and kept a
statement, a role call whose program was not found, and a judge call that kept a statement.
tests/data/shuttle/make_records.py makes them again and says what it substitutes so no path or
host name of the machine that made them is kept. The kept files (output, statement) are byte for
byte what Shuttle kept, so every hash in a record holds.

This file reads those bytes once, at import, and hands them to the core as values: the record's
bytes, and each kept file's bytes fed to a `Reading` as the shell would feed them.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "tests/data/shuttle"
sys.path.insert(0, str(ROOT))

from treadle.core import shuttle as core  # noqa: E402

FOLDER = "/records"
VERDICT = json.loads((ROOT / "tests/data/shuttle-contract/samples/shapes/verdict.json").read_text())["shape"]
HAND_OFF = json.loads((ROOT / "tests/data/shuttle-contract/samples/shapes/hand-off.json").read_text())["shape"]


def load(name: str) -> tuple[dict, dict]:
    """A saved set: the record as a dict (the records folder put in place) and the kept files' bytes by path."""
    record, files = None, {}
    for source in sorted((DATA / name).iterdir()):
        if source.name.endswith(".outcome.json"):
            record = json.loads(source.read_text().replace("{records}", FOLDER))
        else:
            files[f"{FOLDER}/{source.name}"] = source.read_bytes()
    return record, files


SETS = {name: load(name) for name in sorted(p.name for p in DATA.iterdir() if p.is_dir())}


def encode(record) -> bytes:
    return json.dumps(record).encode()


def readings_for(plan: core.Plan, files: dict) -> dict:
    """What the shell would hand back: each wanted file fed to a `Reading` in small blocks, or unreadable."""
    readings = {}
    for want in plan.wanted:
        data = files.get(want.path)
        if data is None:
            readings[want.role] = core.Unreadable("FileNotFoundError")
            continue
        reading = core.Reading(want.keep, want.limit)
        for at in range(0, len(data), 7):
            if not reading.add(data[at : at + 7]):
                break
        readings[want.role] = reading
    return readings


def judge(record, files: dict, capped: bool = False) -> core.Result:
    data = record if isinstance(record, bytes) else encode(record)
    plan = core.judge_record(data, f"{FOLDER}/x.outcome.json")
    return core.finish(plan, readings_for(plan, files), capped)


def edited(name: str, change) -> tuple[dict, dict]:
    record, files = load(name)
    change(record)
    return record, files


class Refused(unittest.TestCase):
    def refused(self, kind: str, record, files: dict | None = None) -> core.RecordRefused:
        with self.assertRaises(core.RecordRefused) as caught:
            judge(record, files or {})
        self.assertEqual(caught.exception.kind, kind)
        return caught.exception


class ReadRealRecords(unittest.TestCase):
    def test_plain_exit_0(self):
        result = judge(*SETS["plain-exit-0"])
        self.assertEqual((result.ending, result.exit_code, result.changed_nothing), ("ended_by_itself", 0, True))
        self.assertEqual(result.commit_before, result.commit_after)
        self.assertRegex(result.commit_after, r"^[0-9a-f]{40}$")
        self.assertIsNone(result.statement)
        self.assertEqual(result.output_tail, "")
        self.assertEqual(result.record_sha256, core.sha256_bytes(encode(SETS["plain-exit-0"][0])))
        self.assertEqual(result.record_path, f"{FOLDER}/x.outcome.json")

    def test_plain_exit_3_keeps_both_streams(self):
        result = judge(*SETS["plain-exit-3"])
        self.assertEqual((result.ending, result.exit_code), ("ended_by_itself", 3))
        self.assertEqual(result.output_tail, "err-text\nout-text\n")

    def test_role_done_has_the_statement_and_the_change(self):
        result = judge(*SETS["role-done"])
        self.assertEqual((result.ending, result.exit_code, result.changed_nothing), ("ended_by_itself", 0, False))
        self.assertNotEqual(result.commit_before, result.commit_after)
        self.assertEqual((result.files_added, result.files_changed, result.files_deleted), (0, 1, 0))
        self.assertEqual(result.statement_state, "right_shape")
        self.assertEqual(result.statement["claim"], "done")
        self.assertEqual(set(result.reference_hashes), {"roles-builder-how-to-hand-back", "roles-builder-what-a-builder-does", "models-stand-in-wording"})
        self.assertEqual(result.statement_path, f"{FOLDER}/slugify-r04.statement.kept")

    def test_a_role_call_that_could_not_start(self):
        result = judge(*SETS["role-could-not-start"])
        self.assertEqual((result.ending, result.reason, result.exit_code), ("could_not_start", "tool_not_installed", None))
        self.assertIsNone(result.commit_after)
        self.assertIsNone(result.statement)

    def test_judge_done_has_the_statement(self):
        result = judge(*SETS["judge-done"])
        self.assertEqual(result.ending, "ended_by_itself")
        self.assertEqual(result.statement["verdict"], "pass")
        self.assertEqual(result.statement_shape_hash, core.shape_hash(VERDICT))

    def test_the_plan_names_the_kept_files_and_how_much_of_each(self):
        plan = core.judge_record(encode(SETS["role-done"][0]))
        self.assertEqual([w.role for w in plan.wanted], ["standard error", "standard output", "statement"])
        self.assertEqual([(w.keep, w.limit) for w in plan.wanted], [(core.TAIL_BYTES, None), (core.TAIL_BYTES, None), (None, core.STATEMENT_CAP)])
        self.assertEqual(core.judge_record(encode(SETS["role-could-not-start"][0])).wanted, ())

    def test_capped_is_passed_on(self):
        self.assertTrue(judge(*SETS["plain-exit-0"], capped=True).stopped_by_cap)
        self.assertFalse(judge(*SETS["plain-exit-0"]).stopped_by_cap)


class EverythingStopped(Refused):
    """The record's `ending.everything_stopped` reaches the result: true, false, no value, and a field that is not a Boolean."""

    def stopped_as(self, pair):
        return judge(*edited("plain-exit-0", lambda d: d["receipt"]["ending"].update(everything_stopped=pair))).everything_stopped

    def test_a_saved_record_says_everything_stopped(self):
        self.assertIs(judge(*SETS["plain-exit-0"]).everything_stopped, True)

    def test_true_and_false_are_told_apart(self):
        self.assertIs(self.stopped_as({"state": "value", "value": True}), True)
        self.assertIs(self.stopped_as({"state": "value", "value": False}), False)

    def test_a_field_with_no_value_is_none(self):
        self.assertIsNone(self.stopped_as({"state": "none", "value": None}))

    def test_a_record_without_the_field_gives_none(self):
        self.assertIsNone(judge(*edited("plain-exit-0", lambda d: d["receipt"]["ending"].pop("everything_stopped"))).everything_stopped)

    def test_a_value_that_is_not_a_boolean_is_malformed(self):
        for value in ("true", 1, None, {"x": 1}):
            self.refused(core.MALFORMED, *edited("plain-exit-0", lambda d, v=value: d["receipt"]["ending"].update(everything_stopped={"state": "value", "value": v})))

    def test_a_field_not_in_the_pair_form_is_malformed(self):
        for pair in (True, "x", {"state": "value"}, {"value": True}):
            self.refused(core.MALFORMED, *edited("plain-exit-0", lambda d, p=pair: d["receipt"]["ending"].update(everything_stopped=p)))

    def test_a_result_built_by_hand_has_none_so_older_callers_keep_working(self):
        self.assertIsNone(core.Result(ending="no_record").everything_stopped)


class RefusedRecords(Refused):
    def test_not_json(self):
        for data in (b"", b"{", b"not json at all", b"\xff"):
            self.refused(core.NOT_JSON, data)

    def test_json_that_is_not_a_record_has_no_version(self):
        for data in (b"[]", b"12", b"null", b'{"header": []}', b"{}"):
            self.refused(core.UNKNOWN_VERSION, data)

    def test_unknown_versions(self):
        for version in (0, 1, 11, 12, 13, 14, 15, 16, 18, "17", 17.0, True, None, [17]):
            self.refused(core.UNKNOWN_VERSION, *edited("plain-exit-0", lambda d, v=version: d["header"].update(record_version=v)))

    def test_version_is_refused_before_any_other_field_is_read(self):
        def change(data):
            data["header"]["record_version"] = 12
            data["receipt"] = "this is not a receipt"

        self.refused(core.UNKNOWN_VERSION, *edited("role-done", change))

    def test_version_is_refused_before_kept_files_are_looked_at(self):
        record, _ = edited("role-done", lambda d: d["header"].update(record_version=12))
        self.refused(core.UNKNOWN_VERSION, record, {})

    def test_receipt_that_is_not_an_object(self):
        for receipt in ("text", [], None, 3):
            self.refused(core.MALFORMED, *edited("plain-exit-0", lambda d, r=receipt: d.update(receipt=r)))

    def test_the_accepted_version_without_the_parts_the_module_reads(self):
        header = {"record_version": 17}
        for data in ({"header": header}, {"header": header, "receipt": {}}, {"header": header, "receipt": {"ending": {}, "execution": {}, "executor": {}}}):
            self.refused(core.MALFORMED, data)

    def test_no_ending_word(self):
        for pair in ({"state": "none", "value": None}, {"state": "value", "value": {"x": 1}}, {"state": "value", "value": 5}):
            self.refused(core.MALFORMED, *edited("plain-exit-0", lambda d, p=pair: d["receipt"]["ending"].update(ending=p)))

    def test_a_field_of_the_wrong_type(self):
        changes = (
            ("execution", "exit_code", "3"),
            ("execution", "exit_code", True),
            ("execution", "changed_nothing", 1),
            ("execution", "fingerprint_after", 7),
            ("execution", "reference_hashes", ["x"]),
            ("ending", "reason_text", {"a": 1}),
        )
        for part, name, value in changes:
            self.refused(core.MALFORMED, *edited("plain-exit-0", lambda d, a=(part, name, value): d["receipt"][a[0]].update({a[1]: {"state": "value", "value": a[2]}})))

    def test_a_field_that_is_missing(self):
        self.refused(core.MALFORMED, *edited("plain-exit-0", lambda d: d["receipt"]["execution"].pop("exit_code")))

    def test_kept_file_named_without_its_hash(self):
        self.refused(core.MALFORMED, *edited("plain-exit-3", lambda d: d["receipt"]["execution"]["standard_output_kept"]["value"].pop("hash")))

    def test_statement_of_the_right_shape_without_a_place_or_a_hash(self):
        self.refused(core.MALFORMED, *edited("role-done", lambda d: d["receipt"]["executor"].update(statement_location={"state": "none", "value": None})))
        self.refused(core.MALFORMED, *edited("role-done", lambda d: d["receipt"]["executor"].update(statement_hash={"state": "none", "value": None})))

    def test_a_deeply_nested_record(self):
        self.refused(core.NOT_JSON, b"[" * 100000)

    def test_a_record_too_large(self):
        with mock.patch.object(core, "RECORD_CAP", 10):
            self.refused(core.MALFORMED, *SETS["plain-exit-0"])

    def test_the_record_gone_is_its_own_kind(self):
        self.assertEqual(core.record_unreadable("FileNotFoundError").kind, core.RECORD_MISSING)


class RefusedKeptFiles(Refused):
    def with_file(self, name: str, path: str, data):
        record, files = load(name)
        files = dict(files)
        if data is None:
            files.pop(path)
        else:
            files[path] = data
        return record, files

    def statement_with(self, text: bytes):
        record, files = load("role-done")
        record["receipt"]["executor"]["statement_hash"]["value"] = core.sha256_bytes(text)
        files[f"{FOLDER}/slugify-r04.statement.kept"] = text
        return record, files

    def test_statement_hash_mismatch(self):
        self.refused(core.HASH_MISMATCH, *self.with_file("role-done", f"{FOLDER}/slugify-r04.statement.kept", b'{"claim": "blocked"}'))

    def test_standard_output_hash_mismatch(self):
        self.refused(core.HASH_MISMATCH, *self.with_file("plain-exit-3", f"{FOLDER}/plain-r01.standard-output.kept", b"changed\n"))

    def test_standard_error_hash_mismatch(self):
        old = SETS["plain-exit-3"][1][f"{FOLDER}/plain-r01.standard-error.kept"]
        self.refused(core.HASH_MISMATCH, *self.with_file("plain-exit-3", f"{FOLDER}/plain-r01.standard-error.kept", old + b"more"))

    def test_kept_file_missing(self):
        self.refused(core.KEPT_FILE_UNUSABLE, *self.with_file("role-done", f"{FOLDER}/slugify-r04.statement.kept", None))

    def test_kept_output_missing(self):
        self.refused(core.KEPT_FILE_UNUSABLE, *self.with_file("plain-exit-0", f"{FOLDER}/slugify-r02.standard-output.kept", None))

    def test_kept_file_the_shell_could_not_read_as_a_plain_file(self):
        record, files = SETS["role-done"]
        plan = core.judge_record(encode(record))
        readings = readings_for(plan, files)
        readings["statement"] = core.Unreadable(core.NOT_A_PLAIN_FILE)
        with self.assertRaises(core.RecordRefused) as caught:
            core.finish(plan, readings)
        self.assertEqual(caught.exception.kind, core.KEPT_FILE_UNUSABLE)
        self.assertIn("not a plain file", str(caught.exception))

    def test_an_empty_hash_in_the_record(self):
        record, files = edited("plain-exit-3", lambda d: d["receipt"]["execution"]["standard_output_kept"]["value"].update(hash=""))
        self.refused(core.KEPT_FILE_UNUSABLE, record, files)

    def test_statement_too_large(self):
        record, files = SETS["role-done"]
        with mock.patch.object(core, "STATEMENT_CAP", 10):
            self.refused(core.KEPT_FILE_UNUSABLE, record, files)

    def test_statement_that_matches_but_is_not_json(self):
        self.refused(core.NOT_JSON, *self.statement_with(b"not json"))

    def test_statement_that_matches_but_is_not_an_object(self):
        self.refused(core.MALFORMED, *self.statement_with(b"[1, 2]"))

    def test_a_deeply_nested_statement(self):
        self.refused(core.NOT_JSON, *self.statement_with(b"[" * 100000))

    def test_nothing_of_a_file_is_used_before_its_hash_matched(self):
        record, files = self.with_file("plain-exit-3", f"{FOLDER}/plain-r01.standard-output.kept", b"changed\n")
        plan = core.judge_record(encode(record))
        with self.assertRaises(core.RecordRefused):
            core.finish(plan, readings_for(plan, files))
        self.assertEqual(plan.result.output_tail, "")


class Readings(unittest.TestCase):
    def feed(self, reading: core.Reading, data: bytes, step: int) -> None:
        for at in range(0, len(data), step):
            if not reading.add(data[at : at + step]):
                break

    def test_the_hash_does_not_depend_on_the_blocks(self):
        data = bytes(range(256)) * 10
        for step in (1, 7, 4096, len(data)):
            reading = core.Reading()
            self.feed(reading, data, step)
            self.assertEqual(reading.sha256, core.sha256_bytes(data))
            self.assertEqual(reading.kept, data)

    def test_keep_holds_the_end(self):
        reading = core.Reading(keep=5)
        self.feed(reading, b"0123456789", 3)
        self.assertEqual(reading.kept, b"56789")

    def test_a_limit_stops_the_reading_and_says_so(self):
        reading = core.Reading(limit=10)
        self.assertTrue(reading.add(b"0123456"))
        self.assertFalse(reading.add(b"789abc"))
        self.assertTrue(reading.too_large)

    def test_a_file_exactly_at_the_limit_is_not_too_large(self):
        reading = core.Reading(limit=10)
        self.assertTrue(reading.add(b"0123456789"))
        self.assertFalse(reading.too_large)

    def test_a_long_output_gives_a_tail_cut_in_a_character_that_still_decodes(self):
        big = ("é" * 10000 + "x").encode()
        record, files = load("plain-exit-3")
        record["receipt"]["execution"]["standard_output_kept"]["value"]["hash"] = core.sha256_bytes(big)
        files[f"{FOLDER}/plain-r01.standard-output.kept"] = big
        result = judge(record, files)
        self.assertEqual(len(result.output_tail), core.OUTPUT_CAP)
        self.assertTrue(result.output_tail.endswith("éx"))


def a_call(**more) -> core.Call:
    fields = dict(
        request_id="item-r01",
        purpose="command",
        thread="item",
        round=1,
        place="/work/place",
        argv=["/usr/bin/tool", "one", "two"],
        time_limit_seconds=30,
        changes_to_place=False,
        records="/work/records",
    )
    fields.update(more)
    return core.Call(**fields)


def request_header(**change) -> dict:
    """A request record's header that matches `a_call()`, with `change` applied."""
    header = {"record_type": "request", "record_version": core.ACCEPTED_RECORD_VERSION, "request_id": "item-r01", "kind": "plain", "thread": "item", "round": 1}
    header.update(change)
    return header


def request_copy(document, header=None, raw: bool = False, **change) -> bytes:
    """Shuttle's copy of a request as bytes: the header that matches `a_call()` (or `header`) with `change`, and the input
    document written as JSON (or `document` as it is, with `raw`)."""
    header = request_header(**change) if header is None else header
    return json.dumps({"header": header, "input": document if raw else json.dumps(document)}).encode()


class Requests(unittest.TestCase):
    def test_the_accepted_versions_are_stated(self):
        self.assertEqual(core.ACCEPTED_RECORD_VERSION, 17)
        self.assertEqual(core.ACCEPTED_INPUT_VERSION, 4)
        self.assertEqual(core.build_document(a_call())["format_version"], 4)

    def test_the_three_kinds(self):
        asks = dict(instruction="do", statement_path="/s.json", statement_shape=VERDICT)
        kinds = {p: core.build_document(a_call(purpose=p, **({} if p == "command" else asks)))["kind"] for p in ("command", "role", "judge")}
        self.assertEqual(kinds, {"command": "plain", "role": "statement_in_closing_call", "judge": "statement_in_notice"})

    def test_a_command_request(self):
        document = core.build_document(a_call())
        self.assertEqual(document["executor"], {"name": "command", "settings": {"command": "/usr/bin/tool", "arguments": ["one", "two"]}})
        self.assertEqual(document["changes_to_place"], "not")
        self.assertEqual((document["place"], document["records_location"]), ("/work/place", "/work/records"))
        self.assertEqual((document["request_id"], document["thread"], document["round"]), ("item-r01", "item", 1))
        for absent in ("instruction", "references", "reach", "statement_location", "statement_shape"):
            self.assertNotIn(absent, document)

    def test_a_role_request_carries_instruction_references_reach_and_statement_place(self):
        reference = core.make_reference("role", "/work/role.md", b"the role\n")
        call = a_call(purpose="role", changes_to_place=True, instruction="do the work", references=(reference,), visible=("/work/seen",), statement_path="/work/statement.json", statement_shape=HAND_OFF)
        document = core.build_document(call)
        self.assertEqual(document["changes_to_place"], "allowed")
        self.assertEqual(document["instruction_hash"], core.sha256_text("do the work"))
        self.assertEqual(document["references"], [{"name": "role", "path": "/work/role.md", "hash": core.sha256_bytes(b"the role\n"), "size": 9, "hash_source": "caller"}])
        self.assertEqual(document["reach"], {"visible": ["/work/seen"]})
        self.assertEqual(document["statement_location"], "/work/statement.json")
        self.assertEqual(document["statement_shape"], HAND_OFF)

    def test_a_statement_purpose_without_a_part_its_kind_needs_is_refused(self):
        whole = dict(instruction="do", statement_path="/s.json", statement_shape=VERDICT)
        for purpose in ("role", "judge"):
            core.build_document(a_call(purpose=purpose, **whole))
            for part in whole:
                with self.subTest(purpose=purpose, part=part), self.assertRaises(ValueError):
                    core.build_document(a_call(purpose=purpose, **dict(whole, **{part: None})))

    def test_a_command_with_a_shape_or_a_statement_path_is_refused(self):
        for more in ({"statement_shape": VERDICT}, {"statement_path": "/s.json"}):
            with self.assertRaises(ValueError):
                core.build_document(a_call(**more))

    def test_unknown_purpose_is_refused(self):
        with self.assertRaises(ValueError):
            core.build_document(a_call(purpose="codex"))

    def test_request_id_must_be_a_plain_name(self):
        for bad in ("", "../x", "a/b", ".hidden", "a b", "-x", "a.b", "a" * 65, "a\n"):
            with self.assertRaises(ValueError, msg=bad):
                core.build_document(a_call(request_id=bad))

    def test_a_request_id_is_used_once(self):
        core.refuse_reused_request("item-r01", False)
        with self.assertRaises(ValueError):
            core.refuse_reused_request("item-r01", True)

    def test_the_documents_text_and_the_records_name(self):
        document = core.build_document(a_call())
        self.assertEqual(json.loads(core.document_text(document)), document)
        self.assertTrue(core.document_text(document).endswith("\n"))
        self.assertEqual(core.record_name("item-r01"), "item-r01.outcome.json")


class RepeatedKeys(Refused):
    """A key held twice in an object is refused at any depth, in each document read: the last one never wins.
    The text is written by hand because `json.dumps` cannot repeat a key."""

    def outcome(self, where: str) -> bytes:
        """A saved outcome record whose text holds one key twice: in the header, or below it (the receipt)."""
        record, _ = load("role-done")
        text = json.dumps(record)
        before, after = {"header": ('"header": {', '"header": {"round": 2, '), "below": ('"receipt": {', '"receipt": {"executor": {}, ')}[where]
        self.assertIn(before, text)
        return text.replace(before, after, 1).encode()

    def test_an_outcome_record_that_repeats_a_header_key(self):
        refused = self.refused(core.NOT_JSON, self.outcome("header"))
        self.assertIn("'round'", str(refused))

    def test_an_outcome_record_that_repeats_a_key_below_the_header(self):
        refused = self.refused(core.NOT_JSON, self.outcome("below"))
        self.assertIn("'executor'", str(refused))

    def test_a_pick_call_outcome_record_that_repeats_a_key(self):
        """The call matches the record's identity (the last value of the repeated `round` is the call's), so only the repeat refuses it."""
        call = a_call(purpose="role", request_id="slugify-r04", thread="slugify", round=1, records=FOLDER,
                      instruction="do", statement_path="/s.json", statement_shape=HAND_OFF)
        record, _ = load("role-done")
        core.judge_pick_record(encode(record), f"{FOLDER}/slugify-r04.outcome.json", call)  # the plain record is accepted
        for where in ("header", "below"):
            with self.subTest(where), self.assertRaises(core.RecordRefused) as caught:
                core.judge_pick_record(self.outcome(where), f"{FOLDER}/slugify-r04.outcome.json", call)
            self.assertEqual(caught.exception.kind, core.NOT_JSON)

    def test_a_kept_statement_that_repeats_a_key(self):
        text = b'{"claim": "done", "claim": "done"}'
        record, files = load("role-done")
        record["receipt"]["executor"]["statement_hash"]["value"] = core.sha256_bytes(text)
        files[f"{FOLDER}/slugify-r04.statement.kept"] = text
        self.assertIn("'claim'", str(self.refused(core.NOT_JSON, record, files)))

    def test_a_request_copy_that_repeats_a_header_key(self):
        data = request_copy({}).replace(b'"header": {', b'"header": {"round": 2, ', 1)
        self.assertEqual(core.check_request_record(data, a_call()).kind, core.REQUEST_RECORD_DIFFERS)

    def test_a_request_copy_that_repeats_a_key_below_the_header(self):
        data = request_copy({}).replace(b'"input": ', b'"input": "{}", "input": ', 1)
        self.assertEqual(core.check_request_record(data, a_call()).kind, core.REQUEST_RECORD_DIFFERS)

    def test_a_request_copys_input_that_repeats_a_key(self):
        data = request_copy('{"statement_location": null, "statement_location": null}', raw=True)
        self.assertEqual(core.check_request_record(data, a_call()).kind, core.REQUEST_RECORD_DIFFERS)

    def test_a_repeated_key_in_a_nested_object_of_the_input(self):
        data = request_copy('{"reach": {"visible": [], "visible": []}}', raw=True)
        self.assertEqual(core.check_request_record(data, a_call()).kind, core.REQUEST_RECORD_DIFFERS)

    def test_the_request_copy_bool_agrees_with_the_check_on_a_repeated_key(self):
        call = a_call()
        good = request_copy({})
        bad = good.replace(b'"header": {', b'"header": {"round": 2, ', 1)
        for data in (good, bad):
            self.assertEqual(core.request_record_verified(data, call), core.check_request_record(data, call) is None)
        self.assertTrue(core.request_record_verified(good, call))
        self.assertFalse(core.request_record_verified(bad, call))

    def test_the_saved_records_are_still_accepted(self):
        for name, (record, files) in SETS.items():
            with self.subTest(name):
                judge(record, files)


class TheShapeSent(unittest.TestCase):
    def sent(self, purpose: str = "judge", shape=VERDICT) -> core.Call:
        if purpose == "command":
            return a_call()
        return a_call(purpose=purpose, instruction="do", statement_path="/s.json", statement_shape=shape)

    def refused(self, record: dict, sent: core.Call):
        with self.assertRaises(core.RecordRefused) as caught:
            core.judge_record(encode(record), sent=sent)
        self.assertEqual(caught.exception.kind, core.SHAPE_MISMATCH)

    def test_the_shape_sent_is_taken(self):
        core.judge_record(encode(SETS["judge-done"][0]), sent=self.sent())
        core.judge_record(encode(SETS["role-done"][0]), sent=self.sent("role", HAND_OFF))
        core.judge_record(encode(SETS["plain-exit-0"][0]), sent=self.sent("command"))

    def test_another_shape_is_refused(self):
        self.refused(SETS["judge-done"][0], self.sent(shape=HAND_OFF))
        self.refused(SETS["judge-done"][0], self.sent("command"))

    def test_a_right_shape_statement_with_no_hash_is_refused(self):
        record, _ = edited("judge-done", lambda d: d["receipt"]["executor"].update(statement_shape_hash={"state": "none", "value": None}))
        self.refused(record, self.sent())

    def test_a_call_that_never_launched_has_no_hash_to_compare(self):
        record, _ = edited("role-could-not-start", lambda d: d["receipt"]["executor"].update(statement_shape_hash={"state": "none", "value": None}, statement_state={"state": "none", "value": None}))
        core.judge_record(encode(record), sent=self.sent("role", HAND_OFF))

    def test_a_record_without_the_field_is_malformed(self):
        record, _ = edited("plain-exit-0", lambda d: d["receipt"]["executor"].pop("statement_shape_hash"))
        with self.assertRaises(core.RecordRefused) as caught:
            core.judge_record(encode(record))
        self.assertEqual(caught.exception.kind, core.MALFORMED)


class TheCap(unittest.TestCase):
    def test_the_cap_is_the_limit_plus_the_margin(self):
        self.assertEqual(core.cap_seconds(a_call()), 30 + core.CALL_MARGIN_SECONDS)
        with mock.patch.object(core, "CALL_MARGIN_SECONDS", 1):
            self.assertEqual(core.cap_seconds(a_call(time_limit_seconds=2)), 3)

    def test_a_given_cap_wins(self):
        self.assertEqual(core.cap_seconds(a_call(), 5), 5)

    def test_the_cap_is_not_part_of_the_request(self):
        self.assertNotIn("cap", json.dumps(core.build_document(a_call(time_limit_seconds=5))))

    def test_no_record_after_the_cap(self):
        result = core.no_record(False, True, 3, "ignored")
        self.assertEqual((result.ending, result.stopped_by_cap), ("no_record", True))
        self.assertIn("did not return within 3 seconds", result.reason_text)

    def test_a_record_there_means_nothing_to_report(self):
        self.assertIsNone(core.no_record(True, True, 3, ""))

    def test_no_record_gives_the_first_line_of_complaint(self):
        result = core.no_record(False, False, 3, "shuttle: refused for a reason\nmore\n")
        self.assertEqual((result.ending, result.stopped_by_cap, result.reason_text), ("no_record", False, "shuttle: refused for a reason"))
        self.assertEqual(core.no_record(False, False, 3, "  \n").reason_text, "no output")
        self.assertEqual(len(core.no_record(False, False, 3, "x" * 1000).reason_text), 300)


def head(verdict: core.PickVerdict) -> tuple:
    return verdict.decision, verdict.exit_code, verdict.ledger_write, verdict.kind


class PickGuardDecisions(unittest.TestCase):
    """The pick call guard's decisions, by value."""

    def test_pick_call_start_the_first_row_that_matches_wins(self):
        self.assertIsNone(core.refuse_start(False, False, False))
        self.assertEqual(core.refuse_start(True, True, True).kind, core.REQUEST_OCCUPIED)
        self.assertEqual(core.refuse_start(None, True, False).kind, core.OUTCOME_OCCUPIED)
        self.assertEqual(core.refuse_start(False, False, True).kind, core.STATEMENT_COPY_OCCUPIED)
        self.assertEqual(core.refuse_start(False, None, True).kind, core.STATEMENT_COPY_OCCUPIED)
        for facts in ((None, False, False), (False, None, False), (False, False, None)):
            verdict = core.refuse_start(*facts)
            self.assertEqual((verdict.kind, verdict.decision, verdict.exit_code), (core.FOLDER_UNUSABLE, core.LOCAL_FAILURE, 4))

    def test_pick_call_start_the_process_that_cannot_start_leaves_the_prior_running_line(self):
        verdict = core.local_failure(core.PROCESS_NOT_STARTED, "no")
        self.assertEqual((verdict.exit_code, verdict.ledger_write), (4, core.LEDGER_PRIOR_RUNNING_ONLY))
        self.assertEqual(core.local_failure(core.REQUEST_OCCUPIED, "no").ledger_write, core.LEDGER_RUNNING_ONLY)

    def test_pick_call_start_the_statement_copy_is_a_direct_child_of_the_documents_folder(self):
        self.assertIsNone(core.statement_copy_name(None, "/docs"))
        self.assertEqual(core.statement_copy_name("/docs/s.json", "/docs/"), "s.json")
        for path in ("/docs/a/s.json", "/elsewhere/s.json", "/docs/../s.json", "/docs"):
            self.assertIsInstance(core.statement_copy_name(path, "/docs"), core.state_folder.Refusal, path)

    def test_pick_call_record_the_name_of_a_kept_file_is_the_expected_direct_child(self):
        ok = "/records/x.statement.kept"
        self.assertEqual(core.record_file_name(ok, "/records", "x.statement.kept"), "x.statement.kept")
        self.assertEqual(core.record_file_name(ok, "/records/", "x.statement.kept"), "x.statement.kept")
        for named in (None, 7, "x.statement.kept", "/other/x.statement.kept", "/records/../records/x.statement.kept", "/records/./x.statement.kept",
                      "/records//x.statement.kept", "/records/sub/x.statement.kept", "/records/y.statement.kept", "/records", "/records/", "/recordsx/x.statement.kept"):
            refused = core.record_file_name(named, "/records", "x.statement.kept")
            self.assertIsInstance(refused, core.RecordRefused, named)
            self.assertEqual(refused.kind, core.EVIDENCE_ESCAPES)

    def test_pick_call_record_the_decisions_and_exits_of_the_table(self):
        result = core.Result(ending="no_record", reason_text="why")
        self.assertEqual(head(core.no_record_verdict(result, False)), (core.REFUSED, 1, core.LEDGER_ENDING_AND_OUTCOME, core.NO_RECORD))
        self.assertEqual(head(core.no_record_verdict(result, True)), (core.STOPPED, 1, core.LEDGER_ENDING_AND_OUTCOME, core.CAP_EXPIRED))
        self.assertEqual(head(core.refused_verdict(core.RecordRefused(core.NOT_JSON, "x"))), (core.RECORD_REFUSED, 1, core.LEDGER_ENDING_AND_OUTCOME, core.NOT_JSON))
        self.assertEqual(head(core.accepted_verdict(result)), (core.ACCEPTED, None, core.LEDGER_CHECKPOINT, None))

    def test_pick_call_record_every_refusal_of_a_record_is_a_row_of_the_table(self):
        self.assertEqual(len(set(core.PICK_ROWS)), len(core.PICK_ROWS))

    def test_pick_call_record_the_request_records_statement_copy_must_be_the_calls(self):
        call = a_call(statement_path="/docs/s.json")
        self.assertIsNone(core.check_request_record(request_copy({"statement_location": "/docs/s.json"}), call))
        self.assertEqual(core.check_request_record(request_copy({"statement_location": "/x"}), call).kind, core.REQUEST_RECORD_DIFFERS)
        self.assertEqual(core.check_request_record(request_copy({}), call).kind, core.REQUEST_RECORD_DIFFERS)
        self.assertIsNone(core.check_request_record(request_copy({}), a_call()))
        for bad in (b"[", request_copy("[", raw=True), request_copy(3, raw=True)):
            self.assertEqual(core.check_request_record(bad, call).kind, core.REQUEST_RECORD_DIFFERS)

    def test_pick_call_record_the_request_records_header_may_name_only_this_call(self):
        call = a_call()
        self.assertIsNone(core.check_request_record(request_copy({}), call))
        for change in ({"request_id": "other-r01"}, {"request_id": 7}, {"kind": "statement_in_notice"}, {"kind": None},
                       {"thread": "other"}, {"round": 2}, {"round": True}, {"round": "1"}):
            refused = core.check_request_record(request_copy({}, **change), call)
            self.assertIsNotNone(refused, change)
            self.assertEqual(refused.kind, core.REQUEST_RECORD_DIFFERS, change)
        for missing in ("request_id", "kind", "thread", "round"):
            header = request_header()
            del header[missing]
            self.assertEqual(core.check_request_record(request_copy({}, header=header), call).kind, core.REQUEST_RECORD_DIFFERS, missing)

    def test_pick_call_record_the_request_records_header_version_must_be_the_accepted_int(self):
        for version in (0, 1, 11, 12, 13, 14, 15, 16, 18, "17", 17.0, True, None, [17]):
            refused = core.check_request_record(request_copy({}, record_version=version), a_call())
            self.assertIsNotNone(refused, version)
            self.assertEqual(refused.kind, core.REQUEST_RECORD_DIFFERS, version)
        self.assertIsNone(core.check_request_record(request_copy({}, record_version=17), a_call()))

    def test_pick_call_record_the_request_records_type_must_be_request(self):
        for record_type in ("outcome", "", None, 3):
            self.assertEqual(core.check_request_record(request_copy({}, record_type=record_type), a_call()).kind, core.REQUEST_RECORD_DIFFERS, record_type)

    def test_pick_call_record_the_request_record_needs_a_header_that_is_an_object(self):
        for header in (None, [], "request", 3):
            data = json.dumps({"header": header, "input": "{}"}).encode()
            self.assertEqual(core.check_request_record(data, a_call()).kind, core.REQUEST_RECORD_DIFFERS, header)
        self.assertEqual(core.check_request_record(json.dumps({"input": "{}"}).encode(), a_call()).kind, core.REQUEST_RECORD_DIFFERS)
        self.assertEqual(core.check_request_record(b"[]", a_call()).kind, core.REQUEST_RECORD_DIFFERS)

    def test_pick_call_record_the_header_is_judged_before_the_statement_copy(self):
        call = a_call(statement_path="/docs/s.json")
        refused = core.check_request_record(request_copy({"statement_location": "/x"}, round=2), call)
        self.assertEqual(refused.kind, core.REQUEST_RECORD_DIFFERS)
        self.assertIn("round", str(refused))

    def test_pick_call_record_a_request_copy_is_verified_exactly_when_it_is_not_refused(self):
        call = a_call(statement_path="/docs/s.json")
        named = {"statement_location": "/docs/s.json"}
        accepted = request_copy(named)
        differing = (request_copy({"statement_location": "/x"}), request_copy({}, round=2), b"[",
                     request_copy(named, round=2), request_copy(named, request_id="other-r01"), request_copy(named, record_version=12),
                     request_copy(named, record_version=13), request_copy(named, record_version=14),
                     request_copy(named, record_version=16), request_copy(named, record_version="17"))
        self.assertTrue(core.request_record_verified(accepted, call))
        for data in (accepted, *differing):
            self.assertEqual(core.request_record_verified(data, call), core.check_request_record(data, call) is None)
        for data in differing:
            self.assertFalse(core.request_record_verified(data, call))


class KeptNames(unittest.TestCase):
    """The names of a call's kept files come from one function, which the guard of a pick's call uses."""

    def test_kept_name_is_the_request_id_the_role_with_dashes_and_the_kept_ending(self):
        self.assertEqual(core.kept_name("slugify-r04", "standard output"), "slugify-r04.standard-output.kept")
        self.assertEqual(core.kept_name("slugify-r04", "standard error"), "slugify-r04.standard-error.kept")
        self.assertEqual(core.kept_name("slugify-r04", "statement"), "slugify-r04.statement.kept")

    def test_kept_name_is_the_name_the_guard_wants_for_each_kept_file_of_a_real_record(self):
        call = a_call(purpose="role", request_id="slugify-r04", thread="slugify", round=1, records=FOLDER,
                      instruction="do", statement_path="/s.json", statement_shape=HAND_OFF)
        record, _ = load("role-done")
        plan = core.judge_pick_record(encode(record), f"{FOLDER}/slugify-r04.outcome.json", call)
        self.assertEqual({want.role for want in plan.wanted}, {"standard output", "standard error", "statement"})
        for want in plan.wanted:
            self.assertEqual(want.name, core.kept_name("slugify-r04", want.role))

    def test_the_outcome_key_for_the_version_read_is_a_named_export(self):
        self.assertEqual(core.OUTCOME_ACCEPTED_VERSION_KEY, "record_version_accepted")


TOKEN_NAMES = ("tokens_in", "tokens_out", "tokens_cached")


def with_counts(**counts):
    """The role-done record with each named `executor_driver` pair replaced by the given pair (a dict) or removed (None)."""
    def change(record):
        group = record["receipt"]["executor_driver"]
        for name, pair in counts.items():
            if pair is None:
                group.pop(name, None)
            else:
                group[name] = pair

    return edited("role-done", change)


def held(value):
    return {"state": "value", "value": value}


class TokenCounts(unittest.TestCase):
    def test_a_record_with_no_counts_gives_none_for_each(self):
        result = judge(*SETS["role-done"])
        self.assertEqual([getattr(result, name) for name in TOKEN_NAMES], [None, None, None])

    def test_counts_with_state_value_are_taken(self):
        result = judge(*with_counts(tokens_in=held(120), tokens_out=held(30), tokens_cached=held(80)))
        self.assertEqual((result.tokens_in, result.tokens_out, result.tokens_cached), (120, 30, 80))

    def test_other_states_are_none(self):
        for state in ("none", "cannot tell"):
            with self.subTest(state=state):
                result = judge(*with_counts(tokens_in={"state": state, "value": None}, tokens_out=held(30)))
                self.assertEqual((result.tokens_in, result.tokens_out), (None, 30))

    def test_the_ends_of_the_range_are_taken(self):
        result = judge(*with_counts(tokens_in=held(0), tokens_out=held(core.MOST_TOKENS)))
        self.assertEqual((result.tokens_in, result.tokens_out), (0, 2**53))

    def test_a_value_treadle_will_not_take_is_none_for_that_count_only(self):
        base = judge(*SETS["role-done"])
        wrong = (True, False, "7", -1, 1.5, 5.0, 2**53 + 1, None)
        for bad in wrong:
            with self.subTest(value=bad):
                result = judge(*with_counts(tokens_in=held(bad), tokens_out=held(30), tokens_cached=held(80)))
                self.assertEqual((result.tokens_in, result.tokens_out, result.tokens_cached), (None, 30, 80))
                self.assertEqual((result.ending, result.exit_code, result.commit_before, result.commit_after), (base.ending, base.exit_code, base.commit_before, base.commit_after))

    def test_a_missing_pair_or_a_pair_without_state_is_none(self):
        for label, pair in (("missing", None), ("no state", {"value": 7}), ("not an object", 7)):
            with self.subTest(label=label):
                result = judge(*with_counts(tokens_in=pair, tokens_out=held(30)))
                self.assertEqual((result.tokens_in, result.tokens_out), (None, 30))

    def test_a_missing_executor_driver_group_gives_none_and_no_refusal(self):
        base = judge(*SETS["role-done"])
        result = judge(*edited("role-done", lambda d: d["receipt"].pop("executor_driver")))
        self.assertEqual([getattr(result, name) for name in TOKEN_NAMES], [None, None, None])
        self.assertEqual((result.ending, result.exit_code), (base.ending, base.exit_code))


if __name__ == "__main__":
    unittest.main()
