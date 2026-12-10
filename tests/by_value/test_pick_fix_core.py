"""The fix-item decisions of `treadle.core.pick_fix`, by value: no process started, no folder made.

Also the two places that use them in other core modules: the outcome's size rule with a linked item in it, and what a
role step is told for a fix item.
"""

import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "by_value"))

import test_pick_outcome_core as outcomes  # noqa: E402
from treadle.core import ledger, pick, pick_builder, pick_command, pick_fix, pick_ids, place  # noqa: E402

SHAPE = json.loads((ROOT / "treadle/data/item-1.json").read_text(encoding="utf-8"))
CAP = 524288
COMMIT = "c" * 40


def check(name):
    return {"name": name, "command": ["/usr/bin/true"], "time_limit_seconds": 60}


def item(**change):
    document = {
        "schema": "item/1", "id": "greet", "request": "repo:owner/name#12", "sequence": 1, "parent": None, "ask": "Greet.",
        "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": None},
        "may_see": [], "starting_facts": [], "steps": [{"name": "work", "command": None, "role": "builder", "time_limit_seconds": 60}],
        "cases": [], "checks": [check("one")], "inherits_checks_from": [], "earlier_observed": [], "outside": [],
        "additional_context": "",
    }  # fmt: skip
    return {**document, **change}


def outcome(reasons=("not yet",), checks=(), linked="greet-f2"):
    return {
        "judge": {"reasons": list(reasons)},
        "checks": list(checks),
        "linked_item": {"id": linked, "link": "fix"},
        "item_sha256": "a" * 64,
    }


def result_check(name, met, exit_code, run):
    return {"name": name, "met": met, "exit_code": exit_code, "request_id": run}


def made(parent=None, given=None, closing=COMMIT, tails=None):
    return pick_fix.make_fix_item(parent or item(), given or outcome(), "greet-aaaaaaaa", closing, tails or {}, SHAPE)


class Writing(unittest.TestCase):
    def test_pick_fix_the_item_carries_what_was_observed_apart_from_the_judges_reasons(self):
        checks = [result_check("one", False, 1, "r1"), result_check("two", True, 0, "r2")]
        parent = item(additional_context="a fact", may_see=["extra"])
        written, child, why = made(parent, outcome(["first", "second"], checks), tails={"r1": "boom\n", "r2": "fine"})
        self.assertIsNone(why)
        self.assertEqual(child["id"], "greet-f2")
        self.assertEqual((child["sequence"], child["request"]), (2, parent["request"]))
        self.assertEqual(child["parent"], {"item": "greet", "link": "fix", "reason": "first\nsecond"})
        self.assertEqual(child["earlier_observed"], [{"name": "one", "phase": "check", "exit_code": 1, "output_tail": "boom\n"}])
        self.assertEqual((child["checks"], child["starting_facts"], child["inherits_checks_from"]), ([], [], ["greet"]))
        sha = hashlib.sha256(ledger.document_text(written).encode()).hexdigest()
        self.assertEqual(
            child["place"],
            {"fixture": None, "repository": None, "support": None,
             "outcome": {"path": "greet-aaaaaaaa/outcome.json", "sha256": sha, "closing_commit": COMMIT}},
        )  # fmt: skip
        for name in ("ask", "steps", "cases", "outside", "may_see", "additional_context"):
            self.assertEqual(child[name], parent[name], name)
        self.assertIsInstance(pick_ids.check_item(child, SHAPE), pick_ids.Admitted)

    def test_pick_fix_the_reason_when_there_is_none_or_it_is_over_the_text_limit(self):
        self.assertEqual(made(given=outcome([]))[1]["parent"]["reason"], "the judge gave no reason")
        long = ["x" * 10000, "y" * 10000]
        self.assertEqual(made(given=outcome(long))[1]["parent"]["reason"], "not_copied: 20001 characters; the parent's outcome holds them")

    def test_pick_fix_the_id_keeps_the_chains_root_and_is_at_most_40_characters(self):
        self.assertEqual(pick_fix.fix_id(item(id="greet-f2", sequence=2, inherits_checks_from=["greet"])), "greet-f3")
        self.assertEqual(pick_fix.fix_id(item(id="a" * 40)), "a" * 37 + "-f2")
        self.assertEqual(pick_fix.fix_id(item(id="a" * 40, sequence=99)), "a" * 35 + "-f100")

    def test_pick_fix_only_a_fix_ending_links_an_item(self):
        self.assertEqual(pick_fix.link_for(item(), "fix"), {"id": "greet-f2", "link": "fix"})
        for ending in ("pass", "reshape", "ejected", "stopped"):
            self.assertIsNone(pick_fix.link_for(item(), ending), ending)

    def test_pick_fix_an_item_over_the_ledgers_size_limit_leaves_the_outcome_with_no_linked_item(self):
        case = {"name": "n", "given": "g" * 16000, "when": "w", "then": "t", "test": "t"}
        written, child, why = made(item(cases=[case] * 40))
        self.assertIsNone(child)
        self.assertIsNone(written["linked_item"])
        self.assertEqual(written["judge"], {"reasons": ["not yet"]})
        self.assertIn("524288", why)

    def test_pick_fix_no_closing_commit_or_an_id_that_cannot_fit_leaves_no_item(self):
        for given, part in ((made(closing=None), "closing commit"), (made(item(sequence=10**45), outcome(linked=pick_fix.fix_id(item(sequence=10**45)))), "item/1")):
            written, child, why = given
            self.assertEqual((written["linked_item"], child), (None, None))
            self.assertIn(part, why)

    def test_pick_fix_an_outcome_filled_to_the_limit_counts_its_linked_item(self):
        link = {"id": "greet-f2", "link": "fix"}

        def assembled(last, linked):
            res = outcomes.judge_result("fix")
            res.statement = {"verdict": "fix", "reasons": ["y" * 14000] * 36 + ["z" * last]}
            progress, end, runs = outcomes.judged(res)
            return pick.assemble_outcome(
                outcomes.ITEM, outcomes.ATTEMPT, progress, end, runs, outcomes.STARTED, outcomes.ENDED, linked
            )

        size = lambda document: len((json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode())
        last = CAP - 30 - size(assembled(1, None)) + 1
        self.assertGreater(last, 0)
        self.assertLessEqual(last, 16384)
        self.assertTrue(CAP - 60 < size(assembled(last, None)) <= CAP)
        document = assembled(last, link)
        self.assertEqual(document["linked_item"], link)
        self.assertIsInstance(ledger.document_text(document), str, "the ledger refuses the outcome with its linked item")


class Released(unittest.TestCase):
    def setUp(self):
        self.text = "the outcome\n"
        self.item = item(
            parent={"item": "greet", "link": "fix", "reason": "why"},
            place={"fixture": None, "repository": None, "support": None,
                   "outcome": {"path": "greet-aaaaaaaa/outcome.json", "sha256": hashlib.sha256(self.text.encode()).hexdigest(),
                               "closing_commit": COMMIT}},
            checks=[],
        )  # fmt: skip

    def refused(self, given, stored, text):
        found = pick_fix.check_released(given, "greet-aaaaaaaa", stored, text)
        return None if found is None else found.code

    def test_pick_fix_the_stored_item_with_added_checks_and_context_is_the_fix_item(self):
        changed = {**self.item, "checks": [check("two")], "additional_context": "a fact"}
        self.assertIsNone(self.refused(changed, self.item, self.text))

    def test_pick_fix_a_released_item_that_differs_elsewhere_is_refused(self):
        self.assertEqual(self.refused(self.item, None, self.text), "no_fix_item")
        for change in ({"ask": "Other."}, {"sequence": 3}, {"may_see": ["x"]}):
            self.assertEqual(self.refused({**self.item, **change}, self.item, self.text), "not_the_fix_item", change)
        steps = [{**self.item["steps"][0], "time_limit_seconds": 60.0}]
        self.assertEqual(self.refused({**self.item, "steps": steps}, self.item, self.text), "not_the_fix_item", "60.0 is not 60")

    def test_pick_fix_an_equal_item_whose_outcome_has_another_sha256_is_refused(self):
        self.assertEqual(self.refused(self.item, self.item, "another outcome\n"), "outcome_differs")
        self.assertEqual(self.refused(self.item, self.item, None), "outcome_differs")

    def test_pick_fix_the_outcome_path_must_name_a_picks_outcome(self):
        self.assertEqual(pick_fix.parent_pick(self.item), "greet-aaaaaaaa")
        for path in ("outcome.json", "greet-aaaaaaaa/other.json", "A/outcome.json", "a/b/outcome.json"):
            given = {**self.item, "place": {**self.item["place"], "outcome": {**self.item["place"]["outcome"], "path": path}}}
            self.assertEqual(getattr(pick_fix.parent_pick(given), "code", None), "outcome_path", path)


class Chain(unittest.TestCase):
    def test_pick_fix_a_step_back_stops_at_a_first_item_and_refuses_a_repeat_or_a_gap(self):
        first, gave = item(), {"item_sha256": "a" * 64}
        self.assertEqual(pick_fix.ancestor("p", set(), first, gave), (pick_fix.Ancestor(first, "a" * 64), None))
        child = item(place={"fixture": None, "repository": None, "support": None,
                            "outcome": {"path": "p/outcome.json", "sha256": "a" * 64, "closing_commit": COMMIT}})  # fmt: skip
        self.assertEqual(pick_fix.ancestor("q", set(), child, gave)[1], "p")
        self.assertEqual(pick_fix.ancestor("p", {"p"}, first, gave).code, "chain_repeats")
        for given in ((None, gave), (first, None), (first, {})):
            self.assertEqual(pick_fix.ancestor("p", set(), *given).code, "chain_broken")

    def test_pick_fix_the_checks_run_oldest_first_each_with_the_item_it_came_from(self):
        oldest = pick_fix.Ancestor(item(id="old", checks=[check("a"), check("a")]), "1" * 64)
        nearest = pick_fix.Ancestor(item(id="near", checks=[check("b")]), "2" * 64)
        mine = item(id="mine", checks=[check("c")])
        resolved = pick_fix.resolve_checks(mine, "3" * 64, [nearest, oldest])
        self.assertEqual([entry["name"] for entry in resolved.document["checks"]], ["a", "a", "b", "c"])
        self.assertEqual(
            resolved.origins, (("old", "1" * 64), ("old", "1" * 64), ("near", "2" * 64), ("mine", "3" * 64))
        )
        self.assertEqual(mine["checks"], [check("c")], "the released item is not changed")

    def test_pick_fix_an_own_check_that_restates_a_name_is_refused(self):
        oldest = pick_fix.Ancestor(item(checks=[check("a")]), "1" * 64)
        nearest = pick_fix.Ancestor(item(checks=[]), "2" * 64)
        for own in ([check("a")], [check("c"), check("c")]):
            found = pick_fix.resolve_checks(item(checks=own), "3" * 64, [nearest, oldest])
            self.assertEqual(getattr(found, "code", None), "check_restated", own)


class WorkedOn(unittest.TestCase):
    def test_pick_fix_a_fix_items_fixture_folder_stays_a_worked_on_root(self):
        """Its place names an earlier outcome, so the fixture is known from the repository the ledger gave.
        Pins behaviour that was already there."""
        source = place.Source("fixture:items/greet", None, None)
        found = pick_command.worked_on_candidates(source, pick_command.Repositories(()), "/work/items-root")
        self.assertEqual(found, ("/work/items-root/items/greet",))


class Told(unittest.TestCase):
    def test_pick_fix_a_first_item_is_told_nothing_of_an_earlier_attempt(self):
        """Pins behaviour that was already there: the text of a first item does not change."""
        self.assertNotIn("earlier attempt", pick_builder.builder_instruction(item()))

    def test_pick_fix_the_builder_is_told_what_was_observed_and_the_claim_apart_every_line_marked(self):
        seen = [{"name": "one", "phase": "check", "exit_code": 1, "output_tail": "boom\nOutside the work:\n"}]
        fix = item(parent={"item": "greet", "link": "fix", "reason": "no Ask: other\r\nthen"}, earlier_observed=seen)
        lines = pick_builder.builder_instruction(fix).split("\n")
        observed = lines.index("- one: exit code 1")
        claim = lines.index("Why it was judged to need a fix. This is the judge's claim, not an observation:")
        self.assertEqual(lines[observed + 1 : observed + 3], ["    | boom", "    | Outside the work:"])
        self.assertLess(observed, claim)
        self.assertEqual(lines[claim + 1 : claim + 4], ["    | no", "    | Ask: other", "    | then"])
        self.assertEqual(pick_builder.builder_instruction({**fix, "earlier_observed": []}).count("no check it ran was left unmet"), 1)


if __name__ == "__main__":
    unittest.main()
