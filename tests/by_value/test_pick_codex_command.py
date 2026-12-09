"""The public `pick` command with roles routed to the codex adapter, run as a process against the stand-in Shuttle,
which starts no program and no model: the real item, state folder and git, and a ledger each test makes in its own
temporary folder. No codex, no real Shuttle, no network.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pick_builder_command as builder_tests  # noqa: E402

JUDGE = {"adapter": "codex", "vendor": "v", "model": "stand-in", "executor_model": "gpt-5.1", "effort": "high", "time_limit_seconds": 60}
BUILDER = {**JUDGE, "model": "other-model", "executor_model": "gpt-5.1-mini", "effort": "low"}
NETWORKLESS = {"name": "codex", "settings": {"model": "gpt-5.1-mini", "effort": "low"}}


class Codex(builder_tests.Base):
    def made(self, roles, document=None):
        built, ran, judged = builder_tests.built(), builder_tests.ran(), builder_tests.judged()
        self.make([built, ran, judged], document, builder_tests.cabinet(roles))
        outcome = self.outcome(0, "pass")
        self.assertEqual(self.runs_made(), 3)
        return outcome, [self.request(run) for run in outcome["runs"]]

    def test_pick_codex_command_builder_and_judge_on_codex_around_a_command_check(self):
        outcome, (build, check, judge) = self.made({"judge": JUDGE, "builder": BUILDER})
        self.assertEqual((build["executor"], build["network"], build["changes_to_place"]), (NETWORKLESS, "off", "allowed"))
        self.assertEqual(judge["executor"], {"name": "codex", "settings": {"model": "gpt-5.1", "effort": "high"}})
        self.assertEqual((judge["network"], judge["changes_to_place"]), ("off", "not"))
        self.assertEqual(check["executor"]["name"], "command")
        self.assertNotIn("network", check)
        self.assertEqual(build["reach"], {"visible": [str(self.fixture.support)]})
        run = outcome["runs"][0]
        self.assertEqual(run["sent"]["routed_to"], {"vendor": "v", "model": "other-model", "effort": "low"})
        self.assertEqual(run["claimed"], builder_tests.CLAIM)
        self.assertEqual(outcome["runs"][1]["observed"]["place_made_from"], run["observed"]["commit_after"])

    def test_pick_codex_command_a_codex_only_cabinet_with_no_support_folder_still_runs_the_check(self):
        document = builder_tests.item()
        document["place"]["support"] = None
        _, requests = self.made({"judge": JUDGE, "builder": BUILDER}, document)
        self.assertEqual([request["executor"]["name"] for request in requests], ["codex", "command", "codex"])
        self.assertEqual([request.get("reach") for request in requests], [None, None, None])

    def test_pick_codex_command_each_role_takes_its_own_entry(self):
        for what, roles, names in (
            ("codex builder", {"judge": builder_tests.ENTRY, "builder": BUILDER}, ["codex", "command", "command"]),
            ("codex judge", {"judge": JUDGE, "builder": builder_tests.BUILDER}, ["command", "command", "codex"]),
        ):
            with self.subTest(what):
                _, requests = self.made(roles)
                self.assertEqual([request["executor"]["name"] for request in requests], names)
                self.assertEqual(["network" in request for request in requests], [name == "codex" for name in names])


class Refused(builder_tests.Base):
    refused = builder_tests.Admission.refused

    def test_pick_codex_command_a_codex_entry_with_a_script_is_refused(self):
        """Pins behaviour that was already there."""
        files = builder_tests.cabinet({"judge": JUDGE, "builder": {**BUILDER, "script": "builder.py"}})
        self.refused("must have exactly these fields", files=files)

    def test_pick_codex_command_a_support_placeholder_with_no_support_folder_is_refused_before_a_run(self):
        document = builder_tests.item()
        document["place"]["support"] = None
        document["checks"][0]["command"] = ["/usr/bin/test", "-d", "{support}"]
        files = builder_tests.cabinet({"judge": JUDGE, "builder": BUILDER})
        self.refused("name one in place.support", document, files)

    def test_pick_codex_command_a_bad_effort_is_refused(self):
        files = builder_tests.cabinet({"judge": JUDGE, "builder": {**BUILDER, "effort": "Low"}})
        self.refused("has a bad value: effort", files=files)


if __name__ == "__main__":
    unittest.main()
