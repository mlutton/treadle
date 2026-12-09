"""What Treadle decides about the cabinet and the routing file, tested on values: no folder made, no process started."""

import hashlib
import json
import unittest

from treadle.core import pick_routing as core
from treadle.core import shuttle


def entry(**changes):
    made = {
        "adapter": "stand-in",
        "script": "builder.py",
        "vendor": "stand-in",
        "model": "stand-in",
        "effort": "none",
        "time_limit_seconds": 60,
    }
    made.update(changes)
    return made


def routing_bytes(roles=None, **top):
    roles = {"builder": entry(), "judge": entry(script="judge.py")} if roles is None else roles
    document = {"version": 1, "roles": roles}
    document.update(top)
    return json.dumps(document).encode("utf-8")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class LocationTests(unittest.TestCase):
    def check(self, setting="/cab", real="/cab", readable=True, forbidden=()):
        return core.check_cabinet_location(setting, real, readable, forbidden)

    def test_a_cabinet_clear_of_every_root_is_admitted(self):
        self.assertIsNone(self.check(forbidden=[("Treadle's checkout", "/code/treadle"), ("Shuttle's checkout", "/code/shuttle")]))
        self.assertIsNone(self.check("/cab/", "/cab"))

    def test_each_refused_row_has_its_code_and_exit_3(self):
        cases = [
            ("cabinet_missing", self.check(setting=None, real="")),
            ("cabinet_missing", self.check(setting="", real="")),
            ("cabinet_relative", self.check(setting="cab", real="")),
            ("cabinet_unreadable", self.check(readable=False)),
            ("cabinet_linked", self.check(setting="/link", real="/cab")),
            ("cabinet_linked", self.check(setting="/a/../cab", real="/cab")),
            ("cabinet_overlap", self.check(forbidden=[("Treadle's checkout", "/cab")])),
        ]
        for code, refusal in cases:
            self.assertEqual((refusal.code, refusal.kind, refusal.exit_code), (code, "admission", 3), code)

    def test_overlap_is_refused_in_both_directions(self):
        inside = self.check(real="/cab", setting="/cab", forbidden=[("the worked-on repository", "/")])
        holding = self.check(real="/cab", setting="/cab", forbidden=[("the worked-on repository", "/cab/inner")])
        for refusal in (inside, holding):
            self.assertEqual(refusal.code, "cabinet_overlap")
        self.assertIsNone(self.check(forbidden=[("the worked-on repository", "/cab2")]))

    def test_the_first_matching_row_wins(self):
        self.assertEqual(self.check(setting="cab", readable=False).code, "cabinet_relative")
        self.assertEqual(self.check(setting="/link", real="/cab", readable=False).code, "cabinet_unreadable")
        self.assertEqual(self.check(setting="/link", real="/cab", forbidden=[("x", "/cab")]).code, "cabinet_linked")


class RoutingTests(unittest.TestCase):
    def check(self, data, used=("builder",)):
        return core.check_routing(data, core.roles_to_resolve(used))

    def code(self, data, used=("builder",)):
        refusal = self.check(data, used)
        self.assertIsInstance(refusal, core.Refusal)
        self.assertEqual((refusal.kind, refusal.exit_code), ("admission", 3))
        return refusal.code

    def test_a_good_file_gives_each_entry_with_the_hash_of_its_bytes_and_its_own(self):
        data = routing_bytes()
        routing = self.check(data)
        self.assertEqual(routing.sha256, sha(data))
        self.assertEqual(sorted(routing.entries), ["builder", "judge"])
        expected = json.dumps(entry(), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(routing.entries["builder"].sha256, sha(expected))
        self.assertEqual(routing.entries["builder"].script, "builder.py")

    def test_the_judge_is_a_used_role_whatever_the_steps_name(self):
        self.assertEqual(core.roles_to_resolve([]), ("judge",))
        self.assertEqual(core.roles_to_resolve(["builder", "builder", "a"]), ("a", "builder", "judge"))
        self.assertEqual(self.code(routing_bytes({"builder": entry()}), used=("builder",)), "role_missing")

    def test_unreadable_routing(self):
        for data in (None, "text", b"\xff\xfe", b"", b"{", b"[1", b"\xef\xbb\xbf" + routing_bytes(), b"[" * 100000):
            self.assertEqual(self.code(data), "routing_unreadable", repr(data)[:30])

    def test_a_key_named_twice_is_refused_at_any_depth(self):
        self.assertEqual(self.code(b'{"version":1,"version":1,"roles":{}}'), "routing_duplicate_key")
        doubled = b'{"version":1,"roles":{"builder":{"adapter":"stand-in","adapter":"stand-in"}}}'
        self.assertEqual(self.code(doubled), "routing_duplicate_key")
        twice = b'{"version":1,"roles":{"builder":{},"builder":{}}}'
        self.assertEqual(self.code(twice), "routing_duplicate_key")

    def test_the_version_must_be_the_integer_one(self):
        for version in (0, 2, "1", True, 1.0, None, [1]):
            self.assertEqual(self.code(routing_bytes(version=version)), "routing_version", repr(version))
        self.assertEqual(self.code(b'{"roles":{}}'), "routing_version")

    def test_the_fields_of_the_file_and_of_each_entry_must_be_exact(self):
        self.assertEqual(self.code(b"[]"), "fields_do_not_fit")
        self.assertEqual(self.code(b'{"version":1}'), "fields_do_not_fit")
        self.assertEqual(self.code(routing_bytes(extra=1)), "fields_do_not_fit")
        for roles in ({}, []):
            self.assertEqual(self.code(routing_bytes(roles)), "fields_do_not_fit", repr(roles))
        self.assertEqual(self.code(routing_bytes({"Builder": entry()})), "fields_do_not_fit")
        self.assertEqual(self.code(routing_bytes({"x" * 41: entry()})), "fields_do_not_fit")
        self.assertEqual(self.code(routing_bytes({"builder": entry(extra=1)})), "fields_do_not_fit")
        lacking = entry()
        del lacking["effort"]
        self.assertEqual(self.code(routing_bytes({"builder": lacking})), "fields_do_not_fit")

    def test_an_entry_with_a_bad_value_is_malformed_used_or_not(self):
        bad = [
            {"adapter": 1},
            {"script": "../x.py"},
            {"script": "x.sh"},
            {"script": "X.py"},
            {"script": "a/b.py"},
            {"script": "-a.py"},
            {"script": "a" * 61 + ".py"},
            {"script": None},
            {"vendor": ""},
            {"vendor": "  "},
            {"model": 3},
            {"effort": None},
            {"effort": "\ud800"},
            {"time_limit_seconds": 0},
            {"time_limit_seconds": 0.0000001},
            {"time_limit_seconds": 1000000001},
            {"time_limit_seconds": True},
            {"time_limit_seconds": "60"},
            {"time_limit_seconds": None},
        ]
        for change in bad:
            data = routing_bytes({"builder": entry(), "judge": entry(), "unused": entry(**change)})
            self.assertEqual(self.code(data), "entry_malformed", repr(change))
        self.assertEqual(self.code(routing_bytes({"builder": []})), "entry_malformed")
        self.assertEqual(self.code(b'{"version":1,"roles":{"builder":{"time_limit_seconds":NaN}}}'), "fields_do_not_fit")
        nan = routing_bytes({"builder": entry(), "judge": entry()}).replace(b"60", b"NaN", 1)
        self.assertEqual(self.code(nan), "entry_malformed")

    def test_the_edges_of_a_value_are_let_through(self):
        for change in ({"time_limit_seconds": 0.000001}, {"time_limit_seconds": 1000000000}, {"time_limit_seconds": 1.5},
                       {"script": "a.py"}, {"script": "a" * 60 + ".py"}, {"script": "a_b-c9.py"}, {"vendor": " x "}):
            roles = {"builder": entry(**change), "judge": entry()}
            self.assertIsInstance(self.check(routing_bytes(roles)), core.Routing, repr(change))

    def test_a_used_role_must_be_there(self):
        self.assertEqual(self.code(routing_bytes(), used=("other",)), "role_missing")

    def test_a_used_role_must_use_the_supported_adapter(self):
        roles = {"builder": entry(adapter="other"), "judge": entry()}
        self.assertEqual(self.code(routing_bytes(roles)), "adapter_unsupported")
        roles = {"builder": entry(), "judge": entry(adapter="other")}
        self.assertEqual(self.code(routing_bytes(roles)), "adapter_unsupported", "the judge is used for every pick")
        unused = {"builder": entry(), "judge": entry(), "other": entry(adapter="other")}
        self.assertIsInstance(self.check(routing_bytes(unused)), core.Routing)

    def test_a_used_roles_model_must_have_the_fixed_form(self):
        for model in ("Stand In", "a/b", "..", "x" * 41, "é"):
            roles = {"builder": entry(model=model), "judge": entry()}
            self.assertEqual(self.code(routing_bytes(roles)), "selector_form", model)

    def test_the_first_matching_row_wins(self):
        both = routing_bytes({"builder": entry(adapter="other", model="X"), "judge": entry()}, extra=1)
        self.assertEqual(self.code(both), "fields_do_not_fit")
        no_role = routing_bytes({"judge": entry(adapter="other")})
        self.assertEqual(self.code(no_role), "role_missing")
        adapter_and_model = routing_bytes({"builder": entry(adapter="other", model="X"), "judge": entry()})
        self.assertEqual(self.code(adapter_and_model), "adapter_unsupported")
        self.assertEqual(self.code(b'{"version":2,"version":2}'), "routing_duplicate_key")

    def test_formatting_changes_the_file_hash_only(self):
        compact = routing_bytes()
        spaced = json.dumps(json.loads(compact), indent=4, sort_keys=True).encode("utf-8")
        one, two = self.check(compact), self.check(spaced)
        self.assertNotEqual(one.sha256, two.sha256)
        self.assertEqual({r: e.sha256 for r, e in one.entries.items()}, {r: e.sha256 for r, e in two.entries.items()})

    def test_editing_one_entry_changes_its_hash_and_the_files_and_not_the_others(self):
        one = self.check(routing_bytes())
        two = self.check(routing_bytes({"builder": entry(effort="high"), "judge": entry(script="judge.py")}))
        self.assertNotEqual(one.entries["builder"].sha256, two.entries["builder"].sha256)
        self.assertEqual(one.entries["judge"].sha256, two.entries["judge"].sha256)
        self.assertNotEqual(one.sha256, two.sha256)

    def test_text_outside_ascii_is_hashed_as_it_is(self):
        roles = {"builder": entry(effort="é"), "judge": entry()}
        routing = self.check(routing_bytes(roles))
        written = json.dumps(entry(effort="é"), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(routing.entries["builder"].sha256, sha(written))

    def test_the_folders_of_a_role_are_its_own_and_its_models(self):
        routing = self.check(routing_bytes({"builder": entry(model="m1"), "judge": entry()}))
        self.assertEqual(core.folders_for(routing, "builder"), ("roles/builder", "models/m1"))


class ReferenceTests(unittest.TestCase):
    FOLDERS = {"roles/builder": core.OK, "models/stand-in": core.OK}

    def check(self, seen, folders=None):
        return core.check_references("/cab", self.FOLDERS if folders is None else folders, seen)

    def good(self, path, data=b"x"):
        return core.Seen(path, core.OK, data)

    def code(self, *args, **kwargs):
        refusal = self.check(*args, **kwargs)
        self.assertIsInstance(refusal, core.Refusal)
        self.assertEqual((refusal.kind, refusal.exit_code), ("admission", 3))
        return refusal.code

    def test_a_name_is_the_relative_path_without_its_final_suffix_joined_by_dashes(self):
        cases = {
            "roles/builder/how-to-hand-back.md": "roles-builder-how-to-hand-back",
            "models/stand-in/wording.md": "models-stand-in-wording",
            "roles/b/a.b.md": "roles-b-a.b",
            "roles/b/noext": "roles-b-noext",
            "roles/b/.hidden": "roles-b-.hidden",
            "roles/b/sub/x.txt": "roles-b-sub-x",
        }
        for path, name in cases.items():
            self.assertEqual(core.reference_name(path), name, path)

    def test_references_come_sorted_by_path_with_the_hash_and_size_of_what_was_read(self):
        found = self.check([self.good("roles/builder/b.md", b"bb"), self.good("models/stand-in/w.md", b"w"), self.good("roles/builder/a.md", b"")])
        self.assertEqual([r.name for r in found], ["models-stand-in-w", "roles-builder-a", "roles-builder-b"])
        self.assertEqual(found[0], shuttle.make_reference("models-stand-in-w", "/cab/models/stand-in/w.md", b"w"))
        self.assertEqual((found[2].sha256, found[2].size), (sha(b"bb"), 2))
        self.assertEqual(found[1].size, 0)

    def test_no_files_gives_no_references(self):
        self.assertEqual(self.check([]), ())

    def test_a_required_folder_missing_or_unusable_is_refused(self):
        for state in (core.MISSING, core.UNUSABLE):
            self.assertEqual(self.code([], {"roles/builder": state, "models/stand-in": core.OK}), "folder_unusable")
            self.assertEqual(self.code([], {"roles/builder": core.OK, "models/stand-in": state}), "folder_unusable")

    def test_a_file_or_a_folder_below_that_cannot_be_used_is_refused(self):
        for state in (core.UNUSABLE, core.FOLDER_UNUSABLE):
            self.assertEqual(self.code([core.Seen("roles/builder/x.md", state)]), "file_unusable")

    def test_a_link_is_refused_as_a_file_and_as_a_folder(self):
        self.assertEqual(self.code([core.Seen("roles/builder/x.md", core.LINKED)]), "reference_linked")
        self.assertEqual(self.code([], {"roles/builder": core.LINKED, "models/stand-in": core.OK}), "reference_linked")

    def test_a_name_off_the_fixed_form_is_refused(self):
        for path in ("roles/builder/Upper.md", "roles/builder/a b.md", "roles/builder/x.y.md", "roles/builder/é.md",
                     "roles/builder/" + "a" * 40 + ".md", "roles/builder/.hidden", "roles/builder/a_b.md"):
            self.assertEqual(self.code([self.good(path)]), "reference_name_form", path)

    def test_the_longest_name_passes_and_one_more_does_not(self):
        longest = "roles-builder-" + "a" * 26
        self.assertEqual(len(longest), 40)
        self.assertEqual(self.check([self.good("roles/builder/" + "a" * 26 + ".md")])[0].name, longest)
        self.assertEqual(self.code([self.good("roles/builder/" + "a" * 27 + ".md")]), "reference_name_form")

    def test_two_files_with_one_name_are_refused(self):
        self.assertEqual(self.code([self.good("roles/builder/x.md"), self.good("roles/builder/x.txt")]), "reference_name_collides")
        self.assertEqual(self.code([self.good("roles/builder/a-b.md"), self.good("roles/builder/a/b.md")]), "reference_name_collides")

    def test_the_first_matching_row_wins(self):
        mixed = [core.Seen("roles/builder/Bad.md", core.OK), core.Seen("roles/builder/l.md", core.LINKED), core.Seen("roles/builder/u.md", core.UNUSABLE)]
        self.assertEqual(self.code(mixed), "file_unusable")
        self.assertEqual(self.code(mixed[:2]), "reference_linked")
        self.assertEqual(self.code(mixed[:1] + [self.good("roles/builder/Bad.txt")]), "reference_name_form")
        self.assertEqual(self.code(mixed, {"roles/builder": core.MISSING, "models/stand-in": core.OK}), "folder_unusable")


class RouteTests(unittest.TestCase):
    def cabinet(self):
        routing = core.check_routing(routing_bytes(), core.roles_to_resolve(["builder"]))
        refs = (shuttle.make_reference("roles-builder-x", "/cab/roles/builder/x.md", b"x"),)
        return core.Cabinet("/cab", routing, {"builder": refs, "judge": ()}), refs

    def test_the_builder_and_the_judge_go_the_same_way(self):
        cabinet, refs = self.cabinet()
        builder = core.route_role(cabinet.routing, "builder", refs)
        judge = core.route_role(cabinet.routing, "judge", ())
        self.assertEqual(builder.entry, cabinet.routing.entries["builder"])
        self.assertEqual(set(builder.provenance), set(judge.provenance))
        self.assertEqual(builder.provenance["routing_sha256"], judge.provenance["routing_sha256"])
        self.assertEqual(builder.provenance["routing_entry_sha256"], cabinet.routing.entries["builder"].sha256)
        self.assertNotEqual(builder.provenance["routing_entry_sha256"], judge.provenance["routing_entry_sha256"])
        self.assertEqual(builder.provenance["references_sent"], {"roles-builder-x": sha(b"x")})
        self.assertEqual(judge.provenance["references_sent"], {})
        self.assertEqual((builder.provenance["vendor"], builder.provenance["model"], builder.provenance["effort"]), ("stand-in",) * 2 + ("none",))

    def test_a_role_the_routing_lacks_is_refused(self):
        cabinet, _ = self.cabinet()
        self.assertEqual(core.route_role(cabinet.routing, "other", ()).code, "role_missing")

    def test_the_command_is_the_two_strings_in_order(self):
        self.assertEqual(core.command_argv("/usr/bin/python3", "/s/builder.py"), ("/usr/bin/python3", "/s/builder.py"))
        for bad in ((None, "x"), ("x", None), (1, 2)):
            with self.assertRaises(TypeError):
                core.command_argv(*bad)


class HashTests(unittest.TestCase):
    def test_none_sent_is_none(self):
        for observed in (None, {}, {"a": "1"}):
            self.assertIsNone(core.reference_hashes_match({}, observed))

    def test_what_was_observed_is_compared_with_what_was_sent(self):
        sent = {"a": "1", "b": "2"}
        self.assertIs(core.reference_hashes_match(sent, {"b": "2", "a": "1"}), True)
        for observed in (None, {}, {"a": "1"}, {"a": "1", "b": "3"}, {"a": "1", "b": "2", "c": "3"}, "x", []):
            self.assertIs(core.reference_hashes_match(sent, observed), False, repr(observed))

    def test_references_that_are_as_admitted_pass(self):
        self.assertIsNone(core.check_reference_hashes({"a": "1"}, {"a": "1"}))
        self.assertIsNone(core.check_reference_hashes({}, {}))

    def test_a_reference_that_differs_or_cannot_be_read_stops_the_run_with_exit_4(self):
        cases = [
            ("reference_changed", {"a": "1"}, {"a": "2"}),
            ("reference_unreadable", {"a": "1"}, {"a": None}),
            ("reference_unreadable", {"a": "1"}, {}),
            ("reference_changed", {"a": "1"}, {"a": "1", "b": "2"}),
        ]
        for code, admitted, current in cases:
            refusal = core.check_reference_hashes(admitted, current)
            self.assertEqual((refusal.code, refusal.kind, refusal.exit_code), (code, "role_run", 4), code)

    def test_a_refusal_is_one_line(self):
        self.assertNotIn("\n", core.check_reference_hashes({"a\nb": "1"}, {"a\nb": None}).message)
        self.assertNotIn("\n", core.check_cabinet_location("/a\nb", "/a\nb", False, []).message)


if __name__ == "__main__":
    unittest.main()
