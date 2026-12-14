"""The offline command harness (tests/by_value/pick_harness.py and the stand-in Shuttle it copies).

By value for its decisions; on real disk, in temporary folders only, for the checkouts, the
stand-in's runs and one call through Treadle's own guard. No box, no vendor model, no real ledger.
"""

import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests/by_value"))

import pick_harness as harness  # noqa: E402

from treadle.core import ledger  # noqa: E402
from treadle.core import shuttle as core  # noqa: E402
from treadle.shell import shuttle, state_folder  # noqa: E402

CONTRACT = ROOT / "tests/data/shuttle-contract"
SHAPE = json.loads((CONTRACT / "samples/shapes/verdict.json").read_text(encoding="utf-8"))["shape"]
ITEM = (ROOT / "tests/data/item-minimal.json").read_bytes()
NOTHING = dict(sample="plain-ended-by-itself", mode="record", exit_code=0, stdout="", stderr="", statement=None, change_place=False)
STANDARD_ERROR = "an error\n"


def entry(**more) -> dict:
    return {**NOTHING, **more}


def git(folder, *args) -> str:
    return subprocess.run(
        ["git", *args], cwd=folder, env=ledger.git_environment(os.environ, os.devnull), check=True, capture_output=True, text=True
    ).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.processes = []
        self.addCleanup(self._stop)

    def _stop(self):
        for process in self.processes:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate()

    def fixture(self, scenario, cabinet=None, support=None, environ=None):
        folder = self.root / f"fixture{len(list(self.root.glob('fixture*')))}"
        folder.mkdir()
        return harness.make_pick_fixture(folder, ITEM, cabinet or {}, support or {}, scenario, environ if environ is not None else {"PATH": os.environ["PATH"]})

    def place(self, name="place") -> Path:
        place = self.root / name
        place.mkdir()
        (place / "file.txt").write_text("one\n")
        for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
            git(place, *args)
        return place

    def document(self, place, request_id="item-r01", records=None, executor="command", kind="plain", **more) -> Path:
        records = records or self.root / f"records-{request_id}"
        records.mkdir(exist_ok=True)
        folder = self.root / f"documents-{request_id}"
        folder.mkdir(exist_ok=True)
        body = {
            "format_version": 2, "request_id": request_id, "records_location": str(records), "thread": "item", "round": 1,
            "kind": kind, "time_limit_seconds": 30, "place": str(place),
            "executor": {"name": executor, "settings": {"command": "/usr/bin/true", "arguments": []}}, "changes_to_place": "not",
        }
        body.update(more)
        path = folder / f"{request_id}.json"
        path.write_text(json.dumps(body))
        return path

    def run_stand_in(self, fixture, document, timeout=20):
        process = harness.start_stand_in(fixture, document)
        self.processes.append(process)
        out, err = process.communicate(timeout=timeout)
        return process.returncode, out, err


class TheDecisions(unittest.TestCase):
    def test_a_file_name_must_be_a_relative_path_of_plain_parts(self):
        for good in ("a", "a/b.json", "roles/builder.md"):
            self.assertIsNone(harness.check_relative_name(good), good)
        for bad in ("", "/a", "../a", "a/../b", "a//b", "a/./b", "a/", None, 3):
            self.assertIsNotNone(harness.check_relative_name(bad), bad)

    def test_a_scenario_is_a_list_of_closed_complete_entries_of_the_right_types(self):
        samples = harness.sample_names()
        self.assertIn("plain-ended-by-itself", samples)
        self.assertIsNone(harness.check_scenario([], samples))
        self.assertIsNone(harness.check_scenario([entry(), entry(exit_code=None, statement={"a": 1}, mode="wait", change_place=True)], samples))
        short = {k: v for k, v in NOTHING.items() if k != "stderr"}
        for wrong in (
            {}, [3], [short], [entry(extra=1)], [entry(sample="nothing-like-it")], [entry(sample="../x")], [entry(mode="other")],
            [entry(exit_code=True)], [entry(exit_code="0")], [entry(exit_code=-1)], [entry(exit_code=256)], [entry(stdout=3)], [entry(stderr=None)],
            [entry(statement=[])], [entry(statement="x")], [entry(change_place=1)], [entry(), entry(mode="")],
        ):
            with self.subTest(wrong=wrong):
                self.assertIsNotNone(harness.check_scenario(wrong, samples))

    def test_the_optional_tokens_key_is_accepted_only_as_its_shape(self):
        samples = harness.sample_names()
        for good in ({}, {"in": 120, "out": None, "cached": "7"}, {"in": True, "omit": ["out", "cached"]}):
            with self.subTest(good=good):
                self.assertIsNone(harness.check_scenario([entry(tokens=good)], samples))
        for wrong in ([], "x", {"other": 1}, {"omit": "in"}, {"omit": ["total"]}, {"omit": [1]}, None):
            with self.subTest(wrong=wrong):
                self.assertIsNotNone(harness.check_scenario([entry(tokens=wrong)], samples))


class TheFixture(Base):
    def test_two_clean_checkouts_with_readable_heads_and_the_given_files(self):
        fixture = self.fixture([entry()], cabinet={"roles/a.md": b"role\n"}, support={"s/x.txt": b"x"})
        for checkout in (fixture.treadle, fixture.shuttle):
            self.assertEqual(git(checkout, "status", "--porcelain"), "")
            self.assertEqual(len(git(checkout, "rev-parse", "HEAD")), 40)
            self.assertEqual(git(checkout, "log", "--format=%an %ae"), "treadle treadle@invalid")
        self.assertEqual(fixture.item.read_bytes(), ITEM)
        self.assertEqual((fixture.cabinet / "roles/a.md").read_bytes(), b"role\n")
        self.assertEqual((fixture.support / "s/x.txt").read_bytes(), b"x")
        self.assertEqual(json.loads(fixture.scenario.read_text(encoding="utf-8")), [entry()])
        self.assertEqual(fixture.scenario.parent, fixture.state)

    def test_the_treadle_checkout_is_the_package_without_caches(self):
        fixture = self.fixture([])
        names = git(fixture.treadle, "ls-files").split("\n")
        self.assertIn("treadle/__main__.py", names)
        self.assertIn("treadle/data/item-1.json", names)
        self.assertEqual([n for n in names if "__pycache__" in n or n.endswith(".pyc")], [])
        self.assertEqual({n.split("/")[0] for n in names}, {"treadle"})

    def test_the_shuttle_checkout_holds_the_stand_in_and_the_pinned_samples(self):
        fixture = self.fixture([])
        names = git(fixture.shuttle, "ls-files").split("\n")
        self.assertIn("shuttle/__main__.py", names)
        self.assertEqual(sorted(n for n in names if n.startswith("samples/")), sorted(f"samples/{p.name}" for p in harness.SAMPLES.glob("*.json")))
        self.assertEqual((fixture.shuttle / "shuttle/__main__.py").read_bytes(), harness.STAND_IN.read_bytes())

    def test_the_environment_names_the_temporary_paths_and_drops_the_callers_git_variables(self):
        fixture = self.fixture([], environ={"PATH": "/usr/bin", "GIT_DIR": "/elsewhere", "GIT_WORK_TREE": "/elsewhere", "OTHER": "kept"})
        env = fixture.environ
        self.assertEqual((env["TREADLE_LEDGER"], env["TREADLE_STATE"], env["TREADLE_CABINET"], env["TREADLE_SHUTTLE"]),
                         tuple(str(p) for p in (fixture.ledger, fixture.state, fixture.cabinet, fixture.shuttle)))
        self.assertEqual(env["PICK_TEST_SHUTTLE_SCENARIO"], str(fixture.scenario))
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(env["OTHER"], "kept")
        self.assertNotIn("GIT_DIR", env)
        self.assertNotIn("GIT_WORK_TREE", env)
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
        for path in (fixture.ledger, fixture.state, fixture.cabinet, fixture.shuttle, fixture.treadle):
            self.assertTrue(str(path).startswith(str(self.root)), path)
        self.assertFalse(fixture.ledger.exists(), "the command makes the ledger")

    def test_what_cannot_be_made_as_asked_is_refused_before_anything_is_written(self):
        for kwargs in (
            dict(scenario=[entry(mode="other")]),
            dict(scenario=[], cabinet={"../out": b""}),
            dict(scenario=[], support={"/abs": b""}),
            dict(scenario=[], cabinet={"a": "text"}),
        ):
            folder = Path(tempfile.mkdtemp(dir=self.root))
            with self.subTest(kwargs=kwargs), self.assertRaises(harness.HarnessError):
                harness.make_pick_fixture(folder, ITEM, kwargs.get("cabinet", {}), kwargs.get("support", {}), kwargs["scenario"], {"PATH": "/usr/bin"})
            if "mode" in str(kwargs):
                self.assertEqual(list(folder.iterdir()), [])
        with self.assertRaises(harness.HarnessError):
            harness.make_pick_fixture(Path(tempfile.mkdtemp(dir=self.root)), "text", {}, {}, [], {"PATH": "/usr/bin"})

    def test_run_pick_command_runs_the_copied_package_from_its_checkout(self):
        fixture = self.fixture([])
        ok = harness.run_pick_command(fixture, ["validate", "item", str(fixture.item)])
        self.assertEqual((ok.exit, ok.stderr), (0, ""), ok.stdout)
        refused = harness.run_pick_command(fixture, ["no-such-command"])
        self.assertEqual(refused.exit, 2)
        self.assertIn("usage", refused.stderr)
        self.assertEqual(git(fixture.treadle, "status", "--porcelain"), "", "running the command leaves the checkout clean")


    def test_start_pick_command_gives_the_same_exit_and_output_as_run_pick_command_without_waiting(self):
        start = getattr(harness, "start_pick_command", None)
        self.assertIsNotNone(start)
        fixture = self.fixture([])
        for argv in (["validate", "item", str(fixture.item)], ["no-such-command"]):
            waited = harness.run_pick_command(fixture, argv)
            process = start(fixture, argv)
            self.processes.append(process)
            self.assertEqual(os.getsid(process.pid), process.pid, "its own session")
            out, err = process.communicate(timeout=60)
            self.assertEqual((process.returncode, out, err), (waited.exit, waited.stdout, waited.stderr), argv)


class TheStandIn(Base):
    def records(self, document) -> Path:
        return Path(json.loads(Path(document).read_text())["records_location"])

    def test_a_record_run_writes_a_record_that_treadles_guard_accepts_and_the_header_is_the_requests(self):
        scenario = [entry(sample="statement_in_notice-ended-by-itself", exit_code=0, stdout="out text\n", stderr=STANDARD_ERROR,
                          statement={"verdict": "pass", "reasons": "ok"})]
        fixture = self.fixture(scenario)
        place = self.place()
        records, documents = self.root / "records", self.root / "documents"
        records.mkdir()
        documents.mkdir()
        references = (core.make_reference("role", "/work/role.md", b"the role\n"),)
        call = core.Call(
            request_id="slugify-r07", purpose="judge", thread="slugify", round=7, place=str(place), argv=["/usr/bin/true"],
            time_limit_seconds=30, changes_to_place=False, records=str(records), instruction="Judge.",
            references=references, statement_path=str(documents / "statement.json"), statement_shape=SHAPE,
        )
        with mock.patch.dict(os.environ, fixture.environ, clear=True), state_folder.open_state(records) as r, state_folder.open_state(documents) as d:
            verdict = shuttle.run_pick_call(call, fixture.shuttle, r, d)
        self.assertEqual((verdict.decision, verdict.kind, verdict.message), ("accepted", None, ""))
        result = verdict.result
        self.assertEqual((result.ending, result.exit_code, result.statement_state), ("ended_by_itself", 0, "right_shape"))
        self.assertEqual(result.statement, {"verdict": "pass", "reasons": "ok"})
        self.assertEqual(result.output_tail, STANDARD_ERROR + "out text\n")
        self.assertEqual(result.statement_shape_hash, core.shape_hash(SHAPE))
        self.assertEqual(result.reference_hashes, {"role": references[0].sha256})
        self.assertTrue(result.changed_nothing)
        self.assertEqual(result.commit_before, git(place, "rev-parse", "HEAD"))
        self.assertEqual(result.commit_after, result.commit_before)
        record = json.loads((records / "slugify-r07.outcome.json").read_text(encoding="utf-8"))
        self.assertEqual({k: record["header"][k] for k in ("request_id", "kind", "thread", "round")},
                         {"request_id": "slugify-r07", "kind": "statement_in_notice", "thread": "slugify", "round": 7})

    def counts(self, **more):
        """The `executor_driver` group the stand-in writes for an entry, and the counts the core reads from that record."""
        fixture = self.fixture([entry(**more)])
        document = self.document(self.place())
        self.assertEqual(self.run_stand_in(fixture, document), (0, "", ""))
        data = (self.records(document) / "item-r01.outcome.json").read_bytes()
        result = core.judge_record(data).result
        return json.loads(data)["receipt"]["executor_driver"], (result.tokens_in, result.tokens_out, result.tokens_cached)

    def test_the_tokens_key_sets_the_receipts_counts(self):
        group, read = self.counts(tokens={"in": 120, "out": 30, "cached": 80})
        self.assertEqual(read, (120, 30, 80))
        self.assertEqual(group["tokens_in"], {"state": "value", "value": 120})

    def test_a_count_sent_as_null_is_state_none_and_any_other_value_is_sent_as_it_is(self):
        group, read = self.counts(tokens={"in": None, "out": "7", "cached": True})
        self.assertEqual(group["tokens_in"], {"state": "none", "value": None})
        self.assertEqual((group["tokens_out"], group["tokens_cached"]), ({"state": "value", "value": "7"}, {"state": "value", "value": True}))
        self.assertEqual(read, (None, None, None))

    def test_omit_leaves_a_pair_out_and_a_count_not_named_keeps_the_templates_state(self):
        group, read = self.counts(tokens={"in": 5, "omit": ["cached"]})
        self.assertNotIn("tokens_cached", group)
        self.assertEqual(group["tokens_out"], {"state": "none", "value": None})
        self.assertEqual(read, (5, None, None))

    def test_an_entry_without_the_key_keeps_the_templates_states(self):
        group, read = self.counts()
        self.assertEqual([group[name]["state"] for name in ("tokens_in", "tokens_out", "tokens_cached")], ["none"] * 3)
        self.assertEqual(read, (None, None, None))

    def test_kept_files_are_written_under_records_and_the_record_hashes_their_bytes(self):
        fixture = self.fixture([entry(stdout="é out\n", stderr="err", statement={"verdict": "fix", "n": "é"}, sample="statement_in_closing_call-ended-by-itself")])
        document = self.document(self.place(), kind="statement_in_closing_call", statement_location="/x/statement.json",
                                 statement_shape=SHAPE, references=[{"name": "a", "path": "/p", "hash": "h1", "size": 1, "hash_source": "caller"}])
        self.assertEqual(self.run_stand_in(fixture, document), (0, "", ""))
        records = self.records(document)
        record = json.loads((records / "item-r01.outcome.json").read_text(encoding="utf-8"))
        execution, executor = record["receipt"]["execution"], record["receipt"]["executor"]
        for field, name, data in (
            ("standard_output_kept", "item-r01.standard-output.kept", "é out\n".encode()),
            ("standard_error_kept", "item-r01.standard-error.kept", b"err"),
        ):
            self.assertEqual((records / name).read_bytes(), data)
            self.assertEqual(execution[field]["value"], {"kept_at": f"{records}/{name}", "hash": hashlib.sha256(data).hexdigest()})
        kept = (records / "item-r01.statement.kept").read_bytes()
        self.assertEqual(json.loads(kept), {"verdict": "fix", "n": "é"})
        self.assertEqual(executor["statement_hash"]["value"], hashlib.sha256(kept).hexdigest())
        self.assertEqual(executor["statement_state"]["value"], "right_shape")
        self.assertEqual(executor["statement_location"]["value"], f"{records}/item-r01.statement.kept")
        canonical = json.dumps(SHAPE, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertEqual(executor["statement_shape_hash"]["value"], hashlib.sha256(canonical).hexdigest())
        self.assertEqual(execution["reference_hashes"]["value"], {"a": "h1"})

    def test_a_null_statement_and_a_null_exit_code_are_recorded_as_nothing_there(self):
        fixture = self.fixture([entry(exit_code=None)])
        document = self.document(self.place())
        self.assertEqual(self.run_stand_in(fixture, document)[0], 0)
        record = json.loads((self.records(document) / "item-r01.outcome.json").read_text(encoding="utf-8"))
        self.assertEqual(record["receipt"]["execution"]["exit_code"], {"state": "none", "value": None})
        self.assertEqual(record["receipt"]["executor"]["statement_state"], {"state": "none", "value": None})
        self.assertEqual(record["receipt"]["execution"]["reference_hashes"], {"state": "none", "value": None})
        self.assertFalse((self.records(document) / "item-r01.statement.kept").exists())

    def test_a_changed_place_has_a_new_closing_commit_and_an_unchanged_one_has_the_same(self):
        fixture = self.fixture([entry(change_place=True), entry()])
        for name, request_id, changes in (("changed", "item-r01", True), ("same", "item-r02", False)):
            place = self.place(name)
            before = git(place, "rev-parse", "HEAD")
            document = self.document(place, request_id)
            self.assertEqual(self.run_stand_in(fixture, document)[0], 0)
            record = json.loads((self.records(document) / f"{request_id}.outcome.json").read_text(encoding="utf-8"))
            execution = record["receipt"]["execution"]
            self.assertEqual(execution["fingerprint_before"]["value"], before)
            self.assertEqual(execution["fingerprint_after"]["value"], git(place, "rev-parse", "HEAD"))
            self.assertEqual(execution["changed_nothing"]["value"], not changes)
            self.assertEqual(execution["files_added"]["value"], int(changes))
            self.assertEqual(git(place, "status", "--porcelain"), "")
            if changes:
                self.assertNotEqual(execution["fingerprint_after"]["value"], before)
                self.assertEqual((place / "built.txt").read_bytes(), b"built\n")
                self.assertEqual(git(place, "log", "--format=%an %ae", "-1"), "fixture fixture@invalid")
                self.assertEqual(git(place, "rev-parse", "HEAD~1"), before)
            else:
                self.assertEqual(execution["fingerprint_after"]["value"], before)
                self.assertFalse((place / "built.txt").exists())

    def test_a_hook_in_the_place_does_not_run_and_the_counts_are_the_commits(self):
        fixture = self.fixture([entry(change_place=True), entry(change_place=True)])
        place = self.place()
        marker = self.root / "hook-ran"
        hook = place / ".git/hooks/post-commit"
        hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
        hook.chmod(0o755)
        document = self.document(place)
        self.assertEqual(self.run_stand_in(fixture, document)[0], 0)
        self.assertFalse(marker.exists())
        counts = json.loads((self.records(document) / "item-r01.outcome.json").read_text())["receipt"]["execution"]
        self.assertEqual((counts["files_added"]["value"], counts["files_changed"]["value"]), (1, 0))
        # built.txt is now tracked with other content: the next closing commit changes it
        (place / "built.txt").write_text("other\n")
        git(place, "commit", "-qam", "other")
        second = self.document(place, "item-r02")
        self.assertEqual(self.run_stand_in(fixture, second)[0], 0)
        counts = json.loads((self.records(second) / "item-r02.outcome.json").read_text())["receipt"]["execution"]
        self.assertEqual((counts["files_added"]["value"], counts["files_changed"]["value"]), (0, 1))

    def test_a_place_with_uncommitted_changes_is_refused_for_a_changing_run(self):
        fixture = self.fixture([entry(change_place=True), entry(change_place=True)])
        place = self.place()
        (place / "built.txt").write_text("untracked\n")
        first = self.document(place)
        code, _, err = self.run_stand_in(fixture, first)
        self.assertEqual((code, len(err.strip().splitlines())), (2, 1))
        (place / "built.txt").unlink()
        (place / "file.txt").write_text("staged\n")
        git(place, "add", "file.txt")
        self.assertEqual(self.run_stand_in(fixture, first)[0], 2)
        self.assertEqual(list(self.records(first).iterdir()), [])

    def test_a_wait_run_is_refused_when_a_marker_is_already_beside_the_request(self):
        fixture = self.fixture([entry(mode="wait"), entry(mode="wait")])
        place = self.place()
        for marker in ("continue", "waiting"):
            document = self.document(place, f"item-{marker}")
            (document.parent / marker).write_bytes(b"")
            code, _, err = self.run_stand_in(fixture, document)
            self.assertEqual((code, len(err.strip().splitlines())), (2, 1), marker)
            self.assertEqual(list(self.records(document).iterdir()), [])

    def test_the_pinned_sample_decides_the_ending(self):
        fixture = self.fixture([entry(sample="time-limit", exit_code=None)])
        document = self.document(self.place())
        self.assertEqual(self.run_stand_in(fixture, document)[0], 0)
        record = json.loads((self.records(document) / "item-r01.outcome.json").read_text(encoding="utf-8"))
        self.assertEqual(record["receipt"]["ending"]["ending"]["value"], "time_limit")

    def test_no_record_and_bad_json_modes(self):
        fixture = self.fixture([entry(mode="no-record", exit_code=7, stdout="o", stderr="e"), entry(mode="bad-json", exit_code=None), entry(mode="no-record", exit_code=None)])
        place = self.place()
        first, second, third = (self.document(place, f"item-r0{n}") for n in (1, 2, 3))
        self.assertEqual(self.run_stand_in(fixture, first), (7, "o", "e"))
        self.assertEqual(list(self.records(first).iterdir()), [])
        self.assertEqual(self.run_stand_in(fixture, second)[0], 0)
        self.assertEqual((self.records(second) / "item-r02.outcome.json").read_bytes(), b"{")
        self.assertEqual([p.name for p in self.records(second).iterdir()], ["item-r02.outcome.json"])
        self.assertEqual(self.run_stand_in(fixture, third)[0], 0)

    def test_the_run_ordinal_picks_the_scenario_entry_and_runs_past_the_end_are_refused(self):
        fixture = self.fixture([entry(exit_code=0), entry(sample="plain-ended-by-itself", exit_code=9)])
        place = self.place()
        codes = []
        for n in (1, 2):
            document = self.document(place, f"item-r0{n}")
            self.assertEqual(self.run_stand_in(fixture, document)[0], 0)
            record = json.loads((self.records(document) / f"item-r0{n}.outcome.json").read_text(encoding="utf-8"))
            codes.append(record["receipt"]["execution"]["exit_code"]["value"])
        self.assertEqual(codes, [0, 9])
        self.assertEqual((fixture.state / "shuttle-run-count").read_text().strip(), "2")
        third = self.document(place, "item-r03")
        code, _, err = self.run_stand_in(fixture, third)
        self.assertEqual(code, 2)
        self.assertIn("no entry for run 3", err)
        self.assertEqual(list(self.records(third).iterdir()), [])

    def test_a_wait_run_signals_readiness_then_goes_on_when_released(self):
        fixture = self.fixture([entry(mode="wait", change_place=True)])
        place = self.place()
        document = self.document(place)
        process = harness.start_stand_in(fixture, document)
        self.processes.append(process)
        waiting = document.parent / "waiting"
        deadline = time.monotonic() + 20
        while not waiting.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(waiting.exists())
        self.assertEqual(waiting.read_bytes(), b"")
        self.assertIsNone(process.poll())
        self.assertEqual(list(self.records(document).iterdir()), [], "nothing is written while it waits")
        self.assertFalse((place / "built.txt").exists())
        harness.release_wait(document)
        process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0)
        self.assertTrue((self.records(document) / "item-r01.outcome.json").exists())
        self.assertTrue((place / "built.txt").exists())

    def test_a_wait_run_is_stopped_by_a_signal_and_leaves_no_record(self):
        fixture = self.fixture([entry(mode="wait")])
        document = self.document(self.place())
        process = harness.start_stand_in(fixture, document)
        self.processes.append(process)
        deadline = time.monotonic() + 20
        while not (document.parent / "waiting").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        os.killpg(process.pid, signal.SIGTERM)
        process.communicate(timeout=20)
        self.assertEqual(process.returncode, -signal.SIGTERM)
        self.assertEqual(list(self.records(document).iterdir()), [])

    def test_a_wait_that_runs_out_exits_3_with_a_diagnostic(self):
        stand_in = harness._stand_in()
        self.assertEqual((stand_in.WAIT_SECONDS, stand_in.EXIT_TIMED_OUT), (30, 3))
        fixture = self.fixture([entry(mode="wait")])
        document = self.document(self.place())
        copy = fixture.shuttle / "shuttle/__main__.py"
        copy.write_text(copy.read_text().replace("WAIT_SECONDS = 30", "WAIT_SECONDS = 0.2"))
        code, _, err = self.run_stand_in(fixture, document)
        self.assertEqual(code, 3)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("continue", err)
        self.assertEqual(list(self.records(document).iterdir()), [])

    def test_a_request_that_is_not_valid_is_refused_with_exit_2_one_line_and_nothing_written(self):
        fixture = self.fixture([entry()] * 8)
        place = self.place()
        for label, document in (
            ("another executor", self.document(place, "item-r01", executor="other")),
            ("a request id with a dot", self.document(place, "a.b")),
            ("an unknown kind", self.document(place, "item-r03", kind="other")),
            ("a place that is not there", self.document(self.root / "gone", "item-r04")),
            ("a place that is not a repository", self.document(self.root / "documents-item-r01", "item-r05")),
        ):
            with self.subTest(label):
                code, out, err = self.run_stand_in(fixture, document)
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(len(err.strip().splitlines()), 1, err)
                self.assertEqual(list(self.records(document).iterdir()), [])
        unreadable = self.root / "unreadable.json"
        unreadable.write_text("not json")
        self.assertEqual(self.run_stand_in(fixture, unreadable)[0], 2)
        self.assertFalse((fixture.state / "shuttle-run-count").exists(), "a refused run is not counted")

    def test_a_record_already_there_is_refused_and_left_as_it_is(self):
        fixture = self.fixture([entry()])
        document = self.document(self.place())
        occupied = self.records(document) / "item-r01.outcome.json"
        occupied.write_bytes(b"theirs")
        code, _, err = self.run_stand_in(fixture, document)
        self.assertEqual(code, 2)
        self.assertEqual(occupied.read_bytes(), b"theirs")
        self.assertEqual([p.name for p in self.records(document).iterdir()], ["item-r01.outcome.json"])

    def test_invalid_argv_and_an_invalid_scenario_are_refused_with_exit_2(self):
        fixture = self.fixture([entry()])
        document = self.document(self.place())
        for argv in ([], ["run"], ["check", str(document)], ["run", str(document), "more"], ["run", "relative.json"]):
            with self.subTest(argv=argv):
                result = subprocess.run([sys.executable, "-m", "shuttle", *argv], cwd=fixture.shuttle, env=fixture.environ, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(len(result.stderr.strip().splitlines()), 1)
        fixture.scenario.write_text(json.dumps([entry(mode="other")]))
        self.assertEqual(self.run_stand_in(fixture, document)[0], 2)
        fixture.scenario.write_text("{")
        self.assertEqual(self.run_stand_in(fixture, document)[0], 2)
        fixture.scenario.unlink()
        self.assertEqual(self.run_stand_in(fixture, document)[0], 2)
        without = {k: v for k, v in fixture.environ.items() if k != "PICK_TEST_SHUTTLE_SCENARIO"}
        result = subprocess.run([sys.executable, "-m", "shuttle", "run", str(document)], cwd=fixture.shuttle, env=without, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.records(document).exists() and list(self.records(document).iterdir()), [])

    def test_the_stand_in_does_not_run_the_requests_program(self):
        fixture = self.fixture([entry()])
        marker = self.root / "ran"
        document = self.document(self.place())
        body = json.loads(document.read_text())
        body["executor"]["settings"] = {"command": "/usr/bin/touch", "arguments": [str(marker)]}
        document.write_text(json.dumps(body))
        self.assertEqual(self.run_stand_in(fixture, document)[0], 0)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
