"""Recovery of abandoned places, decided by value: no folder, no ledger, no process."""

import unittest

from treadle.core import pick_recovery as core
from treadle.core.inflight import PickView


def started():
    return {"state": "started", "started_at": "2026-12-06T00:00:00Z", "pid": 1}


def running(request_id, settled=True, phase="step"):
    return {"state": "running", "phase": phase, "request_id": request_id, "settled": settled, "evidence": None, "commits": []}


def abandoned_line():
    return {"state": "abandoned", "was": "running", "at": "2026-12-06T00:00:01Z", "by": "treadle"}


def view(pick, *runs, last=None):
    """An abandoned pick: started, one settled running line for each id given, then (by default) abandoned."""
    lines = [started(), *[run if isinstance(run, dict) else running(run) for run in runs]]
    lines.append(abandoned_line() if last is None else last)
    return PickView(pick, 0, tuple(lines))


def plan(views, others=(), ids=None, read=True):
    ids = tuple(v.pick for v in views) if ids is None else ids
    return core.plan_abandoned_places(ids, tuple(views), tuple(others), read)


class RemovalTests(unittest.TestCase):
    def test_pick_recovery_an_owned_settled_run_of_an_abandoned_pick_goes(self):
        self.assertEqual(plan([view("pick-a", "pick-a-r1")]), (("pick-a-r1",), ()))

    def test_pick_recovery_older_runs_are_candidates_too_and_a_repeated_id_counts_once(self):
        got = plan([view("pick-a", "pick-a-r1", "pick-a-r2", "pick-a-r1", "pick-a-r10")])
        self.assertEqual(got, (("pick-a-r1", "pick-a-r10", "pick-a-r2"), ()))

    def test_pick_recovery_two_abandoned_picks_in_one_call_each_give_up_their_own(self):
        got = plan([view("pick-a", "pick-a-r1"), view("pick-b", "pick-b-r1")])
        self.assertEqual(got, (("pick-a-r1", "pick-b-r1"), ()))

    def test_pick_recovery_abandoned_picks_of_one_call_do_not_protect_each_other(self):
        # pick-b is abandoned in this call and its last running line names pick-a's settled run: it protects nothing.
        others = [("pick-b", running("pick-a-r1", settled=False))]
        self.assertEqual(plan([view("pick-a", "pick-a-r1")], others, ids=("pick-a", "pick-b")), (("pick-a-r1",), ()))
        # The same line from a pick outside the call does protect it.
        self.assertEqual(plan([view("pick-a", "pick-a-r1")], others, ids=("pick-a",)), ((), (("pick-a-r1", "active_elsewhere"),)))

    def test_pick_recovery_nothing_to_do_gives_nothing(self):
        self.assertEqual(plan([]), ((), ()))
        self.assertEqual(plan([view("pick-a")]), ((), ()))


class OwnershipTests(unittest.TestCase):
    def test_pick_recovery_an_id_that_is_not_the_picks_run_form_is_uncertain(self):
        for bad in ("run-1", "pick-a", "pick-a-r0", "pick-a-r01", "pick-a-r", "pick-a-r1x", "pick-a-rr1", "pick-ab-r1", "pick-a-r-1"):
            with self.subTest(bad=bad):
                self.assertEqual(plan([view("pick-a", bad)]), ((), ((bad, "uncertain_history"),)))

    def test_pick_recovery_another_picks_run_id_in_the_lines_is_uncertain(self):
        self.assertEqual(plan([view("pick-a", "pick-b-r1")]), ((), (("pick-b-r1", "uncertain_history"),)))

    def test_pick_recovery_ids_that_are_not_generated_pick_ids_are_reported_as_invalid_once(self):
        runs = ["Bad_Id", "../x", "", "a" * 70, None, 7, "pick-a-r1"]
        got = plan([view("pick-a", *[running(r) for r in runs])])
        self.assertEqual(got, (("pick-a-r1",), (("<invalid>", "uncertain_history"),)))

    def test_pick_recovery_a_view_whose_pick_id_is_invalid_gives_up_nothing(self):
        for pick in ("Bad_Id", "", None, "-a"):
            with self.subTest(pick=pick):
                got = plan([view(pick, f"{pick}-r1")], ids=(pick,))
                self.assertEqual(got[0], ())
                self.assertTrue(all(reason == "uncertain_history" for _, reason in got[1]), got)

    def test_pick_recovery_a_view_that_is_not_abandoned_last_gives_up_nothing(self):
        for last in (started(), running("pick-a-r1"), {"state": "ended", "ending": "pass"}):
            with self.subTest(last=last["state"]):
                got = plan([view("pick-a", "pick-a-r1", last=last)])
                self.assertEqual(got, ((), (("pick-a-r1", "uncertain_history"),)))

    def test_pick_recovery_an_id_two_abandoned_picks_name_is_uncertain_for_both(self):
        # pick-b names pick-a's run: not owned by pick-b, and pick-a's own claim is shared.
        got = plan([view("pick-a", "pick-a-r1", "pick-a-r2"), view("pick-b", "pick-a-r1")])
        self.assertEqual(got, (("pick-a-r2",), (("pick-a-r1", "uncertain_history"),)))

    def test_pick_recovery_two_claims_are_uncertain_before_any_later_rule_is_looked_at(self):
        # pick-a's own run is unsettled, which alone would be no_settlement; pick-b naming it makes it uncertain first.
        unsettled = view("pick-a", running("pick-a-r1", settled=False))
        got = plan([unsettled, view("pick-b", running("pick-a-r1", settled=False))])
        self.assertEqual(got, ((), (("pick-a-r1", "uncertain_history"),)))

    def test_pick_recovery_an_id_with_two_verdicts_is_never_removed(self):
        # Two views of one pick: the first says settled, the second says its newest line for the run is unsettled.
        settled, unsettled = view("pick-a", "pick-a-r1"), view("pick-a", running("pick-a-r1", settled=False))
        for views in ((settled, unsettled), (unsettled, settled)):
            self.assertEqual(plan(list(views), ids=("pick-a",)), ((), (("pick-a-r1", "no_settlement"),)))

    def test_pick_recovery_a_view_for_a_pick_not_in_the_abandoned_ids_is_ignored(self):
        self.assertEqual(plan([view("pick-a", "pick-a-r1")], ids=("pick-b",)), ((), ()))


class ActiveElsewhereTests(unittest.TestCase):
    def test_pick_recovery_another_picks_last_running_line_protects_the_place_settled_or_not(self):
        for settled in (False, True):
            with self.subTest(settled=settled):
                others = [("pick-b", running("pick-a-r1", settled=settled))]
                self.assertEqual(plan([view("pick-a", "pick-a-r1", "pick-a-r2")], others), (("pick-a-r2",), (("pick-a-r1", "active_elsewhere"),)))

    def test_pick_recovery_a_pick_that_is_over_or_whose_last_line_is_not_running_protects_nothing(self):
        for last in ({"state": "ended", "ending": "pass"}, abandoned_line(), started(), {"state": "ruled"}):
            with self.subTest(last=last["state"]):
                self.assertEqual(plan([view("pick-a", "pick-a-r1")], [("pick-b", last)]), (("pick-a-r1",), ()))

    def test_pick_recovery_active_elsewhere_is_judged_before_settlement(self):
        others = [("pick-b", running("pick-a-r1", settled=False))]
        unsettled = view("pick-a", running("pick-a-r1", settled=False))
        self.assertEqual(plan([unsettled], others), ((), (("pick-a-r1", "active_elsewhere"),)))

    def test_pick_recovery_uncertain_history_is_judged_before_active_elsewhere(self):
        others = [("pick-b", running("run-1"))]
        self.assertEqual(plan([view("pick-a", "run-1")], others), ((), (("run-1", "uncertain_history"),)))

    def test_pick_recovery_malformed_other_lines_protect_nothing_and_do_not_fail(self):
        others = [None, "x", ("only",), ("pick-b", None), ("pick-b", {"state": "running", "request_id": ["pick-a-r1"]}), (3, running("x"))]
        self.assertEqual(plan([view("pick-a", "pick-a-r1")], others), (("pick-a-r1",), ()))


class SettlementTests(unittest.TestCase):
    def test_pick_recovery_a_run_without_a_settled_checkpoint_is_left(self):
        self.assertEqual(plan([view("pick-a", running("pick-a-r1", settled=False))]), ((), (("pick-a-r1", "no_settlement"),)))

    def test_pick_recovery_the_newest_running_line_of_the_run_decides(self):
        later_unsettled = view("pick-a", running("pick-a-r1", settled=True), running("pick-a-r1", settled=False))
        self.assertEqual(plan([later_unsettled]), ((), (("pick-a-r1", "no_settlement"),)))
        later_settled = view("pick-a", running("pick-a-r1", settled=False), running("pick-a-r1", settled=True))
        self.assertEqual(plan([later_settled]), (("pick-a-r1",), ()))

    def test_pick_recovery_a_line_that_only_looks_settled_is_not_proof(self):
        for line in ({**running("pick-a-r1"), "phase": "nonsense"}, {**running("pick-a-r1"), "settled": "yes"}, {**running("pick-a-r1"), "settled": 1}):
            with self.subTest(line=line):
                self.assertEqual(plan([view("pick-a", line)]), ((), (("pick-a-r1", "no_settlement"),)))


class UnreadableHistoryTests(unittest.TestCase):
    def test_pick_recovery_an_unread_history_removes_nothing_and_reports_every_abandoned_pick(self):
        got = plan([], ids=("pick-b", "pick-a", "pick-a"), read=False)
        self.assertEqual(got, ((), (("pick-a", "uncertain_history"), ("pick-b", "uncertain_history"))))

    def test_pick_recovery_an_unread_history_reports_an_invalid_pick_id_as_invalid_once(self):
        got = plan([], ids=("Bad_Id", "pick-a", "../x", None), read=False)
        self.assertEqual(got, ((), (("<invalid>", "uncertain_history"), ("pick-a", "uncertain_history"))))

    def test_pick_recovery_an_unread_history_ignores_the_views_it_is_given(self):
        self.assertEqual(plan([view("pick-a", "pick-a-r1")], read=False), ((), (("pick-a", "uncertain_history"),)))


class ReportOrderTests(unittest.TestCase):
    def test_pick_recovery_reports_are_sorted_by_plain_string_order_with_invalid_wherever_it_falls(self):
        v = view(
            "pick-a",
            running("pick-a-r2", settled=False), running("bad_id"), running("pick-a-r10", settled=False), running("pick-a-r1", settled=False),
        )
        got = plan([v])
        self.assertEqual([i for i, _ in got[1]], ["<invalid>", "pick-a-r1", "pick-a-r10", "pick-a-r2"])
        self.assertEqual(sorted(got[1]), list(got[1]))

    def test_pick_recovery_removals_are_sorted_too(self):
        got = plan([view("pick-b", "pick-b-r2", "pick-b-r1"), view("pick-a", "pick-a-r1")])
        self.assertEqual(got[0], ("pick-a-r1", "pick-b-r1", "pick-b-r2"))


class RemovalFailureTests(unittest.TestCase):
    def test_pick_recovery_a_place_that_is_already_gone_is_clean_and_any_other_failure_is_refused(self):
        self.assertIsNone(core.removal_failure_reason("not_there"))
        for code in ("not_removable", "unsafe", "", None, 3):
            with self.subTest(code=code):
                self.assertEqual(core.removal_failure_reason(code), "removal_refused")


if __name__ == "__main__":
    unittest.main()
