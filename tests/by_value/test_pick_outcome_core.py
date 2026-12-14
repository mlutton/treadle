"""Tests of `treadle.core.pick.assemble_outcome`, by value: no process started, no folder made.

Each ending of a pick is driven through `pick.next_action` with the calls' verdicts, so the `End` and the
`Progress` handed to `assemble_outcome` are the ones the transitions give; the document is then judged by the
outcome shape (`outcome/1`). Then the rules the shape does not state, each with the refusal it gets, and the
small facts of the document (paths, texts, the readings).
"""

import copy
import dataclasses
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import ledger, pick, pick_inventory, pick_judge, pick_places, pick_routing, place, shuttle  # noqa: E402
from treadle.shell import schema  # noqa: E402

PICK_ID = "item-0a1b2c3d"
OUTCOME = schema.load_schema("outcome/1")
STARTED, ENDED = "2026-01-02T03:04:05Z", "2026-01-02T03:09:05Z"
H64 = "ab" * 32
SHA = ("1" * 40, "2" * 40, "3" * 40, "4" * 40, "5" * 40, "6" * 40, "7" * 40)
ATTEMPT = pick.AttemptFacts(item_sha256="cd" * 32, treadle_commit="e" * 40, shuttle_commit="f" * 40, routing_sha256="01" * 32)

ITEM = {
    "id": "demo-item",
    "starting_facts": [{"name": "base", "command": ["/bin/true"], "expect": {"exit_code": 0, "stdout": "x"}, "time_limit_seconds": 5}],
    "steps": [
        {"name": "build", "command": ["/bin/true"], "role": None, "time_limit_seconds": 5},
        {"name": "think", "command": None, "role": "builder", "time_limit_seconds": 5},
    ],
    "checks": [
        {"name": "unit", "command": ["/bin/true"], "time_limit_seconds": 5},
        {"name": "lint", "command": ["/bin/true"], "time_limit_seconds": 5},
    ],
}
FACT_AT, STEP_AT, ROLE_AT, CHECK_AT, SECOND_CHECK_AT, JUDGE_AT = 0, 1, 2, 3, 4, 5
ALL_PASSING = [("fact", 0), ("step", 0), ("step", 0), ("check", 0), ("check", 0)]


# The size rule's table: the free text it bounds, and the free text it leaves alone (the item's names, committed under the
# per-text cap; the cabinet's and routing file's; words Treadle checks or writes itself).
BOUNDED = {"runs.claimed", "runs.observed.reason", "runs.observed.reason_text", "judge.reasons"}
UNTOUCHED = {
    "runs.name",
    "checks.name",
    "runs.sent.references.name",
    "runs.sent.references.file",
    "runs.sent.routed_to.vendor",
    "runs.sent.routed_to.model",
    "runs.sent.routed_to.effort",
    "runs.observed.statement_state",
    "runs.observed.ending",
    "runs.observed.place",
    "runs.reading.expected",
    "judge.verdict_line",
}


def free_text_fields(shape):
    """The dotted names of the shape's fields that take free text: `text`, `json_object`, or a list of text."""
    found = set()

    def walk(spec, where):
        if spec["kind"] == "ref":
            if spec["ref"] == "text_list":
                found.add(where)
                return
            spec = shape["defs"][spec["ref"]]
        if spec["kind"] in ("text", "json_object"):
            found.add(where)
        elif spec["kind"] == "list":
            walk(spec["items"], where)
        elif spec["kind"] == "object":
            for field in spec["fields"]:
                walk(field, f"{where}.{field['name']}" if where else field["name"])

    walk({"kind": "object", "fields": shape["fields"]}, "")
    return found


def run_id(ordinal):
    return f"{PICK_ID}-r{ordinal}"


def result(exit_code=0, ending="ended_by_itself", **more):
    return shuttle.Result(ending=ending, exit_code=exit_code, **more)


def verified(run, *roles):
    """The kept files shown to be the record's, as the guard hands them back: the record and each named role."""
    names = [shuttle.record_name(run)] + [shuttle.kept_name(run, role) for role in roles]
    return tuple(shuttle.Kept(shuttle.RECORDS, name, H64) for name in names)


def accepted(run, res, *roles):
    return shuttle.with_evidence(shuttle.accepted_verdict(res), verified(run, *roles), None)


def judge_result(verdict="pass", exit_code=0, **more):
    statement = {"verdict": verdict, "reasons": ["one.", "two."]}
    return shuttle.Result(
        ending="ended_by_itself",
        exit_code=exit_code,
        statement_state="right_shape",
        statement=statement,
        statement_shape_hash=pick_judge.JUDGE_SHAPE_HASH,
        commit_before=SHA[5],
        commit_after=SHA[5],
        **more,
    )


def sent_for(position):
    if position == ROLE_AT or position == JUDGE_AT:
        refs = (pick.SentReference("role", "roles/builder.md", H64, 12),)
        return pick.Sent(H64, refs, "cc" * 32, pick.RoutedTo("vendor", "model", "low"))
    return pick.Sent()


def facts(position, verdict, refusal=None, stdout_equal=None):
    return pick.RunFacts(run_id(position + 1), sent_for(position), "fixture" if position == 0 else "previous_run", SHA[0], verdict, refusal, stdout_equal)


def refusal_after_claim():
    return pick_places.check_closing_claim("a" * 40, "b" * 40, None, True, None)


def drive(calls, item=ITEM):
    """Run `next_action` over the calls (each `(verdict, refusal, stdout_equal)`), until the pick ends.
    Returns what `assemble_outcome` takes after the item: progress (of the ending call), the end and the facts of the runs."""
    action = pick.next_action(item, pick.Progress(PICK_ID), None)
    runs = []
    for number, (verdict, refusal, stdout_equal) in enumerate(calls):
        runs.append(facts(number, verdict, refusal, stdout_equal))
        following = pick.next_action(item, action.progress, pick.Event(action.phase, action.progress.position, refusal, verdict, stdout_equal))
        if isinstance(following, pick.End):
            return action.progress, following, tuple(runs)
        action = following
    raise AssertionError("the calls did not end the pick")


def passing(count, exits=None):
    """The accepted calls of the first `count` positions."""
    exits = exits or {}
    out = []
    for position in range(count):
        res = result(exits.get(position, 0), commit_before=SHA[position], commit_after=SHA[position + 1])
        out.append((accepted(run_id(position + 1), res, "standard output", "standard error"), None, True if position == 0 else None))
    return out


def judged(res, exits=None, item=ITEM):
    calls = passing(JUDGE_AT, exits) + [(accepted(run_id(JUDGE_AT + 1), res, "statement"), None, None)]
    return drive(calls, item)


def assemble(drove, item=ITEM, attempt=ATTEMPT):
    progress, end, runs = drove
    return pick.assemble_outcome(item, attempt, progress, end, runs, STARTED, ENDED)


def valid(case, document):
    case.assertNotIsInstance(document, pick.OutcomeRefusal, document)
    case.assertEqual(schema.judge(document, OUTCOME), [])
    return document


def early(position, verdict, refusal=None, stdout_equal=None, exits=None):
    return drive(passing(position, exits) + [(verdict, refusal, stdout_equal)])


class TheEndingsAreValidDocuments(unittest.TestCase):
    def doc(self, drove):
        return valid(self, assemble(drove))

    def test_pick_outcome_pass(self):
        document = self.doc(judged(judge_result("pass")))
        self.assertEqual((document["ending"], document["ejected_because"], document["stopped_at"]), ("pass", None, None))
        self.assertEqual(document["judge"], {"request_id": run_id(6), "verdict": "pass", "verdict_line": "", "reasons": ["one.", "two."]})
        self.assertEqual([entry["phase"] for entry in document["runs"]], ["fact", "step", "step", "check", "check", "judge"])
        self.assertEqual([check["met"] for check in document["checks"]], [True, True])

    def test_pick_outcome_fix(self):
        document = self.doc(judged(judge_result("fix")))
        self.assertEqual((document["ending"], document["judge"]["verdict"]), ("fix", "fix"))

    def test_pick_outcome_reshape(self):
        document = self.doc(judged(judge_result("reshape")))
        self.assertEqual((document["ending"], document["judge"]["verdict"]), ("reshape", "reshape"))

    def test_pick_outcome_ejected_for_a_pass_over_a_failed_check(self):
        document = self.doc(judged(judge_result("pass"), exits={CHECK_AT: 2}))
        self.assertEqual((document["ending"], document["ejected_because"], document["stopped_at"]), ("ejected", "pass_over_failed_check", None))
        self.assertEqual([check["met"] for check in document["checks"]], [False, True])
        self.assertEqual(document["checks"][0]["exit_code"], 2)

    def test_pick_outcome_ejected_for_no_verdict(self):
        document = self.doc(judged(judge_result("pass", exit_code=3)))
        self.assertEqual((document["ending"], document["ejected_because"]), ("ejected", "no_verdict"))
        self.assertEqual((document["judge"]["verdict"], document["judge"]["reasons"]), ("none", []))

    def test_pick_outcome_ejected_for_cannot_rule(self):
        document = self.doc(judged(judge_result("cannot_rule")))
        self.assertEqual((document["ending"], document["ejected_because"], document["judge"]["verdict"]), ("ejected", "cannot_rule", "cannot_rule"))

    def test_pick_outcome_ejected_for_assumed(self):
        document = self.doc(judged(judge_result("assumed")))
        self.assertEqual((document["ending"], document["ejected_because"], document["judge"]["verdict"]), ("ejected", "assumed", "assumed"))

    def test_pick_outcome_facts_not_met_when_the_exit_differs(self):
        document = self.doc(early(FACT_AT, accepted(run_id(1), result(3), "standard output"), None, True))
        self.assertEqual((document["ending"], document["stopped_at"]), ("facts_not_met", run_id(1)))
        self.assertEqual(document["runs"][0]["reading"], {"expected": "exit code 0, standard output as given", "met": False})
        self.assertEqual((document["checks"], document["judge"]), ([], None))

    def test_pick_outcome_facts_not_met_when_the_output_differs(self):
        document = self.doc(early(FACT_AT, accepted(run_id(1), result(0), "standard output"), None, False))
        self.assertEqual((document["ending"], document["stopped_at"]), ("facts_not_met", run_id(1)))
        self.assertEqual(document["runs"][0]["reading"]["met"], False)

    def test_pick_outcome_step_failed(self):
        document = self.doc(early(STEP_AT, accepted(run_id(2), result(1)), exits=None))
        self.assertEqual((document["ending"], document["stopped_at"]), ("step_failed", run_id(2)))
        self.assertIsNone(document["runs"][1]["reading"])

    def test_pick_outcome_stopped_by_the_time_limit(self):
        res = result(None, "time_limit", reason="time_limit", reason_text="ran too long", commit_before=SHA[1])
        document = self.doc(early(STEP_AT, accepted(run_id(2), res)))
        self.assertEqual((document["ending"], document["stopped_at"]), ("stopped", run_id(2)))
        self.assertEqual(document["runs"][1]["observed"]["reason_text"], "ran too long")
        self.assertEqual(document["runs"][1]["observed"]["ending"], "time_limit")

    def test_pick_outcome_stopped_at_the_cap_with_no_record(self):
        res = shuttle.Result(ending="no_record", stopped_by_cap=True, reason_text="Shuttle did not return and left no record")
        document = self.doc(early(STEP_AT, shuttle.no_record_verdict(res, True)))
        observed = document["runs"][1]["observed"]
        self.assertEqual((document["ending"], document["stopped_at"]), ("stopped", run_id(2)))
        self.assertEqual((observed["ending"], observed["reason_text"]), ("no_record", "cap_expired: Shuttle did not return and left no record"))
        self.assertIsNone(observed["reason"])

    def test_pick_outcome_refused_when_the_run_could_not_start(self):
        res = result(None, "could_not_start", reason="no_program", reason_text="not found")
        document = self.doc(early(STEP_AT, accepted(run_id(2), res)))
        self.assertEqual((document["ending"], document["stopped_at"]), ("refused", run_id(2)))
        self.assertEqual(document["runs"][1]["observed"]["reason"], "no_program")

    def test_pick_outcome_refused_when_shuttle_left_no_record(self):
        res = shuttle.Result(ending="no_record", reason_text="no output")
        document = self.doc(early(STEP_AT, shuttle.no_record_verdict(res, False)))
        self.assertEqual((document["ending"], document["runs"][1]["observed"]["reason_text"]), ("refused", "no_record: no output"))

    def test_pick_outcome_record_refused_by_the_verdict(self):
        verdict = shuttle.refused_verdict(shuttle.RecordRefused(shuttle.NOT_JSON, "the record is not JSON"))
        document = self.doc(early(STEP_AT, verdict))
        observed = document["runs"][1]["observed"]
        self.assertEqual((document["ending"], document["stopped_at"]), ("record_refused", run_id(2)))
        self.assertEqual(observed["reason_text"], "not_json: the record is not JSON")
        self.assertEqual(observed["ending"], "no_record")
        for field in ("reason", "exit_code", "commit_before", "commit_after", "continues_previous_run", "reference_hashes_match", "files_added", "record", "standard_output", "statement_state"):
            self.assertIsNone(observed[field], field)
        self.assertEqual((observed["place"], observed["place_from"], observed["place_made_from"]), (run_id(2), "previous_run", SHA[0]))
        self.assertIsNone(document["runs"][1]["claimed"])

    def test_pick_outcome_record_refused_by_the_closing_claim_keeps_the_accepted_result(self):
        refusal = refusal_after_claim()
        res = result(0, reason_text="closed fine", commit_before=SHA[1], commit_after=SHA[2], statement={"done": True})
        document = self.doc(early(STEP_AT, accepted(run_id(2), res), refusal))
        observed = document["runs"][1]["observed"]
        self.assertEqual(document["ending"], "record_refused")
        self.assertEqual(observed["reason_text"], f"{refusal.code}: {refusal.message}; closed fine")
        self.assertEqual((observed["ending"], observed["exit_code"], observed["commit_after"]), ("ended_by_itself", 0, SHA[2]))
        self.assertEqual(document["runs"][1]["claimed"], {"done": True})

    def test_pick_outcome_judge_issued_and_ended_early(self):
        calls = passing(JUDGE_AT) + [(accepted(run_id(6), result(None)), None, None)]
        document = self.doc(drive(calls))
        self.assertEqual((document["ending"], document["stopped_at"], document["ejected_because"]), ("record_refused", run_id(6), None))
        self.assertEqual(document["judge"], {"request_id": run_id(6), "verdict": "none", "verdict_line": "", "reasons": []})
        self.assertEqual(len(document["checks"]), 2)
        self.assertIsNone(document["runs"][5]["reading"])

    def test_pick_outcome_a_judge_refused_in_its_call_is_the_same_early_ending(self):
        calls = passing(JUDGE_AT) + [(shuttle.refused_verdict(shuttle.RecordRefused(shuttle.HASH_MISMATCH, "no")), None, None)]
        document = self.doc(drive(calls))
        self.assertEqual((document["ending"], document["judge"]["verdict"]), ("record_refused", "none"))

    def test_pick_outcome_ended_at_a_check_has_that_check_with_met_false(self):
        res = result(None, "time_limit", reason_text="slow", commit_before=SHA[3])
        document = self.doc(early(SECOND_CHECK_AT, accepted(run_id(5), res)))
        self.assertEqual((document["ending"], document["stopped_at"], document["judge"]), ("stopped", run_id(5), None))
        self.assertEqual([(c["name"], c["request_id"], c["exit_code"], c["met"]) for c in document["checks"]], [("unit", run_id(4), 0, True), ("lint", run_id(5), None, False)])
        self.assertEqual(document["runs"][4]["reading"], {"expected": "exit code 0", "met": False})

    def test_pick_outcome_ended_at_a_check_that_has_an_exit_code_records_it(self):
        res = result(7, "memory_limit", reason_text="big", commit_before=SHA[3])
        document = self.doc(early(CHECK_AT, accepted(run_id(4), res)))
        self.assertEqual(document["checks"], [{"name": "unit", "from_item": "demo-item", "from_item_sha256": ATTEMPT.item_sha256, "request_id": run_id(4), "exit_code": 7, "met": False}])


class TheDocumentsFacts(unittest.TestCase):
    def full(self):
        return valid(self, assemble(judged(judge_result("pass"))))

    def test_pick_outcome_the_top_of_the_document(self):
        document = self.full()
        self.assertEqual((document["schema"], document["item_id"], document["item_sha256"]), ("outcome/1", "demo-item", ATTEMPT.item_sha256))
        self.assertEqual(
            document["attempt"],
            {"started": STARTED, "ended": ENDED, "treadle_commit": "e" * 40, "shuttle_commit": "f" * 40, "record_version_accepted": shuttle.ACCEPTED_RECORD_VERSION, "routing_sha256": "01" * 32},
        )
        self.assertIsNone(document["linked_item"])

    def test_pick_outcome_each_run_is_named_by_its_call(self):
        runs = self.full()["runs"]
        self.assertEqual([(r["name"], r["phase"], r["by"], r["role"]) for r in runs], [
            ("base", "fact", "command", None), ("build", "step", "command", None), ("think", "step", "role", "builder"),
            ("unit", "check", "command", None), ("lint", "check", "command", None), ("judge", "judge", "role", "judge"),
        ])
        self.assertEqual([r["request_id"] for r in runs], [run_id(n) for n in (1, 2, 3, 4, 5, 6)])

    def test_pick_outcome_a_reading_is_on_every_fact_and_check_and_on_no_step_or_judge(self):
        for entry in self.full()["runs"]:
            self.assertEqual(entry["reading"] is not None, entry["phase"] in ("fact", "check"), entry["name"])

    def test_pick_outcome_each_run_carries_the_token_counts_of_its_result(self):
        calls = passing(JUDGE_AT)
        counts = dict(tokens_in=120, tokens_out=30, tokens_cached=80)
        res = result(0, commit_before=SHA[ROLE_AT], commit_after=SHA[ROLE_AT + 1], **counts)
        calls[ROLE_AT] = (accepted(run_id(ROLE_AT + 1), res, "standard output", "standard error"), None, None)
        calls.append((accepted(run_id(JUDGE_AT + 1), judge_result("pass"), "statement"), None, None))
        document = valid(self, assemble(drive(calls)))
        for index, entry in enumerate(document["runs"]):
            seen = [entry["observed"].get(name, "absent") for name in ("tokens_in", "tokens_out", "tokens_cached")]
            self.assertEqual(seen, [120, 30, 80] if index == ROLE_AT else [None, None, None], entry["name"])

    def test_pick_outcome_a_run_with_no_record_or_a_refused_record_has_null_counts(self):
        refused = shuttle.refused_verdict(shuttle.RecordRefused(shuttle.NOT_JSON, "the record is not JSON"))
        for label, verdict in (("record refused", refused), ("no record", accepted(run_id(2), result(None, "no_record")))):
            with self.subTest(label=label):
                observed = valid(self, assemble(early(STEP_AT, verdict)))["runs"][1]["observed"]
                self.assertEqual([observed.get(name, "absent") for name in ("tokens_in", "tokens_out", "tokens_cached")], [None, None, None])

    def test_pick_outcome_a_role_is_null_when_the_call_is_a_command(self):
        for entry in self.full()["runs"]:
            self.assertEqual(entry["role"] is None, entry["by"] == "command", entry["name"])

    def test_pick_outcome_the_checks_come_from_the_item_and_its_hash(self):
        checks = self.full()["checks"]
        self.assertEqual([(c["name"], c["from_item"], c["from_item_sha256"], c["request_id"], c["exit_code"], c["met"]) for c in checks],
                         [("unit", "demo-item", ATTEMPT.item_sha256, run_id(4), 0, True), ("lint", "demo-item", ATTEMPT.item_sha256, run_id(5), 0, True)])

    def test_pick_outcome_the_judge_block_is_the_judges_run_and_the_reading(self):
        document = self.full()
        self.assertEqual(document["judge"]["request_id"], document["runs"][-1]["request_id"])

    def test_pick_outcome_what_was_sent_is_as_the_shell_gave_it(self):
        runs = self.full()["runs"]
        self.assertEqual(runs[0]["sent"], {"instruction_sha256": None, "references": [], "routing_entry_sha256": None, "routed_to": None})
        self.assertEqual(
            runs[2]["sent"],
            {
                "instruction_sha256": H64,
                "references": [{"name": "role", "file": "roles/builder.md", "sha256": H64, "size": 12}],
                "routing_entry_sha256": "cc" * 32,
                "routed_to": {"vendor": "vendor", "model": "model", "effort": "low"},
            },
        )

    def test_pick_outcome_a_fact_reading_names_the_exit_and_the_output_only_when_expected(self):
        item = copy.deepcopy(ITEM)
        item["starting_facts"][0]["expect"] = {"exit_code": 3, "stdout": None}
        drove = drive([(accepted(run_id(1), result(4)), None, None)], item)
        document = valid(self, pick.assemble_outcome(item, ATTEMPT, *drove, STARTED, ENDED))
        self.assertEqual(document["runs"][0]["reading"], {"expected": "exit code 3", "met": False})

    def test_pick_outcome_a_check_reading_expects_exit_code_zero(self):
        self.assertEqual([r["reading"] for r in self.full()["runs"][3:5]], [{"expected": "exit code 0", "met": True}] * 2)

    def test_pick_outcome_a_met_fact_has_a_met_reading(self):
        self.assertEqual(self.full()["runs"][0]["reading"], {"expected": "exit code 0, standard output as given", "met": True})

    def test_pick_outcome_continues_previous_run_compares_the_commits(self):
        observed = [r["observed"]["continues_previous_run"] for r in self.full()["runs"]]
        self.assertEqual(observed, [None, True, True, True, True, True])

    def test_pick_outcome_continues_previous_run_is_false_when_the_commits_differ(self):
        calls = passing(JUDGE_AT)
        broken = result(0, commit_before="9" * 40, commit_after="8" * 40)
        calls[2] = (accepted(run_id(3), broken), None, None)
        document = valid(self, assemble(drive(calls + [(accepted(run_id(6), judge_result()), None, None)])))
        self.assertEqual([r["observed"]["continues_previous_run"] for r in document["runs"]], [None, True, False, False, True, True])

    def test_pick_outcome_continues_previous_run_is_null_when_either_commit_is_unknown(self):
        calls = passing(JUDGE_AT)
        calls[1] = (accepted(run_id(2), result(0, commit_before=SHA[1], commit_after=None)), None, None)
        document = valid(self, assemble(drive(calls + [(accepted(run_id(6), judge_result()), None, None)])))
        self.assertEqual([r["observed"]["continues_previous_run"] for r in document["runs"]][:3], [None, True, None])

    def test_pick_outcome_the_observed_fields_are_the_results_as_they_are(self):
        res = result(0, "ended_by_itself", reason=None, commit_before=SHA[0], commit_after=SHA[1], files_added=2, files_changed=3, files_deleted=4, statement_state="right_shape")
        drove = early(FACT_AT, accepted(run_id(1), res, "standard output"), None, False)
        observed = valid(self, assemble(drove))["runs"][0]["observed"]
        self.assertEqual((observed["files_added"], observed["files_changed"], observed["files_deleted"], observed["statement_state"]), (2, 3, 4, "right_shape"))
        self.assertEqual((observed["commit_before"], observed["commit_after"]), (SHA[0], SHA[1]))

    def test_pick_outcome_a_judges_text_over_the_ledgers_limit_is_marked_not_copied(self):
        judge_res = judge_result("pass")
        judge_res.statement = {"verdict": "pass", "reasons": ["y" * 20000]}
        document = valid(self, assemble(drive(passing(JUDGE_AT) + [(accepted(run_id(6), judge_res, "statement"), None, None)])))
        self.assertEqual(document["runs"][5]["claimed"], {"not_copied": "20036 characters; the statement file holds it"})
        self.assertEqual(document["judge"]["reasons"], ["not_copied: 20000 characters; the statement file holds it"])
        self.assertEqual((document["ending"], document["judge"]["verdict"]), ("pass", "pass"))

    def test_pick_outcome_a_document_just_under_the_cap_is_returned_unchanged(self):
        """Pins behaviour already there: nothing is replaced in a document the ledger takes."""

        def made(last):
            statements = [{"summary": "\U0001F600" * 16200}] * 7 + [{"summary": "\U0001F600" * last}]
            item = dict(ITEM, starting_facts=[], checks=[])
            item["steps"] = [{"name": f"s{n}", "command": None, "role": "builder", "time_limit_seconds": 5} for n in range(8)]
            calls = [(accepted(run_id(n + 1), result(0, statement=statement)), None, None) for n, statement in enumerate(statements)]
            progress, end, runs = drive(calls + [(accepted(run_id(9), judge_result("pass")), None, None)], item)
            return statements, valid(self, assemble((progress, end, runs), item))

        def size(document):
            written = ledger.document_text(document)
            self.assertIsInstance(written, str, written)
            return len(written.encode())

        room = (524288 - size(made(1)[1])) // 4
        statements, document = made(1 + room)
        self.assertLess(524288 - size(document), 4)
        self.assertEqual([run["claimed"] for run in document["runs"][:8]], statements)

    def test_pick_outcome_every_free_text_field_of_the_shape_has_a_size_answer(self):
        """Pins the table of the size rule: a field of the shape that takes free text is one the rule bounds or one named
        here as untouched. A new one is in neither until someone says which."""
        shape = json.loads((ROOT / "treadle" / "data" / "outcome-1.json").read_text(encoding="utf-8"))
        self.assertEqual(free_text_fields(shape) - BOUNDED - UNTOUCHED, set())
        self.assertEqual((BOUNDED | UNTOUCHED) - free_text_fields(shape), set())

    def test_pick_outcome_a_path_in_observed_is_relative_when_the_results_paths_are_absolute(self):
        res = result(
            0,
            record_path="/abs/records/" + shuttle.record_name(run_id(1)),
            standard_output_path="/abs/records/" + shuttle.kept_name(run_id(1), "standard output"),
            standard_error_path="/abs/records/" + shuttle.kept_name(run_id(1), "standard error"),
            statement_path="/abs/records/" + shuttle.kept_name(run_id(1), "statement"),
        )
        verdict = accepted(run_id(1), res, "standard output", "standard error", "statement")
        document = valid(self, assemble(early(FACT_AT, verdict, None, False)))
        observed = document["runs"][0]["observed"]
        self.assertEqual(observed["record"], {"path": f"{run_id(1)}/records/{run_id(1)}.outcome.json", "sha256": H64})
        self.assertEqual(observed["standard_output"]["path"], f"{run_id(1)}/records/{run_id(1)}.standard-output.kept")
        self.assertEqual(observed["standard_error"]["path"], f"{run_id(1)}/records/{run_id(1)}.standard-error.kept")
        self.assertEqual(observed["statement_file"]["path"], f"{run_id(1)}/records/{run_id(1)}.statement.kept")
        for field in ("record", "standard_output", "standard_error", "statement_file"):
            self.assertFalse(observed[field]["path"].startswith("/"), field)

    def test_pick_outcome_a_kept_file_that_is_not_verified_is_null(self):
        verdict = shuttle.with_evidence(shuttle.accepted_verdict(result(0)), verified(run_id(1), "standard error"), None)
        observed = valid(self, assemble(early(FACT_AT, verdict, None, False)))["runs"][0]["observed"]
        self.assertIsNotNone(observed["record"])
        self.assertIsNotNone(observed["standard_error"])
        self.assertIsNone(observed["standard_output"])
        self.assertIsNone(observed["statement_file"])

    def test_pick_outcome_a_kept_file_of_the_documents_folder_or_another_name_is_not_found(self):
        other = (shuttle.Kept(shuttle.DOCUMENTS, shuttle.record_name(run_id(1)), H64), shuttle.Kept(shuttle.RECORDS, "other.kept", H64))
        verdict = shuttle.with_evidence(shuttle.accepted_verdict(result(0)), other, None)
        observed = valid(self, assemble(early(FACT_AT, verdict, None, False)))["runs"][0]["observed"]
        self.assertEqual([observed[f] for f in ("record", "standard_output", "standard_error", "statement_file")], [None] * 4)

    def test_pick_outcome_the_place_is_the_run_id_and_comes_from_the_shell(self):
        observed = [(r["observed"]["place"], r["observed"]["place_from"], r["observed"]["place_made_from"]) for r in self.full()["runs"]]
        self.assertEqual(observed[0], (run_id(1), "fixture", SHA[0]))
        self.assertEqual(observed[3], (run_id(4), "previous_run", SHA[0]))

    def test_pick_outcome_reference_hashes_match_is_null_when_none_were_sent_and_compared_when_sent(self):
        calls = passing(JUDGE_AT) + [(accepted(run_id(6), judge_result()), None, None)]
        calls[ROLE_AT] = (accepted(run_id(3), result(0, reference_hashes={"role": H64})), None, None)
        calls[CHECK_AT] = (accepted(run_id(4), result(0, reference_hashes={"role": H64})), None, None)
        document = valid(self, assemble(drive(calls)))
        self.assertEqual([r["observed"]["reference_hashes_match"] for r in document["runs"][:4]], [None, None, True, None])
        calls[ROLE_AT] = (accepted(run_id(3), result(0, reference_hashes={"role": "00" * 32})), None, None)
        document = valid(self, assemble(drive(calls)))
        self.assertIs(document["runs"][2]["observed"]["reference_hashes_match"], False)

    def test_pick_outcome_a_reason_text_this_module_composes_is_cut_and_the_results_own_is_not(self):
        verdict = shuttle.refused_verdict(shuttle.RecordRefused(shuttle.NOT_JSON, "m" * 9000))
        document = valid(self, assemble(early(STEP_AT, verdict)))
        text = document["runs"][1]["observed"]["reason_text"]
        self.assertEqual(len(text), pick.REASON_TEXT_CAP)
        self.assertTrue(text.startswith("not_json: mmm"))
        self.assertLess(pick.REASON_TEXT_CAP, 16 * 1024)
        own = result(None, "time_limit", reason_text="o" * 9000, commit_before=SHA[1])
        document = valid(self, assemble(early(STEP_AT, accepted(run_id(2), own))))
        self.assertEqual(len(document["runs"][1]["observed"]["reason_text"]), 9000)

    def test_pick_outcome_a_refusal_of_the_event_comes_before_the_result_and_the_verdicts_text_is_not_said_twice(self):
        res = shuttle.Result(ending="no_record", stopped_by_cap=True, reason_text="the same words")
        verdict = shuttle.no_record_verdict(res, True)
        text = valid(self, assemble(early(STEP_AT, verdict)))["runs"][1]["observed"]["reason_text"]
        self.assertEqual(text.count("the same words"), 1)


class TheRulesTheShapeDoesNotCheck(unittest.TestCase):
    def refused(self, drove, kind, item=ITEM, **change):
        progress, end, runs = drove
        progress = change.get("progress", progress)
        end = change.get("end", end)
        runs = change.get("runs", runs)
        document = pick.assemble_outcome(item, ATTEMPT, progress, end, runs, STARTED, ENDED)
        self.assertIsInstance(document, pick.OutcomeRefusal, document)
        self.assertEqual(document.kind, kind, document.message)
        self.assertTrue(document.message)

    def ended_stopped(self):
        return early(STEP_AT, accepted(run_id(2), result(None, "time_limit", commit_before=SHA[1])))

    def test_pick_outcome_rule_ejected_because_is_set_on_an_ejected_ending(self):
        progress, end, runs = judged(judge_result("assumed"))
        self.refused((progress, end, runs), pick.OUTCOME_EJECTED_BECAUSE, end=pick.End("ejected", 1, None, None, end.judge))

    def test_pick_outcome_rule_ejected_because_is_null_on_any_other_ending(self):
        progress, end, runs = judged(judge_result("fix"))
        self.refused((progress, end, runs), pick.OUTCOME_EJECTED_BECAUSE, end=pick.End("fix", 1, None, "assumed", end.judge))
        progress, end, runs = self.ended_stopped()
        self.refused((progress, end, runs), pick.OUTCOME_EJECTED_BECAUSE, end=pick.End("stopped", 1, run_id(2), "no_verdict"))

    def test_pick_outcome_rule_stopped_at_is_null_on_pass_fix_reshape_and_ejected(self):
        for verdict in ("pass", "fix", "reshape", "assumed"):
            with self.subTest(verdict):
                progress, end, runs = judged(judge_result(verdict))
                changed = pick.End(end.ending, end.pick_exit, run_id(6), end.ejected_because, end.judge)
                self.refused((progress, end, runs), pick.OUTCOME_STOPPED_AT, end=changed)

    def test_pick_outcome_rule_stopped_at_is_set_on_every_other_ending(self):
        progress, end, runs = self.ended_stopped()
        self.refused((progress, end, runs), pick.OUTCOME_STOPPED_AT, end=pick.End("stopped", 1, None, None))

    def test_pick_outcome_rule_stopped_at_is_the_last_runs_id(self):
        progress, end, runs = self.ended_stopped()
        self.refused((progress, end, runs), pick.OUTCOME_STOPPED_AT, end=pick.End("stopped", 1, run_id(1), None))

    def test_pick_outcome_rule_an_unknown_ending_is_refused(self):
        progress, end, runs = self.ended_stopped()
        self.refused((progress, end, runs), pick.OUTCOME_ENDING, end=pick.End("vanished", 1, run_id(2), None))

    def test_pick_outcome_rule_a_judge_ending_needs_the_judges_reading_and_call(self):
        progress, end, runs = judged(judge_result("pass"))
        self.refused((progress, end, runs), pick.OUTCOME_ENDING, end=pick.End("pass", 0, None, None, None))
        progress, end, runs = self.ended_stopped()
        self.refused((progress, end, runs), pick.OUTCOME_ENDING, end=pick.End("pass", 0, None, None, None))
        reading = pick_judge.Reading("pass", (), "pass", None, 0)
        self.refused((progress, end, runs), pick.OUTCOME_ENDING, end=pick.End("pass", 0, None, None, reading))

    def test_pick_outcome_rule_a_fact_or_step_ending_needs_its_phase(self):
        progress, end, runs = self.ended_stopped()
        self.refused((progress, end, runs), pick.OUTCOME_ENDING, end=pick.End("facts_not_met", 1, run_id(2), None))
        progress, end, runs = early(FACT_AT, accepted(run_id(1), result(3), "standard output"), None, True)
        self.refused((progress, end, runs), pick.OUTCOME_ENDING, end=pick.End("step_failed", 1, run_id(1), None))

    def test_pick_outcome_rule_a_check_is_met_only_on_exit_zero(self):
        progress, end, runs = judged(judge_result("pass"))
        lying = (pick.CheckRecord("unit", run_id(4), 2, True), progress.checks[1])
        self.refused((progress, end, runs), pick.OUTCOME_CHECK_MET, progress=pick.Progress(PICK_ID, progress.position, progress.ordinal, lying))

    def test_pick_outcome_rule_runs_are_not_empty(self):
        progress, end, runs = self.ended_stopped()
        self.refused((progress, end, runs), pick.OUTCOME_NO_RUNS, runs=())

    def test_pick_outcome_rule_the_count_of_runs_is_the_progress_position_plus_one(self):
        progress, end, runs = self.ended_stopped()
        self.refused((progress, end, runs), pick.OUTCOME_RUN_COUNT, runs=runs[:-1])
        self.refused((progress, end, runs), pick.OUTCOME_RUN_COUNT, runs=runs + runs[-1:])

    def test_pick_outcome_rule_run_ids_are_the_picks_in_item_order(self):
        progress, end, runs = self.ended_stopped()
        swapped = (runs[1], runs[0])
        self.refused((progress, end, runs), pick.OUTCOME_RUN_IDS, runs=swapped)
        other = (runs[0], dataclasses.replace(runs[1], run_id="other-r2"))
        self.refused((progress, end, runs), pick.OUTCOME_RUN_IDS, runs=other)

    def test_pick_outcome_rule_a_run_before_the_last_was_accepted_with_a_result(self):
        progress, end, runs = self.ended_stopped()
        refused = shuttle.refused_verdict(shuttle.RecordRefused(shuttle.NOT_JSON, "x"))
        self.refused((progress, end, runs), pick.OUTCOME_RUN_NOT_ACCEPTED, runs=(pick.RunFacts(runs[0].run_id, runs[0].sent, "fixture", SHA[0], refused), *runs[1:]))
        self.refused((progress, end, runs), pick.OUTCOME_RUN_NOT_ACCEPTED, runs=(pick.RunFacts(runs[0].run_id, runs[0].sent, "fixture", SHA[0], None), *runs[1:]))

    def test_pick_outcome_rule_a_position_past_the_items_calls_is_refused(self):
        progress, end, runs = self.ended_stopped()
        far = pick.Progress(PICK_ID, 9, 10, ())
        extra = tuple(pick.RunFacts(run_id(n), pick.Sent(), "previous_run", SHA[0], runs[0].verdict) for n in range(1, 11))
        self.refused((progress, end, runs), pick.OUTCOME_POSITION, progress=far, runs=extra)

    def test_pick_outcome_rule_the_checks_reached_are_the_calls_made(self):
        progress, end, runs = judged(judge_result("pass"))
        self.refused((progress, end, runs), pick.OUTCOME_CHECKS, progress=pick.Progress(PICK_ID, progress.position, progress.ordinal, progress.checks[:1]))
        renamed = (pick.CheckRecord("other", run_id(4), 0, True), progress.checks[1])
        self.refused((progress, end, runs), pick.OUTCOME_CHECKS, progress=pick.Progress(PICK_ID, progress.position, progress.ordinal, renamed))
        moved = (pick.CheckRecord("unit", run_id(5), 0, True), progress.checks[1])
        self.refused((progress, end, runs), pick.OUTCOME_CHECKS, progress=pick.Progress(PICK_ID, progress.position, progress.ordinal, moved))

    def test_pick_outcome_rule_an_early_ending_with_checks_in_progress_is_refused(self):
        progress, end, runs = self.ended_stopped()
        extra = (pick.CheckRecord("unit", run_id(4), 0, True),)
        self.refused((progress, end, runs), pick.OUTCOME_CHECKS, progress=pick.Progress(PICK_ID, progress.position, progress.ordinal, extra))


class TheCoreAnswersWithValues(unittest.TestCase):
    def test_pick_outcome_the_arguments_are_not_changed_and_the_answer_is_the_same_twice(self):
        drove = judged(judge_result("pass"))
        item = copy.deepcopy(ITEM)
        first = pick.assemble_outcome(item, ATTEMPT, *drove, STARTED, ENDED)
        second = pick.assemble_outcome(item, ATTEMPT, *drove, STARTED, ENDED)
        self.assertEqual(first, second)
        self.assertEqual(item, ITEM)
        self.assertIsNot(first, second)

    def test_pick_outcome_the_times_are_written_as_given_and_not_compared(self):
        drove = judged(judge_result("pass"))
        document = pick.assemble_outcome(ITEM, ATTEMPT, *drove, "2026-01-02T03:04:05.5Z", "2026-01-01T00:00:00Z")
        self.assertEqual((document["attempt"]["started"], document["attempt"]["ended"]), ("2026-01-02T03:04:05.5Z", "2026-01-01T00:00:00Z"))

    def test_pick_outcome_the_judge_is_named_by_the_routing_modules_role(self):
        document = assemble(judged(judge_result("pass")))
        self.assertEqual(document["runs"][-1]["role"], pick_routing.JUDGE_ROLE)


if __name__ == "__main__":
    unittest.main()
