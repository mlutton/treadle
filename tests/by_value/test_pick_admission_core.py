"""What Treadle decides when it admits a pick, tested on values: no disk, no process, no folder made."""

import json
import unittest
from pathlib import Path

from treadle.core import ledger
from treadle.core import pick_command as core
from treadle.core import pick_reach, pick_routing

ROOT = Path(__file__).resolve().parents[2]
ITEM_SHAPE = json.loads((ROOT / "treadle" / "data" / "item-1.json").read_text(encoding="utf-8"))
LINE = "repo:owner/name#12"
OWN, SHUTTLE = "/work/own", "/work/shuttle"
COMMIT_A, COMMIT_B = "a" * 40, "b" * 40
ARGV = ["pick", "/work/items/item.json"]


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


def read(document=None, allow_roles=False):
    data = document if isinstance(document, bytes) else json.dumps(item() if document is None else document).encode()
    return core.ItemRead(data, ITEM_SHAPE, allow_roles)


def checkout(path, head=COMMIT_A, clean=True, package=False, **changes):
    made = dict(path=path, real=path, kind="folder", git=core.GitFacts(path, head, clean, ()), package=package)
    made.update(changes)
    return core.Checkout(**made)


def good_roots(**changes):
    made = dict(own=checkout(OWN), shuttle=checkout(SHUTTLE, COMMIT_B, package=True), shuttle_setting=SHUTTLE, repositories=core.Repositories(()))
    made.update(changes)
    return core.RootFacts(**made)


CABINET = pick_routing.Cabinet("/work/cabinet", pick_routing.Routing("0" * 64, {}), {})
SETTINGS = core.SettingsFacts(ledger.Settings("/work/ledger", "/work/state"), core.Located("/work/ledger", "/work/state"))


def admit(argv=ARGV, settings=SETTINGS, item_result=None, roots=None, cabinet=CABINET, reach=(), item_root="/work/items", worked_on=()):
    judged = core.judge_item(read()) if item_result is None else item_result
    return core.check_admission(argv, settings, judged, good_roots() if roots is None else roots, cabinet, reach, item_root, worked_on)


def code(result):
    assert isinstance(result, core.Refusal), result
    return result.code, result.exit_code


class TheTableTests(unittest.TestCase):
    def test_pick_admission_a_good_pick_is_admitted_with_both_commits_and_the_item_hash(self):
        result = admit(worked_on=("/work/items/fixture",))
        self.assertIsInstance(result, core.Admission)
        self.assertEqual((result.own_commit, result.shuttle_commit), (COMMIT_A, COMMIT_B))
        self.assertEqual((result.own_root, result.shuttle_root, result.item_root), (OWN, SHUTTLE, "/work/items"))
        self.assertEqual((result.item.item_id, result.item.line_of_work, result.local_source), ("greet", LINE, None))
        self.assertEqual(result.item_sha256, core.sha256(json.dumps(item()).encode()).hexdigest())
        self.assertEqual(result.worked_on, ("/work/items/fixture",))

    def test_pick_admission_wrong_argv_is_usage_exit_2(self):
        for argv in (["pick"], [], ["pick", "a", "b"], ["place", "a"], ["pick", ""], ["pick", "-h"], ["pick", "a\x00b"], ["pick", 3], "pick x", None):
            with self.subTest(argv=argv):
                self.assertEqual(("usage", 2), code(core.check_admission(argv, None, None, None, None, None)))
        self.assertEqual("/a/item.json", core.check_argv(["pick", "/a/item.json"]))

    def test_pick_admission_an_unreadable_item_is_refused(self):
        refusal = core.refuse("item_unreadable", "no")
        self.assertEqual(("item_unreadable", 3), code(admit(item_result=core.judge_item(refusal))))
        for data in (b"{", b"", b'{"a": 1, "a": 2}', b"\xff"):
            with self.subTest(data=data):
                self.assertEqual(("item_unreadable", 3), code(core.judge_item(read(data))))

    def test_pick_admission_an_item_version_other_than_the_latest_is_unsupported(self):
        for document in (item(schema="item/0"), {k: v for k, v in item().items() if k != "schema"}, item(schema="item/2"), item(schema=None)):
            with self.subTest(schema=document.get("schema")):
                self.assertEqual(("item_version_unsupported", 3), code(core.judge_item(read(document))))

    def test_pick_admission_an_item_06a_refuses_is_refused_with_its_code(self):
        self.assertEqual(("bad_item", 3), code(core.judge_item(read(item(id="a" * 41)))))
        self.assertEqual(("bad_item", 3), code(core.judge_item(read([]))))
        self.assertEqual(("item_id_leading_dash", 3), code(core.judge_item(read(item(id="-x")))))
        roles = item(steps=[{"name": "build", "command": None, "role": "builder", "time_limit_seconds": 60}])
        self.assertEqual(("role_step_not_enabled", 3), code(core.judge_item(read(roles))))
        judged = core.judge_item(read(roles, allow_roles=True))
        self.assertEqual(("builder",), judged.roles)

    def test_pick_admission_a_missing_or_invalid_setting_is_refused(self):
        for environ in ({}, {"TREADLE_LEDGER": "/l"}, {"TREADLE_STATE": "/s"}, {"TREADLE_LEDGER": " ", "TREADLE_STATE": "/s"}):
            with self.subTest(environ=environ):
                self.assertEqual(("setting_missing", 3), code(admit(settings=core.SettingsFacts(ledger.read_settings(environ), None))))

    def test_pick_admission_a_refused_location_is_refused(self):
        refused = core.refuse("inside_forbidden", "the ledger is inside the worked-on repository")
        self.assertEqual(("inside_forbidden", 3), code(admit(settings=core.SettingsFacts(SETTINGS.read, refused))))

    def test_pick_admission_a_refused_cabinet_is_refused(self):
        refusal = pick_routing.Refusal("admission", "cabinet_missing", "no cabinet", 3)
        self.assertEqual(("cabinet_missing", 3), code(admit(cabinet=refusal)))
        self.assertEqual(("cabinet_overlap", 3), code(admit(cabinet=core.refuse("cabinet_overlap", "x"))))

    def test_pick_admission_a_refused_reach_plan_is_refused(self):
        self.assertEqual(("overlaps_protected", 3), code(admit(reach=pick_reach.Refusal(3, "overlaps_protected", "x"))))

    def test_pick_admission_the_shuttle_path_rows(self):
        cases = [
            ("shuttle_path_missing", None, checkout("/x")),
            ("shuttle_path_missing", "  ", checkout("/x")),
            ("shuttle_path_relative", "shuttle", checkout("shuttle", real=None, kind=None, git=None)),
            ("shuttle_path_absent", SHUTTLE, checkout(SHUTTLE, kind="missing", git=None)),
            ("shuttle_path_not_checkout", SHUTTLE, checkout(SHUTTLE, kind="link", git=None)),
            ("shuttle_path_not_checkout", SHUTTLE, checkout(SHUTTLE, kind="other", git=None)),
            ("shuttle_path_not_checkout", SHUTTLE, checkout(SHUTTLE, kind="unreadable", git=None)),
            ("shuttle_path_not_checkout", SHUTTLE, checkout(SHUTTLE, real="/elsewhere", package=True)),
            ("shuttle_path_not_checkout", SHUTTLE, checkout(SHUTTLE, git=core.GitFacts(None, None, None), package=True)),
            ("shuttle_path_not_checkout", SHUTTLE, checkout(SHUTTLE, git=core.refuse("git_unavailable", "no git"), package=True)),
            ("shuttle_path_not_checkout", SHUTTLE, checkout(SHUTTLE, git=core.GitFacts("/work", COMMIT_B, True, ()), package=True)),
            ("shuttle_path_not_checkout", SHUTTLE, checkout(SHUTTLE, package=False)),
        ]
        for expected, setting, shuttle in cases:
            with self.subTest(expected=expected, shuttle=shuttle):
                self.assertEqual((expected, 3), code(admit(roots=good_roots(shuttle=shuttle, shuttle_setting=setting))))

    def test_pick_admission_a_trailing_slash_on_the_shuttle_path_is_the_same_path(self):
        roots = good_roots(shuttle=checkout(SHUTTLE + "/", COMMIT_B, package=True, real=SHUTTLE, git=core.GitFacts(SHUTTLE, COMMIT_B, True, ())), shuttle_setting=SHUTTLE + "/")
        self.assertIsInstance(admit(roots=roots), core.Admission)

    def test_pick_admission_the_treadle_checkout_must_be_established(self):
        for own in (checkout(OWN, kind="missing", git=None), checkout(OWN, real="/other"), checkout(OWN, git=core.GitFacts(None, None, None)),
                    checkout(OWN, git=core.GitFacts("/work", COMMIT_A, True, ())), checkout(None, real=None, kind=None, git=None)):
            with self.subTest(own=own):
                self.assertEqual(("treadle_checkout_unknown", 3), code(admit(roots=good_roots(own=own))))

    def test_pick_admission_a_head_that_cannot_be_read_is_refused_for_each_checkout(self):
        for bad in (None, "", "abc", "A" * 40, "a" * 41):
            with self.subTest(head=bad):
                self.assertEqual(("source_head_unreadable", 3), code(admit(roots=good_roots(own=checkout(OWN, head=bad)))))
                self.assertEqual(("source_head_unreadable", 3), code(admit(roots=good_roots(shuttle=checkout(SHUTTLE, head=bad, package=True)))))

    def test_pick_admission_an_ignored_file_is_harmless_only_when_it_is_known_to_be(self):
        """The table of cases (each a path git ignores): fail closed, so what is not listed harmless counts."""
        def dirty(*ignored):
            return core.ignored_code(core.GitFacts(OWN, COMMIT_A, True, ignored))
        harmless = (
            "__pycache__/x.cpython-312.pyc", "treadle/__pycache__/x.cpython-312.pyc", "a/b/__pycache__/y.pyc",
            ".venv/lib/x.py", ".venv/bin/python", ".idea/x", "notes.txt", "Makefile", "x.cfg", "json", "__pycache__",
        )
        for path in harmless:
            with self.subTest(harmless=path):
                self.assertFalse(dirty(path))
        counts = (
            "treadle/x.py", "treadle/ext.so", "treadle/data/x.json", "treadle/x.pyc", "setup.py", "evil.so", "evil.pyc", "x.pth", "x.pyd",
            "x.zip", "x.egg", "x.whl", "x.pyz", "json/__init__.py", "json.pyc", "docs/x.py", "docs/notes.txt", "shuttle/x.py",
            "x/__pycache__/y.txt", "__pycache__/y", "é.py", "shuttle/é.so",
        )
        for path in counts:
            with self.subTest(counts=path):
                self.assertTrue(dirty(path))
        self.assertTrue(dirty("notes.txt", "json/__init__.py"))
        linked = core.GitFacts(OWN, COMMIT_A, True, ("json", "notes.txt"), ("json",))
        self.assertTrue(core.ignored_code(linked))
        self.assertFalse(core.ignored_code(core.GitFacts(OWN, COMMIT_A, True, ("notes.txt",), ("json",))))  # a name not ignored is not judged
        self.assertFalse(dirty())
        self.assertIsNone(core.ignored_code(core.GitFacts(OWN, COMMIT_A, True, None)))
        self.assertIsNone(core.ignored_code(core.GitFacts(OWN, COMMIT_A, True)))  # not said is not none ignored

    def test_pick_admission_a_checkout_with_ignored_code_or_an_unknown_ignored_list_is_refused(self):
        for ignored in (("json.pyc",), ("treadle/hidden.so",), None):
            with self.subTest(ignored=ignored):
                for roots in (good_roots(own=checkout(OWN, git=core.GitFacts(OWN, COMMIT_A, True, ignored))),
                              good_roots(shuttle=checkout(SHUTTLE, COMMIT_B, package=True, git=core.GitFacts(SHUTTLE, COMMIT_B, True, ignored)))):
                    self.assertEqual(("source_checkout_dirty", 3), code(admit(roots=roots)))

    def test_pick_admission_the_cabinet_and_the_ledger_and_state_folder_may_not_hold_or_be_in_one_another(self):
        located = core.Located("/w/ledger", "/w/state")
        self.assertIsNone(core.cabinet_apart(located, "/w/cabinet"))
        for cabinet in ("/w/cabinet", "/w/ledger", "/w/state", "/w/ledger/inner", "/w/state/inner", "/w", "/"):
            with self.subTest(cabinet=cabinet):
                found = core.cabinet_apart(located, cabinet)
                self.assertEqual(None if cabinet == "/w/cabinet" else ("cabinet_overlap", 3), None if found is None else code(found))
        self.assertEqual(("cabinet_overlap", 3), code(core.cabinet_apart(core.Located("/w/cabinet/l", "/s"), "/w/cabinet")))
        self.assertEqual(("cabinet_overlap", 3), code(core.cabinet_apart(core.Located("/l", "/w/cabinet/roles/judge/st"), "/w/cabinet")))

    def test_pick_admission_a_checkout_that_is_not_clean_is_refused_and_so_is_one_that_could_not_be_checked(self):
        for clean in (False, None):
            with self.subTest(clean=clean):
                self.assertEqual(("source_checkout_dirty", 3), code(admit(roots=good_roots(own=checkout(OWN, clean=clean)))))
                self.assertEqual(("source_checkout_dirty", 3), code(admit(roots=good_roots(shuttle=checkout(SHUTTLE, COMMIT_B, clean=clean, package=True)))))

    def test_pick_admission_an_invalid_mapping_is_refused_last(self):
        refusal = core.refuse("repositories_invalid", "x")
        self.assertEqual(("repositories_invalid", 3), code(admit(roots=good_roots(repositories=refusal))))

    def test_pick_admission_an_unexpected_error_and_a_stop_are_exit_4_and_left_to_the_boundary(self):
        self.assertEqual(4, core.LOCAL_EXIT)
        with self.assertRaises(ValueError):  # a stage nothing excused was not looked at: a mistake of the shell, never a refusal
            core.check_admission(ARGV, SETTINGS, core.judge_item(read()), None, CABINET, ())

    def test_pick_admission_the_first_row_of_the_order_wins(self):
        bad_item = core.judge_item(read(item(schema="item/0")))
        everything = dict(
            settings=core.SettingsFacts(ledger.read_settings({}), None), cabinet=core.refuse("cabinet_missing", "x"),
            reach=core.refuse("support_absent", "x"),
            roots=good_roots(shuttle_setting=None, own=checkout(OWN, clean=False), repositories=core.refuse("repositories_invalid", "x")),
        )
        self.assertEqual(("usage", 2), code(core.check_admission(["pick"], None, None, None, None, None)))
        self.assertEqual(("item_version_unsupported", 3), code(admit(item_result=bad_item, **everything)))
        self.assertEqual(("setting_missing", 3), code(admit(**everything)))
        everything["settings"] = core.SettingsFacts(SETTINGS.read, core.refuse("inside_forbidden", "x"))
        self.assertEqual(("inside_forbidden", 3), code(admit(**everything)))
        everything["settings"] = SETTINGS
        self.assertEqual(("cabinet_missing", 3), code(admit(**everything)))
        everything["cabinet"] = CABINET
        self.assertEqual(("support_absent", 3), code(admit(**everything)))
        everything["reach"] = ()
        self.assertEqual(("shuttle_path_missing", 3), code(admit(**everything)))
        everything["roots"] = good_roots(own=checkout(OWN, clean=False, head=None), repositories=core.refuse("repositories_invalid", "x"))
        self.assertEqual(("source_head_unreadable", 3), code(admit(**everything)))
        everything["roots"] = good_roots(own=checkout(OWN, clean=False), repositories=core.refuse("repositories_invalid", "x"))
        self.assertEqual(("source_checkout_dirty", 3), code(admit(**everything)))
        everything["roots"] = good_roots(repositories=core.refuse("repositories_invalid", "x"))
        self.assertEqual(("repositories_invalid", 3), code(admit(**everything)))


class RepositoriesTests(unittest.TestCase):
    def parse(self, data=None, state=core.PRESENT):
        return core.parse_repositories(core.RepositoriesFile(state, data))

    def test_pick_admission_an_absent_file_and_an_empty_object_are_both_no_overrides(self):
        self.assertEqual(core.Repositories(()), self.parse(None, core.ABSENT))
        self.assertEqual(core.Repositories(()), self.parse(b"{}"))

    def test_pick_admission_a_mapping_is_read_with_its_entries_sorted(self):
        found = self.parse(b'{"repo:b/b": "/y", "repo:a/a": "/x"}')
        self.assertEqual((("repo:a/a", "/x"), ("repo:b/b", "/y")), found.entries)

    def test_pick_admission_a_mapping_that_is_present_but_invalid_is_refused(self):
        cases = {
            "unusable": (None, core.UNUSABLE),
            "not json": (b"{", core.PRESENT),
            "not utf-8": (b'{"repo:a/a": "\xff"}', core.PRESENT),
            "not an object": (b"[]", core.PRESENT),
            "a duplicate key": (b'{"repo:a/a": "/x", "repo:a/a": "/y"}', core.PRESENT),
            "a fixture key": (b'{"fixture:a": "/x"}', core.PRESENT),
            "a key of no form": (b'{"owner/name": "/x"}', core.PRESENT),
            "a key that stops after the prefix": (b'{"repo:a": "/x"}', core.PRESENT),
            "a key with a space": (b'{"repo:a/a b": "/x"}', core.PRESENT),
            "a relative path": (b'{"repo:a/a": "x"}', core.PRESENT),
            "an empty path": (b'{"repo:a/a": ""}', core.PRESENT),
            "a path that is not text": (b'{"repo:a/a": 3}', core.PRESENT),
            "a nul in a path": (b'{"repo:a/a": "/x\\u0000"}', core.PRESENT),
            "a bare constant": (b'{"repo:a/a": NaN}', core.PRESENT),
        }
        for name, (data, state) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(("repositories_unusable" if state == core.UNUSABLE else "repositories_invalid", 3), code(self.parse(data, state)))

    def test_pick_admission_each_entry_must_be_a_checkout_root_with_no_link_in_its_path(self):
        repositories = core.Repositories((("repo:a/a", "/x"),))
        self.assertIs(repositories, core.check_repositories(repositories, {"repo:a/a": checkout("/x", clean=False)}))
        for found in (checkout("/x", real="/y"), checkout("/x", kind="link"), checkout("/x", kind="missing", git=None),
                      checkout("/x", git=core.GitFacts(None, None, None)), checkout("/x", git=core.GitFacts("/", None, None))):
            with self.subTest(found=found):
                self.assertEqual(("repositories_invalid", 3), code(core.check_repositories(repositories, {"repo:a/a": found})))
        self.assertEqual(("repositories_invalid", 3), code(core.check_repositories(repositories, {})))

    def test_pick_admission_only_the_matching_entry_is_worked_on_and_supplies_the_local_source(self):
        repositories = core.Repositories((("repo:a/a", "/x"), ("repo:b/b", "/y")))
        repo = core.judge_item(read(item(place={"fixture": None, "repository": {"name": "repo:b/b", "commit": COMMIT_A}, "outcome": None, "support": "s"})))
        fixture = core.judge_item(read())
        self.assertEqual(("/y",), core.worked_on_candidates(repo.admitted.source, repositories, "/items"))
        self.assertEqual("/y", core.local_clone_source(repo.admitted.source, repositories))
        self.assertEqual(("/items/fixture",), core.worked_on_candidates(fixture.admitted.source, repositories, "/items"))
        self.assertIsNone(core.local_clone_source(fixture.admitted.source, repositories))
        elsewhere = core.judge_item(read(item(place={"fixture": None, "repository": {"name": "repo:c/c", "commit": COMMIT_A}, "outcome": None, "support": "s"})))
        self.assertEqual((), core.worked_on_candidates(elsewhere.admitted.source, repositories, "/items"))
        self.assertIsNone(core.local_clone_source(elsewhere.admitted.source, repositories))
        self.assertEqual(("/items/fixture",), core.worked_on_candidates(fixture.admitted.source, repositories, "/items/"))


class ShuttleAgainTests(unittest.TestCase):
    def test_pick_admission_shuttle_is_asked_again_by_admissions_rules_and_must_not_have_moved(self):
        recheck = getattr(core, "recheck_shuttle", None)
        self.assertIsNotNone(recheck)
        same = checkout(SHUTTLE, COMMIT_B, package=True)
        self.assertIsNone(recheck(same, COMMIT_B))
        for code, found in (
            ("shuttle_moved", checkout(SHUTTLE, COMMIT_A, package=True)),
            ("source_checkout_dirty", checkout(SHUTTLE, COMMIT_B, clean=False, package=True)),
            ("source_checkout_dirty", checkout(SHUTTLE, package=True, git=core.GitFacts(SHUTTLE, COMMIT_B, True, ("later.py",)))),
            ("source_head_unreadable", checkout(SHUTTLE, None, package=True)),
            ("shuttle_path_not_checkout", checkout(SHUTTLE, COMMIT_B, package=False)),
            ("shuttle_path_absent", checkout(SHUTTLE, kind="missing", git=None)),
        ):
            refusal = recheck(found, COMMIT_B)
            self.assertIsNotNone(refusal, code)
            self.assertEqual((refusal.code, refusal.exit_code), (code, 4))


class RootsTests(unittest.TestCase):
    def test_pick_admission_the_cabinet_may_not_overlap_the_worked_on_folder_or_either_checkout(self):
        self.assertEqual(
            (("the worked-on repository", "/w"), ("Treadle's checkout", OWN), ("Shuttle's checkout", SHUTTLE)),
            core.cabinet_forbidden(OWN, SHUTTLE, ("/w",)),
        )
        self.assertEqual((("Treadle's checkout", OWN),), core.cabinet_forbidden(OWN, "relative", ()))
        self.assertEqual((), core.cabinet_forbidden(None, None, ()))

    def test_pick_admission_the_reach_roots_are_the_ledger_state_cabinet_and_both_checkouts(self):
        located = core.Located("/l", "/s")
        self.assertEqual(("/l", "/s", "/c", OWN, SHUTTLE), core.protected_roots(located, "/c", OWN, SHUTTLE))
        self.assertEqual(("/l", "/s", "/c"), core.protected_roots(located, "/c", None, None))

    def test_pick_admission_one_reach_plan_for_each_script_of_a_used_role_the_judge_included(self):
        def entry(script):
            return pick_routing.Entry("stand-in", script, "v", "m", "e", 60, "0" * 64)
        routing = pick_routing.Routing("0" * 64, {"judge": entry("j.py"), "builder": entry("b.py"), "other": entry("j.py")})
        self.assertEqual(("b.py", "j.py"), core.scripts_to_plan(routing, ["builder"]))
        self.assertEqual(("j.py",), core.scripts_to_plan(routing, ["other"]))
        self.assertEqual(("j.py",), core.scripts_to_plan(routing, []))

    def test_pick_admission_the_declared_folders_come_from_the_item(self):
        self.assertEqual(("support", ("a", "b")), core.reach_declarations(item(may_see=["a", "b"])))
        self.assertEqual((None, ()), core.reach_declarations(item(place={"fixture": "f", "repository": None, "outcome": None, "support": None})))


if __name__ == "__main__":
    unittest.main()
