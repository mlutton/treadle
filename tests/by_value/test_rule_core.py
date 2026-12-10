"""What `rule` decides, by value: no disk, no terminal, no process."""

import hashlib
import json
import unittest

from treadle.core import inflight, pick_command, rule as core
from treadle.shell import schema

SHAPE = schema.load_schema("item/1")
LINE = "repo:owner/name#12"
PICK = "greet-0000000a"
ENDINGS = ("fix", "ejected", "reshape")


def item(**changes):
    return {
        "schema": "item/1", "id": "greet-2", "request": LINE, "sequence": 2,
        "parent": {"item": "greet", "link": "reshape", "reason": "why"}, "ask": "Print a greeting.",
        "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": None},
        "may_see": [], "starting_facts": [], "steps": [{"name": "s", "command": ["/usr/bin/true"], "role": None, "time_limit_seconds": 60}],
        "cases": [], "checks": [], "inherits_checks_from": [], "earlier_observed": [], "outside": [], "additional_context": "",
        **changes,
    }  # fmt: skip


def fix_item():
    """An item the item rows admit whose parent's link is `fix`, not `reshape`."""
    outcome = {"path": "greet-0000000a/outcome.json", "sha256": "a" * 64, "closing_commit": "b" * 40}
    return item(
        parent={"item": "greet", "link": "fix", "reason": "why"},
        place={"fixture": None, "repository": None, "outcome": outcome, "support": None},
    )


def judged(document):
    return pick_command.judge_item(pick_command.ItemRead(json.dumps(document).encode(), SHAPE))


def view(name, ending, order, rulings=0):
    lines = ({"state": "started", "line": LINE}, {"state": "ended", "ending": ending})
    return inflight.PickView(name, order, lines, rulings)


def views(*endings):
    return [view(f"p{n}", ending, n) for n, ending in enumerate(endings)]


def code(found):
    return getattr(found, "code", None), getattr(found, "exit_code", None)


class Arguments(unittest.TestCase):
    def test_rule_each_decision_is_read_from_its_own_form(self):
        for decision in ("release-fix", "accept", "abandon"):
            with self.subTest(decision):
                self.assertEqual(core.parse_argv(["rule", PICK, decision, "--reason", "why"]), core.Request(PICK, decision, None, "why"))
        got = core.parse_argv(["rule", PICK, "release-reshaped", "item.json", "--reason", "why"])
        self.assertEqual(got, core.Request(PICK, "release-reshaped", "item.json", "why"))

    def test_rule_wrong_arguments_exit_2(self):
        rows = {
            "nothing": ["rule"],
            "no reason": ["rule", PICK, "accept"],
            "an author": ["rule", PICK, "accept", "--reason", "why", "--by", "x"],
            "an author for the reason": ["rule", PICK, "accept", "--by", "x"],
            "another decision": ["rule", PICK, "release", "--reason", "why"],
            "reshaped with no file": ["rule", PICK, "release-reshaped", "--reason", "why"],
            "a file for accept": ["rule", PICK, "accept", "item.json", "--reason", "why"],
            "an option for the pick": ["rule", "--pick", "accept", "--reason", "why"],
            "an option for the file": ["rule", PICK, "release-reshaped", "-f", "--reason", "why"],
            "a blank reason": ["rule", PICK, "accept", "--reason", " \n "],
            "a long reason": ["rule", PICK, "accept", "--reason", "x" * 16385],
            "a reason that is no text": ["rule", PICK, "accept", "--reason", "a\udcff"],
        }
        for name, argv in rows.items():
            with self.subTest(name):
                self.assertEqual(getattr(core.parse_argv(argv), "exit_code", None), 2)
        self.assertEqual(core.parse_argv(["rule", PICK, "accept", "--reason", "x" * 16384]).reason, "x" * 16384)


class Settings(unittest.TestCase):
    def test_rule_the_author_is_one_printable_line_of_the_setting(self):
        for value in ("o", "The Owner", "x" * 200):
            with self.subTest(value=value[:12]):
                self.assertEqual(core.read_ruler({"TREADLE_RULER": value}), value)
        self.assertEqual(code(core.read_ruler({})), ("ruler_missing", 3))
        self.assertEqual(code(core.read_ruler({"TREADLE_RULER": ""})), ("ruler_missing", 3))
        for value in ("x" * 201, "a\nb", "a\n", "a\tb", "a\u2028b"):
            with self.subTest(value=value[:12]):
                self.assertEqual(code(core.read_ruler({"TREADLE_RULER": value})), ("bad_ruler", 3))

    def test_rule_the_fix_limit_is_unset_or_a_plain_number_from_1_to_99(self):
        self.assertEqual(inflight.read_max_fixes({}), 2)
        for value in ("1", "3", "10", "99"):
            with self.subTest(value):
                self.assertEqual(inflight.read_max_fixes({"TREADLE_MAX_FIXES": value}), int(value))
        for value in ("", "0", "00", "03", "+3", "-1", " 3", "3 ", "3\n", "100", "1_0", "٣", "²", "two"):
            with self.subTest(value=repr(value)):
                self.assertEqual(code(inflight.read_max_fixes({"TREADLE_MAX_FIXES": value}))[0], "bad_max_fixes_setting")


class Holding(unittest.TestCase):
    def holder(self, *endings, max_fixes=2):
        found = inflight.holding_pick(LINE, views(*endings), max_fixes)
        return None if found is None else found.pick

    def test_rule_the_holding_pick_is_the_newest_that_ended_ejected_reshape_or_fix(self):
        self.assertEqual(self.holder("ejected"), "p0")
        self.assertEqual(self.holder("reshape"), "p0")
        self.assertEqual(self.holder("fix", "fix"), "p1")
        self.assertEqual(self.holder("fix", "stopped", "fix"), "p2")
        self.assertEqual(self.holder("fix", "fix", "stopped"), "p1")
        self.assertEqual(self.holder("ejected", "fix", max_fixes=3), "p1")

    def test_rule_a_free_line_has_no_holding_pick(self):
        for endings in ((), ("fix",), ("fix", "pass", "fix"), ("ejected", "pass"), ("fix", "stopped")):
            with self.subTest(endings=endings):
                self.assertIsNone(self.holder(*endings))
        ruled = [view("p0", "fix", 0), view("p1", "fix", 1, rulings=1)]
        self.assertIsNone(inflight.holding_pick(LINE, ruled))

    def test_rule_only_the_holding_pick_of_a_held_line_may_be_ruled_on(self):
        two = views("fix", "fix")
        self.assertEqual(core.holding(LINE, "p1", two, 2), core.Holding(LINE, "p1", "fix"))
        self.assertEqual(code(core.holding(LINE, "p0", two, 2)), ("not_the_holding_pick", 3))
        self.assertEqual(code(core.holding(LINE, "p1", two, 3)), ("line_free", 3))


class Decisions(unittest.TestCase):
    def test_rule_release_fix_fits_only_a_fix_ending_and_the_others_fit_every_holding_ending(self):
        for ending in ENDINGS:
            with self.subTest(decision="release-fix", ending=ending):
                found = core.check_decision("release-fix", ending)
                self.assertEqual(code(found), (None, None) if ending == "fix" else ("not_a_fix_ending", 3))
            for decision in ("release-reshaped", "accept", "abandon"):
                with self.subTest(decision=decision, ending=ending):
                    self.assertIsNone(core.check_decision(decision, ending))

    def test_rule_release_fix_names_the_linked_item_and_the_fix_items_hash(self):
        outcome, text = {"linked_item": {"id": "greet-f3", "link": "fix"}}, '{"id": "greet-f3"}\n'
        self.assertEqual(core.released_fix(outcome, text), {"id": "greet-f3", "sha256": hashlib.sha256(text.encode()).hexdigest()})
        for name, given in {"no linked item": ({"linked_item": None}, text), "no outcome": (None, text), "no file": (outcome, None)}.items():
            with self.subTest(name):
                self.assertEqual(code(core.released_fix(*given)), ("no_linked_item", 3))

    def test_rule_a_reshaped_file_is_named_by_its_id_and_the_hash_of_its_bytes(self):
        found = judged(item())
        self.assertEqual(
            core.reshaped_item(found, "greet", LINE), {"id": "greet-2", "sha256": hashlib.sha256(json.dumps(item()).encode()).hexdigest()}
        )

    def test_rule_each_way_a_reshaped_file_is_refused(self):
        rows = {
            "not an item": (judged({"schema": "item/1"}), "greet", LINE, "bad_item"),
            "unreadable": (pick_command.refuse("item_unreadable", "x"), "greet", LINE, "item_unreadable"),
            "a first item": (judged(item(parent=None)), "greet", LINE, "not_reshaped"),
            "a fix item": (judged(fix_item()), "greet", LINE, "not_reshaped"),
            "another parent": (judged(item()), "other", LINE, "other_parent"),
            "another line": (judged(item()), "greet", "repo:owner/name#13", "other_line"),
        }
        for name, (found, parent, line, expected) in rows.items():
            with self.subTest(name):
                self.assertEqual(code(core.reshaped_item(found, parent, line)), (expected, 3))

    def test_rule_only_the_pick_id_and_a_newline_confirms(self):
        self.assertIsNone(core.check_typed(f"{PICK}\n", PICK))
        for typed in ("", "\n", PICK, f" {PICK}\n", f"{PICK} \n", "greet\n", "y\n"):
            with self.subTest(typed=typed):
                self.assertEqual(code(core.check_typed(typed, PICK)), ("not_confirmed", 3))

    def test_rule_a_terminal_must_be_said_to_be_one(self):
        self.assertIsNone(core.check_terminal(True))
        self.assertEqual(code(core.check_terminal(False)), ("no_terminal", 3))

    def test_rule_the_ruling_records_the_decision_in_its_own_word(self):
        for decision, recorded in {"release-fix": "release_fix", "release-reshaped": "release_reshaped", "accept": "accept", "abandon": "abandon"}.items():
            with self.subTest(decision):
                self.assertEqual(
                    core.ruling_document(PICK, decision, "the owner", "2026-01-01T00:00:00Z", "why", None),
                    {"schema": "ruling/1", "pick": PICK, "decision": recorded, "by": "the owner", "at": "2026-01-01T00:00:00Z", "reason": "why", "item": None},
                )


if __name__ == "__main__":
    unittest.main()
