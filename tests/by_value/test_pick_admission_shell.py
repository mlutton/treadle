"""Admission on real disk: temporary checkouts and a temporary ledger, real git, no Shuttle run, no model, no real ledger."""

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
from treadle.core import pick_command as core  # noqa: E402
from treadle.shell import checkout_facts, pick_admission as shell  # noqa: E402
from treadle.shell.inflight import LineOpen  # noqa: E402
from treadle.shell.ledger import Ledger, WriteRefused  # noqa: E402

LINE = "repo:owner/name#12"
COMMIT = "c" * 40


def item(**changes):
    made = {
        "schema": "item/1", "id": "greet", "request": LINE, "sequence": 1, "parent": None, "ask": "Print a greeting.",
        "place": {"fixture": "fixture", "repository": None, "outcome": None, "support": "support"},
        "may_see": [], "starting_facts": [],
        "steps": [{"name": "greet", "command": ["/usr/bin/echo", "hello"], "role": None, "time_limit_seconds": 60}],
        "cases": [], "checks": [], "inherits_checks_from": [], "earlier_observed": [], "outside": [], "additional_context": "",
    }
    made.update(changes)
    return made


ENTRY = {"adapter": "stand-in", "script": "judge.py", "vendor": "v", "model": "stand-in", "effort": "none", "time_limit_seconds": 60}
CABINET = {
    "routing.json": json.dumps({"version": 1, "roles": {"judge": ENTRY}}).encode(),
    "roles/judge/what.md": b"judge\n",
    "models/stand-in/words.md": b"words\n",
}
SUPPORT = {"judge.py": b"print('judge')\n"}


def git(folder, *args):
    return subprocess.run(
        ["git", *args], cwd=folder, env=ledger_core.git_environment(os.environ, os.devnull), check=True, capture_output=True, text=True
    ).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        self.remade(item())

    def remade(self, document, cabinet=None, support=None):
        """A new world: the item, a cabinet, a support folder, a clean Treadle checkout and a clean stand-in Shuttle checkout."""
        folder = self.base / f"world{len(list(self.base.glob('world*')))}"
        folder.mkdir()
        data = document if isinstance(document, bytes) else json.dumps(document).encode()
        self.fixture = harness.make_pick_fixture(folder, data, CABINET if cabinet is None else cabinet, SUPPORT if support is None else support, [], {"PATH": os.environ["PATH"]})
        self.environ = dict(self.fixture.environ)
        return self.fixture

    def admit(self, argv=None, environ=None, allow_roles=False, treadle=None):
        return shell.admit_at(
            ["pick", str(self.fixture.item)] if argv is None else argv,
            self.environ if environ is None else environ,
            allow_roles,
            str(self.fixture.treadle if treadle is None else treadle),
        )

    def refused(self, found, code):
        self.assertIsInstance(found, core.Refusal, found)
        self.assertEqual((found.code, found.exit_code), (code, 3))

    def no_pick_written(self):
        picks = self.fixture.ledger / "picks"
        self.assertEqual([], list(picks.iterdir()) if picks.exists() else [])


class AdmissionTests(Base):
    def test_pick_admission_a_good_pick_is_admitted_and_nothing_is_started(self):
        found = self.admit()
        self.assertIsInstance(found, shell.Admitted)
        values = found.values
        self.assertEqual((values.own_commit, values.shuttle_commit), (git(self.fixture.treadle, "rev-parse", "HEAD"), git(self.fixture.shuttle, "rev-parse", "HEAD")))
        self.assertEqual((values.own_root, values.shuttle_root, values.item_root), (str(self.fixture.treadle), str(self.fixture.shuttle), str(self.fixture.root)))
        self.assertEqual(len(values.plans), 1)
        self.assertEqual((values.located.ledger_path, values.located.state_path), (str(self.fixture.ledger), str(self.fixture.state)))
        self.assertEqual(values.worked_on, (str(self.fixture.root / "fixture"),))
        self.assertTrue((self.fixture.ledger / "LEDGER").is_file())
        self.no_pick_written()

    def test_pick_admission_the_ledger_is_opened_with_the_default_guard_and_no_ceiling(self):
        seen = []
        real = Ledger.open.__func__

        def spy(cls, settings, worked_on=(), checkout=None, git_ceiling=None):
            seen.append((list(worked_on), git_ceiling))
            return real(cls, settings, worked_on, checkout, git_ceiling)

        with mock.patch.object(Ledger, "open", classmethod(spy)):
            self.assertIsInstance(self.admit(), shell.Admitted)
        self.assertEqual([([self.fixture.root / "fixture"], None)], seen)

    def test_pick_admission_no_contract_file_is_compared_the_stand_in_checkout_holds_none(self):
        self.assertFalse((self.fixture.shuttle / "contract").exists())
        self.assertIsInstance(self.admit(), shell.Admitted)

    def test_pick_admission_a_refusal_before_the_open_makes_no_ledger(self):
        self.environ["TREADLE_SHUTTLE"] = "relative"
        self.refused(self.admit(), "shuttle_path_relative")
        self.assertFalse(self.fixture.ledger.exists())

    def test_pick_admission_wrong_argv_item_and_version(self):
        self.assertEqual(("usage", 2), (lambda r: (r.code, r.exit_code))(self.admit(argv=["pick"])))
        self.refused(self.admit(argv=["pick", str(self.base / "nothing.json")]), "item_unreadable")
        self.refused(self.admit(argv=["pick", str(self.base)]), "item_unreadable")
        self.remade(item(schema="item/0"))
        self.refused(self.admit(), "item_version_unsupported")
        self.remade(b"{not json")
        self.refused(self.admit(), "item_unreadable")
        self.remade(item(id="a" * 41))
        self.refused(self.admit(), "bad_item")

    def test_pick_admission_an_item_over_the_cap_is_unreadable_and_a_link_is_followed_to_its_target(self):
        self.remade(json.dumps(item()).encode() + b" " * (core.ITEM_CAP + 1))
        self.refused(self.admit(), "item_unreadable")
        self.remade(item())
        link = self.base / "link.json"
        link.symlink_to(self.fixture.item)
        self.assertIsInstance(self.admit(argv=["pick", str(link)]), shell.Admitted)

    def test_pick_admission_role_steps_are_refused_until_they_are_allowed(self):
        self.remade(item(steps=[{"name": "build", "command": None, "role": "builder", "time_limit_seconds": 60}]))
        self.refused(self.admit(), "role_step_not_enabled")
        self.refused(self.admit(allow_roles=True), "role_missing")

    def test_pick_admission_a_missing_setting_a_refused_location_and_a_refused_cabinet(self):
        for name in ("TREADLE_LEDGER", "TREADLE_STATE"):
            environ = {k: v for k, v in self.environ.items() if k != name}
            self.refused(self.admit(environ=environ), "setting_missing")
        self.refused(self.admit(environ={**self.environ, "TREADLE_STATE": str(self.fixture.root / "nope")}), "state_missing")
        self.refused(self.admit(environ={**self.environ, "TREADLE_LEDGER": "relative"}), "not_absolute")
        self.refused(self.admit(environ={**self.environ, "TREADLE_CABINET": ""}), "cabinet_missing")
        self.refused(self.admit(environ={**self.environ, "TREADLE_CABINET": str(self.fixture.treadle)}), "cabinet_overlap")
        self.no_pick_written()

    def test_pick_admission_a_folder_that_is_not_a_ledger_is_refused_and_a_failing_open_is_not_a_refusal(self):
        self.fixture.ledger.mkdir()
        (self.fixture.ledger / "stranger.txt").write_text("x")
        found = self.admit()
        self.assertIsInstance(found, core.Refusal)
        self.assertEqual(3, found.exit_code)
        self.fixture.ledger.joinpath("stranger.txt").unlink()
        self.fixture.ledger.rmdir()
        from treadle.shell.ledger import WriteFailed
        with mock.patch.object(Ledger, "open", side_effect=WriteFailed("git failed")):
            with self.assertRaises(WriteFailed):
                self.admit()

    def test_pick_admission_a_ledger_inside_the_worked_on_folder_is_refused(self):
        inside = self.fixture.root / "fixture"
        inside.mkdir()
        self.refused(self.admit(environ={**self.environ, "TREADLE_LEDGER": str(inside / "ledger")}), "inside_forbidden")

    def test_pick_admission_a_worked_on_folder_reached_through_a_link_is_still_an_overlap(self):
        self.remade(item(place={"fixture": "fixture", "repository": None, "outcome": None, "support": "support"}))
        (self.fixture.root / "fixture").symlink_to(self.fixture.support)
        self.refused(self.admit(), "overlaps_protected")

    def test_pick_admission_a_reach_plan_that_is_refused(self):
        self.remade(item(), support={})
        self.refused(self.admit(), "script_absent")
        self.remade(item(place={"fixture": "fixture", "repository": None, "outcome": None, "support": None}))
        self.refused(self.admit(), "support_absent")
        self.remade(item(may_see=["absent"]))
        self.refused(self.admit(), "folder_missing")

    def test_pick_admission_the_shuttle_checkout_rows(self):
        shuttle = self.fixture.shuttle
        self.refused(self.admit(environ={k: v for k, v in self.environ.items() if k != "TREADLE_SHUTTLE"}), "shuttle_path_missing")
        self.refused(self.admit(environ={**self.environ, "TREADLE_SHUTTLE": "shuttle"}), "shuttle_path_relative")
        self.refused(self.admit(environ={**self.environ, "TREADLE_SHUTTLE": str(self.base / "absent")}), "shuttle_path_absent")
        self.refused(self.admit(environ={**self.environ, "TREADLE_SHUTTLE": str(shuttle / "shuttle")}), "shuttle_path_not_checkout")
        plain = self.base / "plain"
        plain.mkdir()
        self.refused(self.admit(environ={**self.environ, "TREADLE_SHUTTLE": str(plain)}), "shuttle_path_not_checkout")
        link = self.base / "shuttle-link"
        link.symlink_to(shuttle)
        self.refused(self.admit(environ={**self.environ, "TREADLE_SHUTTLE": str(link)}), "shuttle_path_not_checkout")
        self.refused(self.admit(environ={**self.environ, "TREADLE_SHUTTLE": str(self.fixture.treadle)}), "shuttle_path_not_checkout")  # no shuttle package
        self.no_pick_written()

    def test_pick_admission_a_clean_branch_and_a_clean_detached_head_are_both_accepted(self):
        git(self.fixture.shuttle, "checkout", "-q", "--detach")
        git(self.fixture.treadle, "checkout", "-q", "--detach")
        self.assertIsInstance(self.admit(), shell.Admitted)

    def test_pick_admission_a_dirty_or_untracked_tree_is_refused_for_each_checkout(self):
        for which in ("shuttle", "treadle"):
            folder = getattr(self.fixture, which)
            with self.subTest(which=which):
                (folder / "new.py").write_text("x = 1\n")
                self.refused(self.admit(), "source_checkout_dirty")  # untracked code
                (folder / "new.py").unlink()
                self.assertIsInstance(self.admit(), shell.Admitted)
                tracked = next(p for p in folder.rglob("*") if p.is_file() and ".git" not in p.parts)
                original = tracked.read_bytes()
                tracked.write_bytes(original + b"\n# changed\n")
                self.refused(self.admit(), "source_checkout_dirty")
                tracked.write_bytes(original)
                self.assertIsInstance(self.admit(), shell.Admitted)

    def test_pick_admission_ignored_files_a_checkout_cannot_load_are_fine_and_any_other_is_a_change(self):
        folder = self.fixture.shuttle
        (folder / ".git/info/exclude").write_text("*.py\n*.pyc\n*.so\n.venv/\nnotes.txt\n*.txt\njson/\n")
        (folder / ".venv/lib").mkdir(parents=True)
        (folder / ".venv/lib/tool.py").write_text("x = 1\n")
        (folder / "shuttle/__pycache__").mkdir()
        (folder / "shuttle/__pycache__/x.pyc").write_bytes(b"\0")
        (folder / "notes.txt").write_text("n\n")
        self.assertIsInstance(self.admit(), shell.Admitted)
        for name in ("shuttle/ghost.py", "shuttle/evil.so", "top.py", "json.pyc", "json/__init__.py", "é.py", "docs/x.txt"):
            with self.subTest(name=name):
                target = folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"x = 1\n")
                self.refused(self.admit(), "source_checkout_dirty")
                target.unlink()
                if target.parent != folder and not any(target.parent.iterdir()):
                    target.parent.rmdir()
        self.assertIsInstance(self.admit(), shell.Admitted)

    def test_pick_admission_an_ignored_link_or_folder_at_the_top_with_a_bare_name_is_a_change(self):
        folder = self.fixture.shuttle
        (folder / ".git/info/exclude").write_text("json\nlinked\n")
        package = self.base / "elsewhere"
        package.mkdir()
        (package / "__init__.py").write_text("x = 1\n")
        (folder / "json").symlink_to(package)
        self.refused(self.admit(), "source_checkout_dirty")
        (folder / "json").unlink()
        (folder / "linked").symlink_to(package / "__init__.py")
        self.refused(self.admit(), "source_checkout_dirty")
        (folder / "linked").unlink()
        (folder / "json").write_text("plain\n")
        self.assertIsInstance(self.admit(), shell.Admitted)

    def test_pick_admission_a_listing_git_could_not_give_is_unknown_and_refuses(self):
        real = checkout_facts._git

        def failing(folder, *args):
            return None if args[:1] == ("ls-files",) else real(folder, *args)

        with mock.patch.object(checkout_facts, "_git", failing):
            facts = checkout_facts.git_root_facts(str(self.fixture.shuttle))
        self.assertIsNone(facts.ignored)
        self.assertTrue(facts.clean)

    def test_pick_admission_the_cabinet_is_apart_from_the_ledger_and_the_state_folder(self):
        cabinet = self.fixture.cabinet
        (cabinet / "roles/judge/st").mkdir()
        self.refused(self.admit(environ={**self.environ, "TREADLE_STATE": str(cabinet / "roles/judge/st")}), "cabinet_overlap")
        self.refused(self.admit(environ={**self.environ, "TREADLE_LEDGER": str(cabinet / "ledger")}), "cabinet_overlap")
        outer = self.base / "outer"
        (outer / "state").mkdir(parents=True)
        files = {path: (cabinet / path).read_bytes() for path in ("routing.json", "roles/judge/what.md", "models/stand-in/words.md")}
        for path, data in files.items():
            (outer / "state/cab" / path).parent.mkdir(parents=True, exist_ok=True)
            (outer / "state/cab" / path).write_bytes(data)
        environ = {**self.environ, "TREADLE_STATE": str(outer / "state"), "TREADLE_CABINET": str(outer / "state/cab")}
        self.refused(self.admit(environ=environ), "cabinet_overlap")
        self.no_pick_written()

    def test_pick_admission_the_checkouts_are_protected_from_a_declared_folder(self):
        for target in ("treadle-checkout", "shuttle-checkout"):  # each is a plain folder below the item root
            with self.subTest(target=target):
                self.remade(item(may_see=[target]))
                self.refused(self.admit(), "overlaps_protected")

    def test_pick_admission_the_row_of_a_fixture_inside_the_ledger_does_not_wait_for_the_cabinet(self):
        inside = self.fixture.root / "fixture"
        inside.mkdir()
        environ = {**self.environ, "TREADLE_LEDGER": str(inside / "ledger"), "TREADLE_CABINET": str(self.base / "no-cabinet")}
        self.refused(self.admit(environ=environ), "inside_forbidden")

    def test_pick_admission_a_shuttle_folder_without_its_main_file_is_not_a_shuttle_checkout(self):
        (self.fixture.shuttle / "shuttle/__main__.py").unlink()
        (self.fixture.shuttle / "shuttle/other.py").write_text("x = 1\n")
        git(self.fixture.shuttle, "add", "-A")
        git(self.fixture.shuttle, "commit", "-q", "-m", "no main")
        self.refused(self.admit(), "shuttle_path_not_checkout")

    def test_pick_admission_a_head_that_cannot_be_read_is_refused(self):
        empty = self.base / "empty-shuttle"
        (empty / "shuttle").mkdir(parents=True)
        (empty / "shuttle/__main__.py").write_text("\n")
        git(empty, "init", "-q", "-b", "main")
        self.refused(self.admit(environ={**self.environ, "TREADLE_SHUTTLE": str(empty)}), "source_head_unreadable")

    def test_pick_admission_the_treadle_checkout_must_be_a_checkout_root(self):
        inner = self.fixture.treadle / "treadle"
        self.refused(self.admit(treadle=inner), "treadle_checkout_unknown")
        self.refused(self.admit(treadle=self.base / "absent"), "treadle_checkout_unknown")
        (self.base / "elsewhere").mkdir()
        self.refused(self.admit(treadle=self.base / "elsewhere"), "treadle_checkout_unknown")

    def test_pick_admission_the_default_treadle_checkout_is_the_one_the_executing_package_is_in(self):
        script = "from treadle.shell import pick_admission as s; print(s.treadle_checkout())"
        run = subprocess.run([sys.executable, "-B", "-c", script], cwd=self.fixture.treadle, env=self.fixture.environ, capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout.strip()), (0, str(self.fixture.treadle)))
        script = (
            "import json, os, sys\nfrom treadle.shell import pick_admission as s\n"
            "found = s.admit_pick(['pick', sys.argv[1]], os.environ)\nprint(type(found).__name__, getattr(found, 'code', ''))"
        )
        run = subprocess.run([sys.executable, "-B", "-c", script, str(self.fixture.item)], cwd=self.fixture.treadle, env=self.fixture.environ, capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout.strip()), (0, "Admitted"), run.stderr)

    def test_pick_admission_an_unexpected_error_and_a_stop_pass_through_and_leave_no_ledger(self):
        for error in (RuntimeError("boom"), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__), mock.patch.object(checkout_facts, "git_root_facts", side_effect=error):
                with self.assertRaises(type(error)):
                    self.admit()
        self.assertFalse(self.fixture.ledger.exists())


class RepositoryMappingTests(Base):
    def with_map(self, text=None, **item_changes):
        files = dict(CABINET)
        if text is not None:
            files["repositories.json"] = text if isinstance(text, bytes) else json.dumps(text).encode()
        self.remade(item(**item_changes), cabinet=files)

    def local_clone(self, name="clone"):
        folder = self.base / name
        folder.mkdir()
        (folder / "a.txt").write_text("a\n")
        git(folder, "init", "-q", "-b", "main")
        git(folder, "add", "-A")
        git(folder, "commit", "-q", "-m", "one")
        return folder

    def place_of(self, repo="repo:owner/name"):
        return {"fixture": None, "repository": {"name": repo, "commit": COMMIT}, "outcome": None, "support": "support"}

    def test_pick_admission_an_absent_file_uses_the_built_in_url_and_an_empty_object_is_valid(self):
        self.with_map(None, place=self.place_of())
        found = self.admit()
        self.assertIsInstance(found, shell.Admitted)
        self.assertEqual((found.values.local_source, found.values.worked_on), (None, ()))
        self.with_map({}, place=self.place_of())
        self.assertIsInstance(self.admit(), shell.Admitted)

    def test_pick_admission_a_matching_entry_is_the_local_source_and_the_worked_on_root_even_with_changes(self):
        clone = self.local_clone()
        (clone / "a.txt").write_text("changed\n")
        (clone / "untracked").write_text("x\n")
        self.with_map({"repo:owner/name": str(clone), "repo:other/thing": str(self.local_clone("second"))}, place=self.place_of())
        found = self.admit()
        self.assertIsInstance(found, shell.Admitted)
        self.assertEqual((found.values.local_source, found.values.worked_on), (str(clone), (str(clone),)))

    def test_pick_admission_a_ledger_inside_a_mapped_checkout_is_refused(self):
        clone = self.local_clone()
        self.with_map({"repo:owner/name": str(clone)}, place=self.place_of())
        environ = {**self.environ, "TREADLE_LEDGER": str(clone / "ledger")}
        self.refused(self.admit(environ=environ), "inside_forbidden")

    def test_pick_admission_a_cabinet_inside_a_mapped_checkout_is_refused(self):
        clone = self.local_clone()
        self.with_map({"repo:owner/name": str(clone)}, place=self.place_of())
        (self.base / "cab-inside").mkdir()
        files = {path: (self.fixture.cabinet / path).read_bytes() for path in ("routing.json", "roles/judge/what.md", "models/stand-in/words.md")}
        files["repositories.json"] = json.dumps({"repo:owner/name": str(clone)}).encode()
        for path, data in files.items():
            target = clone / "cabinet" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        self.refused(self.admit(environ={**self.environ, "TREADLE_CABINET": str(clone / "cabinet")}), "cabinet_overlap")

    def test_pick_admission_a_present_but_invalid_mapping_is_refused(self):
        clone = self.local_clone()
        plain = self.base / "plain"
        plain.mkdir()
        link = self.base / "clone-link"
        link.symlink_to(clone)
        inside = clone / "sub"
        inside.mkdir()
        cases = {
            "not json": b"{",
            "an array": b"[]",
            "a duplicate key": b'{"repo:a/a": "/x", "repo:a/a": "/y"}',
            "a fixture key": json.dumps({"fixture:x": str(clone)}).encode(),
            "a relative path": json.dumps({"repo:a/a": "clone"}).encode(),
            "a path that is not there": json.dumps({"repo:a/a": str(self.base / "nope")}).encode(),
            "a folder that is not a checkout": json.dumps({"repo:a/a": str(plain)}).encode(),
            "a link at the path": json.dumps({"repo:a/a": str(link)}).encode(),
            "a folder inside a checkout": json.dumps({"repo:a/a": str(inside)}).encode(),
            "a .. in the path": json.dumps({"repo:a/a": f"{clone}/../clone"}).encode(),
            "over the cap": b" " * (core.MAPPING_CAP + 1),
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.with_map(text, place=self.place_of())
                self.refused(self.admit(), "repositories_unusable" if name == "over the cap" else "repositories_invalid")

    def test_pick_admission_a_bad_entry_that_is_not_the_matching_one_is_still_refused(self):
        self.with_map({"repo:owner/name": str(self.local_clone()), "repo:other/thing": str(self.base / "nope")}, place=self.place_of())
        self.refused(self.admit(), "repositories_invalid")

    def test_pick_admission_a_link_or_a_folder_at_the_file_is_unusable(self):
        self.with_map(None, place=self.place_of())
        target = self.base / "real.json"
        target.write_text("{}")
        (self.fixture.cabinet / "repositories.json").symlink_to(target)
        self.refused(self.admit(), "repositories_unusable")
        (self.fixture.cabinet / "repositories.json").unlink()
        (self.fixture.cabinet / "repositories.json").mkdir()
        self.refused(self.admit(), "repositories_unusable")

    def test_pick_admission_a_mapping_is_not_read_when_the_cabinet_is_refused(self):
        self.with_map({"repo:owner/name": "/x"}, place=self.place_of())
        self.refused(self.admit(environ={**self.environ, "TREADLE_CABINET": ""}), "cabinet_missing")


class StartTests(Base):
    def test_pick_admission_a_start_calls_start_pick_once_with_the_admitted_values(self):
        found = self.admit()
        with mock.patch.object(shell, "start_pick", return_value="session") as start:
            self.assertEqual("session", shell.start_admitted_pick(found, "greet-00000001"))
        start.assert_called_once_with(found.ledger, found.state, "greet-00000001", "greet", "fixture:fixture", LINE, item())

    def test_pick_admission_a_start_takes_the_line_and_commits_the_start(self):
        found = self.admit()
        with shell.start_admitted_pick(found, "greet-00000001") as session:
            self.assertEqual("greet-00000001", session.pick.pick)
            self.assertTrue((self.fixture.ledger / "picks/greet-00000001/item.json").is_file())
            self.assertEqual(item(), json.loads((self.fixture.ledger / "picks/greet-00000001/item.json").read_text()))
            with self.assertRaises(LineOpen):
                shell.start_admitted_pick(self.admit(), "greet-00000002")

    def test_pick_admission_an_id_already_used_is_a_write_refused_with_its_code(self):
        found = self.admit()
        with shell.start_admitted_pick(found, "greet-00000001"):
            pass
        with self.assertRaises(WriteRefused) as caught:
            shell.start_admitted_pick(self.admit(), "greet-00000001")
        self.assertEqual("pick_exists", caught.exception.code)


class PartsTests(Base):
    def test_pick_admission_path_kind_says_what_is_at_a_path(self):
        (self.base / "f").write_text("x")
        (self.base / "l").symlink_to(self.base / "f")
        self.assertEqual(
            ["folder", "other", "link", "missing"],
            [checkout_facts.path_kind(str(self.base / name)) for name in ("", "f", "l", "absent")] if False else [checkout_facts.path_kind(str(self.base)), checkout_facts.path_kind(str(self.base / "f")), checkout_facts.path_kind(str(self.base / "l")), checkout_facts.path_kind(str(self.base / "absent"))],
        )

    def test_pick_admission_git_root_facts_reports_root_head_and_cleanliness(self):
        folder = self.fixture.shuttle
        found = checkout_facts.git_root_facts(str(folder))
        self.assertEqual((found.root, found.head, found.clean), (str(folder), git(folder, "rev-parse", "HEAD"), True))
        (folder / "x.txt").write_text("x")
        self.assertFalse(checkout_facts.git_root_facts(str(folder)).clean)
        self.assertEqual(str(folder), checkout_facts.git_root_facts(str(folder / "shuttle")).root)
        self.assertEqual(core.GitFacts(None, None, None), checkout_facts.git_root_facts(str(self.base)))

    def test_pick_admission_git_root_facts_with_no_git_is_a_refusal(self):
        with mock.patch.object(checkout_facts.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertEqual("git_unavailable", checkout_facts.git_root_facts(str(self.base)).code)

    def test_pick_admission_git_runs_under_the_ledgers_environment_and_not_the_callers(self):
        seen = []
        real = subprocess.run

        def spy(*args, **kwargs):
            seen.append(kwargs["env"])
            return real(*args, **kwargs)

        with mock.patch.dict(os.environ, {"GIT_DIR": "/nowhere", "GIT_WORK_TREE": "/nowhere"}), mock.patch.object(checkout_facts.subprocess, "run", spy):
            self.assertTrue(checkout_facts.git_root_facts(str(self.fixture.shuttle)).clean)
        self.assertTrue(seen)
        with mock.patch.dict(os.environ, {"GIT_DIR": "/nowhere", "GIT_WORK_TREE": "/nowhere"}):
            wanted = ledger_core.git_environment(os.environ, os.devnull)
        self.assertNotIn("GIT_DIR", wanted)
        for env in seen:
            self.assertEqual(wanted, env)


if __name__ == "__main__":
    unittest.main()
