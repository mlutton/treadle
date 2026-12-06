"""The reach facts on real disk: folders made in a temporary folder, read through the shell and judged by the core.

No process is started and nothing is written outside the test's own temporary folder.
"""

import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import pick_reach as core  # noqa: E402
from treadle.shell import pick_reach as shell  # noqa: E402

NOT_ROOT = os.geteuid() != 0


class Tree(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name).resolve()
        self.item = self.base / "item"
        (self.item / "support").mkdir(parents=True)
        (self.item / "tools" / "lib").mkdir(parents=True)
        (self.item / "support" / "run.py").write_text("print('hi')\n")
        self.elsewhere = self.base / "elsewhere"
        self.elsewhere.mkdir()

    def plan(self, support="support", may_see=(), script="run.py", item=None, protected=(), worked=()):
        item = str(item or self.item)
        declared = core.declared_paths(support, list(may_see))
        found = shell.reach_path_facts(item, declared, script)
        return core.plan_reach(item, worked, protected, support, list(may_see), script, found)

    def refused(self, result, code):
        self.assertIsInstance(result, core.Refusal, result)
        self.assertEqual((result.exit_code, result.code), (3, code), result.message)


class Facts(Tree):
    def test_an_accepted_tree(self):
        result = self.plan(may_see=["tools", "tools/lib"])
        self.assertEqual(result.visible, tuple(str(self.item / p) for p in ("support", "tools", "tools/lib")))
        self.assertEqual(result.script_path, str(self.item / "support" / "run.py"))

    def test_nothing_declared_needs_no_facts_of_the_root(self):
        result = self.plan(support=None, script=None, item=self.base / "gone")
        self.assertEqual(result.visible, ())

    def test_the_item_root_named_through_a_link_is_established_by_its_real_path(self):
        link = self.base / "link"
        link.symlink_to(self.item)
        result = self.plan(item=link)
        self.assertEqual(result.visible, (str(self.item / "support"),))
        self.assertEqual(result.root.real, str(self.item))

    def test_an_item_root_that_is_missing_or_a_file(self):
        (self.base / "file").write_text("x")
        for item in (self.base / "gone", self.base / "file"):
            self.refused(self.plan(item=item), "facts_missing")

    def test_a_declared_folder_that_is_missing(self):
        self.refused(self.plan(may_see=["nothing"]), "folder_missing")
        self.refused(self.plan(may_see=["tools/nothing"]), "folder_missing")

    def test_a_declared_path_that_is_a_file_or_runs_through_one(self):
        self.refused(self.plan(may_see=["support/run.py"]), "not_a_folder")
        self.refused(self.plan(may_see=["support/run.py/more"]), "not_a_folder")

    def test_a_declared_path_that_is_a_special_file(self):
        os.mkfifo(self.item / "pipe")
        self.refused(self.plan(may_see=["pipe"]), "not_a_folder")

    def test_a_link_at_the_end_in_the_middle_and_at_the_start(self):
        (self.item / "end").symlink_to(self.item / "tools")
        (self.item / "tools" / "mid").symlink_to(self.elsewhere)
        (self.item / "start").symlink_to(self.elsewhere)
        for declared in ("end", "tools/mid", "tools/mid/deeper", "start", "start/x"):
            self.refused(self.plan(may_see=[declared]), "folder_linked")

    def test_a_broken_link_is_a_link(self):
        (self.item / "dead").symlink_to(self.base / "nowhere")
        self.refused(self.plan(may_see=["dead"]), "folder_linked")

    def test_a_support_path_that_is_linked(self):
        (self.item / "sup2").symlink_to(self.item / "support")
        self.refused(self.plan(support="sup2"), "folder_linked")

    def test_an_escape(self):
        for declared in ("..", "../elsewhere", "support/../../elsewhere", str(self.elsewhere)):
            self.refused(self.plan(may_see=[declared]), "escapes_item_root")

    def test_a_climb_is_refused_even_through_a_link_or_a_missing_name(self):
        (self.item / "ln").symlink_to(self.elsewhere)
        for declared in ("tools/../tools/lib", "ln/../support", "nothing/../support"):
            self.refused(self.plan(may_see=[declared]), "escapes_item_root")

    @unittest.skipUnless(NOT_ROOT, "a superuser can read a folder whose mode forbids it")
    def test_an_unreadable_folder_cannot_be_established(self):
        locked = self.item / "locked"
        (locked / "inner").mkdir(parents=True)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        self.refused(self.plan(may_see=["locked"]), "facts_missing")
        self.refused(self.plan(may_see=["locked/inner"]), "facts_missing")

    @unittest.skipUnless(NOT_ROOT, "a superuser can read a folder whose mode forbids it")
    def test_an_unreadable_item_root_cannot_be_established(self):
        self.item.chmod(0)
        self.addCleanup(self.item.chmod, 0o755)
        self.refused(self.plan(), "facts_missing")

    @unittest.skipUnless(NOT_ROOT, "a superuser can read a folder whose mode forbids it")
    def test_an_unreadable_support_folder_cannot_be_established(self):
        support = self.item / "support"
        support.chmod(0)
        self.addCleanup(support.chmod, 0o755)
        self.refused(self.plan(), "facts_missing")

    def test_a_missing_support_declaration_with_a_script(self):
        self.refused(self.plan(support=None), "support_absent")

    def test_a_script_that_is_missing_a_link_a_folder_or_a_pipe(self):
        support = self.item / "support"
        self.refused(self.plan(script="absent.py"), "script_absent")
        (support / "ln.py").symlink_to(support / "run.py")
        self.refused(self.plan(script="ln.py"), "script_linked")
        (support / "dir.py").mkdir()
        self.refused(self.plan(script="dir.py"), "script_not_regular")
        os.mkfifo(support / "pipe.py")
        self.refused(self.plan(script="pipe.py"), "script_not_regular")

    def test_a_script_that_is_a_dangling_link(self):
        (self.item / "support" / "dead.py").symlink_to(self.base / "nowhere")
        self.refused(self.plan(script="dead.py"), "script_linked")

    def test_a_script_named_in_a_subfolder_is_not_a_direct_child(self):
        (self.item / "support" / "sub").mkdir()
        (self.item / "support" / "sub" / "a.py").write_text("x")
        self.refused(self.plan(script="sub/a.py"), "script_absent")

    def test_overlap_with_each_kind_of_root_in_both_directions(self):
        inside = str(self.item / "support" / "x")
        for what, roots in {
            "a root inside the folder": (inside,),
            "a root that holds the folder": (str(self.base),),
            "the folder itself": (str(self.item / "support"),),
        }.items():
            self.refused(self.plan(protected=roots), "overlaps_protected")
            self.refused(self.plan(worked=roots), "overlaps_protected")

    def test_a_root_beside_the_folder_is_no_overlap(self):
        self.assertIsInstance(self.plan(protected=(str(self.elsewhere),), worked=(str(self.item / "support-x"),)), core.Plan)

    def test_the_folder_that_holds_the_checkout_of_shuttle_is_refused_and_one_beside_it_is_not(self):
        checkout = self.item / "tools" / "shuttle"
        checkout.mkdir()
        self.refused(self.plan(may_see=["tools"], protected=(str(checkout),)), "overlaps_protected")
        self.assertIsInstance(self.plan(may_see=["tools/lib"], protected=(str(checkout),)), core.Plan)

    def test_the_account_folders_are_barred_and_hold_the_user_home(self):
        facts = shell.reach_path_facts(str(self.item), [], None)
        names = [what for what, _ in facts.barred]
        self.assertEqual(names[:3], [what for what, _ in core.BOX_OWN])
        self.assertIn("the home folder", names)
        self.assertIn("the runtime folder", names)
        self.assertTrue(all(path.startswith("/") for _, path in facts.barred))


class Mutations(Tree):
    """Each test fails when one safeguard of the shell's walk is taken out; the name says which."""

    def test_an_item_root_that_can_be_read_but_not_searched_cannot_be_established(self):
        if not NOT_ROOT:
            self.skipTest("a superuser can search a folder whose mode forbids it")
        self.item.chmod(0o444)
        self.addCleanup(self.item.chmod, 0o755)
        self.refused(self.plan(), "facts_missing")
        self.refused(self.plan(support=None, may_see=["tools"], script=None), "facts_missing")

    def test_a_link_that_the_name_check_misreports_as_a_folder_is_not_followed_on_open(self):
        (self.item / "ln").symlink_to(self.item / "tools")
        following = lambda name, parent: os.stat(name, dir_fd=parent)  # noqa: E731
        with mock.patch.object(shell, "_look", side_effect=following):
            self.refused(self.plan(may_see=["ln"]), "facts_missing")

    def test_a_root_whose_real_path_leads_elsewhere_is_not_established(self):
        real = os.path.realpath
        lies = lambda path: str(self.elsewhere) if path == str(self.item) else real(path)  # noqa: E731
        with mock.patch.object(shell, "_real", side_effect=lies):
            self.refused(self.plan(), "facts_missing")

    def test_a_real_path_with_a_link_in_it_is_not_walked(self):
        (self.base / "alias").symlink_to(self.item)
        real = os.path.realpath
        lies = lambda path: str(self.base / "alias") if path == str(self.item) else real(path)  # noqa: E731
        with mock.patch.object(shell, "_real", side_effect=lies):
            self.refused(self.plan(), "facts_missing")

    def test_a_folder_swapped_between_the_look_and_the_open_is_not_established(self):
        other = os.stat(self.elsewhere)
        look = shell._look

        def swapped(name, parent):
            return other if name == "tools" else look(name, parent)

        with mock.patch.object(shell, "_look", side_effect=swapped):
            self.refused(self.plan(may_see=["tools"]), "facts_missing")


class AccountFolders(Tree):
    def test_an_account_that_cannot_be_found_refuses_everything(self):
        with mock.patch.object(shell.pwd, "getpwuid", side_effect=KeyError("no account")):
            self.refused(self.plan(), "facts_missing")


class Recheck(Tree):
    def setUp(self):
        super().setUp()
        self.accepted = self.plan(may_see=["tools"])

    def test_nothing_changed(self):
        self.assertIsNone(shell.recheck_reach(self.accepted))

    def refused(self, code):
        result = shell.recheck_reach(self.accepted)
        self.assertEqual((result.exit_code, result.code), (4, code), result.message)

    def test_a_folder_swapped_for_another_of_the_same_name(self):
        (self.item / "tools").rename(self.item / "tools-old")
        (self.item / "tools").mkdir()
        self.refused("reach_changed")

    def test_a_folder_that_became_a_link(self):
        (self.item / "tools").rename(self.item / "tools-old")
        (self.item / "tools").symlink_to(self.item / "tools-old")
        self.refused("reach_changed")

    def test_a_folder_that_went_missing(self):
        (self.item / "tools" / "lib").rmdir()
        (self.item / "tools").rmdir()
        self.refused("reach_changed")

    def test_the_script_replaced(self):
        script = self.item / "support" / "run.py"
        script.rename(self.item / "support" / "old.py")
        script.write_text("print('other')\n")
        self.refused("reach_changed")

    def test_the_script_turned_into_a_link(self):
        script = self.item / "support" / "run.py"
        script.unlink()
        script.symlink_to(self.elsewhere / "x.py")
        self.refused("reach_changed")

    def test_the_item_root_replaced(self):
        (self.item).rename(self.base / "item-old")
        fresh = self.base / "item"
        (fresh / "support").mkdir(parents=True)
        (fresh / "tools").mkdir()
        (fresh / "support" / "run.py").write_text("x")
        self.refused("reach_changed")

    def test_the_item_root_gone(self):
        (self.item / "tools" / "lib").rmdir()
        (self.item / "tools").rmdir()
        (self.item / "support" / "run.py").unlink()
        (self.item / "support").rmdir()
        self.item.rmdir()
        self.refused("reach_not_rechecked")

    @unittest.skipUnless(NOT_ROOT, "a superuser can read a folder whose mode forbids it")
    def test_a_folder_that_can_no_longer_be_read(self):
        tools = self.item / "tools"
        tools.chmod(0)
        self.addCleanup(tools.chmod, 0o755)
        self.refused("reach_not_rechecked")

    @unittest.skipUnless(NOT_ROOT, "a superuser can read a folder whose mode forbids it")
    def test_a_support_folder_that_can_no_longer_be_read(self):
        support = self.item / "support"
        support.chmod(0)
        self.addCleanup(support.chmod, 0o755)
        self.refused("reach_not_rechecked")


if __name__ == "__main__":
    unittest.main()
