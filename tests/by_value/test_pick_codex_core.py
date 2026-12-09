"""The codex adapter, tested on values: the routing entry, what a route starts, the request it makes and how long
Treadle waits for it. Nothing is started: no Shuttle, no codex, no model."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json_schema  # noqa: E402
from treadle.core import pick_builder, pick_command, pick_judge, pick_routing, shuttle  # noqa: E402

REQUEST = json.loads((ROOT / "tests/data/shuttle-contract/request.schema.json").read_text(encoding="utf-8"))
CODEX = {"adapter": "codex", "vendor": "v", "model": "m", "executor_model": "gpt-5.1", "effort": "low", "time_limit_seconds": 90}
STAND_IN = {"adapter": "stand-in", "script": "judge.py", "vendor": "v", "model": "m", "effort": "none", "time_limit_seconds": 90}
ITEM = {"ask": "Print a greeting.", "cases": [], "outside": [], "additional_context": ""}


def check(builder, judge=STAND_IN, used=("builder", "judge")):
    return pick_routing.check_routing(json.dumps({"version": 1, "roles": {"builder": builder, "judge": judge}}).encode(), used)


def without(entry, field):
    return {name: value for name, value in entry.items() if name != field}


class Routing(unittest.TestCase):
    def refused(self, code, rows, **given):
        for what, entry in rows.items():
            with self.subTest(what):
                found = check(entry, **given)
                self.assertEqual(getattr(found, "code", found), code)

    def admitted(self, rows):
        for what, entry in rows.items():
            with self.subTest(what):
                self.assertIsInstance(check(entry), pick_routing.Routing)

    def test_pick_codex_an_entry_that_is_not_an_object(self):
        """Pins behaviour that was already there."""
        self.refused("entry_malformed", {"text": "codex", "list": ["codex"], "null": None})

    def test_pick_codex_a_codex_entry_has_exactly_its_six_fields(self):
        """Most rows pin behaviour that was already there: before the codex adapter they were refused with this code
        too. "a script for executor_model" is new: those are the stand-in's six fields."""
        rows = {f"no {field}": without(CODEX, field) for field in CODEX if field != "adapter"}
        rows["a script too"] = {**CODEX, "script": "a.py"}
        rows["a script for executor_model"] = {**without(CODEX, "executor_model"), "script": "a.py"}
        rows["a network field"] = {**CODEX, "network": "on"}
        self.refused("fields_do_not_fit", rows)

    def test_pick_codex_any_other_adapter_has_the_stand_ins_six_fields(self):
        """Pins behaviour that was already there."""
        fields = without(CODEX, "adapter")
        rows = {"stand-in": "stand-in", "other text": "other", "a number": 1, "a list": ["codex"], "Codex": "Codex"}
        self.refused("fields_do_not_fit", {what: {**fields, "adapter": adapter} for what, adapter in rows.items()})
        self.refused("fields_do_not_fit", {"no adapter": fields})

    def test_pick_codex_an_adapter_that_is_not_text(self):
        """Pins behaviour that was already there."""
        self.refused("entry_malformed", {"a number": {**STAND_IN, "adapter": 1}, "a list": {**STAND_IN, "adapter": ["codex"]}})

    def test_pick_codex_the_form_of_the_executor_model(self):
        bad = ("", " ", "-m", ".m", "/m", "a b", "a\n", "é", "a;b", "a" * 101, 1, None, ["m"])
        self.refused("entry_malformed", {repr(value): {**CODEX, "executor_model": value} for value in bad})
        good = ("a", "7", "gpt-5.1-codex", "A:b/c_d.e", "a" * 100)
        self.admitted({value: {**CODEX, "executor_model": value} for value in good})

    def test_pick_codex_the_form_of_the_effort(self):
        bad = ("", "High", "x-high", "a b", "low\n", "a1", "a" * 17, 1, None)
        self.refused("entry_malformed", {repr(value): {**CODEX, "effort": value} for value in bad})
        self.admitted({value: {**CODEX, "effort": value} for value in ("none", "a", "high", "a" * 16)})

    def test_pick_codex_the_other_values_are_judged_as_before(self):
        rows = {"blank vendor": {"vendor": " "}, "model not text": {"model": 1}, "no time": {"time_limit_seconds": 0},
                "a boolean time": {"time_limit_seconds": True}, "a vendor that is not UTF-8": {"vendor": "\ud800"}}
        self.refused("entry_malformed", {what: {**CODEX, **change} for what, change in rows.items()})
        self.refused("selector_form", {"a model that names no folder": {**CODEX, "model": "gpt-5.1"}})

    def test_pick_codex_an_unused_entry_is_judged_too(self):
        found = check({**CODEX, "effort": "High"}, used=("judge",))
        self.assertEqual(getattr(found, "code", found), "entry_malformed")

    def test_pick_codex_a_used_role_with_neither_adapter_is_told_both(self):
        found = check({**STAND_IN, "adapter": "other"})
        self.assertEqual(found.code, "adapter_unsupported")
        self.assertEqual(found.message, "the adapter of builder must be stand-in or codex")

    def test_pick_codex_an_admitted_entry_holds_what_its_adapter_has(self):
        found = check(CODEX)
        self.assertIsInstance(found, pick_routing.Routing)
        builder, judge = found.entries["builder"], found.entries["judge"]
        self.assertEqual((builder.script, builder.executor_model, builder.effort, builder.model), (None, "gpt-5.1", "low", "m"))
        self.assertEqual((judge.script, judge.executor_model), ("judge.py", None))
        self.assertEqual(pick_command.scripts_to_plan(found, ["builder"]), (None, "judge.py"))
        self.assertEqual(pick_command.scripts_to_plan(check(CODEX, CODEX), ["builder"]), (None,))


class Executors(unittest.TestCase):
    def test_pick_codex_what_each_adapter_starts(self):
        entries = check(CODEX).entries
        self.assertEqual(pick_routing.executor_for(entries["builder"], "/py", None), pick_routing.Executor((), "gpt-5.1", "low"))
        self.assertEqual(pick_routing.executor_for(entries["judge"], "/py", "/s/judge.py"), pick_routing.Executor(("/py", "/s/judge.py")))

    def test_pick_codex_an_adapter_that_is_neither_starts_nothing(self):
        entry = pick_routing.Entry("other", "a.py", "v", "m", "e", 60, "0" * 64)
        with self.assertRaises(ValueError):
            pick_routing.executor_for(entry, "/py", "/s/a.py")


def route(role, entry):
    routing = check(entry, entry)
    return pick_routing.route_role(routing, role, ())


def calls(entry):
    """A builder call and a judge call as the shell makes them from a routed entry."""
    script = None if entry["adapter"] == "codex" else "/item/support/judge.py"
    executor = pick_routing.executor_for(route("builder", entry).entry, "/usr/bin/python3", script)
    where = ("/state/place", "/state/records", "/state/documents/s.json", "p-r1", "repo:o/n#1", 1)
    builder = pick_builder.builder_call(pick_builder.builder_instruction(ITEM), (), executor, ("/item/support",), *where, 45)
    judge = pick_judge.judge_call(
        route("judge", entry), pick_judge.judge_instruction(ITEM, []), (), executor, ("/item/support",), *where
    )
    return builder, judge


def a_command(**more):
    made = dict(
        request_id="p-r1", purpose="command", thread="t", round=1, place="/p", argv=["/usr/bin/tool", "one"],
        time_limit_seconds=30, changes_to_place=False, records="/r",
    )
    made.update(more)
    return shuttle.Call(**made)


class Requests(unittest.TestCase):
    def test_pick_codex_the_documents_of_a_codex_builder_and_judge(self):
        builder, judge = (shuttle.build_document(call) for call in calls(CODEX))
        for what, document, changes in (("builder", builder, "allowed"), ("judge", judge, "not")):
            with self.subTest(what):
                self.assertEqual(json_schema.problems(document, REQUEST), [])
                self.assertEqual(document["executor"], {"name": "codex", "settings": {"model": "gpt-5.1", "effort": "low"}})
                self.assertEqual((document["network"], document["changes_to_place"]), ("off", changes))

    def test_pick_codex_stand_in_documents_carry_no_network_key(self):
        """Pins behaviour that was already there. It makes its calls through `executor_for`, which is new, so it is
        shown to bite by breaking the rule, not by running it on the code before the codex adapter."""
        for call in calls(STAND_IN):
            document = shuttle.build_document(call)
            self.assertNotIn("network", document)
            self.assertEqual(document["executor"]["name"], "command")

    def test_pick_codex_a_command_document_is_as_before(self):
        """Pins behaviour that was already there: every key of a command document, and no other."""
        expected = {
            "format_version": 2, "request_id": "p-r1", "records_location": "/r", "thread": "t", "round": 1, "kind": "plain",
            "time_limit_seconds": 30, "place": "/p",
            "executor": {"name": "command", "settings": {"command": "/usr/bin/tool", "arguments": ["one"]}},
            "changes_to_place": "not",
        }  # fmt: skip
        self.assertEqual(shuttle.document_text(shuttle.build_document(a_command())), shuttle.document_text(expected))

    def test_pick_codex_a_call_that_names_codex_wrongly_is_refused(self):
        builder = calls(CODEX)[0]
        rows = {
            "a command purpose": a_command(argv=[], codex_model="m", codex_effort="low"),
            "a model with no effort": shuttle.Call(**{**builder.__dict__, "codex_effort": None}),
            "an effort with no model": shuttle.Call(**{**builder.__dict__, "codex_model": None}),
            "a command as well": shuttle.Call(**{**builder.__dict__, "argv": ["/usr/bin/tool"]}),
        }
        for what, call in rows.items():
            with self.subTest(what), self.assertRaisesRegex(ValueError, "codex"):
                shuttle.build_document(call)

    def test_pick_codex_the_wait_for_each_call(self):
        builder, judge = calls(CODEX)
        stand_in_builder = calls(STAND_IN)[0]
        self.assertEqual(shuttle.cap_seconds(builder), 45 + 120)
        self.assertEqual(shuttle.cap_seconds(judge), 90 + 60)
        self.assertEqual(shuttle.cap_seconds(stand_in_builder), 45 + 60)
        self.assertEqual(shuttle.cap_seconds(a_command()), 30 + 60)
        self.assertEqual(shuttle.cap_seconds(builder, 5), 5)


if __name__ == "__main__":
    unittest.main()
