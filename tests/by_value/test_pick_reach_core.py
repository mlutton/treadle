"""The reach decisions, tested on values: no folder made, no process started, no clock.

Every row of the table has a test, in the order of the table, and so has the request the plan
feeds: the support script is reached only through the approved folder, references stay, the
cabinet stays private, and changes to the place are allowed only for command and role steps.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from treadle.core import pick_reach as core  # noqa: E402
from treadle.core import shuttle  # noqa: E402

ITEM = "/work/item"
REAL = "/work/item"  # the item root's real path
IDENTITY = (1, 100)
BARRED = (*core.BOX_OWN, ("the home folder", "/srv/account"), ("the runtime folder", "/run/account"))
CABINET = "/work/cabinet"


def folder(name, number):
    return core.Component(name, core.FOLDER, (1, number))


def walk_of(declared, *kinds):
    """A walk whose components are the declared path's names; `kinds` overrides a name's kind by index."""
    parts = core.declared_parts(declared)
    components = []
    for index, name in enumerate(parts):
        kind = kinds[index] if index < len(kinds) and kinds[index] is not None else core.FOLDER
        components.append(folder(name, 200 + index) if kind == core.FOLDER else core.Component(name, kind))
        if kind != core.FOLDER:
            break
    return core.Walk(declared, tuple(components))


def script_file(name="run.py"):
    return core.Component(name, core.FILE, (1, 900))


def facts(declared=("support",), *, kinds=None, script=None, root=core.Root(REAL, IDENTITY), barred=BARRED):
    walks = tuple(walk_of(d, *(kinds or {}).get(d, ())) for d in declared if core.declared_parts(d) is not None)
    return core.PathFacts(root, walks, script, barred)


def plan(support="support", may_see=(), script_name="run.py", path_facts=None, worked=("/work/repo",), protected=(CABINET, "/work/ledger", "/work/state", "/work/treadle", "/work/shuttle")):
    declared = core.declared_paths(support, may_see)
    if path_facts is None:
        path_facts = facts(declared, script=script_file(script_name) if script_name else None)
    return core.plan_reach(ITEM, worked, protected, support, list(may_see), script_name, path_facts)


class RefusedAtAdmission(unittest.TestCase):
    def refused(self, result, code):
        self.assertIsInstance(result, core.Refusal, result)
        self.assertEqual((result.exit_code, result.code), (3, code), result.message)
        self.assertNotIn("\n", result.message)

    def test_a_declared_folder_that_is_missing(self):
        for kinds in ([core.MISSING], [None, core.MISSING]):
            declared = "support" if len(kinds) == 1 else "support/inner"
            self.refused(plan(support=declared, path_facts=facts([declared], kinds={declared: kinds})), "folder_missing")

    def test_a_missing_may_see_folder(self):
        self.refused(plan(may_see=["tools"], path_facts=facts(["support", "tools"], kinds={"tools": [core.MISSING]}, script=script_file())), "folder_missing")

    def test_a_declared_path_that_is_not_a_folder(self):
        for kind in (core.FILE, core.OTHER):
            self.refused(plan(path_facts=facts(kinds={"support": [kind]})), "not_a_folder")

    def test_a_declared_path_that_is_linked_at_its_end(self):
        self.refused(plan(path_facts=facts(kinds={"support": [core.LINK]})), "folder_linked")

    def test_a_link_in_the_middle_of_a_declared_path(self):
        declared = "a/b/c"
        self.refused(plan(support=declared, path_facts=facts([declared], kinds={declared: [None, core.LINK]})), "folder_linked")

    def test_a_link_at_the_first_component(self):
        declared = "a/b"
        self.refused(plan(support=declared, path_facts=facts([declared], kinds={declared: [core.LINK]})), "folder_linked")

    def test_a_declared_path_that_escapes_the_item_root(self):
        for declared in ("/etc", "..", "../x", "a/../../x", "/work/item/support"):
            self.refused(plan(support=None, may_see=[declared], script_name=None, path_facts=facts(())), "escapes_item_root")

    def test_an_empty_declared_path_is_refused_and_a_dot_is_the_item_root(self):
        self.refused(plan(support="", path_facts=facts(())), "declared_empty")
        self.refused(plan(support=None, may_see=[""], script_name=None, path_facts=facts(())), "declared_empty")
        self.assertIsNone(core.declared_parts(""))
        self.assertEqual(core.declared_parts("."), ())

    def test_an_escape_is_refused_before_its_facts_are_read(self):
        self.refused(plan(support="..", path_facts=core.PathFacts(None, (), None, BARRED)), "escapes_item_root")

    def test_a_climb_is_refused_even_when_it_stays_inside(self):
        for declared in ("a/../support", "support/.."):
            self.refused(plan(support=declared, path_facts=facts(())), "escapes_item_root")

    def test_each_kind_of_root_overlaps_in_both_directions(self):
        # The ledger, state folder, cabinet, Treadle and Shuttle checkouts arrive as protected roots,
        # a worked-on repository or fixture as a worked-on root; both are checked the same way.
        for root in ("/work/item/support/inside", "/work/item/support", "/work/item", "/work", "/"):
            self.refused(core.plan_reach(ITEM, (), (root,), "support", [], None, facts(script=None)), "overlaps_protected")
            self.refused(core.plan_reach(ITEM, (root,), (), "support", [], None, facts(script=None)), "overlaps_protected")
            self.refused(core.plan_reach(ITEM, (), (root,), None, ["support"], None, facts(script=None)), "overlaps_protected")

    def test_the_default_roots_of_the_helper_do_not_touch_the_folder(self):
        self.assertIsInstance(plan(), core.Plan)

    def test_worked_on_roots_overlap_in_both_directions(self):
        for worked in ("/work/item/support", "/work/item/support/repo", "/work/item"):
            self.refused(core.plan_reach(ITEM, (worked,), (), "support", [], None, facts(script=None)), "overlaps_protected")

    def test_a_sibling_that_only_shares_a_prefix_does_not_overlap(self):
        result = core.plan_reach(ITEM, ("/work/item/support-two",), ("/work/item/sup",), "support", [], None, facts(script=None))
        self.assertIsInstance(result, core.Plan)

    def test_the_box_folders_and_the_account_folders_are_not_shown_whole(self):
        for real in ("/", *(path for _, path in core.BOX_OWN), "/srv/account", "/run/account"):
            there = core.Root(real, IDENTITY)
            result = core.plan_reach(real, (), (), ".", [], None, core.PathFacts(there, (core.Walk(".", ()),), None, BARRED))
            self.refused(result, "overlaps_protected")

    def test_a_folder_inside_the_box_folders_or_inside_home_is_allowed(self):
        for real in (core.BOX_OWN[0][1] + "/case", "/srv/account/code/item"):
            there = core.Root(real, IDENTITY)
            result = core.plan_reach(real, (), (), "support", [], None, core.PathFacts(there, (walk_of("support"),), None, BARRED))
            self.assertIsInstance(result, core.Plan, real)

    def test_facts_that_cannot_be_established(self):
        broken = {
            "no root": core.PathFacts(None, (), None, BARRED),
            "no walk for a path": core.PathFacts(core.Root(REAL, IDENTITY), (), None, BARRED),
            "unreadable component": facts(kinds={"support": [core.UNREADABLE]}),
            "walk stops short": core.PathFacts(core.Root(REAL, IDENTITY), (core.Walk("a/b", (folder("a", 1),)),), None, BARRED),
            "folder without identity": core.PathFacts(core.Root(REAL, IDENTITY), (core.Walk("support", (core.Component("support", core.FOLDER),)),), None, BARRED),
        }
        for what, path_facts in broken.items():
            declared = "a/b" if what == "walk stops short" else "support"
            self.refused(plan(support=declared, path_facts=path_facts), "facts_missing")

    def test_no_root_is_refused_when_only_a_script_was_asked_for(self):
        self.refused(plan(support=None, script_name="run.py", path_facts=core.PathFacts(None, (), None, BARRED)), "facts_missing")

    def test_required_support_is_absent(self):
        self.refused(plan(support=None, script_name="run.py", path_facts=facts(())), "support_absent")

    def test_required_script_is_absent(self):
        self.refused(plan(path_facts=facts(script=core.Component("run.py", core.MISSING))), "script_absent")

    def test_a_script_name_that_is_not_one_plain_name(self):
        for name in ("", ".", "..", "a/b", "/abs"):
            self.refused(plan(script_name=name, path_facts=facts(script=script_file(name))), "script_absent")

    def test_required_script_is_a_link(self):
        self.refused(plan(path_facts=facts(script=core.Component("run.py", core.LINK))), "script_linked")

    def test_required_script_is_nonregular(self):
        for kind in (core.OTHER, core.FILE):
            script = core.Component("run.py", kind)  # a "file" with no identity is not established either
            self.refused(plan(path_facts=facts(script=script)), "script_not_regular")

    def test_an_unreadable_script_cannot_be_established(self):
        self.refused(plan(path_facts=facts(script=core.Component("run.py", core.UNREADABLE))), "facts_missing")

    def test_script_facts_for_another_name_or_none_cannot_be_established(self):
        for script in (None, script_file("other.py")):
            self.refused(plan(path_facts=facts(script=script)), "facts_missing")

    def test_the_first_row_wins_when_a_path_fails_two_ways(self):
        both = facts(["support", "tools"], kinds={"support": [core.MISSING], "tools": [core.LINK]}, script=core.Component("run.py", core.LINK))
        self.refused(plan(may_see=["tools"], path_facts=both), "folder_missing")
        linked_first = facts(["support", "tools"], kinds={"tools": [core.LINK]}, script=core.Component("run.py", core.LINK))
        self.refused(plan(may_see=["tools"], path_facts=linked_first), "folder_linked")
        self.refused(plan(path_facts=facts(script=core.Component("run.py", core.LINK)), worked=("/work/item/support",)), "overlaps_protected")

    def test_a_refusal_is_one_line_even_when_a_name_holds_a_newline(self):
        result = plan(support="a\nb", path_facts=facts(["a\nb"], kinds={"a\nb": [core.MISSING]}))
        self.assertNotIn("\n", result.message)


class Accepted(unittest.TestCase):
    def test_the_support_folder_then_may_see_folders_in_order(self):
        result = plan(may_see=["tools", "lib/py"], path_facts=facts(["support", "tools", "lib/py"], script=script_file()))
        self.assertEqual(result.visible, ("/work/item/support", "/work/item/tools", "/work/item/lib/py"))
        self.assertEqual(result.support, "/work/item/support")
        self.assertEqual(result.script_path, "/work/item/support/run.py")

    def test_a_repeat_is_listed_once(self):
        result = plan(may_see=["./support", "tools"], path_facts=facts(["support", "./support", "tools"], script=script_file()))
        self.assertEqual(result.visible, ("/work/item/support", "/work/item/tools"))

    def test_no_extra_folders_gives_an_empty_list(self):
        result = plan(support=None, may_see=[], script_name=None, path_facts=core.PathFacts(None, (), None, BARRED))
        self.assertEqual(result.visible, ())
        self.assertIsNone(result.support)
        self.assertIsNone(result.script_path)

    def test_may_see_without_support_or_script(self):
        result = plan(support=None, may_see=["tools"], script_name=None, path_facts=facts(["tools"]))
        self.assertEqual(result.visible, ("/work/item/tools",))

    def test_support_without_a_script(self):
        result = plan(script_name=None, path_facts=facts())
        self.assertEqual(result.visible, ("/work/item/support",))
        self.assertIsNone(result.script_path)

    def test_the_item_root_as_a_real_path_under_a_root_of_slash(self):
        result = core.plan_reach("/", (), (), "support", [], None, core.PathFacts(core.Root("/", IDENTITY), (walk_of("support"),), None, BARRED))
        self.assertEqual(result.visible, ("/support",))

    def test_support_is_substituted_with_the_checked_path(self):
        result = plan()
        self.assertEqual(core.substitute_support(["python", "{support}/run.py"], result), ["python", "/work/item/support/run.py"])
        with self.assertRaises(ValueError):
            core.substitute_support(["python", "{support}"], plan(support=None, script_name=None, path_facts=facts(())))


class TheRequest(unittest.TestCase):
    def call(self, result, step, references=()):
        return shuttle.Call(
            request_id="r-1", purpose="command", thread="t", round=1, place="/places/p1", argv=["python", result.script_path],
            time_limit_seconds=5, changes_to_place=core.changes_to_place(step), records="/records",
            references=tuple(references), visible=result.visible,
        )

    def test_the_support_script_is_reached_only_through_the_approved_folder(self):
        result = plan(may_see=["tools"], path_facts=facts(["support", "tools"], script=script_file()))
        document = shuttle.build_document(self.call(result, "command_step"))
        self.assertEqual(document["reach"], {"visible": ["/work/item/support", "/work/item/tools"]})
        self.assertIn(result.script_path, [f"{p}/{result.script_name}" for p in document["reach"]["visible"]])

    def test_references_stay_individual_and_the_cabinet_is_not_added(self):
        reference = shuttle.Reference(name="outcome", path="/work/item/support/notes.txt", sha256="a" * 64, size=3)
        document = shuttle.build_document(self.call(plan(), "check", [reference]))
        self.assertEqual([r["path"] for r in document["references"]], ["/work/item/support/notes.txt"])
        self.assertEqual(document["reach"]["visible"], ["/work/item/support"])
        self.assertNotIn(CABINET, str(document))

    def test_no_extra_folders_leaves_the_reach_out(self):
        result = plan(support=None, may_see=[], script_name=None, path_facts=core.PathFacts(None, (), None, BARRED))
        document = shuttle.build_document(shuttle.Call(
            request_id="r-1", purpose="command", thread="t", round=1, place="/places/p1", argv=["true"],
            time_limit_seconds=5, changes_to_place=core.changes_to_place("facts"), records="/records", visible=result.visible))
        self.assertNotIn("reach", document)

    def test_changes_are_disallowed_for_facts_checks_and_judge_and_allowed_for_steps(self):
        self.assertEqual({s: core.changes_to_place(s) for s in core.CHANGES_TO_PLACE},
                         {"facts": False, "check": False, "judge": False, "command_step": True, "role_step": True})
        document = shuttle.build_document(self.call(plan(), "facts"))
        self.assertEqual(document["changes_to_place"], "not")
        document = shuttle.build_document(self.call(plan(), "command_step"))
        self.assertEqual(document["changes_to_place"], "allowed")

    def test_an_unknown_step_is_refused(self):
        with self.assertRaises(ValueError):
            core.changes_to_place("review")


class Recheck(unittest.TestCase):
    def setUp(self):
        self.plan = plan(may_see=["tools"], path_facts=facts(["support", "tools"], script=script_file()))
        self.same = facts(["support", "tools"], script=script_file())

    def test_the_same_facts_pass(self):
        self.assertIsNone(core.recheck_reach(self.plan, self.same))

    def refused(self, found, code):
        result = core.recheck_reach(self.plan, found)
        self.assertEqual((result.exit_code, result.code), (4, code), result.message)
        self.assertIn("prior committed state stays", result.message)

    def test_a_folder_replaced_by_another_with_the_same_name(self):
        other = core.Walk("tools", (core.Component("tools", core.FOLDER, (1, 777)),))
        self.refused(core.PathFacts(self.same.root, (self.same.walks[0], other), self.same.script, BARRED), "reach_changed")

    def test_a_folder_that_became_a_link_or_went_missing(self):
        for kind in (core.LINK, core.MISSING, core.FILE):
            found = facts(["support", "tools"], kinds={"tools": [kind]}, script=script_file())
            self.refused(found, "reach_changed")

    def test_an_interior_component_that_changed(self):
        deep = plan(support="a/b", path_facts=facts(["a/b"], script=script_file()))
        moved = core.Walk("a/b", (folder("a", 999), folder("b", 201)))
        result = core.recheck_reach(deep, core.PathFacts(self.same.root, (moved,), script_file(), BARRED))
        self.assertEqual(result.code, "reach_changed")

    def test_the_item_root_replaced(self):
        found = facts(["support", "tools"], script=script_file(), root=core.Root(REAL, (1, 5)))
        self.refused(found, "reach_changed")
        found = facts(["support", "tools"], script=script_file(), root=core.Root("/elsewhere", IDENTITY))
        self.refused(found, "reach_changed")

    def test_the_script_replaced_or_turned_into_a_link(self):
        for script in (core.Component("run.py", core.FILE, (1, 901)), core.Component("run.py", core.LINK), core.Component("run.py", core.MISSING)):
            self.refused(facts(["support", "tools"], script=script), "reach_changed")

    def test_facts_that_cannot_be_found_again(self):
        unreadable = facts(["support", "tools"], kinds={"tools": [core.UNREADABLE]}, script=script_file())
        for found in (
            core.PathFacts(None, (), None, BARRED),
            unreadable,
            facts(["support", "tools"], script=core.Component("run.py", core.UNREADABLE)),
            facts(["support", "tools"], script=None),
            facts(["support"], script=script_file()),
        ):
            self.refused(found, "reach_not_rechecked")

    def test_a_plan_with_nothing_declared_passes_on_a_root_that_is_gone(self):
        empty = plan(support=None, may_see=[], script_name=None, path_facts=core.PathFacts(None, (), None, BARRED))
        self.assertIsNone(core.recheck_reach(empty, core.PathFacts(None, (), None, BARRED)))


if __name__ == "__main__":
    unittest.main()
