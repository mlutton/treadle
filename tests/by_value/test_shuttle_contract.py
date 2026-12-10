"""Treadle held to the copy of Shuttle's contract under tests/data/shuttle-contract.

By value, from files read once: the documents the core builds against Shuttle's request shape, the
copy against Shuttle's own lock, the shape hash against Shuttle's samples, and Shuttle's sample
records and the saved ones read. One test, skipped unless SHUTTLE_CHECKOUT is set, compares the
copy with a checkout.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests/by_value"))

import json_schema  # noqa: E402
import pick_rehearsal as rehearsal  # noqa: E402

from treadle.core import shuttle as core  # noqa: E402

COPY = rehearsal.COPY


def load(relative: str) -> dict:
    return json.loads((COPY / relative).read_text(encoding="utf-8"))


REQUEST = load("request.schema.json")
OUTCOME = load("outcome.schema.json")
LOCK = load("lock.json")
SHAPES = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted((COPY / "samples/shapes").glob("*.json"))}


def a_call(purpose: str, **more) -> core.Call:
    fields = dict(
        request_id="item-r01",
        purpose=purpose,
        thread="item",
        round=1,
        place="/work/place",
        argv=["/usr/bin/tool", "one"],
        time_limit_seconds=30,
        changes_to_place=False,
        records="/work/records",
    )
    if purpose in core.STATEMENT_PURPOSES:
        fields.update(instruction="do the work", statement_path="/work/statement.json", statement_shape=SHAPES["verdict"]["shape"])
    fields.update(more)
    return core.Call(**fields)


class Documents(unittest.TestCase):
    def test_a_document_of_each_purpose_fits_the_request_shape(self):
        reference = core.make_reference("role", "/work/role.md", b"the role\n")
        for purpose in core.KIND_FOR_PURPOSE:
            for more in ({}, {"references": (reference,), "visible": ("/work/seen",), "changes_to_place": True}):
                with self.subTest(purpose=purpose, more=sorted(more)):
                    self.assertEqual(json_schema.problems(core.build_document(a_call(purpose, **more)), REQUEST), [])
        for name, sample in SHAPES.items():
            with self.subTest(shape=name):
                self.assertEqual(json_schema.problems(core.build_document(a_call("role", statement_shape=sample["shape"])), REQUEST), [])

    def test_a_document_that_does_not_fit_is_seen(self):
        document = core.build_document(a_call("judge"))
        without_shape = {k: v for k, v in document.items() if k != "statement_shape"}
        plain = core.build_document(a_call("command"))
        for wrong in (
            dict(document, format_version=1),
            dict(document, kind="judge"),
            dict(document, vendor="x"),
            dict(document, request_id="a.b"),
            without_shape,
            dict(plain, statement_shape=document["statement_shape"]),
            dict(plain, statement_location="/x"),
        ):
            self.assertNotEqual(json_schema.problems(wrong, REQUEST), [])

    def test_a_request_id_the_core_takes_fits_the_shape(self):
        for request_id in ("a", "A" * 64, "a_-9"):
            self.assertEqual(json_schema.problems(core.build_document(a_call("command", request_id=request_id)), REQUEST), [])
        for request_id in ("A" * 65, "a.b"):
            with self.assertRaises(ValueError):
                core.build_document(a_call("command", request_id=request_id))

    def test_a_keyword_the_reader_does_not_know_fails(self):
        for schema in ({"contains": {}}, {"properties": {"a": {"allOf": []}}}, {"$defs": {"x": {"format": "uri"}}}):
            with self.assertRaises(json_schema.UnknownKeyword):
                json_schema.problems({}, schema)


class TheCopy(unittest.TestCase):
    def test_each_shape_has_the_version_treadle_accepts_and_the_locks_hash(self):
        self.assertEqual(REQUEST["x-contract-version"], core.ACCEPTED_INPUT_VERSION)
        self.assertEqual(OUTCOME["x-contract-version"], core.ACCEPTED_RECORD_VERSION)
        for name, schema in (("input", REQUEST), ("record", OUTCOME)):
            body = {k: v for k, v in schema.items() if k != "x-contract-version"}
            # Shuttle's rule for its own lock is written the way the statement shape's hash is.
            self.assertEqual(core.shape_hash(body), LOCK[name][str(schema["x-contract-version"])], name)

    def test_the_shape_hash_is_shuttles(self):
        self.assertEqual(sorted(SHAPES), ["hand-off", "non-ascii", "verdict"])
        for name, sample in SHAPES.items():
            self.assertEqual(core.shape_hash(sample["shape"]), sample["sha256"], name)

    @unittest.skipUnless(os.environ.get("SHUTTLE_CHECKOUT"), "SHUTTLE_CHECKOUT is not set")
    def test_the_copy_is_the_checkouts(self):
        self.assertEqual(rehearsal.contract_differences(Path(os.environ["SHUTTLE_CHECKOUT"]) / "contract"), ())

    def test_the_comparison_names_each_file_that_differs(self):
        """The comparison itself, on a copy made here, so it runs with no checkout."""
        with tempfile.TemporaryDirectory() as folder:
            theirs = Path(folder) / "contract"
            shutil.copytree(COPY, theirs)
            self.assertEqual(rehearsal.contract_differences(theirs), ())
            (theirs / "lock.json").write_bytes(b"{}\n")
            (theirs / "samples/shapes/verdict.json").unlink()
            (theirs / "samples/outcomes/new.txt").write_bytes(b"")
            self.assertEqual(rehearsal.contract_differences(theirs), ("lock.json", "samples/outcomes/new.txt", "samples/shapes/verdict.json"))
            self.assertIn("request.schema.json", rehearsal.contract_differences(Path(folder) / "absent"))


class Records(unittest.TestCase):
    def test_shuttles_sample_records_are_read(self):
        paths = sorted((COPY / "samples/outcomes").glob("*.json"))
        self.assertEqual(len(paths), 8)
        for path in paths:
            with self.subTest(path.name):
                result = core.judge_record(path.read_bytes()).result
                self.assertTrue(result.ending)

    def test_a_sample_record_answers_the_shape_it_was_asked_with(self):
        for kind, purpose, shape in (("statement_in_closing_call", "role", "hand-off"), ("statement_in_notice", "judge", "verdict")):
            data = (COPY / f"samples/outcomes/{kind}-ended-by-itself.json").read_bytes()
            result = core.judge_record(data, sent=a_call(purpose, statement_shape=SHAPES[shape]["shape"])).result
            self.assertEqual(result.statement_shape_hash, SHAPES[shape]["sha256"])

    def test_the_saved_records_fit_the_record_shape(self):
        paths = sorted((ROOT / "tests/data/shuttle").glob("*/*.outcome.json"))
        self.assertEqual(len(paths), 5)
        for path in paths:
            with self.subTest(path.parent.name):
                self.assertEqual(json_schema.problems(json.loads(path.read_text(encoding="utf-8")), OUTCOME), [])


if __name__ == "__main__":
    unittest.main()
