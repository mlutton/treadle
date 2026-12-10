"""Fix items through the public `pick` command, run as a process: the stand-in Shuttle, the real item, state folder and
git, and a ledger each test makes in its own temporary folder. No box, no model, no network."""

import dataclasses
import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/by_value"))

import pick_harness as harness  # noqa: E402
import test_pick_command_public as public  # noqa: E402

BUILDER = {"adapter": "stand-in", "script": "builder.py", "vendor": "v", "model": "stand-in", "effort": "none", "time_limit_seconds": 60}
CABINET = {
    **public.CABINET,
    "routing.json": json.dumps({"version": 1, "roles": {"judge": public.ENTRY, "builder": BUILDER}}).encode(),
    "roles/builder/what.md": b"build\n",
}
SUPPORT = {**public.SUPPORT, "builder.py": b"print('builder')\n"}
MARK = "    | "
CLAIM = "Why it was judged to need a fix. This is the judge's claim, not an observation:"


def check(name):
    return {"name": name, "command": ["/usr/bin/true"], "time_limit_seconds": 60}


def item():
    return {**public.item(), "steps": [{"name": "work", "command": None, "role": "builder", "time_limit_seconds": 60}], "checks": [check("check")]}


def ran(exit_code=0, stdout="", change_place=False):
    return {**public.ran(), "exit_code": exit_code, "stdout": stdout, "change_place": change_place}


def parent_runs(verdict="fix", reasons=("the greeting is wrong",), exit_code=1, change=True):
    return [ran(change_place=change), ran(exit_code, stdout="expected hello\n"), public.judged(verdict, reasons)]


class Base(public.Base):
    def make(self, scenario):
        folder = self.base / "world"
        folder.mkdir()
        self.fixture = harness.make_pick_fixture(
            folder, json.dumps(item()).encode(), CABINET, SUPPORT, scenario, {"PATH": public.os.environ["PATH"]}
        )
        (folder / "fixture").mkdir()
        (folder / "fixture/file.txt").write_text("one\n")
        self.argv = ["pick", str(self.fixture.item)]

    def new_pick(self, argv, before):
        """Run the command: its (exit, stdout, stderr) and the one pick it started."""
        got = self.command(argv)
        added = sorted(set(self.picks()) - set(before))
        self.assertEqual(len(added), 1, got)
        return got, added[0]

    def parent(self):
        """Run the first item to its ending and return the pick id."""
        got, pick_id = self.new_pick(self.argv, [])
        self.assertEqual(got[:2], (1, f"picks/{pick_id}/outcome.json\n"), got[2])
        return pick_id

    def document(self, pick_id, name):
        text = self.at_head(pick_id, name)
        self.assertIsNotNone(text, f"{name} of {pick_id}")
        return json.loads(text)

    def release(self, document, name="fix.json"):
        """The owner's copy beside the parent's item file; the command's arguments to run it."""
        path = self.fixture.item.parent / name
        path.write_text(json.dumps(document))
        return ["pick", str(path)]

    def instruction(self, pick_id, ordinal):
        folder = self.fixture.state / "bulk" / pick_id / f"{pick_id}-r{ordinal}" / "documents"
        found = [json.loads(path.read_text()) for path in folder.glob("*.json")]
        texts = [document["instruction"] for document in found if isinstance(document, dict) and "instruction" in document]
        self.assertEqual(len(texts), 1, [path.name for path in folder.iterdir()])
        return texts[0]


class Writing(Base):
    def test_pick_fix_public_a_fix_verdict_commits_the_outcome_and_the_fix_item_together(self):
        self.make(parent_runs())
        got, pick_id = self.new_pick(self.argv, [])
        self.assertEqual(got, (1, f"picks/{pick_id}/outcome.json\n", f"Fix item: picks/{pick_id}/fix-item.json\n"))
        outcome = self.document(pick_id, "outcome.json")
        child = self.document(pick_id, "fix-item.json")
        self.assertEqual(outcome["linked_item"], {"id": "greet-f2", "link": "fix"})
        commits = {public.git(self.fixture.ledger, "log", "--format=%H", "--", f"picks/{pick_id}/{name}") for name in ("outcome.json", "fix-item.json")}
        self.assertEqual(len(commits), 1, commits)
        written = subprocess.run(
            ["git", "show", f"HEAD:picks/{pick_id}/outcome.json"], cwd=self.fixture.ledger, env=self.fixture.environ,
            capture_output=True, check=True, timeout=harness.COMMAND_TIMEOUT_SECONDS,
        ).stdout  # fmt: skip
        closing = outcome["runs"][-1]["observed"]["commit_after"]
        self.assertEqual(child["place"]["outcome"], {"path": f"{pick_id}/outcome.json", "sha256": hashlib.sha256(written).hexdigest(), "closing_commit": closing})
        self.assertEqual(child["parent"], {"item": "greet", "link": "fix", "reason": "the greeting is wrong"})
        self.assertEqual(child["earlier_observed"], [{"name": "check", "phase": "check", "exit_code": 1, "output_tail": "expected hello\n"}])
        self.assertEqual((child["id"], child["sequence"], child["inherits_checks_from"], child["checks"]), ("greet-f2", 2, ["greet"], []))

    def test_pick_fix_public_a_fix_verdict_over_passing_checks_still_writes_the_item(self):
        self.make(parent_runs(exit_code=0))
        pick_id = self.parent()
        self.assertEqual(self.document(pick_id, "fix-item.json")["earlier_observed"], [])


class Running(Base):
    def test_pick_fix_public_the_fix_item_runs_to_a_pass_from_the_parents_closing_commit(self):
        self.make([*parent_runs(), ran(), ran(), ran(), public.judged()])
        first = self.parent()
        closing = self.document(first, "outcome.json")["runs"][-1]["observed"]["commit_after"]
        child = self.document(first, "fix-item.json")
        child["checks"] = [check("added")]
        got, second = self.new_pick(self.release(child), [first])
        self.assertEqual(got, (0, f"picks/{second}/outcome.json\n", ""))
        outcome = self.document(second, "outcome.json")
        observed = outcome["runs"][0]["observed"]
        self.assertEqual((observed["place_from"], observed["place_made_from"]), ("outcome", closing))
        parent_sha = self.document(first, "outcome.json")["item_sha256"]
        self.assertEqual(
            [(entry["name"], entry["from_item"], entry["from_item_sha256"], entry["met"]) for entry in outcome["checks"]],
            [("check", "greet", parent_sha, True), ("added", "greet-f2", outcome["item_sha256"], True)],
        )
        self.assertEqual(self.document(second, "item.json")["checks"], [check("added")], "the item as released")
        told = self.instruction(second, 1).split("\n")
        seen = told.index("- check: exit code 1")
        claim = told.index(CLAIM)
        self.assertEqual(told[seen + 1], f"{MARK}expected hello")
        self.assertEqual(told[claim + 1], f"{MARK}the greeting is wrong")
        self.assertLess(seen, claim)

    def refused(self, document, picks, *words):
        before = public.git(self.fixture.ledger, "rev-parse", "HEAD") if self.fixture.ledger.joinpath(".git").exists() else None
        self.assertFailed(self.command(self.release(document)), 3, *words)
        self.assertEqual(self.picks(), picks)
        if before is not None:
            self.assertEqual(public.git(self.fixture.ledger, "rev-parse", "HEAD"), before)

    def test_pick_fix_public_an_item_that_is_not_what_was_written_is_refused(self):
        self.make([*parent_runs(), ran(), ran(), public.judged()])
        first = self.parent()
        child = self.document(first, "fix-item.json")
        self.refused({**child, "checks": [check("check")]}, [first], "may not restate", "'check'")
        self.refused({**child, "ask": "Print nothing."}, [first], "differs in ask")
        other = {**child["place"]["outcome"], "path": "greet-00000000/outcome.json"}
        self.refused({**child, "place": {**child["place"], "outcome": other}}, [first], "holds no fix item", "greet-00000000")
        got, second = self.new_pick(self.release({**child, "additional_context": "The greeting is hello."}), [first])
        self.assertEqual(got[0], 0, got[2])
        passed = {**child["place"]["outcome"], "path": f"{second}/outcome.json"}  # a pick that is there and wrote none
        self.refused({**child, "place": {**child["place"], "outcome": passed}}, sorted([first, second]), "holds no fix item", second)

    def test_pick_fix_public_a_fix_item_makes_no_ledger(self):
        self.make(parent_runs())
        first = self.parent()
        child = self.document(first, "fix-item.json")
        for name, made in (("missing", False), ("empty", True)):
            with self.subTest(name):
                folder = self.fixture.root / f"ledger-{name}"
                if made:
                    folder.mkdir()
                kept = self.fixture
                self.fixture = dataclasses.replace(kept, environ={**kept.environ, "TREADLE_LEDGER": str(folder)})
                self.assertFailed(self.command(self.release(child)), 3, "there is no ledger")
                self.fixture = kept
                self.assertEqual((folder.exists(), list(folder.iterdir()) if made else []), (made, []))
        self.assertEqual(self.picks(), [first])

    def test_pick_fix_public_two_fix_endings_in_a_row_hold_the_line(self):
        self.make([*parent_runs(), *parent_runs(change=False)])
        first = self.parent()
        got, second = self.new_pick(self.release(self.document(first, "fix-item.json")), [first])
        self.assertEqual(got, (1, f"picks/{second}/outcome.json\n", f"Fix item: picks/{second}/fix-item.json\n"))
        next_item = self.document(second, "fix-item.json")
        self.assertEqual((next_item["id"], next_item["inherits_checks_from"]), ("greet-f3", ["greet-f2", "greet"]))
        self.refused(next_item, sorted([first, second]), "held")


if __name__ == "__main__":
    unittest.main()
