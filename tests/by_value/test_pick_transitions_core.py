"""Tests of treadle.core.pick, by value: no process started, no folder made.

Every row of the module's table has a case, in the order of the table, then the order cases (which row beats
which), the judge's results reaching the end unchanged, `stopped_at` and `ejected_because` on every kind of
end, and the values a caller may not hand in.
"""

import sys
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import pick, pick_checkpoint, pick_inventory, pick_judge, pick_places, pick_reach, pick_routing, shuttle  # noqa: E402

PICK_ID = "item-0a1b2c3d"
FACT_AT, STEP_AT, ROLE_AT, CHECK_AT, SECOND_CHECK_AT, JUDGE_AT = 0, 1, 2, 3, 4, 5

ITEM = {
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
BARE = {"starting_facts": [], "steps": [ITEM["steps"][0]], "checks": []}


def run_id(ordinal):
    return f"{PICK_ID}-r{ordinal}"


def at(position, checks=()):
    return pick.Progress(PICK_ID, position, position + 1, tuple(checks))


def phase_of(position):
    return ("fact", "step", "step", "check", "check", "judge")[position]


def result(exit_code=0, ending="ended_by_itself", **more):
    return shuttle.Result(ending=ending, exit_code=exit_code, **more)


def accepted(res):
    return shuttle.accepted_verdict(res)


def event(position, verdict=None, refusal=None, stdout_equal=None):
    return pick.Event(phase_of(position), position, refusal, verdict, stdout_equal)


def after(position, exit_code=0, **more):
    return event(position, accepted(result(exit_code)), **more)


def judge_result(verdict="pass", exit_code=0, statement_state="right_shape", **more):
    statement = {"verdict": verdict, "reasons": ["why."]}
    return shuttle.Result(
        ending="ended_by_itself",
        exit_code=exit_code,
        statement_state=statement_state,
        statement=statement,
        statement_shape_hash=pick_judge.JUDGE_SHAPE_HASH,
        **more,
    )


def checks_met(first=0, second=0):
    return (pick.CheckRecord("unit", run_id(4), first, first == 0), pick.CheckRecord("lint", run_id(5), second, second == 0))


def judge_step(res, checks=None):
    return pick.next_action(ITEM, at(JUDGE_AT, checks_met() if checks is None else checks), event(JUDGE_AT, accepted(res)))


def ends(action, ending, exit_code=1, stopped_at=None, ejected_because=None):
    return (
        isinstance(action, pick.End)
        and (action.ending, action.pick_exit, action.stopped_at, action.ejected_because) == (ending, exit_code, stopped_at, ejected_because)
    )


class TheCalls(unittest.TestCase):
    def test_pick_transitions_start_runs_the_first_fact(self):
        action = pick.next_action(ITEM, pick.Progress(PICK_ID), None)
        self.assertEqual((action.phase, action.kind, action.run_id), ("fact", "command", run_id(1)))
        self.assertEqual(action.progress, pick.Progress(PICK_ID))

    def test_pick_transitions_start_with_no_facts_runs_the_first_step(self):
        action = pick.next_action(BARE, pick.Progress(PICK_ID), None)
        self.assertEqual((action.phase, action.kind, action.run_id), ("step", "command", run_id(1)))

    def test_pick_transitions_the_phase_words_are_the_checkpoints(self):
        self.assertEqual({"fact", "step", "check", "judge"}, set(pick_checkpoint.PHASES))

    def test_pick_transitions_the_order_is_facts_steps_checks_then_the_judge(self):
        seen, progress, action = [], pick.Progress(PICK_ID), None
        action = pick.next_action(ITEM, progress, None)
        while isinstance(action, pick.Run):
            seen.append((action.phase, action.kind, action.run_id))
            action = pick.next_action(ITEM, action.progress, event(action.progress.position, accepted(result(0)), stdout_equal=True))
            if isinstance(action, pick.Run) and action.phase == "judge":
                seen.append((action.phase, action.kind, action.run_id))
                break
        self.assertEqual(
            seen,
            [("fact", "command", run_id(1)), ("step", "command", run_id(2)), ("step", "role", run_id(3)), ("check", "command", run_id(4)), ("check", "command", run_id(5)), ("judge", "judge", run_id(6))],
        )

    def test_pick_transitions_run_ids_count_from_one_and_the_progress_advances(self):
        action = pick.next_action(ITEM, at(FACT_AT), after(FACT_AT, stdout_equal=True))
        self.assertEqual(action.progress, pick.Progress(PICK_ID, 1, 2, ()))
        self.assertEqual(action.run_id, run_id(2))

    def test_pick_transitions_a_run_id_the_ids_refuse_is_a_local_failure(self):
        long_id = "a" * 70
        action = pick.next_action(ITEM, pick.Progress(long_id), None)
        self.assertIsInstance(action, pick.LocalFailure)
        self.assertEqual(action.pick_exit, 4)
        self.assertEqual(action.kind, pick_ids_refusal_code(long_id))


class TheEntryAtAPosition(unittest.TestCase):
    def test_pick_transitions_the_entry_at_a_position_is_the_items_own_and_none_for_the_judge(self):
        entry_at = getattr(pick, "entry_at", None)
        self.assertIsNotNone(entry_at)
        entries = [ITEM["starting_facts"][0], *ITEM["steps"], *ITEM["checks"]]
        for position, entry in enumerate(entries):
            self.assertIs(entry_at(ITEM, position), entry, position)
        self.assertIsNone(entry_at(ITEM, JUDGE_AT))
        with self.assertRaises(ValueError):
            entry_at(ITEM, JUDGE_AT + 1)


def pick_ids_refusal_code(pick_id):
    from treadle.core import pick_ids

    return pick_ids.make_run_id(pick_id, 1).code


class Row1LocalRefusal(unittest.TestCase):
    def local(self, refusal=None, verdict=None):
        return pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, verdict, refusal))

    def test_pick_transitions_row1_a_place_failure_is_a_local_failure_with_its_code_and_message(self):
        refusal = pick_places.local_failure("git", "no git")
        action = self.local(refusal)
        self.assertEqual((action.kind, action.message, action.pick_exit), (refusal.code, refusal.message, 4))

    def test_pick_transitions_row1_a_reach_recheck_is_a_local_failure(self):
        action = self.local(pick_reach.Refusal(4, "reach_changed", "it changed"))
        self.assertEqual((action.kind, action.message), ("reach_changed", "it changed"))

    def test_pick_transitions_row1_a_reference_recheck_is_a_local_failure(self):
        action = self.local(pick_routing.Refusal(pick_routing.ROLE_RUN, "reference_changed", "it changed", 4))
        self.assertEqual((action.kind, action.message), ("reference_changed", "it changed"))

    def test_pick_transitions_row1_an_inventory_not_kept_is_a_local_failure(self):
        action = self.local(pick_inventory.Refusal(pick_inventory.INVENTORY_NOT_WRITTEN, "not kept"))
        self.assertEqual((action.kind, action.message), (pick_inventory.INVENTORY_NOT_WRITTEN, "not kept"))

    def test_pick_transitions_row1_each_kind_of_the_seams_local_failure_verdict_keeps_kind_and_message(self):
        for kind in (shuttle.REQUEST_OCCUPIED, shuttle.OUTCOME_OCCUPIED, shuttle.STATEMENT_COPY_OCCUPIED, shuttle.FOLDER_UNUSABLE, shuttle.PROCESS_NOT_STARTED):
            with self.subTest(kind=kind):
                action = self.local(verdict=shuttle.local_failure(kind, "m " + kind))
                self.assertEqual((action.kind, action.message, action.pick_exit), (kind, "m " + kind, 4))

    def test_pick_transitions_row1_a_refusal_before_any_call_needs_no_verdict(self):
        self.assertIsInstance(self.local(pick_reach.Refusal(4, "c", "m"), None), pick.LocalFailure)

    def test_pick_transitions_row1_a_refusal_of_exit_four_after_an_accepted_call_is_a_local_failure(self):
        action = self.local(pick_reach.Refusal(4, "c", "m"), accepted(result()))
        self.assertIsInstance(action, pick.LocalFailure)


def record_refused_claim():
    return pick_places.check_closing_claim("a" * 40, "b" * 40, None, True, None)


class Rows2To9TheCallEndsEarly(unittest.TestCase):
    def step(self, verdict=None, refusal=None):
        return pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, verdict, refusal))

    def test_pick_transitions_row2_a_refused_record_ends_record_refused(self):
        refused = shuttle.refused_verdict(shuttle.RecordRefused(shuttle.MALFORMED, "bad"))
        self.assertTrue(ends(self.step(refused), "record_refused", 1, run_id(2)))

    def test_pick_transitions_row2_a_refused_record_that_was_capped_is_the_same(self):
        refused = shuttle.refused_verdict(shuttle.RecordRefused(shuttle.NOT_JSON, "bad"))
        self.assertTrue(ends(self.step(refused), "record_refused", 1, run_id(2)))

    def test_pick_transitions_row3_a_continuity_refusal_of_kind_record_refused_ends_record_refused(self):
        refusal = record_refused_claim()
        self.assertEqual(pick_places.exit_for(refusal), 1)
        self.assertTrue(ends(self.step(accepted(result()), refusal), "record_refused", 1, run_id(2)))

    def test_pick_transitions_row3_needs_no_verdict(self):
        self.assertTrue(ends(self.step(None, record_refused_claim()), "record_refused", 1, run_id(2)))

    def test_pick_transitions_row4_a_normal_end_with_no_exit_code_ends_record_refused(self):
        self.assertTrue(ends(self.step(accepted(result(None))), "record_refused", 1, run_id(2)))

    def test_pick_transitions_row5_no_record_at_the_cap_ends_stopped(self):
        self.assertTrue(ends(self.step(shuttle.no_record_verdict(result(None, shuttle.NO_RECORD), True)), "stopped", 1, run_id(2)))

    def test_pick_transitions_row6_an_accepted_record_stopped_by_the_cap_ends_stopped(self):
        for ending in ("time_limit", "ended_by_itself", "could_not_start"):
            with self.subTest(ending=ending):
                res = result(0 if ending == "ended_by_itself" else None, ending, stopped_by_cap=True)
                self.assertTrue(ends(self.step(accepted(res)), "stopped", 1, run_id(2)))

    def test_pick_transitions_row7_a_run_that_could_not_start_ends_refused(self):
        self.assertTrue(ends(self.step(accepted(result(None, "could_not_start"))), "refused", 1, run_id(2)))

    def test_pick_transitions_row8_no_record_and_no_cap_ends_refused(self):
        self.assertTrue(ends(self.step(shuttle.no_record_verdict(result(None, shuttle.NO_RECORD), False)), "refused", 1, run_id(2)))

    def test_pick_transitions_row9_any_other_ending_that_is_not_normal_ends_stopped(self):
        for ending in ("time_limit", "memory_limit", "stopped_from_outside", "asked_for_a_human", "execution_failed"):
            with self.subTest(ending=ending):
                self.assertTrue(ends(self.step(accepted(result(None, ending))), "stopped", 1, run_id(2)))

    def test_pick_transitions_early_ends_name_the_call_in_every_phase(self):
        for position in (FACT_AT, STEP_AT, CHECK_AT, JUDGE_AT):
            with self.subTest(position=position):
                action = pick.next_action(ITEM, at(position, checks_met()), event(position, accepted(result(None, "time_limit"))))
                self.assertTrue(ends(action, "stopped", 1, run_id(position + 1)))


class Rows10To14TheCallsContent(unittest.TestCase):
    def test_pick_transitions_row10_a_fact_with_another_exit_ends_facts_not_met(self):
        action = pick.next_action(ITEM, at(FACT_AT), after(FACT_AT, 1, stdout_equal=True))
        self.assertTrue(ends(action, "facts_not_met", 1, run_id(1)))

    def test_pick_transitions_row10_the_expected_exit_may_not_be_zero(self):
        item = {**ITEM, "starting_facts": [{**ITEM["starting_facts"][0], "expect": {"exit_code": 2, "stdout": None}}]}
        self.assertIsInstance(pick.next_action(item, at(FACT_AT), after(FACT_AT, 2)), pick.Run)
        self.assertTrue(ends(pick.next_action(item, at(FACT_AT), after(FACT_AT, 0)), "facts_not_met", 1, run_id(1)))

    def test_pick_transitions_row11_a_false_stdout_answer_ends_facts_not_met(self):
        action = pick.next_action(ITEM, at(FACT_AT), after(FACT_AT, 0, stdout_equal=False))
        self.assertTrue(ends(action, "facts_not_met", 1, run_id(1)))

    def test_pick_transitions_row11_an_answer_of_true_goes_on(self):
        self.assertIsInstance(pick.next_action(ITEM, at(FACT_AT), after(FACT_AT, 0, stdout_equal=True)), pick.Run)

    def test_pick_transitions_row11_no_answer_goes_on_only_when_no_output_is_expected(self):
        item = {**ITEM, "starting_facts": [{**ITEM["starting_facts"][0], "expect": {"exit_code": 0, "stdout": None}}]}
        self.assertIsInstance(pick.next_action(item, at(FACT_AT), after(FACT_AT, 0)), pick.Run)
        with self.assertRaises(ValueError):
            pick.next_action(ITEM, at(FACT_AT), after(FACT_AT, 0))

    def test_pick_transitions_a_fact_that_hit_the_time_limit_with_a_false_stdout_answer_ends_stopped(self):
        action = pick.next_action(ITEM, at(FACT_AT), event(FACT_AT, accepted(result(None, "time_limit")), stdout_equal=False))
        self.assertTrue(ends(action, "stopped", 1, run_id(1)))

    def test_pick_transitions_the_stdout_answer_is_ignored_outside_the_fact_phase(self):
        self.assertIsInstance(pick.next_action(ITEM, at(STEP_AT), after(STEP_AT, 0, stdout_equal=False)), pick.Run)
        self.assertIsInstance(pick.next_action(ITEM, at(CHECK_AT), after(CHECK_AT, 0, stdout_equal=False)), pick.Run)

    def test_pick_transitions_row12_a_step_with_a_nonzero_exit_ends_step_failed(self):
        action = pick.next_action(ITEM, at(STEP_AT), after(STEP_AT, 3))
        self.assertTrue(ends(action, "step_failed", 1, run_id(2)))

    def test_pick_transitions_row13_a_check_that_exits_zero_is_recorded_met(self):
        action = pick.next_action(ITEM, at(CHECK_AT), after(CHECK_AT, 0))
        self.assertEqual(action.progress.checks, (pick.CheckRecord("unit", run_id(4), 0, True),))
        self.assertEqual((action.phase, action.run_id), ("check", run_id(5)))

    def test_pick_transitions_row13_a_check_that_exits_nonzero_is_recorded_unmet_and_goes_on(self):
        action = pick.next_action(ITEM, at(CHECK_AT), after(CHECK_AT, 7))
        self.assertEqual(action.progress.checks, (pick.CheckRecord("unit", run_id(4), 7, False),))
        self.assertIsInstance(action, pick.Run)

    def test_pick_transitions_row13_the_checks_keep_their_order_and_the_judge_follows(self):
        first = pick.next_action(ITEM, at(CHECK_AT), after(CHECK_AT, 1))
        second = pick.next_action(ITEM, first.progress, after(SECOND_CHECK_AT, 0))
        self.assertEqual([check.name for check in second.progress.checks], ["unit", "lint"])
        self.assertEqual((second.phase, second.kind, second.run_id), ("judge", "judge", run_id(6)))

    def test_pick_transitions_row14_a_met_fact_goes_on_to_the_first_step(self):
        action = pick.next_action(ITEM, at(FACT_AT), after(FACT_AT, 0, stdout_equal=True))
        self.assertEqual((action.phase, action.kind), ("step", "command"))

    def test_pick_transitions_row14_a_step_with_exit_zero_goes_on_to_a_role_step(self):
        action = pick.next_action(ITEM, at(STEP_AT), after(STEP_AT, 0))
        self.assertEqual((action.phase, action.kind), ("step", "role"))


class Row15TheJudge(unittest.TestCase):
    def test_pick_transitions_row15_pass_ends_pass_with_exit_zero_and_the_reading(self):
        action = judge_step(judge_result("pass"))
        self.assertTrue(ends(action, "pass", 0))
        self.assertEqual(action.judge, pick_judge.read_judge(judge_result("pass"), [{"name": "unit", "exit_code": 0}, {"name": "lint", "exit_code": 0}]))

    def test_pick_transitions_row15_fix_and_reshape_end_unchanged(self):
        for word in ("fix", "reshape"):
            with self.subTest(word=word):
                self.assertTrue(ends(judge_step(judge_result(word)), word, 1))

    def test_pick_transitions_row15_assumed_and_cannot_rule_end_ejected_for_that_reason(self):
        for word in ("assumed", "cannot_rule"):
            with self.subTest(word=word):
                self.assertTrue(ends(judge_step(judge_result(word)), "ejected", 1, None, word))

    def test_pick_transitions_row15_a_pass_over_a_failed_check_is_ejected(self):
        action = judge_step(judge_result("pass"), checks_met(1, 0))
        self.assertTrue(ends(action, "ejected", 1, None, "pass_over_failed_check"))
        self.assertEqual(action.judge.verdict, "pass")

    def test_pick_transitions_row15_a_nonzero_judge_exit_is_ejected_no_verdict(self):
        self.assertTrue(ends(judge_step(judge_result("pass", exit_code=2)), "ejected", 1, None, "no_verdict"))

    def test_pick_transitions_row15_a_statement_that_is_not_a_verdict_is_ejected_no_verdict(self):
        for res in (judge_result("pass", statement_state="wrong_shape"), judge_result("maybe")):
            with self.subTest(res=res):
                self.assertTrue(ends(judge_step(res), "ejected", 1, None, "no_verdict"))

    def test_pick_transitions_row15_every_result_reaches_the_end_as_read_judge_gives_it(self):
        for word in pick_judge.VERDICT_WORDS:
            for checks in (checks_met(), checks_met(1, 0)):
                with self.subTest(word=word, met=checks[0].met):
                    res = judge_result(word)
                    reading = pick_judge.read_judge(res, [{"name": c.name, "exit_code": c.exit_code} for c in checks])
                    action = judge_step(res, checks)
                    self.assertEqual((action.ending, action.pick_exit, action.ejected_because, action.judge), (reading.ending, reading.pick_exit, reading.ejected_because, reading))

    def test_pick_transitions_row15_a_judge_with_no_checks_passes_vacuously(self):
        item = {**ITEM, "checks": []}
        action = pick.next_action(item, at(3, ()), pick.Event("judge", 3, None, accepted(judge_result("pass"))))
        self.assertTrue(ends(action, "pass", 0))

    def test_pick_transitions_a_judge_that_ended_normally_with_the_cap_reached_ends_stopped(self):
        action = judge_step(judge_result("pass", stopped_by_cap=True))
        self.assertTrue(ends(action, "stopped", 1, run_id(6)))

    def test_pick_transitions_a_judge_call_that_ends_early_names_the_call_and_has_no_reading(self):
        action = judge_step(result(None, "time_limit"))
        self.assertTrue(ends(action, "stopped", 1, run_id(6)))
        self.assertIsNone(action.judge)


    def test_pick_transitions_row9_comes_before_rows_10_and_12(self):
        late = event(FACT_AT, accepted(result(1, "time_limit")), stdout_equal=True)
        self.assertTrue(ends(pick.next_action(ITEM, at(FACT_AT), late), "stopped", 1, run_id(1)))
        slow_step = event(STEP_AT, accepted(result(3, "time_limit")))
        self.assertTrue(ends(pick.next_action(ITEM, at(STEP_AT), slow_step), "stopped", 1, run_id(2)))

    def test_pick_transitions_a_local_failure_verdict_beats_a_closing_claim_refusal(self):
        verdict = shuttle.local_failure(shuttle.FOLDER_UNUSABLE, "no folder")
        action = pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, verdict, record_refused_claim()))
        self.assertEqual((type(action), action.kind), (pick.LocalFailure, shuttle.FOLDER_UNUSABLE))

    def test_pick_transitions_a_closing_claim_refusal_beats_a_stopped_or_refused_verdict(self):
        for verdict in (
            shuttle.no_record_verdict(result(None, shuttle.NO_RECORD), True),
            shuttle.no_record_verdict(result(None, shuttle.NO_RECORD), False),
        ):
            with self.subTest(decision=verdict.decision):
                action = pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, verdict, record_refused_claim()))
                self.assertTrue(ends(action, "record_refused", 1, run_id(2)))

    def test_pick_transitions_row15_the_judge_is_given_each_checks_own_exit_code(self):
        checks = (pick.CheckRecord("unit", run_id(4), 7, False), pick.CheckRecord("lint", run_id(5), 0, True))
        res = judge_result("pass")
        with mock.patch.object(pick_judge, "read_judge", wraps=pick_judge.read_judge) as spy:
            action = judge_step(res, checks)
        spy.assert_called_once_with(res, [{"name": "unit", "exit_code": 7}, {"name": "lint", "exit_code": 0}])
        self.assertTrue(ends(action, "ejected", 1, None, "pass_over_failed_check"))


class TheOrder(unittest.TestCase):
    def test_pick_transitions_a_local_refusal_beats_a_refused_record(self):
        refused = shuttle.refused_verdict(shuttle.RecordRefused(shuttle.MALFORMED, "bad"))
        action = pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, refused, pick_reach.Refusal(4, "c", "m")))
        self.assertIsInstance(action, pick.LocalFailure)

    def test_pick_transitions_a_local_refusal_beats_a_closing_claim_refusal_as_the_one_slot_decides_by_exit(self):
        local = pick_places.local_failure("git", "x")
        self.assertIsInstance(pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, accepted(result()), local)), pick.LocalFailure)

    def test_pick_transitions_a_refused_record_beats_the_cap(self):
        refused = shuttle.refused_verdict(shuttle.RecordRefused(shuttle.MALFORMED, "bad"))
        self.assertTrue(ends(pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, refused)), "record_refused", 1, run_id(2)))

    def test_pick_transitions_the_cap_with_an_accepted_record_beats_the_ending(self):
        res = result(None, "could_not_start", stopped_by_cap=True)
        self.assertTrue(ends(pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, accepted(res))), "stopped", 1, run_id(2)))

    def test_pick_transitions_an_unmet_fact_skips_everything_after_it(self):
        action = pick.next_action(ITEM, at(FACT_AT), after(FACT_AT, 1))
        self.assertIsInstance(action, pick.End)

    def test_pick_transitions_failed_checks_still_lead_to_exactly_one_judge(self):
        action = pick.next_action(ITEM, at(CHECK_AT), after(CHECK_AT, 1))
        action = pick.next_action(ITEM, action.progress, after(SECOND_CHECK_AT, 1))
        self.assertEqual((action.phase, action.run_id), ("judge", run_id(6)))
        ended = pick.next_action(ITEM, action.progress, event(JUDGE_AT, accepted(judge_result("fix"))))
        self.assertIsInstance(ended, pick.End)

    def test_pick_transitions_the_judge_is_not_run_after_a_step_fails(self):
        action = pick.next_action(ITEM, at(ROLE_AT), after(ROLE_AT, 1))
        self.assertTrue(ends(action, "step_failed", 1, run_id(3)))

    def test_pick_transitions_a_bad_step_exit_does_not_reach_the_checks(self):
        self.assertIsInstance(pick.next_action(ITEM, at(STEP_AT), after(STEP_AT, 1)), pick.End)


class StoppedAtAndEjectedBecause(unittest.TestCase):
    def test_pick_transitions_stopped_at_is_the_current_run_for_every_early_end(self):
        cases = [
            (FACT_AT, after(FACT_AT, 1), "facts_not_met"),
            (FACT_AT, after(FACT_AT, 0, stdout_equal=False), "facts_not_met"),
            (STEP_AT, after(STEP_AT, 1), "step_failed"),
            (STEP_AT, event(STEP_AT, accepted(result(None, "time_limit"))), "stopped"),
            (STEP_AT, event(STEP_AT, accepted(result(None, "could_not_start"))), "refused"),
            (STEP_AT, event(STEP_AT, shuttle.refused_verdict(shuttle.RecordRefused(shuttle.MALFORMED, "b"))), "record_refused"),
            (JUDGE_AT, event(JUDGE_AT, accepted(result(None, "time_limit"))), "stopped"),
        ]
        for position, ev, ending in cases:
            with self.subTest(ending=ending, position=position):
                action = pick.next_action(ITEM, at(position, checks_met()), ev)
                self.assertTrue(ends(action, ending, 1, run_id(position + 1), None))

    def test_pick_transitions_the_judges_own_endings_have_no_stopped_at_and_only_ejected_has_a_reason(self):
        for word, ending, because, code in (("pass", "pass", None, 0), ("fix", "fix", None, 1), ("reshape", "reshape", None, 1), ("assumed", "ejected", "assumed", 1), ("cannot_rule", "ejected", "cannot_rule", 1)):
            with self.subTest(word=word):
                self.assertTrue(ends(judge_step(judge_result(word)), ending, code, None, because))

    def test_pick_transitions_a_local_failure_carries_no_end(self):
        action = pick.next_action(ITEM, at(STEP_AT), event(STEP_AT, None, pick_reach.Refusal(4, "c", "m")))
        self.assertFalse(hasattr(action, "stopped_at"))


class ValuesThatFitNoRow(unittest.TestCase):
    def raises(self, progress, ev):
        with self.assertRaises(ValueError):
            pick.next_action(ITEM, progress, ev)

    def test_pick_transitions_an_unknown_verdict_decision_is_the_callers_mistake(self):
        self.raises(at(STEP_AT), event(STEP_AT, shuttle.PickVerdict("surprise", 1, "x")))

    def test_pick_transitions_an_accepted_verdict_with_no_result_is_the_callers_mistake(self):
        self.raises(at(STEP_AT), event(STEP_AT, shuttle.PickVerdict(shuttle.ACCEPTED, None, "x")))

    def test_pick_transitions_an_event_with_nothing_in_it_is_the_callers_mistake(self):
        self.raises(at(STEP_AT), event(STEP_AT))

    def test_pick_transitions_a_position_past_the_items_calls_is_the_callers_mistake(self):
        self.raises(at(JUDGE_AT + 1), pick.Event("judge", JUDGE_AT + 1, None, accepted(result())))
        with self.assertRaises(ValueError):
            pick.next_action(ITEM, at(JUDGE_AT + 1), None)

    def test_pick_transitions_an_event_for_another_call_is_the_callers_mistake(self):
        self.raises(at(STEP_AT), after(FACT_AT))
        self.raises(at(STEP_AT), pick.Event("check", STEP_AT, None, accepted(result())))

    def test_pick_transitions_a_refusal_of_another_exit_is_the_callers_mistake(self):
        self.raises(at(STEP_AT), event(STEP_AT, None, pick_reach.Refusal(3, "c", "m")))

    def test_pick_transitions_a_value_that_is_not_a_refusal_is_the_callers_mistake(self):
        self.raises(at(STEP_AT), event(STEP_AT, None, "no"))

    def test_pick_transitions_a_start_after_the_pick_began_is_the_callers_mistake(self):
        with self.assertRaises(ValueError):
            pick.next_action(ITEM, at(STEP_AT), None)


class TheValues(unittest.TestCase):
    def test_pick_transitions_the_values_are_frozen(self):
        with self.assertRaises(Exception):
            pick.Progress(PICK_ID).position = 3

    def test_pick_transitions_never_started_says_only_that_the_run_could_not_start(self):
        self.assertTrue(shuttle.never_started(result(None, "could_not_start")))
        for ending in shuttle.ENDINGS:
            if ending != "could_not_start":
                self.assertFalse(shuttle.never_started(result(None, ending)))


if __name__ == "__main__":
    unittest.main()
