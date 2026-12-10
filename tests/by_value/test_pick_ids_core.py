"""What Treadle decides about pick, run and place ids and the first item, tested on values: no disk, no process."""

import json
import unittest
from pathlib import Path

from treadle.core import pick_ids as core
from treadle.core import pick_session

ITEM_SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "treadle" / "data" / "item-1.json").read_text(encoding="utf-8"))
LINE = "repo:owner/name#12"


def item(**changes):
    made = {
        "schema": "item/1",
        "id": "greet",
        "request": LINE,
        "sequence": 1,
        "parent": None,
        "ask": "Print a greeting.",
        "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": None},
        "may_see": [],
        "starting_facts": [],
        "steps": [{"name": "greet", "command": ["/usr/bin/echo", "hello"], "role": None, "time_limit_seconds": 60}],
        "cases": [],
        "checks": [],
        "inherits_checks_from": [],
        "earlier_observed": [],
        "outside": [],
        "additional_context": "",
    }
    made.update(changes)
    return made


def check(document=None):
    return core.check_item(item() if document is None else document, ITEM_SCHEMA)


def refused(result):
    assert isinstance(result, core.Refusal), result
    return result.kind, result.code, result.exit_code


class CheckItemTests(unittest.TestCase):
    def test_pick_ids_the_sample_item_fits_the_shape_the_tests_use(self):
        self.assertEqual([], core.schema.judge(item(), ITEM_SCHEMA))

    def test_pick_ids_a_valid_first_item_is_admitted_with_its_thread_and_round(self):
        admitted = check(item(request=LINE, sequence=3))
        self.assertIsInstance(admitted, core.Admitted)
        self.assertEqual((admitted.item_id, admitted.line_of_work, admitted.thread, admitted.round), ("greet", LINE, LINE, 3))
        self.assertEqual((admitted.source.repository, admitted.source.commit), ("fixture:fixture", None))

    def test_pick_ids_an_item_that_fails_item_1_is_refused_at_admission(self):
        for name, document in {
            "not an object": [],
            "no id": {k: v for k, v in item().items() if k != "id"},
            "an extra field": item(extra=1),
            "a wrong version": item(schema="item/0"),
            "id of 41 characters": item(id="a" * 41),
        }.items():
            with self.subTest(name=name):
                self.assertEqual((core.ADMISSION, "bad_item", 3), refused(check(document)))

    def test_pick_ids_an_item_id_of_40_characters_is_admitted_and_41_is_refused_by_the_shape(self):
        self.assertIsInstance(check(item(id="a" * 40)), core.Admitted)
        self.assertEqual("bad_item", check(item(id="a" * 41)).code)

    def test_pick_ids_an_item_id_with_a_leading_dash_is_refused_at_admission(self):
        self.assertEqual([], core.schema.judge(item(id="-greet"), ITEM_SCHEMA))  # the shape alone lets it by
        self.assertEqual((core.ADMISSION, "item_id_leading_dash", 3), refused(check(item(id="-greet"))))
        self.assertIsInstance(check(item(id="g-")), core.Admitted)

    def test_pick_ids_each_given_fact_of_a_later_item_is_refused_with_its_own_code(self):
        parent = {"item": "earlier", "link": "fix", "reason": "why"}
        outcome = {"path": "o.json", "sha256": "a" * 64, "closing_commit": "b" * 40}
        cases = {
            "a fix parent with no outcome": (item(parent=parent), "fix_without_outcome"),
            "a re-run parent": (item(parent={**parent, "link": "re-run"}), "parent_given"),
            "outcome": (item(place={"fixture": None, "repository": None, "outcome": outcome, "support": None}), "outcome_given"),
            "inherited checks": (item(inherits_checks_from=["earlier"]), "inherited_checks_given"),
            "earlier observations": (item(earlier_observed=[{"name": "c", "phase": "check", "exit_code": 1, "output_tail": ""}]), "earlier_observations_given"),
        }
        for name, (document, code) in cases.items():
            with self.subTest(name=name):
                result = check(document)
                self.assertEqual((core.ADMISSION, code, 3), refused(result))

    def test_pick_ids_a_fix_item_is_admitted_with_no_source_yet(self):
        outcome = {"path": "greet-aaaaaaaa/outcome.json", "sha256": "a" * 64, "closing_commit": "b" * 40}
        fix = item(
            parent={"item": "earlier", "link": "fix", "reason": "why"},
            place={"fixture": None, "repository": None, "outcome": outcome, "support": None},
            inherits_checks_from=["earlier"],
            earlier_observed=[{"name": "c", "phase": "check", "exit_code": 1, "output_tail": ""}],
        )
        admitted = check(fix)
        self.assertIsInstance(admitted, core.Admitted, admitted)
        self.assertIsNone(admitted.source)

    def test_pick_ids_a_reshaped_item_is_admitted_as_a_first_item_is(self):
        parent = {"item": "earlier", "link": "reshape", "reason": "why"}
        admitted = check(item(parent=parent))
        self.assertIsInstance(admitted, core.Admitted, admitted)
        self.assertEqual(admitted.source, check(item()).source)
        self.assertEqual(refused(check(item(parent=parent, inherits_checks_from=["earlier"])))[1], "inherited_checks_given")

    def test_pick_ids_a_role_step_is_admitted(self):
        steps = [{"name": "work", "command": None, "role": "builder", "time_limit_seconds": 60}]
        self.assertIsInstance(check(item(steps=steps)), core.Admitted)

    def test_pick_ids_a_support_placeholder_with_no_support_folder_is_refused_wherever_the_command_is(self):
        command = ["/usr/bin/test", "-d", "{support}/data"]
        timed = {"time_limit_seconds": 60}
        rows = {
            "a starting fact": {"starting_facts": [{"name": "f", "command": command, "expect": {"exit_code": 0, "stdout": None}, **timed}]},
            "a step": {"steps": [{"name": "s", "command": command, "role": None, **timed}]},
            "a check": {"checks": [{"name": "c", "command": command, **timed}]},
        }
        place = {"fixture": "fixture", "repository": None, "outcome": None, "support": "support"}
        for what, change in rows.items():
            with self.subTest(what):
                found = check(item(**change))
                self.assertEqual(getattr(found, "code", None), "support_missing", found)
                self.assertIsInstance(check(item(place=place, **change)), core.Admitted)

    def test_pick_ids_a_program_named_with_the_placeholder_is_not_replaced_so_not_refused(self):
        """Pins behaviour that was already there: the placeholder is replaced in arguments only."""
        steps = [{"name": "s", "command": ["/opt/{support}/tool"], "role": None, "time_limit_seconds": 60}]
        self.assertIsInstance(check(item(steps=steps)), core.Admitted)

    def test_pick_ids_the_first_failing_row_wins(self):
        parent = {"item": "earlier", "link": "fix", "reason": "why"}
        steps = [{"name": "work", "command": None, "role": "builder", "time_limit_seconds": 60}]
        self.assertEqual("item_id_leading_dash", check(item(id="-a", parent=parent, steps=steps)).code)
        self.assertEqual("fix_without_outcome", check(item(parent=parent, steps=steps)).code)

    def test_pick_ids_a_place_that_names_a_repository_is_admitted_with_its_commit(self):
        place = {"fixture": None, "repository": {"name": "repo:owner/name", "commit": "c" * 40}, "outcome": None, "support": None}
        admitted = check(item(place=place))
        self.assertEqual((admitted.source.repository, admitted.source.commit), ("repo:owner/name", "c" * 40))

    def test_pick_ids_the_longest_item_id_always_has_room_for_its_run_id(self):
        # 40 + dash + 8 = 49 for the pick id; "-r" and 13 digits more make 64
        pick = core.make_pick_id("a" * 40, "0123abcd")
        self.assertIsInstance(core.make_run_id(pick, 10**12), str)


class PlannedRunIdTests(unittest.TestCase):
    def test_pick_ids_a_planned_run_id_that_cannot_fit_is_refused_at_admission_when_the_shape_lets_a_long_id_by(self):
        # item/1 caps an id at 40, so the row is reached only through a looser shape: here one that takes 60.
        loose = json.loads(json.dumps(ITEM_SCHEMA))
        loose["defs"]["id"]["pattern"] = "[a-z0-9-]{1,60}"
        self.assertEqual([], core.schema.judge(item(id="a" * 60), loose))
        result = core.check_item(item(id="a" * 60), loose)
        self.assertEqual((core.ADMISSION, "run_id_does_not_fit", 3), refused(result))
        self.assertIsInstance(core.check_item(item(id="a" * 40), loose), core.Admitted)


class PickIdTests(unittest.TestCase):
    def test_pick_ids_a_pick_id_is_the_item_id_a_dash_and_the_suffix(self):
        self.assertEqual("greet-0123abcd", core.make_pick_id("greet", "0123abcd"))

    def test_pick_ids_different_suffixes_make_different_ids(self):
        self.assertNotEqual(core.make_pick_id("greet", "00000000"), core.make_pick_id("greet", "00000001"))

    def test_pick_ids_a_suffix_that_is_not_eight_lowercase_hexadecimal_characters_is_a_local_failure(self):
        for suffix in ("", "0123abc", "0123abcde", "0123ABCD", "0123abcg", "0123abc\n", None, 12345678, b"0123abcd"):
            with self.subTest(suffix=suffix):
                self.assertEqual((core.LOCAL, "invalid_suffix", 4), refused(core.make_pick_id("greet", suffix)))

    def test_pick_ids_an_id_that_fails_the_pick_form_is_a_local_failure(self):
        for item_id in ("-greet", "Greet", "gre et", "", 5, None):
            with self.subTest(item_id=item_id):
                result = core.make_pick_id(item_id, "0123abcd")
                self.assertEqual(core.LOCAL, result.kind)
                self.assertEqual(4, result.exit_code)

    def test_pick_ids_the_longest_item_id_gives_a_pick_id_the_pick_form_accepts(self):
        made = core.make_pick_id("a" * 40, "0123abcd")
        self.assertEqual(49, len(made))
        self.assertIsNone(pick_session.check_pick_id(made))

    def test_pick_ids_a_pick_id_of_64_characters_fits_and_one_of_65_does_not(self):
        self.assertIsInstance(core.make_pick_id("a" * 55, "0123abcd"), str)  # 55 + 1 + 8 = 64
        self.assertEqual("invalid_pick_id", core.make_pick_id("a" * 56, "0123abcd").code)  # 65


class RunIdTests(unittest.TestCase):
    PICK = "greet-0123abcd"

    def test_pick_ids_a_run_id_is_the_pick_id_and_the_ordinal(self):
        self.assertEqual("greet-0123abcd-r1", core.make_run_id(self.PICK, 1))

    def test_pick_ids_the_place_id_is_the_run_id_and_passes_the_same_check(self):
        run = core.make_run_id(self.PICK, 2)
        self.assertIsNone(pick_session.check_pick_id(run))

    def test_pick_ids_the_ordinal_goes_from_one_digit_to_two_without_a_change_in_form(self):
        self.assertEqual("greet-0123abcd-r9", core.make_run_id(self.PICK, 9))
        self.assertEqual("greet-0123abcd-r10", core.make_run_id(self.PICK, 10))
        self.assertNotEqual(core.make_run_id(self.PICK, 1), core.make_run_id(self.PICK, 10))

    def test_pick_ids_an_ordinal_that_is_not_a_whole_number_from_one_is_a_local_failure(self):
        for ordinal in (0, -1, 1.0, "1", None, True, [1]):
            with self.subTest(ordinal=ordinal):
                self.assertEqual((core.LOCAL, "invalid_ordinal", 4), refused(core.make_run_id(self.PICK, ordinal)))

    def test_pick_ids_a_pick_id_that_is_not_text_is_a_local_failure(self):
        self.assertEqual((core.LOCAL, "invalid_pick_id", 4), refused(core.make_run_id(None, 1)))

    def test_pick_ids_thirteen_ordinal_digits_fit_the_longest_pick_id_and_a_fourteenth_does_not(self):
        longest = core.make_pick_id("a" * 40, "0123abcd")
        fits = core.make_run_id(longest, 10**12)  # 13 digits
        self.assertEqual(64, len(fits))
        self.assertIsNone(pick_session.check_pick_id(fits))
        too_long = core.make_run_id(longest, 10**13)  # 14 digits: 65 characters
        self.assertEqual((core.LOCAL, "invalid_pick_id", 4), refused(too_long))

    def test_pick_ids_a_pick_id_that_leaves_no_room_refuses_even_the_first_ordinal(self):
        self.assertEqual("invalid_pick_id", core.make_run_id("a" * 62, 1).code)  # 62 + "-r1" = 65
        self.assertIsInstance(core.make_run_id("a" * 61, 1), str)  # 64

    def test_pick_ids_every_refusal_message_is_one_line(self):
        for result in (core.make_pick_id("x", "a\nb"), core.make_run_id("a\nb", 1), core.make_run_id("a-b", 0), check(item(id="-a"))):
            self.assertNotIn("\n", result.message)


if __name__ == "__main__":
    unittest.main()
