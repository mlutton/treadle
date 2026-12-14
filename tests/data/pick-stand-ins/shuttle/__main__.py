"""A stand-in for Shuttle's command line, for tests of Treadle's pick command. It starts no program and no box.

Run as `python -m shuttle run <request document>` from a checkout that holds this package as
`shuttle/__main__.py` and the pinned outcome samples under `samples/<name>.json` (the harness
`tests/by_value/pick_harness.py` builds that checkout). It reads the request, takes the next entry of
a scenario, and writes the outcome record and the kept files that entry says, from fixture data. It
never runs the request's program or a model: the request's executor must be `command` or `codex`,
and nothing else is looked at but the request's own fields.

The scenario is the JSON file named by `PICK_TEST_SHUTTLE_SCENARIO` (an absolute path): a list whose
zero-based index is the run's ordinal minus one. The ordinal is one more than the number of runs
this stand-in has accepted before, kept as a decimal number in `shuttle-run-count` beside the
scenario file. Each entry is a closed object with all of these fields:

* `sample`: the name, without extension, of a pinned outcome sample under `samples/`; it is the
  template of the record.
* `mode`: `record`, `no-record`, `bad-json` or `wait`.
* `exit_code`: an integer or null; `stdout` and `stderr`: strings; `statement`: an object or null.
* `change_place`: a boolean. True writes `built.txt` ("built" and a newline) in the request's place
  and makes a new closing commit there with a fixture-only identity.

An entry may also hold the optional key `tokens`, an object with any of `in`, `out`, `cached` and `omit`.
Each of `in`, `out` and `cached` sets the record's `executor_driver.tokens_in`, `tokens_out` or
`tokens_cached`: null writes the state `none`, any other JSON value is written as it is under the state
`value` (so a test can send a bool, text or a decimal). `omit` is a list of `in`, `out` and `cached`
whose pair is left out of the record. Without the key the template's pairs stay as they are.

What each mode does, after the checks below:

* `record`: write the kept files and the record; exit 0.
* `wait`: write an empty `waiting` file beside the request document, wait until a sibling empty
  `continue` file is there (at most 30 seconds), then do as `record`. A signal ends it at once.
* `no-record`: write nothing in the records folder; print `stdout` and `stderr` as they are; exit
  with `exit_code` (0 when it is null).
* `bad-json`: write a record that is a lone opening brace and no kept file; print as `no-record`
  does; exit with `exit_code` (0 when it is null).

Exits:

* 0  the run was carried out as its scenario entry says (a `no-record` or `bad-json` run exits with
     the entry's `exit_code`, so it may differ)
* 2  refused before anything was written in the records folder: wrong argv, a scenario or entry
     that is not valid, a request that is not valid or whose executor is neither `command` nor `codex`, a place
     that is not a Git repository, holds uncommitted changes when `change_place` is true or already
     holds `built.txt` as it would be written, a `waiting` or `continue` file already beside the
     request in `wait` mode, or a record that is already there. One line on standard error says which.
* 3  the wait for `continue` ran out. One line on standard error.

The decisions are the pure functions at the top (`validate_scenario`, `validate_request`,
`shape_hash`, `build_record`); `main` does the effects.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
MODES = ("record", "no-record", "bad-json", "wait")
FIELDS = ("sample", "mode", "exit_code", "stdout", "stderr", "statement", "change_place")
TOKEN_KEYS = {"in": "tokens_in", "out": "tokens_out", "cached": "tokens_cached"}  # the `tokens` key's names, and the receipt's
EXECUTORS = ("command", "codex")
KINDS = ("plain", "statement_in_closing_call", "statement_in_notice")
SCENARIO_SETTING = "PICK_TEST_SHUTTLE_SCENARIO"
COUNT_FILE = "shuttle-run-count"
WAIT_SECONDS = 30
EXIT_REFUSED, EXIT_TIMED_OUT = 2, 3
BUILT = b"built\n"
# The same options Treadle gives its own Git calls: no hooks, no signing, no file-system monitor.
GIT_OPTIONS = ("-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "core.fsmonitor=false")


class Refused(Exception):
    """A reason the run is refused with exit 2, as one line."""


def shape_hash(shape: dict) -> str:
    """The hash of a statement shape: canonical UTF-8 JSON, sorted keys, compact separators, no ASCII escapes."""
    text = json.dumps(shape, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_scenario(scenario: object, samples: "set[str] | frozenset[str]") -> str | None:
    """The first thing wrong with a scenario, as a line, or None. `samples` are the sample names there are."""
    if not isinstance(scenario, list):
        return "the scenario is not a list"
    for index, entry in enumerate(scenario):
        where = f"scenario entry {index}"
        if not isinstance(entry, dict):
            return f"{where} is not an object"
        if not set(FIELDS) <= set(entry) <= {*FIELDS, "tokens"}:
            return f"{where} must hold exactly the fields {', '.join(FIELDS)}, and may hold tokens"
        if not isinstance(entry["sample"], str) or entry["sample"] not in samples:
            return f"{where}: sample is not the name of a pinned sample"
        if entry["mode"] not in MODES:
            return f"{where}: mode is not one of {', '.join(MODES)}"
        code = entry["exit_code"]
        if code is not None and (type(code) is not int or not 0 <= code <= 255):
            return f"{where}: exit_code is not null or an integer from 0 to 255"
        if not isinstance(entry["stdout"], str) or not isinstance(entry["stderr"], str):
            return f"{where}: stdout and stderr must be strings"
        if entry["statement"] is not None and not isinstance(entry["statement"], dict):
            return f"{where}: statement is not null or an object"
        if type(entry["change_place"]) is not bool:
            return f"{where}: change_place is not a boolean"
        if "tokens" in entry:
            problem = _tokens_problem(entry["tokens"])
            if problem:
                return f"{where}: {problem}"
    return None


def _tokens_problem(tokens: object) -> str | None:
    if not isinstance(tokens, dict) or not set(tokens) <= {*TOKEN_KEYS, "omit"}:
        return f"tokens is not an object holding only {', '.join((*TOKEN_KEYS, 'omit'))}"
    omit = tokens.get("omit", [])
    if not isinstance(omit, list) or any(name not in TOKEN_KEYS for name in omit):
        return f"tokens.omit is not a list of {', '.join(TOKEN_KEYS)}"
    return None


def validate_request(document: object) -> str | None:
    """The first thing wrong with a request document, as a line, or None. Only the fields this stand-in reads."""
    if not isinstance(document, dict):
        return "the request is not a JSON object"
    executor = document.get("executor")
    name = executor.get("name") if isinstance(executor, dict) else None
    if name not in EXECUTORS:
        return f"the request's executor is {name!r}, not one of {', '.join(EXECUTORS)}"
    request_id = document.get("request_id")
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        return "the request's request_id is not a plain name"
    if document.get("kind") not in KINDS:
        return "the request's kind is not one this stand-in answers"
    for field in ("records_location", "place"):
        value = document.get(field)
        if not isinstance(value, str) or not value.startswith("/"):
            return f"the request's {field} is not an absolute path"
    if not isinstance(document.get("thread"), str) or type(document.get("round")) is not int:
        return "the request's thread or round is missing or of the wrong type"
    shape = document.get("statement_shape")
    if shape is not None and not isinstance(shape, dict):
        return "the request's statement_shape is not an object"
    references = document.get("references", [])
    if not isinstance(references, list) or any(
        not isinstance(r, dict) or not isinstance(r.get("name"), str) or not isinstance(r.get("hash"), str) for r in references
    ):
        return "the request's references are not a list of named hashes"
    return None


def _pair(value: object) -> dict:
    return {"state": "none", "value": None} if value is None else {"state": "value", "value": value}


def count_changes(name_status: str) -> tuple[int, int]:
    """The files added and changed, from the lines of `git diff --name-status`; a kind of line not known is not counted."""
    kinds = [line.split("\t", 1)[0] for line in name_status.splitlines() if line]
    return kinds.count("A"), kinds.count("M")


def kept_names(request_id: str) -> dict[str, str]:
    return {
        "standard_output": f"{request_id}.standard-output.kept",
        "standard_error": f"{request_id}.standard-error.kept",
        "statement": f"{request_id}.statement.kept",
    }


def statement_bytes(statement: dict) -> bytes:
    """The kept statement: JSON as UTF-8, or all escaped when it holds text UTF-8 cannot write, as a real executor's
    file may hold the escape."""
    try:
        return json.dumps(statement, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(statement).encode("ascii")


def _put_tokens(group: dict, tokens: dict) -> None:
    """Set or leave out the token pairs of the receipt's `executor_driver` group, as the entry's `tokens` says."""
    for key, name in TOKEN_KEYS.items():
        if key in tokens:
            group[name] = _pair(tokens[key])
        if key in tokens.get("omit", []):
            del group[name]


def build_record(template: dict, request: dict, entry: dict, before: str, after: str, change: tuple[int, int]) -> tuple[dict, dict[str, bytes]]:
    """The outcome record and the kept files (name to bytes) for a `record` run, from values.

    `template` is the pinned sample, `request` a valid request, `entry` a valid scenario entry,
    `before` and `after` the place's commit before and after the run, `change` the files added and
    changed. The template is not changed; its ending and every field not named here stay as it has them."""
    record = json.loads(json.dumps(template))
    request_id = request["request_id"]
    folder = request["records_location"].rstrip("/")
    names = kept_names(request_id)
    kept = {names["standard_output"]: entry["stdout"].encode("utf-8"), names["standard_error"]: entry["stderr"].encode("utf-8")}
    header = record["header"]
    header.update(request_id=request_id, kind=request["kind"], thread=request["thread"], round=request["round"])
    execution, executor = record["receipt"]["execution"], record["receipt"]["executor"]
    execution["exit_code"] = _pair(entry["exit_code"])
    execution["fingerprint_before"], execution["fingerprint_after"] = _pair(before), _pair(after)
    execution["changed_nothing"] = _pair(before == after)
    execution["files_added"], execution["files_changed"], execution["files_deleted"] = _pair(change[0]), _pair(change[1]), _pair(0)
    references = request.get("references", [])
    execution["reference_hashes"] = _pair({r["name"]: r["hash"] for r in references} if references else None)
    for field, key in (("standard_output_kept", "standard_output"), ("standard_error_kept", "standard_error")):
        name = names[key]
        execution[field] = _pair({"kept_at": f"{folder}/{name}", "hash": sha256_bytes(kept[name])})
    _put_tokens(record["receipt"]["executor_driver"], entry.get("tokens", {}))
    shape = request.get("statement_shape")
    executor["statement_shape_hash"] = _pair(None if shape is None else shape_hash(shape))
    statement = entry["statement"]
    if statement is None:
        executor["statement_state"] = executor["statement_hash"] = executor["statement_location"] = _pair(None)
    else:
        name = names["statement"]
        kept[name] = statement_bytes(statement)
        executor["statement_state"] = _pair("right_shape")
        executor["statement_hash"] = _pair(sha256_bytes(kept[name]))
        executor["statement_location"] = _pair(f"{folder}/{name}")
    return record, kept


def git_environment(environ: "dict[str, str]") -> dict[str, str]:
    """The environment for this stand-in's own Git calls: no GIT_ variable of the caller's, no config, a fixture identity."""
    env = {k: v for k, v in environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
        GIT_AUTHOR_NAME="fixture", GIT_AUTHOR_EMAIL="fixture@invalid",
        GIT_COMMITTER_NAME="fixture", GIT_COMMITTER_EMAIL="fixture@invalid",
    )
    return env


def _git(place: Path, environ: dict, *args: str) -> str:
    result = subprocess.run(["git", *GIT_OPTIONS, *args], cwd=place, env=environ, capture_output=True, text=True)
    if result.returncode != 0:
        message = (result.stderr.strip().splitlines() or ["no message"])[0]
        raise Refused(f"git {args[0]} failed in the place: {message}")
    return result.stdout.strip()


def _read_json(path: Path, what: str) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refused(f"{what} cannot be read as JSON: {type(error).__name__}") from error


def _next_ordinal(state: Path) -> int:
    try:
        count = int((state / COUNT_FILE).read_text(encoding="ascii").strip())
    except FileNotFoundError:
        count = 0
    except (OSError, ValueError) as error:
        raise Refused(f"{COUNT_FILE} cannot be read as a number: {type(error).__name__}") from error
    return count + 1


def _sample_names(samples: Path) -> frozenset[str]:
    return frozenset(path.stem for path in samples.glob("*.json"))


def _wait_for(marker: Path) -> bool:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if marker.exists():
            return True
        time.sleep(0.02)
    return marker.exists()


def _carry_out(entry: dict, request: dict, template: dict, document: Path, environ: dict, place: Path) -> int:
    folder = Path(request["records_location"])
    if entry["mode"] in ("no-record", "bad-json"):
        if entry["mode"] == "bad-json":
            _write_new(folder / f"{request['request_id']}.outcome.json", b"{")
        sys.stdout.write(entry["stdout"])
        sys.stderr.write(entry["stderr"])
        return entry["exit_code"] or 0
    if entry["mode"] == "wait":
        (document.parent / "waiting").write_bytes(b"")
        if not _wait_for(document.parent / "continue"):
            print(f"shuttle stand-in: no 'continue' file beside the request after {WAIT_SECONDS} seconds", file=sys.stderr)
            return EXIT_TIMED_OUT
    git = git_environment(environ)
    before = _git(place, git, "rev-parse", "HEAD")
    if entry["change_place"]:
        (place / "built.txt").write_bytes(BUILT)
        _git(place, git, "add", "built.txt")
        _git(place, git, "commit", "-q", "-m", "closing")
    after = _git(place, git, "rev-parse", "HEAD")
    change = count_changes(_git(place, git, "diff", "--name-status", before, after))
    record, kept = build_record(template, request, entry, before, after, change)
    for name, data in kept.items():
        _write_new(folder / name, data)
    _write_new(folder / f"{request['request_id']}.outcome.json", (json.dumps(record, indent=2) + "\n").encode("utf-8"))
    return 0


def _write_new(path: Path, data: bytes) -> None:
    try:
        with open(path, "xb") as handle:
            handle.write(data)
    except OSError as error:
        raise Refused(f"cannot write {path.name} in the records folder: {type(error).__name__}") from error


def _check_before_writing(entry: dict, request: dict, document: Path, place: Path, environ: dict) -> None:
    folder = Path(request["records_location"])
    if not folder.is_dir():
        raise Refused("the request's records_location is not a folder")
    if not place.is_dir():
        raise Refused("the request's place is not a folder")
    if entry["mode"] in ("record", "wait"):
        git = git_environment(environ)
        _git(place, git, "rev-parse", "HEAD")
        if entry["change_place"] and _git(place, git, "status", "--porcelain"):
            raise Refused("the place has changes that are not committed, so the closing commit would not be the stand-in's alone")
        if entry["change_place"] and (place / "built.txt").exists() and (place / "built.txt").read_bytes() == BUILT:
            raise Refused("the place already holds built.txt as it would be written, so no new commit can be made")
    if entry["mode"] == "wait" and any((Path(document).parent / marker).exists() for marker in ("waiting", "continue")):
        raise Refused("a 'waiting' or 'continue' file is already beside the request")
    if entry["mode"] != "no-record":
        names = [f"{request['request_id']}.outcome.json", *kept_names(request["request_id"]).values()]
        if any((folder / name).exists() or (folder / name).is_symlink() for name in names):
            raise Refused("a record or kept file of this request is already in the records folder")


def main(argv: list[str], environ: "dict[str, str]") -> int:
    """Run as `python -m shuttle run <document>`; see the module docstring for what it does and its exits."""
    try:
        if len(argv) != 2 or argv[0] != "run":
            raise Refused("usage: python -m shuttle run <request document>")
        setting = environ.get(SCENARIO_SETTING, "")
        if not setting.startswith("/"):
            raise Refused(f"{SCENARIO_SETTING} is not set to an absolute path")
        scenario_path = Path(setting)
        samples = Path(__file__).resolve().parents[1] / "samples"
        scenario = _read_json(scenario_path, "the scenario")
        problem = validate_scenario(scenario, _sample_names(samples))
        if problem:
            raise Refused(problem)
        document = Path(argv[1])
        if not document.is_absolute():
            raise Refused("the request document is not an absolute path")
        request = _read_json(document, "the request")
        problem = validate_request(request)
        if problem:
            raise Refused(problem)
        ordinal = _next_ordinal(scenario_path.parent)
        if ordinal > len(scenario):
            raise Refused(f"the scenario has no entry for run {ordinal}")
        entry = scenario[ordinal - 1]
        place = Path(request["place"])
        _check_before_writing(entry, request, document, place, environ)
        template = _read_json(samples / f"{entry['sample']}.json", "the sample")
        (scenario_path.parent / COUNT_FILE).write_text(f"{ordinal}\n", encoding="ascii")
        return _carry_out(entry, request, template, document, environ, place)
    except Refused as refusal:
        print(f"shuttle stand-in: {refusal}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], dict(os.environ)))
