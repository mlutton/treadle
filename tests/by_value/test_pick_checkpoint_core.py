"""The checkpoint lines' decisions, by value: no folder made, no process started."""

import json
import unittest
from pathlib import Path
from unittest import mock

from treadle.core import ledger as ledger_core
from treadle.core import pick_checkpoint as core

C1 = "1" * 40
STARTED = {"state": "started", "seq": 1}


def evidence(request_id, name="inventory.json"):
    return {"path": f"{request_id}/{name}", "sha256": "a" * 64}


def running(request_id, phase="step", settled=False, ev=None, commits=()):
    return {"state": "running", "phase": phase, "request_id": request_id, "settled": settled,
            "evidence": ev, "commits": list(commits)}


def code(result):
    return (result.kind, result.code) if isinstance(result, ledger_core.Refusal) else result


class PhaseTests(unittest.TestCase):
    def test_pick_checkpoint_the_phases_are_the_ones_the_outcome_shape_lists(self):
        shape = json.loads((Path(__file__).resolve().parents[2] / "treadle" / "data" / "outcome-1.json").read_text())

        def phase_words(node):
            if isinstance(node, dict):
                if node.get("name") == "phase" and node.get("kind") == "word":
                    yield tuple(node["words"])
                for value in node.values():
                    yield from phase_words(value)
            elif isinstance(node, list):
                for value in node:
                    yield from phase_words(value)

        self.assertEqual(set(phase_words(shape)), {core.PHASES})


class RunningLineTests(unittest.TestCase):
    def test_pick_checkpoint_the_first_running_line_follows_started(self):
        line = core.running_line([STARTED], "fact", "run-1")
        self.assertEqual(line, {"phase": "fact", "request_id": "run-1", "settled": False, "evidence": None, "commits": []})
        self.assertNotIn("state", line)

    def test_pick_checkpoint_every_phase_is_accepted_and_no_other(self):
        for phase in ("fact", "step", "check", "judge"):
            self.assertIsInstance(core.running_line([STARTED], phase, "r"), dict)
        for phase in ("Fact", "steps", "", None, 3, ["step"]):
            with self.subTest(phase=phase):
                self.assertEqual(code(core.running_line([STARTED], phase, "r")), ("form", "invalid_phase"))

    def test_pick_checkpoint_a_run_after_a_settled_run_of_another_id_may_begin(self):
        previous = [STARTED, running("run-1", settled=True)]
        self.assertEqual(core.running_line(previous, "check", "run-2")["request_id"], "run-2")

    def test_pick_checkpoint_a_bad_request_id_is_refused(self):
        for value in ("", "-a", "A", "a_b", "x" * 65, None, 7, ["a"]):
            with self.subTest(value=value):
                self.assertEqual(code(core.running_line([STARTED], "step", value)), ("form", "invalid_request_id"))

    def test_pick_checkpoint_a_run_may_not_begin_after_anything_else(self):
        cases = {
            "unsettled run": [STARTED, running("run-1")],
            "same id after its settlement": [STARTED, running("run-1", settled=True)],
            "ended": [STARTED, {"state": "ended", "ending": "pass", "at": "t"}],
            "abandoned": [STARTED, {"state": "abandoned"}],
            "no lines": [],
            "not a list": None,
            "line not an object": ["started"],
            "settled flag not a boolean": [STARTED, running("run-1", settled="true")],
        }
        for name, previous in cases.items():
            request_id = "run-1" if name == "same id after its settlement" else "run-2"
            with self.subTest(name=name):
                self.assertEqual(code(core.running_line(previous, "step", request_id)), ("write", "running_out_of_order"))

    def test_pick_checkpoint_a_line_over_the_ledger_limit_is_refused(self):
        self.assertIsInstance(core.running_line([STARTED], "step", "r"), dict)
        with mock.patch.object(ledger_core, "MAX_LINE_BYTES", 20):
            self.assertEqual(code(core.running_line([STARTED], "step", "r")), ("form", "line_too_big"))


class SettledLineTests(unittest.TestCase):
    def previous(self, phase="step", request_id="run-1"):
        return [STARTED, running(request_id, phase=phase)]

    def settle(self, **over):
        args = dict(previous=self.previous(), phase="step", request_id="run-1", evidence=evidence("run-1"),
                    closing=C1, changed=True, returned=True)
        args.update(over)
        return core.settled_line(**args)

    def test_pick_checkpoint_a_returned_run_that_changed_the_place_settles_with_its_commit(self):
        line = self.settle()
        self.assertEqual(line, {"phase": "step", "request_id": "run-1", "settled": True,
                                "evidence": evidence("run-1"), "commits": [C1]})
        self.assertNotIn("state", line)

    def test_pick_checkpoint_no_verified_closing_commit_adds_no_entry(self):
        self.assertEqual(self.settle(closing=None)["commits"], [])

    def test_pick_checkpoint_a_place_that_did_not_change_adds_no_entry(self):
        self.assertEqual(self.settle(changed=False)["commits"], [])

    def test_pick_checkpoint_an_absent_record_still_settles_with_null_evidence(self):
        line = self.settle(evidence=None, closing=None, changed=False)
        self.assertEqual((line["settled"], line["evidence"], line["commits"]), (True, None, []))

    def test_pick_checkpoint_a_run_whose_return_is_not_established_stays_unsettled(self):
        self.assertIsNone(self.settle(returned=False))

    def test_pick_checkpoint_an_unmatched_latest_line_refuses_the_settlement(self):
        cases = {
            "other request id": dict(previous=self.previous(request_id="run-2")),
            "other phase": dict(previous=self.previous(phase="check")),
            "already settled": dict(previous=[STARTED, running("run-1", settled=True)]),
            "only started": dict(previous=[STARTED]),
            "empty": dict(previous=[]),
            "not a list": dict(previous=None),
            "ended": dict(previous=[STARTED, {"state": "ended", "ending": "pass", "at": "t"}]),
        }
        for name, over in cases.items():
            with self.subTest(name=name):
                self.assertEqual(code(self.settle(**over)), ("write", "settlement_mismatch"))
                # an unreturned run on a mismatched ledger is still refused, not skipped
                self.assertEqual(code(self.settle(returned=False, **over)), ("write", "settlement_mismatch"))

    def test_pick_checkpoint_an_earlier_unsettled_line_does_not_stand_for_the_latest(self):
        previous = [STARTED, running("run-1"), running("run-2", phase="check", settled=True)]
        self.assertEqual(code(self.settle(previous=previous)), ("write", "settlement_mismatch"))

    def test_pick_checkpoint_a_bad_phase_or_request_id_is_refused(self):
        self.assertEqual(code(self.settle(phase="steps")), ("form", "invalid_phase"))
        self.assertEqual(code(self.settle(request_id="Run")), ("form", "invalid_request_id"))

    def test_pick_checkpoint_a_bad_evidence_pointer_is_refused(self):
        bad = [
            "run-1/inventory.json",
            {"path": "run-1/inventory.json"},
            {"path": "run-1/inventory.json", "sha256": "a" * 64, "extra": 1},
            {"path": "run-1/inventory.json", "sha256": "A" * 64},
            {"path": "run-1/inventory.json", "sha256": "a" * 63},
            {"path": "run-1/inventory.json", "sha256": 7},
            {"path": 7, "sha256": "a" * 64},
            {"path": "run-2/inventory.json", "sha256": "a" * 64},
            {"path": "inventory.json", "sha256": "a" * 64},
            {"path": "/run-1/inventory.json", "sha256": "a" * 64},
            {"path": "run-1/../inventory.json", "sha256": "a" * 64},
            {"path": "run-1/./inventory.json", "sha256": "a" * 64},
            {"path": "run-1//inventory.json", "sha256": "a" * 64},
            {"path": "run-1/in ventory.json", "sha256": "a" * 64},
            {"path": "/".join(["run-1"] + ["d"] * 10), "sha256": "a" * 64},
        ]
        for value in bad:
            with self.subTest(value=value):
                self.assertEqual(code(self.settle(evidence=value)), ("form", "invalid_evidence"))

    def test_pick_checkpoint_a_bad_commit_is_refused_whether_or_not_it_would_be_used(self):
        for value in ("", "abc", "A" * 40, "1" * 39, "1" * 41, 7, [C1]):
            for changed in (True, False):
                with self.subTest(value=value, changed=changed):
                    self.assertEqual(code(self.settle(closing=value, changed=changed)), ("form", "invalid_commit"))

    def test_pick_checkpoint_changed_and_returned_must_be_booleans(self):
        for value in (1, 0, "true", None):
            with self.subTest(value=value):
                self.assertEqual(code(self.settle(changed=value)), ("form", "invalid_checkpoint_fact"))
                self.assertEqual(code(self.settle(returned=value)), ("form", "invalid_checkpoint_fact"))

    def test_pick_checkpoint_a_line_over_the_ledger_limit_is_refused(self):
        with mock.patch.object(ledger_core, "MAX_LINE_BYTES", 20):
            self.assertEqual(code(self.settle()), ("form", "line_too_big"))


class SettledCheckpointTests(unittest.TestCase):
    def test_pick_checkpoint_only_a_settled_running_line_of_the_run_proves_it(self):
        self.assertTrue(core.is_settled_checkpoint(running("run-1", settled=True), "run-1"))
        for line in (running("run-1"), running("run-2", settled=True), running("run-1", settled="true"),
                     {**running("run-1", settled=True), "state": "started"}, {"state": "ended"}, None, [], "x"):
            with self.subTest(line=line):
                self.assertFalse(core.is_settled_checkpoint(line, "run-1"))
        self.assertFalse(core.is_settled_checkpoint(running("run-1", settled=True), None))
        self.assertFalse(core.is_settled_checkpoint({**running("run-1", settled=True), "phase": "x"}, "run-1"))


class ManyRunTests(unittest.TestCase):
    """A pick of many runs: each line is small and holds only its own run's pointers."""

    RUNS = 60

    def build(self):
        lines = [STARTED]
        for n in range(self.RUNS):
            request_id, phase = f"run-{n}", core.PHASES[n % 4]
            first = core.running_line(lines, phase, request_id)
            self.assertIsInstance(first, dict, first)
            lines.append({**first, "state": "running", "seq": len(lines) + 1})
            settled = core.settled_line(
                lines, phase, request_id, evidence(request_id), f"{n:040x}" if n % 3 else None, n % 2 == 0, True
            )
            self.assertIsInstance(settled, dict, settled)
            lines.append({**settled, "state": "running", "seq": len(lines) + 1})
        return lines

    def test_pick_checkpoint_each_line_of_a_many_run_pick_holds_only_its_own_pointers(self):
        lines = self.build()
        self.assertEqual(len(lines), 1 + 2 * self.RUNS)
        seen_commits = []
        for line in lines[1:]:
            self.assertLess(len(json.dumps(line).encode()), ledger_core.MAX_LINE_BYTES)
            self.assertIn(line["evidence"], (None, evidence(line["request_id"])))
            self.assertLessEqual(len(line["commits"]), 1)
            seen_commits += line["commits"]
        self.assertEqual(len(seen_commits), len(set(seen_commits)))
        for n in range(self.RUNS):
            running_line, settled = lines[1 + 2 * n], lines[2 + 2 * n]
            self.assertEqual((running_line["evidence"], running_line["commits"]), (None, []))
            self.assertTrue(core.is_settled_checkpoint(settled, f"run-{n}"))
            self.assertEqual(settled["commits"], [f"{n:040x}"] if n % 3 and n % 2 == 0 else [])


if __name__ == "__main__":
    unittest.main()
