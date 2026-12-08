"""Tests of treadle.core.pick_loop, by value: no folder, no process, no clock, no signal."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import pick, pick_inventory, pick_places, pick_reach, pick_routing, place, shuttle  # noqa: E402
from treadle.core import pick_loop as core  # noqa: E402

COMMAND = ["/usr/bin/tool", "{support}/check.sh", "--flag"]


def plan(script="judge.py", visible=("/item/a", "/item/b"), support="/item/support"):
    return pick_reach.Plan(
        item_root="/item", declarations=("support", "a", "b"), script_name=script, root=None, walks=(), script=None,
        visible=tuple(visible), support=support, script_path=None if script is None else f"{support}/{script}",
    )  # fmt: skip


def entry(command=COMMAND, limit=30):
    return {"name": "a name", "command": command, "time_limit_seconds": limit, "role": None}


def call(phase=pick.FACT, command=COMMAND, plan_made=None, **more):
    arguments = dict(thread="repo:o/n#1", round=1, run_id="item-1a2b3c4d-r1", place_path="/state/places/p", records_path="/state/bulk/p/r/records")
    arguments.update(more)
    return core.command_call(entry(command), phase, plan=plan() if plan_made is None else plan_made, **arguments)


def closing_refusal():
    return place.refuse(pick_places.RECORD_REFUSED, "closing_missing", "the record names no closing commit")


def local_place_refusal():
    return pick_places.local_failure("a place", "no git")


def inventory_refusal():
    return pick_inventory.Refusal("inventory_not_written", "the inventory could not be written")


def reach_refusal():
    return pick_reach.Refusal(4, "reach_changed", "a folder changed")


def routing_refusal():
    return pick_routing.Refusal(pick_routing.ROLE_RUN, "role_failed", "a role failed", 4)


class CommandCall(unittest.TestCase):
    def test_pick_loop_a_fact_is_a_read_only_command_call_with_the_plans_folders(self):
        made = call(pick.FACT)
        self.assertEqual(
            (made.request_id, made.purpose, made.thread, made.round, made.place, made.records),
            ("item-1a2b3c4d-r1", "command", "repo:o/n#1", 1, "/state/places/p", "/state/bulk/p/r/records"),
        )
        self.assertEqual((made.argv, made.time_limit_seconds, made.visible), (["/usr/bin/tool", "/item/support/check.sh", "--flag"], 30, ("/item/a", "/item/b")))
        self.assertFalse(made.changes_to_place)
        self.assertEqual((made.instruction, made.references, made.statement_path, made.statement_shape), (None, (), None, None))

    def test_pick_loop_a_step_may_change_the_place_and_a_check_may_not(self):
        self.assertTrue(call(pick.STEP).changes_to_place)
        self.assertFalse(call(pick.CHECK).changes_to_place)

    def test_pick_loop_each_phase_builds_a_document_the_request_guard_accepts(self):
        for phase in (pick.FACT, pick.STEP, pick.CHECK):
            document = shuttle.build_document(call(phase))
            self.assertIsInstance(document, dict, phase)

    def test_pick_loop_the_item_without_a_support_folder_leaves_a_command_without_the_word_alone(self):
        made = call(command=["/usr/bin/true"], plan_made=plan(support=None))
        self.assertEqual(made.argv, ["/usr/bin/true"])

    def test_pick_loop_a_command_that_asks_for_support_without_a_folder_raises(self):
        with self.assertRaises(ValueError):
            call(plan_made=plan(support=None))

    def test_pick_loop_the_judge_a_role_step_and_an_unknown_phase_are_not_a_command_call(self):
        for phase in (pick.JUDGE, "other"):
            with self.assertRaises(ValueError):
                call(phase)
        with self.assertRaises(ValueError):
            core.command_call(entry(None), pick.STEP, "t", 1, "r", "/p", "/r", plan())


class Plans(unittest.TestCase):
    def test_pick_loop_a_command_uses_the_first_plan(self):
        first, second = plan("one.py"), plan("two.py")
        self.assertIs(core.command_plan((first, second)), first)

    def test_pick_loop_no_plan_at_all_refuses_a_command_and_a_script(self):
        self.assertIsInstance(core.command_plan(()), core.Failure)
        self.assertIsInstance(core.plan_for((), "judge.py"), core.Failure)

    def test_pick_loop_plan_for_finds_the_plan_of_the_script(self):
        one, two = plan("one.py"), plan("two.py")
        self.assertIs(core.plan_for((one, two), "two.py"), two)

    def test_pick_loop_plan_for_refuses_a_script_no_plan_was_made_for(self):
        found = core.plan_for((plan("one.py"),), "other.py")
        self.assertIsInstance(found, core.Failure)
        self.assertIn("other.py", found.message)


class PlaceFrom(unittest.TestCase):
    def test_pick_loop_a_first_run_names_the_kind_of_the_items_place(self):
        self.assertEqual(core.place_from(None, {"fixture": "f", "repository": None, "outcome": None}), "fixture")
        self.assertEqual(core.place_from(None, {"fixture": None, "repository": {"name": "o/n", "commit": "a" * 40}, "outcome": None}), "repository")
        self.assertEqual(core.place_from(None, {"fixture": None, "repository": None, "outcome": {"path": "x"}}), "outcome")

    def test_pick_loop_a_later_run_is_from_the_previous_run_whatever_the_place_was(self):
        for item_place in ({"fixture": "f"}, {"repository": {"name": "o/n"}}, {"outcome": {"path": "x"}}):
            self.assertEqual(core.place_from("b" * 40, item_place), "previous_run")

    def test_pick_loop_a_place_that_names_none_or_two_raises(self):
        for item_place in ({}, {"fixture": None, "repository": None}, {"fixture": "f", "repository": {"name": "o/n"}}):
            with self.assertRaises(ValueError):
                core.place_from(None, item_place)


class ReferenceFile(unittest.TestCase):
    def test_pick_loop_a_file_below_the_cabinet_is_named_relative_to_it(self):
        self.assertEqual(core.reference_file("/cab/roles/judge/what.md", "/cab"), "roles/judge/what.md")
        self.assertEqual(core.reference_file("/cab/roles/judge/what.md", "/cab/"), "roles/judge/what.md")

    def test_pick_loop_a_sibling_folder_with_the_same_beginning_is_outside(self):
        self.assertIsInstance(core.reference_file("/cabinet/x.md", "/cab"), core.Failure)

    def test_pick_loop_the_cabinet_itself_and_a_path_elsewhere_are_outside(self):
        for path in ("/cab", "/cab/", "/elsewhere/x.md", "relative/x.md", ""):
            self.assertIsInstance(core.reference_file(path, "/cab"), core.Failure, path)

    def test_pick_loop_an_empty_dot_or_dotdot_part_is_refused(self):
        for path in ("/cab/a/../b.md", "/cab/./b.md", "/cab//b.md", "/cab/a/.."):
            self.assertIsInstance(core.reference_file(path, "/cab"), core.Failure, path)


class FirstRefusal(unittest.TestCase):
    def test_pick_loop_no_refusal_and_one_refusal(self):
        self.assertIsNone(core.first_refusal(None, None))
        refusal = closing_refusal()
        self.assertIs(core.first_refusal(refusal, None), refusal)
        self.assertIs(core.first_refusal(None, refusal), refusal)

    def test_pick_loop_an_inventory_failure_beats_a_refused_closing_claim_in_either_order(self):
        closing, inventory = closing_refusal(), inventory_refusal()
        self.assertIs(core.first_refusal(closing, inventory), inventory)
        self.assertIs(core.first_refusal(inventory, closing), inventory)

    def test_pick_loop_a_local_failure_beats_a_refused_closing_claim(self):
        closing, local = closing_refusal(), local_place_refusal()
        self.assertIs(core.first_refusal(closing, local), local)
        self.assertIs(core.first_refusal(local, closing), local)

    def test_pick_loop_of_two_local_failures_the_first_is_reported(self):
        for first, second in (
            (local_place_refusal(), inventory_refusal()),
            (inventory_refusal(), reach_refusal()),
            (reach_refusal(), routing_refusal()),
            (routing_refusal(), local_place_refusal()),
        ):
            self.assertIs(core.first_refusal(first, second), first)

    def test_pick_loop_of_two_refused_closing_claims_the_first_is_reported(self):
        first, second = closing_refusal(), closing_refusal()
        self.assertIs(core.first_refusal(first, second), first)

    def test_pick_loop_something_that_is_not_a_refusal_raises(self):
        with self.assertRaises(ValueError):
            core.first_refusal("no", closing_refusal())


def accepted(stopped):
    return shuttle.accepted_verdict(shuttle.Result(ending="ended_by_itself", everything_stopped=stopped))


class Returned(unittest.TestCase):
    def test_pick_loop_an_accepted_record_that_says_everything_stopped_is_a_return(self):
        self.assertTrue(core.returned(accepted(True)))

    def test_pick_loop_an_accepted_record_that_says_no_or_nothing_is_not(self):
        self.assertFalse(core.returned(accepted(False)))
        self.assertFalse(core.returned(accepted(None)))

    def test_pick_loop_no_record_proves_nothing(self):
        self.assertFalse(core.returned(None))
        result = shuttle.Result(ending="no_record", everything_stopped=True)
        for verdict in (shuttle.no_record_verdict(result, False), shuttle.no_record_verdict(result, True)):
            self.assertFalse(core.returned(verdict))
        self.assertFalse(core.returned(shuttle.refused_verdict(shuttle.RecordRefused(shuttle.MALFORMED, "x"))))
        self.assertFalse(core.returned(shuttle.local_failure(shuttle.NO_RECORD, "x")))

    def test_pick_loop_a_verdict_other_than_accepted_that_carries_a_true_result_is_not_a_return(self):
        result = shuttle.Result(ending="ended_by_itself", everything_stopped=True)
        verdict = shuttle.PickVerdict(shuttle.STOPPED, 1, shuttle.LEDGER_ENDING_AND_OUTCOME, None, "", result)
        self.assertFalse(core.returned(verdict))

    def test_pick_loop_a_run_that_would_go_on_without_a_proved_return_is_a_local_failure(self):
        run = pick.Run(pick.STEP, pick.COMMAND, "r-2", pick.Progress("p"))
        failure = core.unreturned_continues(run, False)
        self.assertIsInstance(failure, core.Failure)
        self.assertIsNone(core.unreturned_continues(run, True))

    def test_pick_loop_an_end_or_a_failure_needs_no_proof_to_stop(self):
        end = pick.End("step_failed", 1, "r-1", None)
        for action in (end, pick.LocalFailure("kind", "message")):
            self.assertIsNone(core.unreturned_continues(action, False))


class ExitFor(unittest.TestCase):
    def test_pick_loop_the_ways_that_keep_their_producers_exit(self):
        self.assertEqual(core.exit_for(core.USAGE, 2), 2)
        self.assertEqual(core.exit_for(core.ADMISSION, 3), 3)
        self.assertEqual((core.exit_for(core.START, 3), core.exit_for(core.START, 4)), (3, 4))
        self.assertEqual((core.exit_for(core.COMMITTED, 0), core.exit_for(core.COMMITTED, 1)), (0, 1))

    def test_pick_loop_the_ways_that_are_always_four(self):
        self.assertEqual(core.exit_for(core.LOCAL), 4)
        self.assertEqual(core.exit_for(core.UNPUBLISHED), 4)

    def test_pick_loop_a_failure_to_print_the_path_beats_the_endings_exit(self):
        self.assertEqual(core.exit_for(core.UNPUBLISHED, 4), 4)
        self.assertEqual(core.exit_for(core.COMMITTED, 0), 0)

    def test_pick_loop_an_exit_the_producer_cannot_give_raises(self):
        for way, produced in (
            (core.USAGE, 3), (core.USAGE, None), (core.ADMISSION, 2), (core.ADMISSION, 4), (core.START, 2), (core.START, 1),
            (core.COMMITTED, 4), (core.COMMITTED, 2), (core.COMMITTED, None), (core.LOCAL, 3), (core.UNPUBLISHED, 0),
        ):
            with self.assertRaises(ValueError, msg=(way, produced)):
                core.exit_for(way, produced)

    def test_pick_loop_a_way_that_is_not_one_raises(self):
        for way in ("", "other", None):
            with self.assertRaises(ValueError):
                core.exit_for(way, 1)

    def test_pick_loop_the_exits_match_the_producers_constants(self):
        self.assertEqual((core.EXIT_ENDED, core.EXIT_LOCAL), (pick.EXIT_ENDED, pick.EXIT_LOCAL))
        self.assertEqual((core.EXIT_USAGE, core.EXIT_REFUSED), (2, 3))


class Decisions(unittest.TestCase):
    def test_pick_loop_the_usage_refusal_is_its_own_way_and_any_other_admission_refusal_is_the_other(self):
        self.assertEqual((core.admission_way(2), core.admission_way(3)), (core.USAGE, core.ADMISSION))

    def test_pick_loop_only_a_used_pick_id_is_drawn_again_and_only_below_the_limit(self):
        self.assertTrue(core.draw_again("pick_exists", 1, 5))
        self.assertTrue(core.draw_again("pick_exists", 4, 5))
        self.assertFalse(core.draw_again("pick_exists", 5, 5))
        for code in (None, "other", ""):
            self.assertFalse(core.draw_again(code, 1, 5))


class Text(unittest.TestCase):
    def test_pick_loop_the_lines_are_exact(self):
        self.assertEqual(core.abandoned_line("item-1a2b3c4d"), "Abandoned pick: item-1a2b3c4d\n")
        self.assertEqual(core.left_line("item-1a2b3c4d-r2", "no_settlement"), "Place left: item-1a2b3c4d-r2 no_settlement\n")
        self.assertEqual(core.path_line("picks/item-1a2b3c4d/outcome.json"), "picks/item-1a2b3c4d/outcome.json\n")

    def test_pick_loop_the_outcome_path_is_relative_to_the_ledger(self):
        self.assertEqual(core.outcome_path("item-1a2b3c4d"), "picks/item-1a2b3c4d/outcome.json")

    def test_pick_loop_abandoned_picks_and_left_places_come_in_id_order(self):
        self.assertEqual(core.abandoned_lines(["b-00000002", "a-00000001"]), ["Abandoned pick: a-00000001\n", "Abandoned pick: b-00000002\n"])
        self.assertEqual(
            core.left_lines([("p-r2", "removal_refused"), ("p-r10", "no_settlement"), ("p-r1", "no_settlement")]),
            ["Place left: p-r1 no_settlement\n", "Place left: p-r10 no_settlement\n", "Place left: p-r2 removal_refused\n"],
        )
        self.assertEqual((core.abandoned_lines([]), core.left_lines([])), ([], []))


class OneRunsRefusal(unittest.TestCase):
    def named(self, name):
        found = getattr(core, name, None)
        self.assertIsNotNone(found, name)
        return found

    def test_pick_loop_a_rechecks_refusal_is_the_runs_own(self):
        run_refusal = self.named("run_refusal")
        refused = reach_refusal()
        self.assertIs(run_refusal(refused, None, None), refused)

    def test_pick_loop_an_inventory_pointer_is_no_refusal_and_an_inventory_refusal_beats_the_closing_claims(self):
        run_refusal = self.named("run_refusal")
        closing, inventory = closing_refusal(), inventory_refusal()
        pointer = {"path": "p-r1/inventory.json", "sha256": "a" * 64}
        self.assertIsNone(run_refusal(None, None, pointer))
        self.assertIs(run_refusal(None, closing, pointer), closing)
        self.assertIs(run_refusal(None, closing, inventory), inventory)

    def test_pick_loop_evidence_is_kept_of_a_call_that_was_made_only(self):
        keeps = self.named("keeps_evidence")
        self.assertFalse(keeps(None))
        self.assertFalse(keeps(shuttle.local_failure("request_occupied", "there")))
        self.assertTrue(keeps(shuttle.accepted_verdict(shuttle.Result(ending="ended_by_itself"))))
        self.assertTrue(keeps(shuttle.no_record_verdict(shuttle.no_record(False, False, 1, ""), False)))


def route():
    entry = pick_routing.Entry("stand-in", "judge.py", "vendor", "model", "effort", 60, "e" * 64)
    return pick_routing.RoleRoute("judge", entry, {})


def reference(name, path):
    return shuttle.Reference(name, path, name[0] * 64, 3)


class TheCallsOwnValues(unittest.TestCase):
    def named(self, name):
        found = getattr(core, name, None)
        self.assertIsNotNone(found, name)
        return found

    def test_pick_loop_only_a_fact_has_an_expected_standard_output(self):
        expected = self.named("expected_stdout")
        fact = {"expect": {"exit_code": 0, "stdout": "yes\n"}}
        self.assertEqual(expected(pick.FACT, fact), "yes\n")
        self.assertIsNone(expected(pick.FACT, {"expect": {"exit_code": 0, "stdout": None}}))
        for phase in (pick.STEP, pick.CHECK, pick.JUDGE):
            self.assertIsNone(expected(phase, None), phase)

    def test_pick_loop_a_runs_files_are_below_its_own_folder(self):
        names = self.named("bulk_names")("greet-aaaaaaaa-r2")
        self.assertEqual(
            (names.documents_at, names.records_at, names.statement),
            ("greet-aaaaaaaa-r2/documents", "greet-aaaaaaaa-r2/records", "greet-aaaaaaaa-r2.statement.json"),
        )

    def test_pick_loop_the_place_changed_only_when_a_closing_commit_differs_from_the_opening(self):
        changed = self.named("place_changed")
        self.assertTrue(changed("a" * 40, "b" * 40))
        self.assertFalse(changed("a" * 40, "a" * 40))
        self.assertFalse(changed("a" * 40, None))

    def test_pick_loop_the_judges_checks_are_in_order_each_with_its_own_runs_tail(self):
        checks = self.named("judge_checks")
        records = (pick.CheckRecord("first", "p-r2", 0, True), pick.CheckRecord("second", "p-r3", 1, False))
        self.assertEqual(
            checks(records, {"p-r1": "a step", "p-r2": "one", "p-r3": "two"}),
            [{"name": "first", "exit_code": 0, "output_tail": "one"}, {"name": "second", "exit_code": 1, "output_tail": "two"}],
        )
        self.assertEqual(checks((), {}), [])

    def test_pick_loop_what_the_judge_was_sent_names_the_references_relative_to_the_cabinet(self):
        sent = self.named("judge_sent")
        made = sent(route(), "Judge.\n", (reference("a-what", "/cab/roles/judge/what.md"),), "/cab")
        self.assertEqual(
            made,
            pick.Sent(
                shuttle.sha256_text("Judge.\n"),
                (pick.SentReference("a-what", "roles/judge/what.md", "a" * 64, 3),),
                "e" * 64,
                pick.RoutedTo("vendor", "model", "effort"),
            ),
        )

    def test_pick_loop_a_reference_outside_the_cabinet_passes_its_failure_through(self):
        sent = self.named("judge_sent")
        references = (reference("a-in", "/cab/in.md"), reference("b-out", "/elsewhere/out.md"))
        made = sent(route(), "Judge.\n", references, "/cab")
        self.assertEqual(made.kind, "reference_outside_cabinet")


if __name__ == "__main__":
    unittest.main()
