"""A pick in flight, decided by value: no disk, no lock, no process."""

import ast
import unittest
from pathlib import Path

from treadle.core import inflight as core
from treadle.core.ledger import Refusal

ROOT = Path(__file__).resolve().parents[2]
LINE = "repo:someone/project#12"
OTHER = "repo:someone/project#13"


def pick(name, *states, line=LINE, at="2026-12-03T10:00:00Z", order=0):
    """A PickView: the first line is stamped as the ledger stamps it."""
    first = {"state": states[0] if states else "started", "line": line, "started_at": at, "seq": 1}
    lines = [first]
    for n, state in enumerate(states[1:], 2):
        lines.append({"seq": n, **(state if isinstance(state, dict) else {"state": state})})
    return core.PickView(name, order, tuple(lines))


def ended(ending):
    return {"state": "ended", "ending": ending}


class LockNameTests(unittest.TestCase):
    def test_a_line_becomes_one_plain_file_name(self):
        name = core.lock_file_name(LINE)
        self.assertEqual(name, "repo%3Asomeone%2Fproject%2312.lock")
        self.assertNotIn("/", name)
        self.assertNotIn("#", name)

    def test_two_lines_never_share_a_name(self):
        lines = ["repo:a-b/c#1", "repo:a/b-c#1", "repo:a_b/c#1", "repo:a/b_c#1", "repo:a/b.c#1", "repo:a/b#11", "repo:a/b#1"]
        names = {core.lock_file_name(line) for line in lines}
        self.assertEqual(len(names), len(lines))

    def test_the_longest_line_still_fits_a_file_name(self):
        line = f"repo:{'a' * 100}/a{'.' * 98}b#{'9' * 10}"
        self.assertLess(len(core.lock_file_name(line).encode()), 255)

    def test_a_bad_line_is_refused_not_named(self):
        for bad in ("", "repo:a/b", "../x#1", "repo:a/b#1/../..", None, 12):
            self.assertIsInstance(core.lock_file_name(bad), Refusal, bad)


class StatusTests(unittest.TestCase):
    def status(self, held, *views, max_fixes=2):
        return core.line_status(LINE, held, list(views), max_fixes)

    def test_no_picks_and_no_lock_is_free(self):
        self.assertEqual(self.status(False), core.FREE)

    def test_a_held_lock_is_open(self):
        self.assertEqual(self.status(True, pick("p1", "started")), core.OPEN)

    def test_a_held_lock_is_open_even_when_the_ledger_shows_a_hold(self):
        self.assertEqual(self.status(True, pick("p1", "started", ended("ejected"))), core.OPEN)

    def test_ejection_and_reshape_hold_the_line(self):
        for ending in ("ejected", "reshape"):
            self.assertEqual(self.status(False, pick("p1", "started", ended(ending))), core.HELD, ending)

    def test_other_endings_leave_it_free(self):
        for ending in ("pass", "facts_not_met", "step_failed", "stopped", "refused", "record_refused"):
            self.assertEqual(self.status(False, pick("p1", "started", ended(ending))), core.FREE, ending)

    def test_a_ruling_frees_a_held_line(self):
        held = pick("p1", "started", ended("ejected"), "ruled")
        self.assertEqual(self.status(False, held), core.FREE)

    def test_a_ruling_file_frees_a_held_line(self):
        held = core.PickView("p1", 0, pick("p1", "started", ended("ejected")).lines, rulings=1)
        self.assertEqual(self.status(False, held), core.FREE)

    def test_a_pick_abandoned_does_not_hold_the_line(self):
        self.assertEqual(self.status(False, pick("p1", "started", "running", "abandoned")), core.FREE)

    def test_a_started_pick_with_a_free_lock_is_not_open(self):
        self.assertEqual(self.status(False, pick("p1", "started", "running")), core.FREE)

    def test_fix_items_in_a_row_hold_it_at_the_limit(self):
        one = pick("p1", "started", ended("fix"), order=0)
        two = pick("p2", "started", ended("fix"), order=1)
        self.assertEqual(self.status(False, one), core.FREE)
        self.assertEqual(self.status(False, one, two), core.HELD)
        self.assertEqual(self.status(False, one, two, max_fixes=3), core.FREE)

    def test_a_pass_between_fixes_starts_the_count_again(self):
        views = [
            pick("p1", "started", ended("fix"), order=0),
            pick("p2", "started", ended("pass"), order=1),
            pick("p3", "started", ended("fix"), order=2),
        ]
        self.assertEqual(self.status(False, *views), core.FREE)

    def test_only_a_pass_or_a_ruling_starts_the_count_of_fixes_again(self):
        for ending in ("facts_not_met", "step_failed", "stopped", "refused", "record_refused"):
            with self.subTest(ending):
                views = [pick(f"p{n}", "started", ended(word), order=n) for n, word in enumerate(("fix", ending, "fix"))]
                self.assertEqual(self.status(False, *views), core.HELD)

    def test_a_ruling_after_two_fixes_frees_the_line(self):
        views = [
            pick("p1", "started", ended("fix"), at="2026-12-03T10:00:00Z"),
            pick("p2", "started", ended("fix"), "ruled", order=1),
        ]
        self.assertEqual(self.status(False, *views), core.FREE)

    def test_the_order_is_the_ledgers_not_the_clocks_or_the_names(self):
        # Same second, ids against the order: the later pick (aa) was ejected after bb passed.
        same = "2026-12-03T10:00:00Z"
        passed = pick("bb", "started", ended("pass"), at=same, order=0)
        ejected = pick("aa", "started", ended("ejected"), at=same, order=1)
        for given in ([passed, ejected], [ejected, passed]):
            self.assertEqual(self.status(False, *given), core.HELD)
        # And the other way round: an ejection, then a ruling-free pass after it frees the line.
        passed_later = pick("aa", "started", ended("pass"), at=same, order=1)
        ejected_first = pick("bb", "started", ended("ejected"), at=same, order=0)
        self.assertEqual(self.status(False, passed_later, ejected_first), core.FREE)

    def test_a_missing_or_odd_start_time_changes_nothing(self):
        odd = core.PickView("a", 1, ({"state": "started", "line": LINE, "started_at": "z"}, ended("ejected") | {"seq": 2}))
        early = core.PickView("b", 0, ({"state": "started", "line": LINE}, ended("pass") | {"seq": 2}))
        self.assertEqual(self.status(False, odd, early), core.HELD)

    def test_fix_counts_use_the_ledger_order_in_one_second(self):
        same = "2026-12-03T10:00:00Z"
        views = [
            pick("zz", "started", ended("fix"), at=same, order=0),
            pick("mm", "started", ended("pass"), at=same, order=1),
            pick("aa", "started", ended("fix"), at=same, order=2),
        ]
        self.assertEqual(self.status(False, *views), core.FREE)  # the pass came between the fixes
        views[1] = pick("mm", "started", ended("fix"), at=same, order=1)
        self.assertEqual(self.status(False, *views), core.HELD)

    def test_the_file_at_the_lock_path_is_the_one_locked(self):
        self.assertTrue(core.same_file((1, 2), (1, 2)))
        self.assertFalse(core.same_file((1, 2), (1, 3)))
        self.assertFalse(core.same_file((1, 2), (9, 2)))
        self.assertFalse(core.same_file((1, 2), None))

    def test_another_line_does_not_count(self):
        other = pick("p1", "started", ended("ejected"), line=OTHER)
        self.assertEqual(self.status(False, other), core.FREE)


class PlanTests(unittest.TestCase):
    def plan(self, *views, taken=True, pid=4242, now="2026-12-03T12:00:00Z", **kw):
        return core.plan_pick(LINE, taken, list(views), pid, now, **kw)

    def refusal(self, result, kind):
        self.assertIsInstance(result, Refusal)
        self.assertEqual(result.kind, kind)
        self.assertNotIn("\n", result.message)

    def test_a_free_line_starts_a_pick(self):
        plan = self.plan()
        self.assertEqual(plan.abandon, ())
        self.assertEqual(plan.start, {"state": "started", "started_at": "2026-12-03T12:00:00Z", "pid": 4242})

    def test_a_second_pick_is_refused_when_the_lock_was_not_taken(self):
        self.refusal(self.plan(pick("p1", "started", "running"), taken=False), core.LINE_OPEN)

    def test_a_held_line_refuses_a_pick(self):
        self.refusal(self.plan(pick("p1", "started", ended("ejected"))), core.LINE_HELD)
        self.refusal(self.plan(pick("p1", "started", ended("reshape"))), core.LINE_HELD)

    def test_open_is_said_before_held(self):
        self.refusal(self.plan(pick("p1", "started", ended("ejected")), taken=False), core.LINE_OPEN)

    def test_a_started_pick_with_a_free_lock_is_abandoned_and_the_new_pick_goes_on(self):
        plan = self.plan(pick("p1", "started"), pick("p2", "started", "running", order=1))
        self.assertEqual([a.pick for a in plan.abandon], ["p1", "p2"])
        self.assertEqual(plan.abandon[1].state, {"state": "abandoned", "was": "running", "at": "2026-12-03T12:00:00Z", "by": "treadle"})
        self.assertEqual(plan.start["state"], "started")

    def test_an_ended_or_already_abandoned_pick_is_not_abandoned_again(self):
        plan = self.plan(pick("p1", "started", ended("pass")), pick("p2", "started", "abandoned"))
        self.assertEqual(plan.abandon, ())

    def test_another_lines_started_pick_is_left_alone(self):
        self.assertEqual(self.plan(pick("p1", "started", line=OTHER)).abandon, ())

    def test_a_held_line_abandons_nothing(self):
        self.refusal(self.plan(pick("p1", "started", ended("ejected")), pick("p2", "started")), core.LINE_HELD)

    def test_pid_and_time_are_shown_never_weighed(self):
        # The same plan whatever the pid is, and a pick with the pid of a live process is abandoned all the same.
        a = self.plan(pick("p1", "started"), pid=1)
        b = self.plan(pick("p1", "started"), pid=999999)
        self.assertEqual(a.abandon, b.abandon)
        stored = {**pick("p1", "started").lines[0], "pid": 1}
        self.assertEqual(len(self.plan(core.PickView("p1", 0, (stored,))).abandon), 1)

    def test_bad_values_are_refused(self):
        self.refusal(core.plan_pick("nope", True, [], 1, "t"), "form")
        self.refusal(self.plan(pid=0), core.BAD_FACT)
        self.refusal(self.plan(pid=True), core.BAD_FACT)
        self.refusal(self.plan(now=""), core.BAD_FACT)
        self.refusal(self.plan(now="a\nb"), core.BAD_FACT)
        self.refusal(self.plan(max_fixes=0), core.BAD_FACT)


class StartedOrderTests(unittest.TestCase):
    def test_picks_come_in_the_order_of_the_listing_each_once(self):
        from treadle.core.ledger import started_order

        listing = "picks/bb/item.json\0picks/aa/item.json\0picks/bb/item.json\0picks/aa/lines.jsonl\0picks/x/y/item.json\0"
        self.assertEqual(started_order(listing), ["bb", "aa"])
        self.assertEqual(started_order(""), [])


class PurityTests(unittest.TestCase):
    ALLOWED = {"collections.abc", "dataclasses", "treadle.core.ledger"}

    def test_the_core_imports_nothing_that_reaches_outside_the_process(self):
        tree = ast.parse((ROOT / "treadle" / "core" / "inflight.py").read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module)
        self.assertLessEqual(imported, self.ALLOWED)

    def test_the_core_calls_no_open_print_or_input(self):
        tree = ast.parse((ROOT / "treadle" / "core" / "inflight.py").read_text())
        called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertFalse(called & {"open", "print", "input", "exec", "eval", "__import__"})


if __name__ == "__main__":
    unittest.main()
