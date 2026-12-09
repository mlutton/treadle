"""A role step's shape, instruction, call and claim, and the two decisions beside them, tested on values: no
process started, no folder made.
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json_schema  # noqa: E402
from treadle.core import pick, pick_builder as core  # noqa: E402
from treadle.core import ledger, pick_ids, pick_loop, shuttle  # noqa: E402
from treadle.core.pick_routing import Executor  # noqa: E402

REQUEST = json.loads((ROOT / "tests/data/shuttle-contract/request.schema.json").read_text(encoding="utf-8"))
ITEM_SCHEMA = json.loads((ROOT / "treadle/data/item-1.json").read_text(encoding="utf-8"))

ITEM = {
    "ask": "Print a greeting.",
    "cases": [
        {"name": "greets", "given": "no input.", "when": "it runs.", "then": "it prints hello.", "test": "test_greets"},
        {"name": "quiet", "given": "a flag.", "when": "it runs.", "then": "it prints nothing.", "test": "test_quiet"},
    ],
    "outside": [{"what": "The planner", "repository": "repo:o/planner"}, {"what": "The docs", "repository": None}],
    "additional_context": "",
}


def a_call(time_limit=45):
    reference = shuttle.Reference("roles-builder-what", "/cab/roles/builder/what.md", "a" * 64, 3)
    return core.builder_call(
        core.builder_instruction(ITEM), (reference,), Executor(("/usr/bin/python3", "/item/support/builder.py")),
        ("/item/support",), "/state/places/p-r1", "/state/records", "/state/documents/p-r1.statement.json", "p-r1", "repo:o/n#1", 1,
        time_limit,
    )  # fmt: skip


class Instruction(unittest.TestCase):
    def test_pick_builder_the_instruction_holds_the_ask_each_case_and_each_outside_entry(self):
        text = core.builder_instruction(ITEM)
        for line in (
            "Ask: Print a greeting.",
            "- greets: given no input. When it runs. Then it prints hello. (test: test_greets)",
            "- quiet: given a flag. When it runs. Then it prints nothing. (test: test_quiet)",
            "- The planner (in repo:o/planner)",
            "- The docs",
            "The role file and the model file are provided as references. Read them first.",
        ):
            self.assertIn(line, text.splitlines())
        self.assertTrue(text.endswith("\n"))

    def test_pick_builder_additional_context_is_in_the_instruction_only_when_it_is_not_blank(self):
        text = core.builder_instruction({**ITEM, "additional_context": "Use the old name."})
        self.assertIn("Additional context:\nUse the old name.\n", text)
        for blank in ("", "  \n "):
            self.assertNotIn("Additional context", core.builder_instruction({**ITEM, "additional_context": blank}), repr(blank))

    def test_pick_builder_an_item_with_nothing_outside_says_so(self):
        self.assertIn("- nothing is named", core.builder_instruction({**ITEM, "outside": []}).splitlines())


class ShapeAndCall(unittest.TestCase):
    def test_pick_builder_the_shape_is_a_text_summary_and_two_lists_of_text(self):
        fields = core.builder_shape()["fields"]
        self.assertEqual(
            [(field["name"], field["kind"], field.get("items")) for field in fields],
            [("summary", "text", None), ("evidence", "list", {"kind": "text"}), ("remaining_work", "list", {"kind": "text"})],
        )
        for field in fields:
            self.assertTrue(field["about"].startswith("The builder's claim"), field["name"])

    def test_pick_builder_the_request_fits_the_pinned_shape_and_carries_the_shape_and_the_steps_limit(self):
        document = shuttle.build_document(a_call())
        self.assertEqual(json_schema.problems(document, REQUEST), [])
        self.assertEqual(
            (document["kind"], document["changes_to_place"], document["time_limit_seconds"]),
            ("statement_in_closing_call", "allowed", 45),
        )
        self.assertEqual(document["statement_shape"], core.builder_shape())
        self.assertEqual(shuttle.shape_hash(document["statement_shape"]), shuttle.shape_hash(core.builder_shape()))
        self.assertEqual([reference["name"] for reference in document["references"]], ["roles-builder-what"])
        self.assertEqual(document["reach"], {"visible": ["/item/support"]})


class Claim(unittest.TestCase):
    def claim(self, length):
        """A statement whose JSON text is `length` characters."""
        empty = len(json.dumps({"summary": ""}))
        made = {"summary": "é" * (length - empty)}
        self.assertEqual(len(json.dumps(made, ensure_ascii=False)), length)
        return made

    def test_pick_builder_a_claim_at_the_ledgers_text_limit_is_copied(self):
        statement = self.claim(16384)
        self.assertEqual(ledger.MAX_TEXT_CHARS, 16384)
        self.assertEqual(pick.builder_claim(statement), statement)

    def test_pick_builder_a_claim_one_character_over_is_replaced_by_a_marker(self):
        self.assertEqual(pick.builder_claim(self.claim(16385)), {"not_copied": "16385 characters; the statement file holds it"})

    def test_pick_builder_a_claim_that_cannot_be_written_as_utf_8_is_replaced_by_a_marker(self):
        marker = {"not_copied": "text that cannot be written as UTF-8; the statement file holds it"}
        for what, statement in {"in a text": {"summary": "a \ud800"}, "in a list": {"evidence": ["\udfff"]}}.items():
            with self.subTest(what):
                self.assertEqual(pick.builder_claim(statement), marker)

    def test_pick_builder_no_claim_stays_none(self):
        self.assertIsNone(pick.builder_claim(None))


class Decisions(unittest.TestCase):
    def item(self, role):
        return {
            "schema": "item/1", "id": "greet", "request": "repo:owner/name#12", "sequence": 1, "parent": None, "ask": "a",
            "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": "support"}, "may_see": [],
            "starting_facts": [], "steps": [{"name": "work", "command": None, "role": role, "time_limit_seconds": 60}], "cases": [],
            "checks": [], "inherits_checks_from": [], "earlier_observed": [], "outside": [], "additional_context": "",
        }  # fmt: skip

    def test_pick_builder_a_step_may_name_any_role_but_the_judge(self):
        self.assertIsInstance(pick_ids.check_item(self.item("builder"), ITEM_SCHEMA), pick_ids.Admitted)
        refusal = pick_ids.check_item(self.item("judge"), ITEM_SCHEMA)
        self.assertEqual((getattr(refusal, "code", None), getattr(refusal, "exit_code", None)), ("judge_role_named", 3))

    def test_pick_builder_only_an_already_ignored_sighup_is_left_alone(self):
        rows = {("SIGHUP", True): False, ("SIGHUP", False): True, ("SIGTERM", True): True, ("SIGINT", True): True}
        for (name, ignored), handled in rows.items():
            with self.subTest(name=name, ignored=ignored):
                self.assertIs(pick_loop.handles_signal(name, ignored), handled)


if __name__ == "__main__":
    unittest.main()
