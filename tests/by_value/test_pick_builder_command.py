"""The public `pick` command on items with a role step, run as a process against the stand-in Shuttle: the real item,
state folder and git, and a ledger each test makes in its own temporary folder. No box, no model, no network.

The stand-in Shuttle runs no program, so what a role run does is its scenario entry's: `change_place` for the work,
`statement` for the claim and `exit_code` for the exit.
"""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/by_value"))

import pick_harness as harness  # noqa: E402

ENTRY = {"adapter": "stand-in", "script": "judge.py", "vendor": "v", "model": "stand-in", "effort": "none", "time_limit_seconds": 60}
BUILDER = {**ENTRY, "script": "builder.py", "model": "other-model", "time_limit_seconds": 600}
SUPPORT = {"judge.py": b"print('judge')\n", "builder.py": b"print('builder')\n"}
CLAIM = {"summary": "All done and every check passes.", "evidence": ["trust me"], "remaining_work": []}
BUILD_STEP = {"name": "build", "command": None, "role": "builder", "time_limit_seconds": 45}


def cabinet(roles=None):
    made = {"judge": ENTRY, "builder": BUILDER} if roles is None else roles
    return {
        "routing.json": json.dumps({"version": 1, "roles": made}).encode(),
        "roles/judge/what.md": b"judge\n",
        "roles/builder/what.md": b"build\n",
        "models/stand-in/words.md": b"words\n",
        "models/other-model/words.md": b"other words\n",
    }


def item(step=None):
    return {
        "schema": "item/1", "id": "greet", "request": "repo:owner/name#12", "sequence": 1, "parent": None, "ask": "Print a greeting.",
        "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": "support"},
        "may_see": [], "starting_facts": [], "steps": [step or BUILD_STEP], "cases": [],
        "checks": [{"name": "check", "command": ["/usr/bin/true"], "time_limit_seconds": 60}],
        "inherits_checks_from": [], "earlier_observed": [], "outside": [], "additional_context": "",
    }  # fmt: skip


def ran(exit_code=0, sample="plain-ended-by-itself", statement=None, change_place=False):
    return dict(sample=sample, mode="record", exit_code=exit_code, stdout="", stderr="", statement=statement, change_place=change_place)


def built(statement=CLAIM, exit_code=0):
    return ran(exit_code, "statement_in_closing_call-ended-by-itself", statement, change_place=True)


def judged(verdict="pass"):
    return ran(sample="statement_in_notice-ended-by-itself", statement={"verdict": verdict, "reasons": []})


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()

    def make(self, scenario, document=None, files=None):
        folder = self.base / f"world{len(list(self.base.glob('world*')))}"
        folder.mkdir()
        data = json.dumps(item() if document is None else document).encode()
        self.fixture = harness.make_pick_fixture(
            folder, data, cabinet() if files is None else files, SUPPORT, scenario, {"PATH": os.environ["PATH"]}
        )
        (folder / "fixture").mkdir()
        (folder / "fixture/file.txt").write_text("one\n")

    def command(self):
        return harness.run_pick_command(self.fixture, ["pick", str(self.fixture.item)])

    def runs_made(self):
        count = self.fixture.state / "shuttle-run-count"
        return int(count.read_text()) if count.exists() else 0

    def outcome(self, exit_code, ending):
        """The outcome the command committed, after checking its exit and ending."""
        done = self.command()
        self.assertEqual(done.exit, exit_code, done.stderr)
        outcome = json.loads((self.fixture.ledger / done.stdout.strip()).read_text(encoding="utf-8"))
        self.assertEqual(outcome["ending"], ending)
        return outcome

    def request(self, run):
        run_id = run["request_id"]
        pick_id = run_id.rsplit("-", 1)[0]
        return json.loads((self.fixture.state / "bulk" / pick_id / run_id / "documents" / f"{run_id}.json").read_text(encoding="utf-8"))


class RoleSteps(Base):
    def test_pick_builder_command_the_check_sees_the_builders_commit_and_the_judge_runs_once(self):
        self.make([built(), ran(), judged()])
        outcome = self.outcome(0, "pass")
        build, check, judge = outcome["runs"]
        self.assertEqual(self.runs_made(), 3)
        self.assertEqual([run["phase"] for run in outcome["runs"]], ["step", "check", "judge"])
        self.assertEqual((build["by"], build["role"], build["claimed"]), ("role", "builder", CLAIM))
        self.assertNotEqual(build["observed"]["commit_after"], build["observed"]["commit_before"])
        self.assertEqual(check["observed"]["place_made_from"], build["observed"]["commit_after"])
        self.assertEqual(check["observed"]["place_from"], "previous_run")

        request = self.request(build)
        self.assertEqual(build["sent"]["instruction_sha256"], hashlib.sha256(request["instruction"].encode()).hexdigest())
        self.assertIn("Ask: Print a greeting.", request["instruction"].splitlines())
        self.assertEqual(
            sorted(reference["file"] for reference in build["sent"]["references"]),
            ["models/other-model/words.md", "roles/builder/what.md"],
        )
        self.assertEqual(
            {reference["sha256"] for reference in build["sent"]["references"]},
            {hashlib.sha256(data).hexdigest() for data in (b"build\n", b"other words\n")},
        )
        self.assertIs(build["observed"]["reference_hashes_match"], True)
        self.assertEqual(build["sent"]["routed_to"], {"vendor": "v", "model": "other-model", "effort": "none"})
        self.assertEqual((request["changes_to_place"], request["time_limit_seconds"]), ("allowed", 45))
        self.assertEqual(request["executor"]["settings"]["arguments"], [str(self.fixture.support / "builder.py")])
        self.assertEqual(self.request(judge)["changes_to_place"], "not")

    def test_pick_builder_command_each_role_request_starts_the_executing_interpreter(self):
        """Pins behaviour that was already there. It can only fail where the tests run on another interpreter than the
        one a wrong request would name."""
        self.make([built(), ran(), judged()])
        build, _, judge = self.outcome(0, "pass")["runs"]
        for run in (build, judge):
            self.assertEqual(self.request(run)["executor"]["settings"]["command"], sys.executable)

    def test_pick_builder_command_a_claim_of_completion_does_not_meet_a_failing_check(self):
        self.make([built(), ran(1), judged()])
        outcome = self.outcome(1, "ejected")
        self.assertEqual(outcome["ejected_because"], "pass_over_failed_check")
        self.assertEqual([(check["exit_code"], check["met"]) for check in outcome["checks"]], [(1, False)])
        self.assertEqual(outcome["runs"][0]["observed"]["exit_code"], 0)
        self.assertEqual(outcome["runs"][0]["claimed"], CLAIM)

    def test_pick_builder_command_a_nonzero_role_step_ends_step_failed_whatever_it_claims(self):
        self.make([built(exit_code=3)])
        outcome = self.outcome(1, "step_failed")
        self.assertEqual(self.runs_made(), 1)
        self.assertEqual(outcome["stopped_at"], outcome["runs"][0]["request_id"])
        self.assertEqual(outcome["runs"][0]["claimed"], CLAIM)

    def test_pick_builder_command_a_role_step_with_no_statement_goes_on(self):
        self.make([built(statement=None), ran(), judged()])
        outcome = self.outcome(0, "pass")
        self.assertIsNone(outcome["runs"][0]["claimed"])

    def test_pick_builder_command_a_long_claim_is_not_copied_and_the_outcome_is_committed(self):
        claim = {**CLAIM, "summary": "x" * 17000}
        self.make([built(claim), ran(), judged()])
        build = self.outcome(0, "pass")["runs"][0]
        self.assertEqual(list(build["claimed"]), ["not_copied"])
        self.assertTrue(build["claimed"]["not_copied"].endswith("characters; the statement file holds it"))
        kept = self.fixture.state / "bulk" / build["request_id"].rsplit("-", 1)[0] / build["observed"]["statement_file"]["path"]
        self.assertEqual(json.loads(kept.read_text(encoding="utf-8")), claim)


    def test_pick_builder_command_a_claim_with_a_lone_surrogate_does_not_lose_the_outcome(self):
        self.make([built({**CLAIM, "summary": "done \ud800"}), ran(), judged()])
        build = self.outcome(0, "pass")["runs"][0]
        self.assertEqual(build["claimed"], {"not_copied": "text that cannot be written as UTF-8; the statement file holds it"})
        self.assertIsNotNone(build["observed"]["statement_file"])


class Admission(Base):
    def refused(self, words, document=None, files=None):
        self.make([], document, files)
        done = self.command()
        self.assertEqual((done.exit, done.stdout), (3, ""), done.stderr)
        self.assertIn(words, done.stderr)
        self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        self.assertFalse(self.fixture.ledger.exists())
        self.assertEqual(self.runs_made(), 0)

    def test_pick_builder_command_a_role_with_no_route_is_refused(self):
        self.refused("has no entry for the role builder", files=cabinet({"judge": ENTRY}))

    def test_pick_builder_command_a_role_with_an_unsupported_adapter_is_refused(self):
        self.refused("the adapter of builder must be", files=cabinet({"judge": ENTRY, "builder": {**BUILDER, "adapter": "other"}}))

    def test_pick_builder_command_a_role_with_no_folder_is_refused(self):
        files = {name: data for name, data in cabinet().items() if not name.startswith("roles/builder/")}
        self.refused("roles/builder is missing", files=files)

    def test_pick_builder_command_a_step_naming_the_judge_is_refused(self):
        self.refused("may not name the role judge", item({**BUILD_STEP, "role": "judge"}))

    def test_pick_builder_command_a_step_the_item_shape_refuses_stays_refused(self):
        """Pins behaviour that was already there: the item's shape refuses these before any role rule."""
        rows = {
            "command and role": {**BUILD_STEP, "command": ["/usr/bin/true"]},
            "neither": {**BUILD_STEP, "role": None},
            "bad role name": {**BUILD_STEP, "role": "../builder"},
        }
        for what, step in rows.items():
            with self.subTest(what):
                self.refused("does not fit item/1", item(step))


if __name__ == "__main__":
    unittest.main()
