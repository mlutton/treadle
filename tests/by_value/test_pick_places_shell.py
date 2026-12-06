"""A pick's places on real disk, with git, in a temporary folder and a ledger of the test's own.

No Shuttle, no network and no real ledger: a closing commit is made by hand in a place, the way
Shuttle does, and the record's claim about it is a `Result` built here.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treadle.core import ledger as ledger_core
from treadle.core import pick_checkpoint
from treadle.core import pick_places as core
from treadle.core import place as place_core
from treadle.core.shuttle import Result
from treadle.shell import pick_places as shell
from treadle.shell import place
from treadle.shell.ledger import Ledger, Settings
from treadle.shell.pick_session import append_running, start_pick

FIXTURE_REPO = "fixture:fx"
REPO = "repo:acme/widget"
LINE = "repo:acme/widget#7"
PICK = "pick-a"


def git(folder, *args):
    env = ledger_core.git_environment(os.environ, os.devnull)
    return subprocess.run(
        ["git", *ledger_core.GIT_OPTIONS, *args], cwd=folder, env=env, check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ).stdout.strip()


def close(folder, name, text, freeze=None):
    """A closing commit made in a place the way Shuttle does: the files as they are, a child of HEAD."""
    (Path(folder) / name).write_text(text)
    before = git(folder, "rev-parse", "HEAD")
    git(folder, "add", "--force", "--all")
    tree = git(folder, "write-tree")
    after = git(folder, "commit-tree", tree, "-p", before, "-m", "closing")
    if freeze:
        git(folder, "update-ref", f"refs/shuttle/freeze/{freeze}", after)
    return after


def returned(before, after, ending="ended_by_itself"):
    return Result(ending=ending, commit_before=before, commit_after=after, changed_nothing=before == after)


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
        self.items = self.root / "items"
        (self.items / "fx").mkdir(parents=True)
        (self.items / "fx" / "hello.txt").write_text("hello\n")
        session = start_pick(self.ledger, self.state, PICK, "item-1", REPO, LINE, {"ask": "x"})
        self.addCleanup(session.pick.release)
        self.session = session

    @property
    def places(self):
        return self.state / "places"

    def place_names(self):
        return sorted(entry.name for entry in self.places.iterdir()) if self.places.exists() else []

    def begin(self, request_id):
        """Commit the running line of a run: what a place is made after."""
        line = pick_checkpoint.running_line(self.ledger.lines(PICK), "step", request_id)
        self.assertIsInstance(line, dict, line)
        append_running(self.session, line)

    def settle(self, request_id, closing=None, changed=False):
        line = pick_checkpoint.settled_line(self.ledger.lines(PICK), "step", request_id, None, closing, changed, True)
        self.assertIsInstance(line, dict, line)
        append_running(self.session, line)

    def first(self, request_id="run-1"):
        self.begin(request_id)
        return shell.prepare_place(self.ledger, PICK, request_id, self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None)

    def refused(self, call, code):
        with self.assertRaises(shell.PickPlacesError) as caught:
            call()
        self.assertEqual(caught.exception.refusal.code, code, caught.exception.refusal)
        return caught.exception

    def upstream(self):
        folder = self.root / "upstream"
        folder.mkdir()
        git(folder, *place_core.init_args())
        (folder / "a.txt").write_text("a\n")
        git(folder, "add", "-A")
        git(folder, "commit", "-q", "-m", "one")
        return folder, git(folder, "rev-parse", "HEAD")


class PrepareTests(Base):
    def test_pick_places_a_fixture_gives_a_fresh_place_at_its_opening_commit(self):
        folder, opening = self.first()
        self.assertEqual(folder, self.places / "run-1")
        self.assertEqual(git(folder, "rev-parse", "HEAD"), opening)
        self.assertEqual((folder / "hello.txt").read_text(), "hello\n")
        self.assertEqual(git(folder, "for-each-ref"), "")

    def test_pick_places_a_repository_source_gives_a_fresh_place_with_none_of_the_clones_references(self):
        upstream, start = self.upstream()
        self.begin("run-1")
        folder, opening = shell.prepare_place(
            self.ledger, PICK, "run-1", self.state, REPO, {"repository": {"name": REPO, "commit": start}},
            self.items, None, remote=str(upstream),
        )
        self.assertEqual(opening, start)
        self.assertEqual((folder / "a.txt").read_text(), "a\n")
        clone = self.state / "clones" / "repo" / "acme" / "widget.git"
        self.assertEqual(git(clone, "rev-parse", f"{place_core.START_REFERENCE}{start}"), start)  # the clone holds it
        references = git(folder, "for-each-ref", "--format=%(refname)")
        self.assertEqual(references, "")
        self.assertNotIn("refs/treadle/", references)
        self.assertEqual(git(folder, "rev-list", "--all"), start)

    def test_pick_places_nothing_of_another_runs_references_enters_a_place(self):
        folder, opening = self.first("run-1")
        closing = close(folder, "out.txt", "one\n", freeze="run-1")
        self.assertEqual(shell.preserve_closing(self.state, FIXTURE_REPO, "run-1", opening, returned(opening, closing)), closing)
        self.settle("run-1", closing, True)
        self.begin("run-2")
        again, _ = shell.prepare_place(self.ledger, PICK, "run-2", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, closing)
        self.assertEqual(git(again, "for-each-ref"), "")
        self.assertEqual(git(again, "rev-parse", "HEAD"), closing)

    def test_pick_places_no_place_is_made_when_the_committed_last_line_is_missing(self):
        self.refused(  # the started line is the latest: no running line yet
            lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
            "line_not_running",
        )
        self.assertEqual(self.place_names(), [])
        self.assertFalse((self.state / "clones").exists())

    def test_pick_places_no_place_is_made_when_the_pick_has_no_lines_at_all(self):
        error = self.refused(
            lambda: shell.prepare_place(self.ledger, "no-such-pick", "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
            "no_running_line",
        )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(self.place_names(), [])
        self.assertFalse((self.state / "clones").exists())

    def test_pick_places_no_place_is_made_when_the_running_line_names_another_request(self):
        self.begin("run-0")
        error = self.refused(
            lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
            "line_names_another_request",
        )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(self.place_names(), [])
        self.assertFalse((self.state / "clones").exists())

    def test_pick_places_no_place_is_made_when_the_running_line_is_settled(self):
        self.begin("run-0")
        self.settle("run-0")
        self.refused(
            lambda: shell.prepare_place(self.ledger, PICK, "run-0", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
            "line_not_running",
        )
        self.assertEqual(self.place_names(), [])

    def test_pick_places_a_malformed_source_is_refused_before_any_place_is_made(self):
        self.begin("run-1")
        error = self.refused(
            lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx", "outcome": {}}, self.items, None),
            "bad_place",
        )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(self.place_names(), [])
        self.assertFalse((self.state / "clones").exists())

    def test_pick_places_a_fixture_that_is_a_link_or_missing_is_refused(self):
        (self.items / "real").mkdir()
        (self.items / "linked").symlink_to(self.items / "real")
        for fixture in ("linked", "nothing", "fx/hello.txt", "linked/inside"):
            with self.subTest(fixture=fixture):
                request = "run-" + fixture.replace("/", "-").replace(".", "-")
                self.begin(request)
                error = self.refused(
                    lambda: shell.prepare_place(self.ledger, PICK, request, self.state, FIXTURE_REPO, {"fixture": fixture}, self.items, None),
                    "fixture_not_a_folder",
                )
                self.assertEqual(error.exit_code, 4)
                self.settle(request)
        self.assertEqual(self.place_names(), [])

    def test_pick_places_a_starting_commit_the_clone_does_not_hold_is_refused(self):
        self.begin("run-1")
        error = self.refused(
            lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, "9" * 40),
            "closing_commit_missing",
        )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(self.place_names(), [])

    def test_pick_places_a_source_that_cannot_be_resolved_is_refused(self):
        self.begin("run-1")
        outcome = {"outcome": {"closing_commit": "9" * 40}}
        error = self.refused(
            lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, outcome, self.items, None),
            "closing_commit_missing",
        )
        self.assertEqual(error.exit_code, 4)
        error = self.refused(
            lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, "not a form", outcome, self.items, None),
            "bad_repository",
        )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(self.place_names(), [])

    def test_pick_places_a_place_id_that_exists_is_refused_and_the_place_is_left_alone(self):
        folder, _ = self.first("run-1")
        (folder / "mine.txt").write_text("keep\n")
        error = self.refused(
            lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
            "place_exists",
        )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual((folder / "mine.txt").read_text(), "keep\n")
        self.assertEqual(self.place_names(), ["run-1"])

    def test_pick_places_a_checkout_head_that_disagrees_is_refused_and_the_place_is_not_left(self):
        self.begin("run-1")
        real = place._git

        def lying(cwd, *args, **kwargs):
            out = real(cwd, *args, **kwargs)
            return "f" * 40 if args[:2] == ("rev-parse", "HEAD") else out

        with mock.patch.object(place, "_git", lying):
            error = self.refused(
                lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
                place_core.HEAD_DIFFERS,
            )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(self.place_names(), [])

    def test_pick_places_git_that_fails_in_the_preparation_is_refused_and_the_place_is_not_left(self):
        self.begin("run-1")
        real = place._git

        def failing(cwd, *args, **kwargs):
            if args[0] == "fetch":
                raise place.PlaceError(place_core.git_failure("fetch", "no"))
            return real(cwd, *args, **kwargs)

        with mock.patch.object(place, "_git", failing):
            error = self.refused(
                lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
                "git_failed",
            )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(self.place_names(), [])

    def test_pick_places_git_that_cannot_be_started_is_a_local_failure_with_exit_4(self):
        self.begin("run-1")
        with mock.patch.object(place, "subprocess") as subprocess_stub:
            subprocess_stub.run.side_effect = FileNotFoundError("git")
            error = self.refused(
                lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
                "git_failed",
            )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(shell.exit_for_error(error), 4)

    def test_pick_places_a_ledger_that_cannot_be_read_is_a_local_failure_with_exit_4(self):
        self.begin("run-1")
        with mock.patch.object(Ledger, "lines", side_effect=OSError("disk")):
            error = self.refused(
                lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
                core.LOCAL_FAILURE,
            )
        self.assertEqual(error.exit_code, 4)
        self.assertEqual(self.place_names(), [])

    def test_pick_places_a_local_file_failure_in_making_the_place_is_exit_4(self):
        self.begin("run-1")
        with mock.patch.object(place, "first_place", side_effect=PermissionError("no")):
            error = self.refused(
                lambda: shell.prepare_place(self.ledger, PICK, "run-1", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, None),
                core.LOCAL_FAILURE,
            )
        self.assertEqual(error.exit_code, 4)


class PreserveTests(Base):
    def keep(self, request_id, opening, closing, **kwargs):
        return shell.preserve_closing(self.state, FIXTURE_REPO, request_id, opening, returned(opening, closing, **kwargs))

    def clone(self):
        return self.state / "clones" / "fixture" / "fx.git"

    def test_pick_places_a_changed_place_keeps_its_closing_commit_and_the_next_place_opens_at_exactly_it(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "changed\n", freeze="run-1")
        self.assertEqual(self.keep("run-1", opening, closing), closing)
        self.assertEqual(git(self.clone(), "rev-parse", f"{place_core.RUN_REFERENCE}run-1"), closing)
        self.settle("run-1", closing, True)
        self.assertIsNone(shell.clean_place(self.ledger, PICK, "run-1", self.state))
        self.assertEqual(self.place_names(), [])
        self.begin("run-2")
        again, next_opening = shell.prepare_place(self.ledger, PICK, "run-2", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, closing)
        self.assertEqual(next_opening, closing)
        self.assertEqual(git(again, "rev-parse", "HEAD"), closing)
        self.assertEqual((again / "out.txt").read_text(), "changed\n")

    def test_pick_places_a_closing_commit_without_a_freeze_reference_is_kept_by_its_id(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "changed\n")
        self.assertEqual(git(folder, "for-each-ref", "--format=%(refname)"), "")
        self.assertEqual(self.keep("run-1", opening, closing), closing)
        self.assertEqual(git(self.clone(), "rev-parse", f"{place_core.RUN_REFERENCE}run-1"), closing)

    def test_pick_places_a_place_that_changed_nothing_keeps_the_opening_commit_and_opens_the_next_at_it(self):
        folder, opening = self.first()
        self.assertEqual(self.keep("run-1", opening, opening), opening)
        self.assertEqual(git(self.clone(), "rev-parse", f"{place_core.RUN_REFERENCE}run-1"), opening)
        self.settle("run-1", opening, False)
        self.assertIsNone(shell.clean_place(self.ledger, PICK, "run-1", self.state))
        self.begin("run-2")
        again, next_opening = shell.prepare_place(self.ledger, PICK, "run-2", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, opening)
        self.assertEqual((next_opening, git(again, "rev-parse", "HEAD")), (opening, opening))

    def test_pick_places_a_keep_repeated_for_the_same_commit_is_allowed(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "changed\n")
        self.assertEqual(self.keep("run-1", opening, closing), closing)
        self.assertEqual(self.keep("run-1", opening, closing), closing)
        self.assertEqual(git(self.clone(), "rev-parse", f"{place_core.RUN_REFERENCE}run-1"), closing)

    def test_pick_places_a_keep_that_conflicts_with_an_existing_reference_is_refused_and_the_reference_stays(self):
        folder, opening = self.first()
        first = close(folder, "out.txt", "one\n")
        self.keep("run-1", opening, first)
        second = close(folder, "out.txt", "two\n")
        error = self.refused(lambda: self.keep("run-1", opening, second), place_core.REFERENCE_REUSED)
        self.assertEqual((error.refusal.kind, error.exit_code), ("mismatch", 4))
        self.assertEqual(git(self.clone(), "rev-parse", f"{place_core.RUN_REFERENCE}run-1"), first)

    def test_pick_places_an_early_stop_that_claims_no_closing_keeps_nothing(self):
        folder, opening = self.first()
        for before in (opening, None):
            with self.subTest(before=before):
                result = Result(ending="time_limit", commit_before=before, commit_after=None)
                self.assertIsNone(shell.preserve_closing(self.state, FIXTURE_REPO, "run-1", opening, result))
        no_record = Result(ending="no_record")
        self.assertIsNone(shell.preserve_closing(self.state, FIXTURE_REPO, "run-1", opening, no_record))
        self.assertNotIn(place_core.RUN_REFERENCE, git(self.clone(), "for-each-ref", "--format=%(refname)"))

    def test_pick_places_an_early_stop_that_claims_a_closing_keeps_it_like_any_other(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "partial\n")
        self.assertEqual(self.keep("run-1", opening, closing, ending="time_limit"), closing)
        self.assertEqual(git(self.clone(), "rev-parse", f"{place_core.RUN_REFERENCE}run-1"), closing)

    def test_pick_places_an_opening_that_differs_is_record_refused_and_keeps_nothing(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "changed\n")
        error = self.refused(
            lambda: shell.preserve_closing(self.state, FIXTURE_REPO, "run-1", "e" * 40, returned(opening, closing)), core.OPENING_DIFFERS
        )
        self.assertEqual((error.refusal.kind, error.exit_code), ("record_refused", 1))
        self.assertNotIn(place_core.RUN_REFERENCE, git(self.clone(), "for-each-ref", "--format=%(refname)"))

    def test_pick_places_a_missing_or_invalid_closing_id_on_normal_completion_is_record_refused(self):
        folder, opening = self.first()
        for after, code in ((None, core.CLOSING_MISSING), ("not-a-commit", core.CLOSING_INVALID), ("B" * 40, core.CLOSING_INVALID)):
            with self.subTest(after=after):
                error = self.refused(
                    lambda: shell.preserve_closing(self.state, FIXTURE_REPO, "run-1", opening, returned(opening, after)), code
                )
                self.assertEqual(error.exit_code, 1)

    def test_pick_places_a_claimed_object_that_is_not_in_the_place_is_record_refused(self):
        folder, opening = self.first()
        error = self.refused(lambda: self.keep("run-1", opening, "d" * 40), core.CLOSING_ABSENT)
        self.assertEqual((error.refusal.kind, error.exit_code), ("record_refused", 1))
        self.assertNotIn(place_core.RUN_REFERENCE, git(self.clone(), "for-each-ref", "--format=%(refname)"))

    def test_pick_places_a_claim_for_a_commit_of_another_place_is_record_refused(self):
        folder, opening = self.first("run-1")
        other = close(folder, "out.txt", "elsewhere\n")
        self.settle_and_begin("run-1", "run-2")
        second, _ = shell.prepare_place(self.ledger, PICK, "run-2", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, opening)
        self.refused(lambda: shell.preserve_closing(self.state, FIXTURE_REPO, "run-2", opening, returned(opening, other)), core.CLOSING_ABSENT)
        self.assertTrue(second.exists())

    def settle_and_begin(self, old, new):
        self.settle(old)
        self.begin(new)

    def test_pick_places_a_reference_that_fails_verification_is_record_refused(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "changed\n")
        real = place._git

        def lying(cwd, *args, **kwargs):
            out = real(cwd, *args, **kwargs)
            return "f" * 40 if args[:2] == ("rev-parse", "--verify") else out

        with mock.patch.object(place, "_git", lying):
            error = self.refused(lambda: self.keep("run-1", opening, closing), core.CLOSING_NOT_KEPT)
        self.assertEqual((error.refusal.kind, error.exit_code), ("record_refused", 1))
        self.assertNotIn(place_core.RUN_REFERENCE, git(self.clone(), "for-each-ref", "--format=%(refname)"))

    def test_pick_places_a_place_git_cannot_read_is_a_local_failure_never_an_absent_object(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "changed\n")
        objects = folder / ".git" / "objects"
        objects.rename(folder / ".git" / "objects-away")
        error = self.refused(lambda: self.keep("run-1", opening, closing), "git_failed")
        self.assertEqual((error.refusal.kind, error.exit_code), ("failed", 4))
        (folder / ".git" / "objects-away").rename(objects)
        os.rename(folder / ".git", folder / ".git-away")
        error = self.refused(lambda: self.keep("run-1", opening, closing), "git_failed")
        self.assertEqual(error.exit_code, 4)

    def test_pick_places_a_corrupt_object_or_a_parent_repository_is_never_an_absent_object(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "changed\n")
        loose = folder / ".git" / "objects" / closing[:2] / closing[2:]
        loose.unlink()  # loose objects are read-only files
        loose.write_bytes(b"not a git object")
        error = self.refused(lambda: self.keep("run-1", opening, closing), "git_failed")
        self.assertEqual(error.exit_code, 4)
        git(self.root, *place_core.init_args())  # a repository above the place must not be found in its stead
        os.rename(folder / ".git", folder / ".git-away")
        error = self.refused(lambda: self.keep("run-1", opening, closing), "git_failed")
        self.assertEqual(error.exit_code, 4)

    def test_pick_places_a_closing_id_that_is_not_a_commit_object_is_record_refused(self):
        folder, opening = self.first()
        tree = git(folder, "rev-parse", "HEAD^{tree}")
        error = self.refused(lambda: self.keep("run-1", opening, tree), core.CLOSING_ABSENT)
        self.assertEqual(error.exit_code, 1)

    def test_pick_places_git_that_cannot_be_started_in_the_keep_is_exit_4(self):
        folder, opening = self.first()
        closing = close(folder, "out.txt", "changed\n")
        with mock.patch.object(place, "subprocess") as subprocess_stub:
            subprocess_stub.run.side_effect = FileNotFoundError("git")
            error = self.refused(lambda: self.keep("run-1", opening, closing), "git_failed")
        self.assertEqual((error.refusal.kind, error.exit_code), ("failed", 4))  # never read as an absent object
        with mock.patch.object(place, "place_object_check", side_effect=OSError("disk")):
            error = self.refused(lambda: self.keep("run-1", opening, closing), core.LOCAL_FAILURE)
        self.assertEqual(error.exit_code, 4)


class CleanTests(Base):
    def test_pick_places_a_place_is_left_until_its_settled_checkpoint_is_committed(self):
        folder, opening = self.first()
        self.assertEqual(shell.clean_place(self.ledger, PICK, "run-1", self.state), ("run-1", "no_settlement"))
        self.assertTrue(folder.exists())
        lines_before = self.ledger.lines(PICK)
        self.settle("run-1", None, False)
        self.assertIsNone(shell.clean_place(self.ledger, PICK, "run-1", self.state))
        self.assertFalse(folder.exists())
        self.assertEqual(self.ledger.lines(PICK)[: len(lines_before)], lines_before)

    def test_pick_places_cleaning_writes_nothing_to_the_ledger(self):
        folder, _ = self.first()
        self.settle("run-1")
        committed = self.ledger.lines(PICK)
        head = git(self.root / "ledger", "rev-parse", "HEAD")
        self.assertIsNone(shell.clean_place(self.ledger, PICK, "run-1", self.state))
        self.assertEqual(self.ledger.lines(PICK), committed)
        self.assertEqual(git(self.root / "ledger", "rev-parse", "HEAD"), head)

    def test_pick_places_another_runs_place_is_not_removed(self):
        folder, _ = self.first("run-1")
        self.settle("run-1")
        self.begin("run-2")
        other, _ = shell.prepare_place(self.ledger, PICK, "run-2", self.state, FIXTURE_REPO, {"fixture": "fx"}, self.items, self.first_commit(folder))
        self.assertIsNone(shell.clean_place(self.ledger, PICK, "run-1", self.state))
        self.assertEqual(shell.clean_place(self.ledger, PICK, "run-2", self.state), ("run-2", "no_settlement"))
        self.assertTrue(other.exists())

    def first_commit(self, folder):
        commit = git(folder, "rev-parse", "HEAD")
        shell.preserve_closing(self.state, FIXTURE_REPO, "run-1", commit, returned(commit, commit))
        return commit

    def test_pick_places_a_removal_the_helper_refuses_leaves_and_reports_the_place(self):
        folder, _ = self.first()
        self.settle("run-1")
        with mock.patch.object(place, "remove_place", side_effect=place.PlaceError(place_core.refuse("unsafe", "not_removable", "no"))):
            self.assertEqual(shell.clean_place(self.ledger, PICK, "run-1", self.state), ("run-1", "removal_refused"))
        self.assertTrue(folder.exists())

    def test_pick_places_a_ledger_that_cannot_be_read_proves_no_settlement(self):
        folder, _ = self.first()
        self.settle("run-1")
        with mock.patch.object(Ledger, "lines", side_effect=OSError("disk")):
            self.assertEqual(shell.clean_place(self.ledger, PICK, "run-1", self.state), ("run-1", "no_settlement"))
        self.assertTrue(folder.exists())

    def test_pick_places_a_place_that_is_a_link_is_unlinked_and_what_it_points_at_stays(self):
        self.begin("run-9")
        self.settle("run-9")
        target = self.root / "precious"
        target.mkdir()
        (target / "file.txt").write_text("keep\n")
        self.places.mkdir(exist_ok=True)
        (self.places / "run-9").symlink_to(target)
        self.assertIsNone(shell.clean_place(self.ledger, PICK, "run-9", self.state))
        self.assertFalse((self.places / "run-9").is_symlink())
        self.assertEqual((target / "file.txt").read_text(), "keep\n")


if __name__ == "__main__":
    unittest.main()
