"""Whole picks through a real Shuttle checkout's command driver, on stand-in scripts: no model and no vendor's tool.

Opt-in: with `SHUTTLE_CHECKOUT` unset or empty both tests skip (docs/checks.md, "Rehearsal against Shuttle"). With it set,
a host or checkout that cannot serve fails the test before any fixture is made. Each pick has its own ledger, state
folder and cabinet in the test's temporary folder; Shuttle's run areas are its own and are left alone.

Both tests pin behaviour that was already there.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests/by_value"))

import pick_harness as harness  # noqa: E402
import pick_rehearsal as rehearsal  # noqa: E402

from treadle.core import ledger  # noqa: E402

STAND_INS = ROOT / "tests/data/pick-stand-ins"
CLAIM = {"summary": "built.txt is written.", "evidence": ["built.txt"], "remaining_work": []}
ENTRY = {"adapter": "stand-in", "vendor": "none", "model": "stand-in", "effort": "none", "time_limit_seconds": 60}

FACT = {"name": "echo", "command": ["/usr/bin/echo", "ready"], "expect": {"exit_code": 0, "stdout": "ready\n"}, "time_limit_seconds": 60}
COMMAND_STEP = {"name": "build", "command": ["/usr/bin/touch", "built.txt"], "role": None, "time_limit_seconds": 60}
ROLE_STEP = {"name": "build", "command": None, "role": "builder", "time_limit_seconds": 60}
CHECK = {"name": "check", "command": ["/usr/bin/test", "-f", "built.txt"], "time_limit_seconds": 60}


def item(step):
    return {
        "schema": "item/1", "id": "rehearsal", "request": "repo:owner/name#1", "sequence": 1, "parent": None, "ask": "Write built.txt.",
        "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": "support"},
        "may_see": [], "starting_facts": [FACT], "steps": [step], "cases": [], "checks": [CHECK],
        "inherits_checks_from": [], "earlier_observed": [], "outside": [], "additional_context": "",
    }  # fmt: skip


def cabinet():
    routes = {role: {**ENTRY, "script": f"{role}.py"} for role in ("builder", "judge")}
    return {
        "routing.json": json.dumps({"version": 1, "roles": routes}).encode(),
        "roles/builder/what.md": b"Build what is asked.\n",
        "roles/judge/what.md": b"Judge what was built.\n",
        "models/stand-in/words.md": b"A script plays the model.\n",
    }


def support():
    builder = {"statement": CLAIM, "exit_code": 0, "write_marker": True}
    judge = {"statement": {"verdict": "pass", "reasons": []}, "exit_code": 0}
    return {
        "builder.py": (STAND_INS / "builder.py").read_bytes(),
        "judge.py": (STAND_INS / "judge.py").read_bytes(),
        "builder-steering.json": json.dumps(builder).encode(),
        "judge-steering.json": json.dumps(judge).encode(),
    }


class Rehearsal(unittest.TestCase):
    def pick(self, step):
        """Run one pick of an item with this step; assert it passed and every request was the command driver's.

        Returns the outcome, the request documents' kinds, what each request starts and the fixture."""
        checkout = os.environ.get(rehearsal.SETTING)
        environ = rehearsal.rehearsal_environment(ledger.git_environment(os.environ, os.devnull))
        answer, reason = rehearsal.check_rehearsal_setup(rehearsal.gather_facts(checkout, environ))
        if answer == rehearsal.SKIP:
            self.skipTest(reason)
        if answer != rehearsal.RUN:
            self.fail(reason)

        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base = Path(scratch.name).resolve()
        fixture = harness.make_pick_fixture(base, json.dumps(item(step)).encode(), cabinet(), support(), [], environ)
        (base / "fixture").mkdir()
        (base / "fixture/file.txt").write_text("one\n")
        fixture.environ["TREADLE_SHUTTLE"] = checkout

        done = harness.run_pick_command(fixture, ["pick", str(fixture.item)])
        printed = done.stdout.strip()
        self.assertTrue(printed, done.stderr)
        outcome = json.loads((fixture.ledger / printed).read_text(encoding="utf-8"))
        seen = json.dumps([[run["phase"], run["observed"]["ending"], run["observed"]["reason"]] for run in outcome["runs"]])
        self.assertEqual((done.exit, outcome["ending"]), (0, "pass"), f"{done.stderr}{seen}")
        self.assertEqual([run["phase"] for run in outcome["runs"]], ["fact", "step", "check", "judge"])
        self.assertEqual([(check["exit_code"], check["met"]) for check in outcome["checks"]], [(0, True)])
        self.assertEqual(outcome["judge"]["verdict"], "pass")

        requests = []
        for run in outcome["runs"]:
            run_id = run["request_id"]
            document = fixture.state / "bulk" / run_id.rsplit("-", 1)[0] / run_id / "documents" / f"{run_id}.json"
            requests.append(json.loads(document.read_text(encoding="utf-8")))
        # Shuttle starts a vendor's tool only for that vendor's driver, so this is also "none was started".
        self.assertEqual([request["executor"]["name"] for request in requests], ["command"] * 4)
        kinds = [request["kind"] for request in requests]
        starts = [(request["executor"]["settings"]["command"], request["executor"]["settings"]["arguments"]) for request in requests]
        return outcome, kinds, starts, fixture

    def test_a_command_step_pick(self):
        _, kinds, starts, fixture = self.pick(COMMAND_STEP)
        self.assertEqual(kinds, ["plain", "plain", "plain", "statement_in_notice"])
        self.assertEqual(
            starts,
            [
                ("/usr/bin/echo", ["ready"]),
                ("/usr/bin/touch", ["built.txt"]),
                ("/usr/bin/test", ["-f", "built.txt"]),
                (sys.executable, [str(fixture.support / "judge.py")]),
            ],
        )

    def test_a_role_step_pick(self):
        outcome, kinds, starts, fixture = self.pick(ROLE_STEP)
        self.assertEqual(kinds, ["plain", "statement_in_closing_call", "plain", "statement_in_notice"])
        self.assertEqual(
            starts,
            [
                ("/usr/bin/echo", ["ready"]),
                (sys.executable, [str(fixture.support / "builder.py")]),
                ("/usr/bin/test", ["-f", "built.txt"]),
                (sys.executable, [str(fixture.support / "judge.py")]),
            ],
        )
        build = outcome["runs"][1]
        self.assertEqual(build["claimed"], CLAIM)
        self.assertEqual(build["observed"]["files_added"], 1)
        self.assertIs(build["observed"]["reference_hashes_match"], True)


if __name__ == "__main__":
    unittest.main()
