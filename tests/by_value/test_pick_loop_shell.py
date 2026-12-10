"""The pick command's loop, in the test's own process: the real item, ledger, state folder and git, against the stand-in
Shuttle. No box, no model, no network and no real ledger: each test makes its ledger in its own temporary folder.

The stand-in's scenario variable goes in `os.environ`, which is the environment Treadle hands Shuttle.
`pick_admission.treadle_checkout` is replaced to name the fixture's Treadle checkout. A test that needs a record the
stand-in cannot write, or a failure nothing on disk gives, replaces one function and says which.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/by_value"))

import pick_harness as harness  # noqa: E402

from treadle.core import ledger as ledger_core  # noqa: E402
from treadle.core import pick, pick_checkpoint, pick_inventory, place, schema as schema_core  # noqa: E402
from treadle.shell import pick_admission, pick_command as shell, schema  # noqa: E402
from treadle.shell import pick_inventory as inventory_shell, pick_reach, pick_routing  # noqa: E402
from treadle.shell.ledger import Ledger, Settings, WriteFailed  # noqa: E402

LINE = "repo:owner/name#12"
ENTRY = {"adapter": "stand-in", "script": "judge.py", "vendor": "v", "model": "stand-in", "effort": "none", "time_limit_seconds": 60}
CABINET = {
    "routing.json": json.dumps({"version": 1, "roles": {"judge": ENTRY}}).encode(),
    "roles/judge/what.md": b"judge\n",
    "models/stand-in/words.md": b"words\n",
}
SUPPORT = {"judge.py": b"print('judge')\n"}
PICK = "greet-aaaaaaaa"
OUTCOME_PATH = f"picks/{PICK}/outcome.json"
FOUR_CALLS = ["fact", "step", "check", "judge"]


def run_id(ordinal, pick_id=PICK):
    return f"{pick_id}-r{ordinal}"


def item(expected_stdout=None, repository=None):
    given = {"fixture": None if repository else "fixture", "repository": repository, "outcome": None, "support": "support"}
    return {
        "schema": "item/1", "id": "greet", "request": LINE, "sequence": 1, "parent": None, "ask": "Print a greeting.",
        "place": given, "may_see": [],
        "starting_facts": [
            {"name": "fact", "command": ["/usr/bin/true"], "expect": {"exit_code": 0, "stdout": expected_stdout}, "time_limit_seconds": 60}
        ],
        "steps": [{"name": "step", "command": ["/usr/bin/true"], "role": None, "time_limit_seconds": 60}],
        "cases": [], "checks": [{"name": "check", "command": ["/usr/bin/true"], "time_limit_seconds": 60}],
        "inherits_checks_from": [], "earlier_observed": [], "outside": [], "additional_context": "",
    }  # fmt: skip


def ran(exit_code=0, sample="plain-ended-by-itself", mode="record", stdout="", stderr="", statement=None, change_place=False):
    return dict(sample=sample, mode=mode, exit_code=exit_code, stdout=stdout, stderr=stderr, statement=statement, change_place=change_place)


def judged(verdict="pass", reasons=(), **more):
    statement = None if verdict is None else {"verdict": verdict, "reasons": list(reasons)}
    return ran(sample="statement_in_notice-ended-by-itself", statement=statement, **more)


def four(fact=None, step=None, check=None, judge=None):
    return [fact or ran(), step or ran(), check or ran(), judge or judged()]


def git(folder, *args):
    return subprocess.run(
        ["git", *args], cwd=folder, env=ledger_core.git_environment(os.environ, os.devnull), check=True, capture_output=True, text=True
    ).stdout.strip()


def settled(count):
    """The state words of `count` runs that each have a running and a settled line."""
    return [("running", False), ("running", True)] * count


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()

    def make(self, scenario, document=None, cabinet=None):
        folder = self.base / "world"
        folder.mkdir()
        data = json.dumps(item() if document is None else document).encode()
        self.fixture = harness.make_pick_fixture(
            folder, data, {**CABINET, **(cabinet or {})}, SUPPORT, scenario, {"PATH": os.environ["PATH"]}
        )
        (folder / "fixture").mkdir()
        (folder / "fixture/file.txt").write_text("one\n")
        return self.fixture

    def run_main(self, suffix="aaaaaaaa", draw=None, errors=None):
        """(exit, stderr text, stdout text) of `main` run in this process."""
        errors, out = errors or io.StringIO(), io.StringIO()
        with (
            mock.patch.dict(os.environ, {harness.SCENARIO_SETTING: str(self.fixture.scenario)}),
            mock.patch.object(pick_admission, "treadle_checkout", return_value=str(self.fixture.treadle)),
            mock.patch.object(sys, "stderr", errors),
            mock.patch.object(sys, "stdout", out),
        ):
            code = shell.main(["pick", str(self.fixture.item)], self.fixture.environ, draw_suffix=draw or (lambda: suffix))
        return code, errors.getvalue(), out.getvalue()

    # What was left behind

    def lines(self, pick_id=PICK):
        opened = Ledger.open(Settings.from_environment(self.fixture.environ), worked_on=[], checkout=self.fixture.treadle)
        return opened.lines(pick_id)

    def states(self, pick_id=PICK):
        return [(line["state"], line.get("settled")) for line in self.lines(pick_id)]

    def outcome(self, pick_id=PICK):
        """The committed outcome, or None."""
        if not git(self.fixture.ledger, "ls-tree", "--name-only", "HEAD", f"picks/{pick_id}/outcome.json"):
            return None
        return json.loads(git(self.fixture.ledger, "show", f"HEAD:picks/{pick_id}/outcome.json"))

    def runs_made(self):
        count = self.fixture.state / "shuttle-run-count"
        return int(count.read_text()) if count.exists() else 0

    def bulk(self, ordinal):
        return self.fixture.state / "bulk" / PICK / run_id(ordinal)

    def places(self):
        folder = self.fixture.state / "places"
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def assertEnded(self, got, ending, runs, because=None, unsettled=False):
        """The command printed the outcome's path, and the committed lines and outcome are those of `runs` calls ending so."""
        code, errors, out = got
        self.assertEqual((code, out), (0 if ending == "pass" else 1, f"{OUTCOME_PATH}\n"), errors)
        expected = [("started", None), *settled(runs)]
        if unsettled:
            expected.pop()
        self.assertEqual(self.states(), [*expected, ("ended", None)])
        outcome = self.outcome()
        self.assertEqual(schema_core.judge(outcome, schema.load_schema("outcome/1")), [])
        self.assertEqual((outcome["ending"], outcome["ejected_because"]), (ending, because))
        self.assertEqual([entry["phase"] for entry in outcome["runs"]], FOUR_CALLS[:runs])
        self.assertEqual(self.runs_made(), runs)
        return outcome

    def assertLineFree(self):
        """A second start on the line is not refused as open: the lock was released."""

        def stub(admitted, session):
            raise RuntimeError("the second start was made")

        with mock.patch.object(shell, "run_started_pick", stub):
            code, errors, _ = self.run_main("cccccccc")
        self.assertEqual(code, 4)
        self.assertIn("the second start was made", errors)

    def assertStopped(self, got, states, runs, word):
        """Exit 4, one line naming `word`, no outcome, these committed lines, and the line is free again."""
        code, errors, out = got
        self.assertEqual(self.states(), [("started", None), *states], errors)
        self.assertEqual((code, out, self.runs_made()), (4, "", runs), errors)
        self.assertEqual(len(errors.splitlines()), 1, errors)
        self.assertIn(word, errors)
        self.assertIsNone(self.outcome())
        self.assertLineFree()

    def changed_verdict(self, ordinal, change):
        """Replace the call to Shuttle by one that applies `change` to the result of the run of this ordinal."""
        real = getattr(shell, "run_pick_call", None)
        self.assertIsNotNone(real)

        def doubled(call, *args, **kwargs):
            verdict = real(call, *args, **kwargs)
            if call.request_id == run_id(ordinal):
                change(verdict.result)
            return verdict

        return mock.patch.object(shell, "run_pick_call", doubled)

    def failing_commit(self, start_of_message):
        """Replace the ledger's git so that a commit whose message starts so fails; the list holds what was refused."""
        real = Ledger._git
        refused = []

        def git_that_fails(ledger, *args):
            if args[0] == "commit" and any(str(arg).startswith(start_of_message) for arg in args):
                refused.append(args)
                raise WriteFailed("the commit failed")
            return real(ledger, *args)

        return mock.patch.object(Ledger, "_git", git_that_fails), refused


class Endings(Base):
    def test_pick_loop_a_pass_runs_every_call_commits_the_outcome_and_leaves_no_place(self):
        self.make(four())
        outcome = self.assertEnded(self.run_main(), "pass", 4)
        self.assertEqual(outcome["stopped_at"], None)
        self.assertEqual(self.places(), [])

    def test_pick_loop_a_fix_verdict_ends_fix_with_a_linked_item(self):
        self.make(four(judge=judged("fix", ["not yet"])))
        outcome = self.assertEnded(self.run_main(), "fix", 4)
        self.assertEqual(outcome["linked_item"], {"id": "greet-f2", "link": "fix"})
        self.assertEqual(outcome["judge"]["reasons"], ["not yet"])

    def test_pick_loop_a_reshape_verdict_ends_reshape(self):
        self.make(four(judge=judged("reshape")))
        self.assertEnded(self.run_main(), "reshape", 4)

    def test_pick_loop_an_assumed_verdict_ejects(self):
        self.make(four(judge=judged("assumed")))
        self.assertEnded(self.run_main(), "ejected", 4, because="assumed")

    def test_pick_loop_a_cannot_rule_verdict_ejects(self):
        self.make(four(judge=judged("cannot_rule")))
        self.assertEnded(self.run_main(), "ejected", 4, because="cannot_rule")

    def test_pick_loop_a_pass_over_a_failed_check_ejects(self):
        self.make(four(check=ran(1)))
        outcome = self.assertEnded(self.run_main(), "ejected", 4, because="pass_over_failed_check")
        self.assertEqual([(check["exit_code"], check["met"]) for check in outcome["checks"]], [(1, False)])

    def test_pick_loop_a_judge_with_no_statement_ejects_with_no_verdict(self):
        self.make(four(judge=judged(None)))
        self.assertEnded(self.run_main(), "ejected", 4, because="no_verdict")

    def test_pick_loop_a_fact_with_another_exit_ends_facts_not_met(self):
        self.make(four(fact=ran(1)))
        self.assertEnded(self.run_main(), "facts_not_met", 1)

    def test_pick_loop_a_fact_with_other_output_ends_facts_not_met(self):
        self.make(four(fact=ran(stdout="no\n")), item(expected_stdout="yes\n"))
        self.assertEnded(self.run_main(), "facts_not_met", 1)

    def test_pick_loop_a_fact_with_the_expected_output_goes_on(self):
        self.make(four(fact=ran(stdout="yes\n")), item(expected_stdout="yes\n"))
        self.assertEnded(self.run_main(), "pass", 4)

    def test_pick_loop_a_failing_step_ends_step_failed(self):
        self.make(four(step=ran(1)))
        outcome = self.assertEnded(self.run_main(), "step_failed", 2)
        self.assertEqual(outcome["stopped_at"], run_id(2))

    def test_pick_loop_a_run_that_reached_its_time_limit_ends_stopped(self):
        self.make(four(step=ran(None, sample="time-limit")))
        self.assertEnded(self.run_main(), "stopped", 2)

    def test_pick_loop_a_run_with_no_record_ends_refused_and_leaves_its_place(self):
        self.make(four(step=ran(2, mode="no-record")))
        got = self.run_main()
        self.assertEnded(got, "refused", 2, unsettled=True)
        self.assertEqual(got[1], f"Place left: {run_id(2)} no_settlement\n")
        self.assertEqual(self.places(), [run_id(2)])

    def test_pick_loop_a_record_that_is_not_json_ends_record_refused(self):
        self.make(four(step=ran(mode="bad-json")))
        self.assertEnded(self.run_main(), "record_refused", 2, unsettled=True)

    def test_pick_loop_a_judge_with_no_record_ends_refused_with_no_verdict_written(self):
        self.make(four(judge=ran(2, mode="no-record")))
        outcome = self.assertEnded(self.run_main(), "refused", 4, unsettled=True)
        self.assertEqual((outcome["judge"]["verdict"], outcome["stopped_at"]), ("none", run_id(4)))

    def test_pick_loop_a_refused_closing_claim_ends_record_refused_and_settles_with_no_commit(self):
        self.make(four(step=ran(change_place=True)))

        def claim_another(result):
            result.commit_after = "f" * 40

        with self.changed_verdict(2, claim_another):
            got = self.run_main()
        self.assertEnded(got, "record_refused", 2)
        self.assertEqual([line["commits"] for line in self.lines() if line.get("settled")], [[], []])
        self.assertEqual(self.places(), [])


class WhatIsKept(Base):
    def test_pick_loop_a_later_broken_record_leaves_the_earlier_inventories_and_settled_lines(self):
        self.make(four(check=ran(mode="bad-json")))
        self.assertEnded(self.run_main(), "record_refused", 3, unsettled=True)
        pointers = [line["evidence"] for line in self.lines() if line.get("settled")]
        self.assertEqual([pointer["path"] for pointer in pointers], [f"{run_id(n)}/inventory.json" for n in (1, 2)])
        for number in (1, 2):
            self.assertTrue((self.bulk(number) / "inventory.json").is_file(), number)

    def test_pick_loop_a_changed_steps_kept_commit_is_where_the_next_place_is_made_from(self):
        self.make(four(step=ran(change_place=True)))
        outcome = self.assertEnded(self.run_main(), "pass", 4)
        observed = [entry["observed"] for entry in outcome["runs"]]
        closing = observed[1]["commit_after"]
        self.assertNotEqual(closing, observed[1]["commit_before"])
        self.assertEqual([seen["place_from"] for seen in observed], ["fixture", "previous_run", "previous_run", "previous_run"])
        self.assertEqual(observed[2]["place_made_from"], closing)
        self.assertEqual([line["commits"] for line in self.lines() if line.get("settled")], [[], [closing], [], []])

    def test_pick_loop_the_judge_is_told_the_checks_output_and_sent_cabinet_relative_references(self):
        self.make(four(check=ran(1, stderr="the check said so\n"), judge=judged("fix")))
        outcome = self.assertEnded(self.run_main(), "fix", 4)
        document = json.loads((self.bulk(4) / "documents" / f"{run_id(4)}.json").read_text())
        self.assertIn("- check: exit code 1\n    | the check said so\n", document["instruction"])
        sent = outcome["runs"][3]["sent"]
        self.assertEqual(sorted(ref["file"] for ref in sent["references"]), ["models/stand-in/words.md", "roles/judge/what.md"])
        self.assertEqual(sent["routed_to"], {"vendor": "v", "model": "stand-in", "effort": "none"})

    def test_pick_loop_no_request_document_names_an_environment(self):
        self.make(four())
        self.assertEnded(self.run_main(), "pass", 4)
        documents = [self.bulk(n) / "documents" / f"{run_id(n)}.json" for n in range(1, 5)]
        self.assertEqual(len([path for path in documents if path.is_file()]), 4)
        for path in documents:
            self.assertNotIn("environment", json.loads(path.read_text()), path.name)

    def test_pick_loop_each_run_is_shown_the_support_and_declared_folders_and_each_role_only_its_own_references(self):
        builder = {**ENTRY, "script": "builder.py", "model": "other-model"}
        cabinet = {
            "routing.json": json.dumps({"version": 1, "roles": {"judge": ENTRY, "builder": builder}}).encode(),
            "roles/builder/other.md": b"the builder's\n",
            "models/other-model/more.md": b"more\n",
        }
        document = {**item(), "may_see": ["extra"]}
        document["steps"] = [{"name": "step", "command": None, "role": "builder", "time_limit_seconds": 60}]
        step = ran(sample="statement_in_closing_call-ended-by-itself")
        self.make(four(step=step), document, cabinet)
        (self.fixture.support / "builder.py").write_bytes(b"print('builder')\n")
        (self.fixture.root / "extra").mkdir()
        self.assertEnded(self.run_main(), "pass", 4)
        requests = [json.loads((self.bulk(n) / "documents" / f"{run_id(n)}.json").read_text()) for n in range(1, 5)]
        shown = [str(self.fixture.support), str(self.fixture.root / "extra")]
        self.assertEqual([request.get("reach") for request in requests], [{"visible": shown}] * 4)
        self.assertEqual([requests[n].get("references") for n in (0, 2)], [None] * 2)

        def sent(request):
            return sorted(reference["path"] for reference in request["references"])

        inside = self.fixture.cabinet
        self.assertEqual(sent(requests[1]), [str(inside / "models/other-model/more.md"), str(inside / "roles/builder/other.md")])
        self.assertEqual(sent(requests[3]), [str(inside / "models/stand-in/words.md"), str(inside / "roles/judge/what.md")])
        for number in (2, 4):
            statement = str(self.bulk(number) / "documents" / f"{run_id(number)}.statement.json")
            self.assertEqual(requests[number - 1]["statement_location"], statement)
        for number, request in enumerate(requests, 1):
            self.assertEqual(request["records_location"], str(self.bulk(number) / "records"), number)
            self.assertEqual(request["place"], str(self.fixture.state / "places" / run_id(number)), number)

    def test_pick_loop_a_mapped_repository_is_fetched_from_its_local_checkout_only(self):
        source = self.base / "source"
        source.mkdir()
        (source / "file.txt").write_text("one\n")
        for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
            git(source, *args)
        commit = git(source, "rev-parse", "HEAD")
        mapping = json.dumps({"repo:owner/name": str(source)}).encode()
        self.make(four(), item(repository={"name": "repo:owner/name", "commit": commit}), {"repositories.json": mapping})
        with mock.patch.object(place, "remote_for", return_value=str(self.base / "no-such-remote")):
            outcome = self.assertEnded(self.run_main(), "pass", 4)
        first = outcome["runs"][0]["observed"]
        self.assertEqual((first["place_from"], first["place_made_from"]), ("repository", commit))


class Rechecks(Base):
    def test_pick_loop_shuttle_then_the_references_then_the_reach_are_checked_again_before_each_call(self):
        self.make(four())
        call, look = getattr(shell, "run_pick_call", None), getattr(shell, "look_at_checkout", None)
        self.assertIsNotNone(call)
        self.assertIsNotNone(look)
        seen = []

        def noting(word, real):
            def noted(*args, **kwargs):
                seen.append(word)
                return real(*args, **kwargs)

            return noted

        with (
            mock.patch.object(pick_routing, "recheck_references", noting("references", pick_routing.recheck_references)),
            mock.patch.object(pick_reach, "recheck_reach", noting("reach", pick_reach.recheck_reach)),
            mock.patch.object(shell, "run_pick_call", noting("call", call)),
            mock.patch.object(shell, "look_at_checkout", noting("shuttle", look)),
        ):
            self.assertEnded(self.run_main(), "pass", 4)
        self.assertEqual(seen, ["shuttle", "references", "reach", "call"] * 4)

    def commit_to_shuttle(self):
        (self.fixture.shuttle / "later.txt").write_text("later\n")
        git(self.fixture.shuttle, "add", "later.txt")
        git(self.fixture.shuttle, "commit", "-q", "-m", "later")

    def test_pick_loop_a_new_commit_in_shuttles_checkout_after_admission_stops_before_any_run(self):
        self.make(four())

        def draw():
            self.commit_to_shuttle()
            return "aaaaaaaa"

        self.assertStopped(self.run_main(draw=draw), [("running", False)], 0, "shuttle_moved")

    def test_pick_loop_shuttles_checkout_made_dirty_during_a_pick_stops_before_the_next_run(self):
        self.make(four())

        def dirty(result):
            (self.fixture.shuttle / "untracked.txt").write_text("x\n")

        with self.changed_verdict(1, dirty):
            got = self.run_main()
        (self.fixture.shuttle / "untracked.txt").unlink()  # a dirty checkout would refuse the second start at admission
        self.assertStopped(got, [*settled(1), ("running", False)], 1, "source_checkout_dirty")

    def test_pick_loop_a_reference_changed_after_admission_stops_before_the_judge_runs(self):
        self.make(four())

        def draw():
            (self.fixture.cabinet / "roles/judge/what.md").write_bytes(b"changed\n")
            return "aaaaaaaa"

        self.assertStopped(self.run_main(draw=draw), [*settled(3), ("running", False)], 3, "reference_changed")

    def test_pick_loop_a_support_folder_replaced_after_admission_stops_before_any_run(self):
        self.make(four())

        def draw():
            self.fixture.support.rename(self.fixture.root / "support-before")
            self.fixture.support.mkdir()
            (self.fixture.support / "judge.py").write_bytes(SUPPORT["judge.py"])
            return "aaaaaaaa"

        self.assertStopped(self.run_main(draw=draw), [("running", False)], 0, "reach_changed")


class Return(Base):
    @staticmethod
    def not_stopped(result):
        result.everything_stopped = False

    def test_pick_loop_a_continuing_verdict_with_no_proof_of_return_stops_with_the_running_line_kept(self):
        self.make(four())
        with self.changed_verdict(1, self.not_stopped):
            got = self.run_main()
        self.assertStopped(got, [("running", False)], 1, "return_not_proved")

    def test_pick_loop_an_ending_verdict_with_no_proof_of_return_commits_the_outcome_and_leaves_the_place(self):
        self.make(four())
        with self.changed_verdict(4, self.not_stopped):
            got = self.run_main()
        self.assertEnded(got, "pass", 4, unsettled=True)
        self.assertEqual(got[1], f"Place left: {run_id(4)} no_settlement\n")
        self.assertEqual(self.places(), [run_id(4)])

    def test_pick_loop_an_earlier_pick_left_running_is_reported_before_the_first_run(self):
        self.make([ran(), *four()])
        with self.changed_verdict(1, self.not_stopped):
            self.assertEqual(self.run_main()[0], 4)
        self.assertEqual(self.states(), [("started", None), ("running", False)])
        real = shell.run_pick_call
        errors = io.StringIO()

        def noted(*args, **kwargs):
            errors.write("a run\n")
            return real(*args, **kwargs)

        with mock.patch.object(shell, "run_pick_call", noted):
            code, text, _ = self.run_main("bbbbbbbb", errors=errors)
        self.assertEqual(code, 0, text)
        said = text.splitlines()
        self.assertEqual(said[0], f"Abandoned pick: {PICK}")
        self.assertTrue(said[1].startswith(f"Place left: {run_id(1)} "), text)
        self.assertEqual(said[2:], ["a run"] * 4)


class LocalFailures(Base):
    def test_pick_loop_a_runs_bulk_folder_already_there_stops_and_is_left_as_it_is(self):
        self.make(four())
        self.bulk(1).mkdir(parents=True)
        (self.bulk(1) / "kept").write_text("theirs\n")
        self.assertStopped(self.run_main(), [("running", False)], 0, "FileExistsError")
        self.assertEqual([path.name for path in self.bulk(1).iterdir()], ["kept"])
        self.assertEqual((self.bulk(1) / "kept").read_text(), "theirs\n")

    def test_pick_loop_a_running_line_whose_commit_fails_stops_before_any_run(self):
        self.make(four())
        patch, refused = self.failing_commit("run ")
        with patch:
            code, errors, out = self.run_main()
        self.assertEqual(len(refused), 1, errors)
        self.assertEqual((code, out, self.runs_made(), self.states()), (4, "", 0, [("started", None)]), errors)
        self.assertIn("the commit failed", errors)
        self.assertIsNone(self.outcome())
        self.assertLineFree()

    def test_pick_loop_a_refused_running_line_stops_before_any_run(self):
        self.make(four())
        refusal = ledger_core.Refusal(ledger_core.WRITE, pick_checkpoint.RUNNING_OUT_OF_ORDER, "not now")
        with mock.patch.object(pick_checkpoint, "running_line", return_value=refusal):
            got = self.run_main()
        self.assertStopped(got, [], 0, f"{ledger_core.WRITE}: not now")

    def test_pick_loop_a_final_commit_that_fails_leaves_no_outcome(self):
        self.make(four())
        patch, refused = self.failing_commit("end ")
        with patch:
            code, errors, out = self.run_main()
        self.assertEqual(self.states(), [("started", None), *settled(4)], errors)
        self.assertEqual((code, out, len(refused)), (4, "", 1), errors)
        self.assertIsNone(self.outcome())
        self.assertLineFree()

    def test_pick_loop_an_outcome_over_the_documents_size_limit_is_cut_and_committed(self):
        self.make(four(judge=judged("fix", ["x" * 14000] * 40)))
        self.assertEnded(self.run_main(), "fix", 4)
        self.assertEqual(self.outcome()["judge"]["reasons"], ["not_copied: the outcome is full; 40 reasons; the statement file holds them"])

    def test_pick_loop_an_outcome_that_does_not_fit_its_shape_stops(self):
        self.make(four())
        with mock.patch.object(pick, "assemble_outcome", return_value={"schema": "outcome/1"}):
            got = self.run_main()
        self.assertStopped(got, settled(4), 4, "outcome_not_in_shape")

    def test_pick_loop_an_inventory_that_cannot_be_kept_stops_with_no_settled_line(self):
        self.make(four())
        refusal = pick_inventory.Refusal(pick_inventory.INVENTORY_NOT_WRITTEN, "no room")
        with mock.patch.object(inventory_shell, "write_inventory", return_value=refusal):
            got = self.run_main()
        self.assertStopped(got, [("running", False)], 1, "inventory_not_written")


if __name__ == "__main__":
    unittest.main()
