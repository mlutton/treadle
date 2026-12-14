"""The version 1 item and outcome shapes, judged by value: documents in, problems out."""

import copy
import json
import unittest
from pathlib import Path

from treadle.core import shapes
from treadle.core import shuttle as core_shuttle
from treadle.shell import schema

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "samples" / "slugify" / "item.json"
ITEM = json.loads(SAMPLE.read_text())
OUTCOME = json.loads((ROOT / "tests" / "data" / "outcome-1-minimal.json").read_text())

H64 = "a" * 64
H40 = "b" * 40
OUTCOME_REF = {"path": "parent/outcome.json", "sha256": H64, "closing_commit": H40}
REPO_PLACE = {"name": "repo:example/widgets", "commit": H40}


def put(document, path, value):
    out = copy.deepcopy(document)
    node = out
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return out


def named(path):
    """The name the parser gives the field at a path: steps[0].role."""
    out = ""
    for key in path:
        out += f"[{key}]" if isinstance(key, int) else (f".{key}" if out else key)
    return out


def item_problems(document):
    return schema.judge(document, schema.load_schema("item/1"))


def outcome_problems(document):
    return schema.judge(document, schema.load_schema("outcome/1"))


def place(**held):
    return {"fixture": None, "repository": None, "outcome": None, "support": None, **held}


def run_entry(phase="check", by="command", **over):
    entry = {
        "name": "run the tests", "phase": phase, "by": by, "role": None, "request_id": "req-2",
        "sent": {"instruction_sha256": None, "references": [], "routing_entry_sha256": None, "routed_to": None},
        "observed": {
            "place": "places/2", "place_from": "previous_run", "place_made_from": H40, "ending": "ended_by_itself",
            "reason": None, "reason_text": None, "exit_code": 0, "commit_before": H40, "commit_after": H40,
            "continues_previous_run": True, "reference_hashes_match": None, "files_added": 0,
            "files_changed": 0, "files_deleted": 0, "record": {"path": "r.json", "sha256": H64},
            "statement_file": None, "standard_output": None, "standard_error": None, "statement_state": None,
            "tokens_in": None, "tokens_out": None, "tokens_cached": None,
        },
        "claimed": None,
        "reading": {"expected": "exit code 0", "met": True},
    }
    entry.update(over)
    return entry


def full_outcome():
    role_run = run_entry(
        "step", "role", role="builder", name="write slugify",
        sent={
            "instruction_sha256": H64,
            "references": [{"name": "roles-builder-role", "file": "roles/builder/role.md", "sha256": H64, "size": 10}],
            "routing_entry_sha256": H64,
            "routed_to": {"vendor": "v", "model": "m", "effort": "low"},
        },
        claimed={"claim": "done"}, reading=None,
    )
    return {
        **OUTCOME,
        "ending": "ejected",
        "ejected_because": "pass_over_failed_check",
        "stopped_at": None,
        "runs": [run_entry("fact", name="slug.py is there"), role_run, run_entry(), run_entry("judge", "role", role="judge", name="judge", reading=None)],
        "checks": [{"name": "run the tests", "from_item": "slugify", "from_item_sha256": H64, "request_id": "req-2", "exit_code": 1, "met": False}],
        "judge": {"request_id": "req-3", "verdict": "pass", "verdict_line": "VERDICT: pass", "reasons": []},
        "linked_item": {"id": "slugify-fix", "link": "fix"},
    }


class ItemAccepted(unittest.TestCase):
    def test_the_prototype_sample_in_the_new_form(self):
        self.assertEqual(item_problems(ITEM), [])

    def test_each_place_form(self):
        for label, held in (
            ("fixture", place(fixture="place")),
            ("repository", place(repository=REPO_PLACE)),
            ("earlier outcome", place(outcome=OUTCOME_REF)),
            ("fixture with support", place(fixture="place", support="support")),
        ):
            with self.subTest(label=label):
                self.assertEqual(item_problems(put(ITEM, ["place"], held)), [])

    def test_a_role_step_and_a_fix_item(self):
        item = put(ITEM, ["steps", 0, "command"], None)
        item = put(item, ["steps", 0, "role"], "builder")
        item = put(item, ["parent"], {"item": "slugify", "link": "fix", "reason": "r"})
        item = put(item, ["inherits_checks_from"], ["slugify"])
        item = put(item, ["earlier_observed"], [{"name": "run the tests", "phase": "check", "exit_code": 1, "output_tail": "FAIL"}])
        item = put(item, ["place"], place(outcome=OUTCOME_REF))
        self.assertEqual(item_problems(item), [])

    def test_other_ticket_and_repository_forms(self):
        for path, value in (
            (["request"], "repo:a-b/c.d_e#12"),
            (["outside"], [{"what": "w", "repository": "fixture:place/sub"}]),
            (["outside"], [{"what": "w", "repository": "repo:a/b"}]),
            (["steps", 0, "time_limit_seconds"], 0.5),
        ):
            with self.subTest(path=path):
                self.assertEqual(item_problems(put(ITEM, path, value)), [])


class ItemRejected(unittest.TestCase):
    def test_command_and_role_both(self):
        found = item_problems(put(ITEM, ["steps", 1, "command"], ["/usr/bin/true"]))
        self.assertEqual(len(found), 1)
        self.assertIn("exactly one of steps[1].command, steps[1].role", found[0])
        self.assertIn("are all set", found[0])

    def test_command_and_role_neither(self):
        item = put(put(ITEM, ["steps", 0, "command"], None), ["steps", 0, "role"], None)
        found = item_problems(item)
        self.assertEqual(len(found), 1)
        self.assertIn("exactly one of steps[0].command, steps[0].role", found[0])
        self.assertIn("none is", found[0])

    def test_two_places(self):
        for label, held in (
            ("fixture and repository", place(fixture="place", repository=REPO_PLACE)),
            ("fixture and outcome", place(fixture="place", outcome=OUTCOME_REF)),
            ("repository and outcome", place(repository=REPO_PLACE, outcome=OUTCOME_REF)),
            ("all three", place(fixture="place", repository=REPO_PLACE, outcome=OUTCOME_REF)),
        ):
            with self.subTest(label=label):
                found = item_problems(put(ITEM, ["place"], held))
                self.assertEqual(len(found), 1)
                self.assertIn("exactly one of place.fixture, place.repository, place.outcome", found[0])

    def test_no_place(self):
        found = item_problems(put(ITEM, ["place"], place()))
        self.assertEqual(len(found), 1)
        self.assertIn("none is", found[0])

    def test_unknown_words(self):
        table = [
            ("parent link", ["parent"], {"item": "a", "link": "retry", "reason": "r"}),
            ("earlier phase", ["earlier_observed"], [{"name": "n", "phase": "judge", "exit_code": 1, "output_tail": ""}]),
            ("schema version", ["schema"], "item/2"),
            ("old schema", ["schema"], "item/0"),
        ]
        for label, path, value in table:
            with self.subTest(label=label):
                found = item_problems(put(ITEM, path, value))
                self.assertTrue(found and all(line.startswith(named(path)) or named(path) in line for line in found[:1]), found)

    def test_unknown_fields_are_refused(self):
        table = [
            (["vendor"], "vendor is not a field of it"),
            (["steps", 0, "model"], "steps[0].model is not a field of it"),
            (["steps", 0, "by"], "steps[0].by is not a field of it"),
            (["place", "base_commit"], "place.base_commit is not a field of it"),
            (["steps", 0, "mark"], "steps[0].mark is not a field of it"),
        ]
        for path, expected in table:
            with self.subTest(path=path):
                self.assertEqual(item_problems(put(ITEM, path, "x")), [expected])

    def test_wrong_forms(self):
        table = [
            ("free-text ticket", ["request"], "slug-requests"),
            ("ticket without number", ["request"], "repo:a/b"),
            ("ticket number zero", ["request"], "repo:a/b#0"),
            ("fixture as place repository", ["place"], place(repository={"name": "fixture:place", "commit": H40})),
            ("short commit", ["place"], place(repository={"name": "repo:a/b", "commit": "abc"})),
            ("outside repository free text", ["outside"], [{"what": "w", "repository": "somewhere"}]),
            ("absolute may_see", ["may_see"], ["/abs"]),
            ("role not an id", ["steps", 1, "role"], "Builder"),
            ("fact without limit text", ["starting_facts", 0, "time_limit_seconds"], "60"),
            ("check limit zero", ["checks", 0, "time_limit_seconds"], 0),
            ("outcome hash short", ["place"], place(outcome={**OUTCOME_REF, "sha256": "abc"})),
        ]
        for label, path, value in table:
            with self.subTest(label=label):
                found = item_problems(put(ITEM, path, value))
                self.assertTrue(found and all(line.startswith(named(path)) or named(path) in line for line in found[:1]), found)

    def test_time_limits_are_required_for_facts_and_checks(self):
        for path in (["starting_facts", 0, "time_limit_seconds"], ["checks", 0, "time_limit_seconds"]):
            with self.subTest(path=path):
                item = copy.deepcopy(ITEM)
                holder = item[path[0]][path[1]]
                del holder[path[2]]
                self.assertEqual(len(item_problems(item)), 1)

    def test_the_item_names_no_vendor_model_or_field_of_shuttle(self):
        banned = {"vendor", "model", "effort", "kind", "reach", "visible", "thread", "round", "program", "arguments", "executor", "shuttle"}
        shape = schema.load_schema("item/1")
        words: set[str] = set()

        def walk(node):
            if isinstance(node, dict):
                if "name" in node:
                    words.add(node["name"].lower())
                for word in node.get("words", []):
                    words.add(word.lower())
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(shape["fields"])
        self.assertEqual(words & banned, set())


BAD_PATHS = ["../x", "a/../b", "a//b", ".", "a/.", "/abs", "a/", "", "my dir", "a/b/c/d/e/f/g/h/i/j/k"]


class RelativePaths(unittest.TestCase):
    def test_item_paths_refuse_what_the_ledger_form_refuses(self):
        places = {
            "place.fixture": lambda v: put(ITEM, ["place"], place(fixture=v)),
            "place.support": lambda v: put(ITEM, ["place", "support"], v),
            "may_see[0]": lambda v: put(ITEM, ["may_see"], [v]),
            "place.outcome.path": lambda v: put(ITEM, ["place"], place(outcome={**OUTCOME_REF, "path": v})),
        }
        for where, make in places.items():
            for bad in BAD_PATHS:
                with self.subTest(where=where, path=bad):
                    found = item_problems(make(bad))
                    self.assertEqual(len(found), 1, found)
                    self.assertTrue(found[0].startswith(where + " must be"), found)
            for good in ("a", "a/b.c", ".hidden/x_y-z"):
                with self.subTest(where=where, path=good):
                    self.assertEqual(item_problems(make(good)), [])

    def test_outcome_file_paths(self):
        for where in ("runs[0].observed.record.path", "runs[0].observed.standard_output.path"):
            for bad in BAD_PATHS:
                with self.subTest(where=where, path=bad):
                    path = ["runs", 0, "observed", where.split(".")[2], "path"]
                    document = put(full_outcome(), path[:-1], {"path": "x", "sha256": H64})
                    found = outcome_problems(put(document, path, bad))
                    self.assertEqual(len(found), 1, found)
                    self.assertTrue(found[0].startswith(where + " must be"), found)


class RequestIds(unittest.TestCase):
    PATHS = {
        "runs[0].request_id": ["runs", 0, "request_id"],
        "checks[0].request_id": ["checks", 0, "request_id"],
        "judge.request_id": ["judge", "request_id"],
        "stopped_at": ["stopped_at"],
    }

    def test_the_form_the_shuttle_module_checks(self):
        for where, path in self.PATHS.items():
            for bad in ("../../x", "a/b", "", " a", "-a", ".a", "a b"):
                with self.subTest(where=where, request_id=bad):
                    found = outcome_problems(put(full_outcome(), path, bad))
                    self.assertEqual(len(found), 1, found)
                    self.assertTrue(found[0].startswith(where + " must be"), found)
            for good in ("req-2", "A1._-b", "x"):
                with self.subTest(where=where, request_id=good):
                    self.assertEqual(outcome_problems(put(full_outcome(), path, good)), [])


class Numbers(unittest.TestCase):
    def test_an_overflowing_literal_is_refused_when_read(self):
        text = SAMPLE.read_text().replace('"time_limit_seconds": 30', '"time_limit_seconds": 1e999', 1)
        self.assertIn("1e999", text)
        value, problem = schema.load_document(text.encode())
        self.assertIsNone(value)
        self.assertIn("too large", problem)
        value, problem = schema.load_document(b'{"a": -1e999}')
        self.assertIsNotNone(problem)
        self.assertEqual(schema.load_document(b'{"a": 1.5e300}'), ({"a": 1.5e300}, None))


class OutcomeShape(unittest.TestCase):
    def test_minimal_and_full(self):
        self.assertEqual(outcome_problems(OUTCOME), [])
        self.assertEqual(outcome_problems(full_outcome()), [])

    def test_the_accepted_record_version_is_the_one_shuttle_accepts(self):
        attempt = next(f for f in schema.load_schema("outcome/1")["fields"] if f["name"] == "attempt")
        constant = next(f for f in attempt["fields"] if f["name"] == "record_version_accepted")
        self.assertEqual(constant["value"], core_shuttle.ACCEPTED_RECORD_VERSION)
        self.assertEqual(OUTCOME["attempt"]["record_version_accepted"], core_shuttle.ACCEPTED_RECORD_VERSION)

    def test_record_version_accepted_takes_only_integer_17(self):
        path = ["attempt", "record_version_accepted"]
        self.assertEqual(outcome_problems(put(OUTCOME, path, 17)), [])
        for bad in (0, 1, 11, 12, 13, 14, 15, 16, 17.0, True, 18, "17", None, [17]):
            with self.subTest(value=bad):
                self.assertEqual(len(outcome_problems(put(OUTCOME, path, bad))), 1)
        missing = copy.deepcopy(OUTCOME)
        del missing["attempt"][path[1]]
        self.assertEqual(len(outcome_problems(missing)), 1)

    def test_every_ending_and_reason_and_verdict_and_phase_and_source(self):
        for ending in ("pass", "fix", "reshape", "facts_not_met", "step_failed", "stopped", "refused", "record_refused"):
            with self.subTest(ending=ending):
                self.assertEqual(outcome_problems(put(OUTCOME, ["ending"], ending)), [])
        for reason in ("pass_over_failed_check", "no_verdict", "cannot_rule", "assumed"):
            with self.subTest(reason=reason):
                doc = put(put(OUTCOME, ["ending"], "ejected"), ["ejected_because"], reason)
                self.assertEqual(outcome_problems(doc), [])
        for verdict in ("pass", "fix", "reshape", "assumed", "none", "cannot_rule"):
            with self.subTest(verdict=verdict):
                self.assertEqual(outcome_problems(put(full_outcome(), ["judge", "verdict"], verdict)), [])
        for source in ("fixture", "repository", "outcome", "previous_run"):
            with self.subTest(source=source):
                self.assertEqual(outcome_problems(put(full_outcome(), ["runs", 0, "observed", "place_from"], source)), [])

    def test_unknown_words_refused(self):
        table = [
            ("ending", ["ending"], "no_verdict"),
            ("ending stopped_at_step", ["ending"], "stopped_at_step"),
            ("reason", ["ejected_because"], "other"),
            ("verdict", ["judge", "verdict"], "no_verdict"),
            ("phase", ["runs", 0, "phase"], "judging"),
            ("by", ["runs", 0, "by"], "executor"),
            ("place_from", ["runs", 0, "observed", "place_from"], "freeze"),
            ("link", ["linked_item", "link"], "re-run"),
            ("schema", ["schema"], "outcome/0"),
        ]
        for label, path, value in table:
            with self.subTest(label=label):
                found = outcome_problems(put(full_outcome(), path, value))
                self.assertTrue(found and found[0].startswith(named(path)), found)

    def test_ejected_needs_its_reason(self):
        found = outcome_problems(put(OUTCOME, ["ending"], "ejected"))
        self.assertEqual(len(found), 1)
        self.assertIn("ejected_because must be text that is not blank when ending is ejected", found[0])

    def test_a_role_run_needs_its_role(self):
        found = outcome_problems(put(full_outcome(), ["runs", 1, "role"], None))
        self.assertEqual(len(found), 1)
        self.assertIn("role must be text that is not blank when by is role", found[0])

    def test_observed_and_claimed_are_apart(self):
        shape = schema.load_schema("outcome/1")
        run = next(f for f in shape["fields"] if f["name"] == "runs")["items"]["fields"]
        self.assertTrue({"sent", "observed", "claimed", "reading"} <= {f["name"] for f in run})
        found = outcome_problems(put(full_outcome(), ["runs", 0, "claimed"], "text"))
        self.assertEqual(found, ["runs[0].claimed must be an object"])

    def test_token_counts_are_whole_numbers_or_null_and_required(self):
        for name in ("tokens_in", "tokens_out", "tokens_cached"):
            path = ["runs", 1, "observed", name]
            for good in (None, 0, 120):
                with self.subTest(name=name, good=good):
                    self.assertEqual(outcome_problems(put(full_outcome(), path, good)), [])
            for bad in (-1, "7", 1.5, True):
                with self.subTest(name=name, bad=bad):
                    self.assertEqual(len(outcome_problems(put(full_outcome(), path, bad))), 1)
            with self.subTest(name=name, bad="missing"):
                document = full_outcome()
                del document["runs"][1]["observed"][name]
                self.assertEqual(len(outcome_problems(document)), 1)

    def test_commits_and_hashes_are_checked(self):
        for path in (["attempt", "treadle_commit"], ["attempt", "shuttle_commit"], ["checks", 0, "from_item_sha256"]):
            with self.subTest(path=path):
                self.assertEqual(len(outcome_problems(put(full_outcome(), path, "abc"))), 1)

    def test_linked_item_names_the_child_by_id_only(self):
        self.assertEqual(
            outcome_problems(put(full_outcome(), ["linked_item", "sha256"], H64)),
            ["linked_item.sha256 is not a field of it"],
        )


class WhichShape(unittest.TestCase):
    def test_by_value(self):
        table = [
            ("item", {"schema": "item/0"}, "item/0"),
            ("item", {"schema": "item/1"}, "item/1"),
            ("item", {"schema": "item/9"}, "item/1"),
            ("item", {"schema": "outcome/1"}, "item/1"),
            ("item", {}, "item/1"),
            ("item", [], "item/1"),
            ("outcome", {"schema": "outcome/0"}, "outcome/0"),
            ("outcome", {"schema": 1}, "outcome/1"),
        ]
        for kind, document, expected in table:
            with self.subTest(kind=kind, document=document):
                self.assertEqual(shapes.shape_name(kind, document), expected)

    def test_unknown_kind(self):
        with self.assertRaises(ValueError):
            shapes.shape_name("ledger", {})

    def test_the_two_tables_agree_and_each_shape_keeps_its_schema_const(self):
        for kind, versions in shapes.VERSIONS.items():
            self.assertEqual(shapes.LATEST[kind], max(versions))
            for version in versions:
                name = f"{kind}/{version}"
                with self.subTest(name=name):
                    self.assertIn(name, schema.SHAPE_FILES)
                    shape = schema.load_schema(name)
                    self.assertEqual(shape["schema_version"], version)
                    first = shape["fields"][0]
                    self.assertEqual((first["name"], first["kind"], first["value"]), ("schema", "const", name))
        self.assertEqual(set(shapes.KINDS), set(shapes.VERSIONS))
        self.assertEqual(schema.SHAPE_FILES["item"], schema.SHAPE_FILES["item/0"])
        self.assertEqual(schema.SHAPE_FILES["outcome"], schema.SHAPE_FILES["outcome/0"])
        self.assertEqual(set(schema.SHAPE_FILES), {n for k, v in shapes.VERSIONS.items() for x in v for n in (f"{k}/{x}",)} | set(shapes.KINDS))

    def test_old_shapes_still_load_and_unknown_do_not(self):
        self.assertEqual(schema.load_schema("item")["schema_version"], 0)
        self.assertEqual(schema.load_schema("item/0")["schema_version"], 0)
        self.assertEqual(schema.load_schema("outcome/1")["schema_version"], 1)
        with self.assertRaises(ValueError):
            schema.load_schema("../item")


if __name__ == "__main__":
    unittest.main()
