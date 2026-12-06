"""The checkpoint lines on a real ledger, made in a temporary folder: attribution by commit."""

import json
import tempfile
import unittest
from pathlib import Path

from treadle.core import ledger as ledger_core
from treadle.core import pick_checkpoint
from treadle.shell.ledger import Ledger, LedgerDamaged, Settings
from treadle.shell.pick_session import append_running, start_pick

REPO = "repo:someone/project"
LINE_A = "repo:someone/project#12"
LINE_B = "repo:someone/project#13"
C1, C2, C3 = "1" * 40, "2" * 40, "3" * 40


class AttributionTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        self.state = root / "state"
        self.state.mkdir()
        checkout = root / "checkout"
        checkout.mkdir()
        self.ledger = Ledger.open(Settings(root / "ledger", self.state), checkout=checkout, git_ceiling=root)

    def run_pick(self, session, request_id, phase, closing, changed, ev=None):
        """One run through both checkpoints, committed by append_running."""
        pick = session.pick.pick
        first = pick_checkpoint.running_line(self.ledger.lines(pick), phase, request_id)
        self.assertIsInstance(first, dict, first)
        append_running(session, first)
        settled = pick_checkpoint.settled_line(
            self.ledger.lines(pick), phase, request_id, ev, closing, changed, True
        )
        self.assertIsInstance(settled, dict, settled)
        append_running(session, settled)

    def start(self, pick, line):
        session = start_pick(self.ledger, self.state, pick, "item-1", REPO, line, {"ask": "x"})
        self.addCleanup(session.pick.release)
        return session

    def test_pick_checkpoint_lookup_finds_the_producing_pick_and_an_unchanged_run_adds_none(self):
        with self.start("pick-a", LINE_A) as session:
            self.run_pick(session, "run-1", "step", C1, True)
            self.run_pick(session, "run-2", "check", C2, False)  # the place did not change: no entry
            self.run_pick(session, "run-3", "judge", None, True)  # no verified closing commit: no entry
        with self.start("pick-b", LINE_B) as session:
            self.run_pick(session, "run-1", "step", C3, True)
        self.assertEqual(self.ledger.pick_for_commit(C1), "pick-a")
        self.assertEqual(self.ledger.pick_for_commit(C3), "pick-b")
        self.assertIsNone(self.ledger.pick_for_commit(C2))
        lines = self.ledger.lines("pick-a")
        self.assertEqual([line["commits"] for line in lines[1:]], [[], [C1], [], [], [], []])
        for line in lines[1:]:
            self.assertLess(len(json.dumps(line).encode()), ledger_core.MAX_LINE_BYTES)

    def test_pick_checkpoint_an_evidence_pointer_is_committed_and_read_back_whole(self):
        pointer = {"path": "run-1/inventory.json", "sha256": "a" * 64}
        with self.start("pick-a", LINE_A) as session:
            self.run_pick(session, "run-1", "step", C1, True, ev=pointer)
        lines = self.ledger.lines("pick-a")
        self.assertEqual([line["evidence"] for line in lines[1:]], [None, pointer])
        self.assertTrue(pick_checkpoint.is_settled_checkpoint(lines[-1], "run-1"))
        self.assertFalse(pick_checkpoint.is_settled_checkpoint(lines[-2], "run-1"))

    def test_pick_checkpoint_one_commit_attributed_to_two_picks_raises_on_lookup_only(self):
        with self.start("pick-a", LINE_A) as session:
            self.run_pick(session, "run-1", "step", C1, True)
        with self.start("pick-b", LINE_B) as session:
            self.run_pick(session, "run-1", "step", C1, True)  # the write is not refused
        with self.assertRaises(LedgerDamaged) as caught:
            self.ledger.pick_for_commit(C1)
        self.assertEqual(caught.exception.code, "commit_claimed_twice")


if __name__ == "__main__":
    unittest.main()
