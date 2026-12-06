"""Recovery of abandoned places on real disk, in a temporary folder and a ledger of the test's own.

No Shuttle, no network and no real ledger. A pick is abandoned the way the ledger abandons it: it is started,
its lock let go, and the next start on its line writes the abandonment.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treadle.core import pick_checkpoint
from treadle.core import place as place_core
from treadle.shell import pick_recovery as shell
from treadle.shell import place
from treadle.shell.ledger import Ledger, LedgerError, Settings
from treadle.shell.pick_session import append_running, start_pick

REPO = "repo:acme/widget"
LINE = "repo:acme/widget#7"
OTHER_LINE = "repo:acme/widget#8"


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        checkout = self.root / "checkout"
        checkout.mkdir()
        self.ledger = Ledger.open(Settings(self.root / "ledger", self.state), checkout=checkout, git_ceiling=self.root)

    @property
    def places(self):
        return self.state / "places"

    def start(self, pick, line=LINE):
        session = start_pick(self.ledger, self.state, pick, "item-1", REPO, line, {"ask": "x"})
        self.addCleanup(session.pick.release)
        return session

    def do_run(self, session, request_id, settled=True):
        """Commit the running line of a run, and its settled line when asked, then make the run's place."""
        pick = session.pick.pick
        line = pick_checkpoint.running_line(self.ledger.lines(pick), "step", request_id)
        self.assertIsInstance(line, dict, line)
        append_running(session, line)
        if settled:
            done = pick_checkpoint.settled_line(self.ledger.lines(pick), "step", request_id, None, None, False, True)
            self.assertIsInstance(done, dict, done)
            append_running(session, done)
        self.places.mkdir(exist_ok=True)
        (self.places / request_id).mkdir(exist_ok=True)

    def abandoned(self, pick="pick-a", runs=("pick-a-r1",), settled=True):
        """A pick with a run for each id, abandoned by the next start on its line. Returns the next pick's session."""
        first = self.start(pick)
        for request_id in runs:
            self.do_run(first, request_id, settled=settled)
        first.pick.release()
        later = self.start("pick-z")
        self.assertIn(pick, later.abandoned)
        return later

    def names(self):
        return sorted(entry.name for entry in self.places.iterdir()) if self.places.exists() else []


class RecoveryTests(Base):
    def test_pick_recovery_a_settled_place_of_an_abandoned_pick_is_removed_and_nothing_is_reported(self):
        later = self.abandoned()
        (self.places / "unrelated").mkdir()
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), ())
        self.assertEqual(self.names(), ["unrelated"])

    def test_pick_recovery_nothing_is_written_to_the_ledger(self):
        later = self.abandoned()
        before = (self.ledger.picks(), {p: self.ledger.lines(p) for p in self.ledger.picks()})
        shell.recover_abandoned_places(self.ledger, self.state, later.abandoned)
        self.assertEqual(before, (self.ledger.picks(), {p: self.ledger.lines(p) for p in self.ledger.picks()}))

    def test_pick_recovery_an_unsettled_run_is_left_and_reported(self):
        later = self.abandoned(settled=False)
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), (("pick-a-r1", "no_settlement"),))
        self.assertEqual(self.names(), ["pick-a-r1"])

    def test_pick_recovery_with_nothing_to_remove_no_call_is_made_and_places_is_not_made(self):
        later = self.abandoned(settled=False)
        os.rmdir(self.places / "pick-a-r1")
        os.rmdir(self.places)
        with mock.patch.object(place, "remove_place") as removal:
            self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), (("pick-a-r1", "no_settlement"),))
            self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, ()), ())
        removal.assert_not_called()
        self.assertFalse(self.places.exists())

    def test_pick_recovery_a_missing_place_is_already_clean(self):
        later = self.abandoned()
        os.rmdir(self.places / "pick-a-r1")
        (self.places / "other").mkdir()
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), ())
        self.assertEqual(self.names(), ["other"])

    def test_pick_recovery_a_missing_places_folder_is_clean_too(self):
        later = self.abandoned()
        os.rmdir(self.places / "pick-a-r1")
        os.rmdir(self.places)
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), ())

    def test_pick_recovery_a_place_that_is_a_link_is_unlinked_and_what_it_points_at_stays(self):
        later = self.abandoned()
        os.rmdir(self.places / "pick-a-r1")
        target = self.root / "precious"
        target.mkdir()
        (target / "file.txt").write_text("keep\n")
        (self.places / "pick-a-r1").symlink_to(target)
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), ())
        self.assertFalse((self.places / "pick-a-r1").is_symlink())
        self.assertEqual((target / "file.txt").read_text(), "keep\n")

    def test_pick_recovery_another_picks_active_place_is_left_and_reported(self):
        later = self.abandoned()
        other = self.start("pick-b", OTHER_LINE)  # a pick still going on another line, naming the same place
        self.do_run(other, "pick-a-r1", settled=False)
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), (("pick-a-r1", "active_elsewhere"),))
        self.assertEqual(self.names(), ["pick-a-r1"])

    def test_pick_recovery_a_pick_in_the_call_does_not_protect_another_picks_place(self):
        # pick-b, still going on another line, is handed in as abandoned and names pick-a's place in its last running
        # line. Two picks then name the place, so it is uncertain, and it is not protected as another pick's.
        later = self.abandoned()
        other = self.start("pick-b", OTHER_LINE)
        self.do_run(other, "pick-a-r1", settled=False)
        got = shell.recover_abandoned_places(self.ledger, self.state, (*later.abandoned, "pick-b"))
        self.assertEqual(got, (("pick-a-r1", "uncertain_history"),))
        self.assertEqual(self.names(), ["pick-a-r1"])

    def test_pick_recovery_an_id_that_is_not_the_picks_own_is_left_whatever_the_disk_holds(self):
        later = self.abandoned(runs=("run-1",))
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), (("run-1", "uncertain_history"),))
        self.assertEqual(self.names(), ["run-1"])

    def test_pick_recovery_two_abandoned_picks_and_a_repeated_pick_id_in_one_call(self):
        first = self.start("pick-a")
        self.do_run(first, "pick-a-r1")
        first.pick.release()
        second = self.start("pick-b")
        self.do_run(second, "pick-b-r1")
        self.do_run(second, "pick-b-r2", settled=False)
        second.pick.release()
        self.start("pick-z")
        ids = ("pick-b", "pick-a", "pick-b")
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, ids), (("pick-b-r2", "no_settlement"),))
        self.assertEqual(self.names(), ["pick-b-r2"])

    def test_pick_recovery_a_pick_id_the_ledger_does_not_hold_gives_nothing(self):
        self.start("pick-a")
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, ("pick-nobody", "Bad_Id")), ())


class UnreadableTests(Base):
    def test_pick_recovery_a_failed_read_removes_nothing_and_reports_every_abandoned_pick(self):
        later = self.abandoned()
        for error in (OSError("disk"), LedgerError("damaged"), ValueError("bad"), RecursionError("deep"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "x")):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(Ledger, "lines", side_effect=error), mock.patch.object(place, "remove_place") as removal:
                    got = shell.recover_abandoned_places(self.ledger, self.state, ("pick-a", "Bad_Id"))
                self.assertEqual(got, (("<invalid>", "uncertain_history"), ("pick-a", "uncertain_history")))
                removal.assert_not_called()
                self.assertEqual(self.names(), ["pick-a-r1"])
        self.assertEqual(later.abandoned, ("pick-a",))

    def test_pick_recovery_a_failed_listing_is_a_failed_read(self):
        self.abandoned()
        with mock.patch.object(Ledger, "picks", side_effect=OSError("disk")):
            self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, ("pick-a",)), (("pick-a", "uncertain_history"),))
        self.assertEqual(self.names(), ["pick-a-r1"])

    def test_pick_recovery_every_line_is_read_before_any_removal(self):
        first = self.start("pick-a")
        self.do_run(first, "pick-a-r1")
        first.pick.release()
        second = self.start("pick-b")
        self.do_run(second, "pick-b-r1")
        second.pick.release()
        self.start("pick-z")
        events = []
        real_lines, real_remove = Ledger.lines, place.remove_place

        def lines(ledger, pick):
            events.append(("read", pick))
            return real_lines(ledger, pick)

        def remove(state, place_id):
            events.append(("remove", place_id))
            return real_remove(state, place_id)

        with mock.patch.object(Ledger, "lines", lines), mock.patch.object(place, "remove_place", remove):
            self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, ("pick-a", "pick-b")), ())
        kinds = [kind for kind, _ in events]
        self.assertEqual(kinds.count("remove"), 2)
        self.assertEqual({name for kind, name in events if kind == "read"}, {"pick-a", "pick-b", "pick-z"})
        self.assertEqual(kinds, ["read"] * 3 + ["remove"] * 2)


class RemovalFailureTests(Base):
    def test_pick_recovery_a_refusal_of_the_helper_is_removal_refused_and_the_others_still_go(self):
        first = self.start("pick-a")
        self.do_run(first, "pick-a-r1")
        self.do_run(first, "pick-a-r2")
        first.pick.release()
        later = self.start("pick-z")
        real = place.remove_place

        def remove(state, place_id):
            if place_id == "pick-a-r1":
                raise place.PlaceError(place_core.refuse("unsafe", "not_removable", "no"))
            return real(state, place_id)

        with mock.patch.object(place, "remove_place", remove):
            got = shell.recover_abandoned_places(self.ledger, self.state, later.abandoned)
        self.assertEqual(got, (("pick-a-r1", "removal_refused"),))
        self.assertEqual(self.names(), ["pick-a-r1"])

    def test_pick_recovery_an_os_error_in_removal_is_removal_refused(self):
        later = self.abandoned()
        with mock.patch.object(place, "remove_place", side_effect=OSError("disk")):
            self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), (("pick-a-r1", "removal_refused"),))

    def test_pick_recovery_a_refusal_that_says_the_place_is_not_there_is_clean(self):
        later = self.abandoned()
        with mock.patch.object(place, "remove_place", side_effect=place.PlaceError(place_core.refuse("unsafe", "not_there", "gone"))):
            self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), ())

    def test_pick_recovery_a_places_folder_that_cannot_be_changed_refuses_and_the_entry_stays(self):
        later = self.abandoned()
        self.addCleanup(os.chmod, self.places, 0o700)
        os.chmod(self.places, 0o500)
        if os.access(self.places, os.W_OK):
            self.skipTest("the folder is still writable (running as root): no genuine refusal to make")
        self.assertEqual(shell.recover_abandoned_places(self.ledger, self.state, later.abandoned), (("pick-a-r1", "removal_refused"),))
        self.assertEqual(self.names(), ["pick-a-r1"])


if __name__ == "__main__":
    unittest.main()
