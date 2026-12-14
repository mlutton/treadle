"""What Treadle decides about Shuttle: requests built from values, records judged from bytes.

Plain functions on values. Nothing here touches disk, starts a process, sends a signal, reads
the clock or the environment; the shell (`treadle.shell.shuttle`) does those and hands the core
what it saw. A path is carried as text.

It accepts one record version (`ACCEPTED_RECORD_VERSION`) and one input version
(`ACCEPTED_INPUT_VERSION`), and refuses any other record version before it reads a field of the
record other than the version itself. The versions are those of Shuttle's published contract; a
copy of it, with the commit it came from, is under tests/data/shuttle-contract.

A kind that expects a statement is sent the shape of that statement (`Call.statement_shape`).
Shuttle judges the shape; this module only refuses to send one where Shuttle would refuse the
request for having it or lacking it. The record carries the shape's hash, and a record that
carries another than that of the shape sent is not of this call's request.

The two steps of reading a record: `judge_record` takes the record's bytes and returns what the
record says plus the kept files it names (`Plan`); the shell reads each of those files once, into
a `Reading`; `finish` judges those readings against the record's hashes and returns the `Result`.
A pick's call is guarded by `judge_pick_record` and `finish_pick`, which add the call's identity and the names of the kept
files to those checks, and by the decisions after "the guard of one pick's call" below (`PickVerdict`).

A record that is not JSON, one of an unknown version, a record of the right version that is not
the shape this module reads, and a kept file whose hash is not the record's are each raised as
`RecordRefused`, as is a record of another shape than the one sent; its `kind` says which.
"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from treadle.core import ledger, state_folder

ACCEPTED_RECORD_VERSION = 17
ACCEPTED_INPUT_VERSION = 4
# The most a token count may be and still be taken: Shuttle's own bound (`shuttle/core/tokens.py`, `MOST`).
MOST_TOKENS = 2**53
# The key of an outcome document that names the record version this module reads (its value is
# ACCEPTED_RECORD_VERSION); the other modules write it by this name.
OUTCOME_ACCEPTED_VERSION_KEY = "record_version_accepted"

# The longest Treadle waits for one call to Shuttle, from start to return, is the call's own time
# limit plus this margin for Shuttle's start and stop. The run's limit itself is Shuttle's to
# enforce; the cap only stops Treadle waiting for ever on a Shuttle that does not return. Past the
# cap Treadle asks Shuttle to stop (Shuttle handles that: it ends the run, removes its run area
# and writes its record) and waits STOP_GRACE_SECONDS for it to end before it forces it.
# A codex role run adds CODEX_CLOSING_SECONDS (`cap_seconds`). Shuttle's own commits of the place
# have limits of their own that the wait does not add up; they are normally quick.
CALL_MARGIN_SECONDS = 60
CODEX_CLOSING_SECONDS = 60  # Shuttle's own limit for the closing call it makes after a codex role run
STOP_GRACE_SECONDS = 30
RECORD_CAP = 16_000_000  # bytes of a record that are read
OUTPUT_CAP = 4000  # characters kept of a run's standard output and standard error
TAIL_BYTES = 4 * OUTPUT_CAP  # a character is at most four bytes of UTF-8
STATEMENT_CAP = 1_000_000  # bytes of a kept statement that are read

# Treadle's three purposes and the Shuttle kind each is run as.
KIND_FOR_PURPOSE = {"command": "plain", "role": "statement_in_closing_call", "judge": "statement_in_notice"}
# The purposes whose kind expects a statement.
STATEMENT_PURPOSES = ("role", "judge")

# The ending words Shuttle's contract lists; a record with another is not one this module reads.
ENDINGS = ("ended_by_itself", "time_limit", "memory_limit", "stopped_from_outside", "asked_for_a_human", "could_not_start", "execution_failed")
STATEMENT_STATES = ("right_shape", "wrong_shape")

# Shuttle's characters and length for a request id, and a first character that is a letter or digit.
REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")

# Why a record was refused.
NOT_JSON = "not_json"  # the record, or the kept statement, is not JSON, is nested too deeply, or repeats a key
RECORD_MISSING = "record_missing"  # the record file is not there or cannot be read
MALFORMED = "malformed"  # the accepted version, but a field the module reads is missing or of the wrong type
UNKNOWN_VERSION = "unknown_version"
HASH_MISMATCH = "hash_mismatch"
KEPT_FILE_UNUSABLE = "kept_file_unusable"  # missing, not a plain file, no hash in the record, or too large
SHAPE_MISMATCH = "shape_mismatch"  # the record's statement shape is not the one sent

# Why a record read for a pick's call was refused; one for each row of the guard's table (`PICK_ROWS`).
RECORD_TOO_LARGE = "record_too_large"
REQUEST_ID_DIFFERS = "request_id_differs"
KIND_DIFFERS = "kind_differs"
THREAD_DIFFERS = "thread_differs"
ROUND_DIFFERS = "round_differs"
REQUEST_RECORD_DIFFERS = "request_record_differs"  # Shuttle's copy of the request names another statement copy than the call's
EVIDENCE_ESCAPES = "evidence_escapes"
EVIDENCE_LINKED = "evidence_linked"
EVIDENCE_NONREGULAR = "evidence_nonregular"
EVIDENCE_MISSING = "evidence_missing"
EVIDENCE_UNREADABLE = "evidence_unreadable"
EVIDENCE_TOO_LARGE = "evidence_too_large"
EVIDENCE_HASH_DIFFERS = "evidence_hash_differs"
STATEMENT_ON_OTHER_ENDING = "statement_on_other_ending"
SHAPE_HASH_DIFFERS = "shape_hash_differs"
SHAPE_HASH_MISSING = "shape_hash_missing"


class RecordRefused(Exception):
    """A Shuttle record, or a file it keeps, was not used. `kind` says why."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Reference:
    """A file handed to the executor, with the hash and size Treadle computed."""

    name: str
    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Call:
    """What Treadle wants run. Every path is text."""

    request_id: str
    purpose: str  # command | role | judge
    thread: str
    round: int
    place: str
    argv: list[str]  # the program and its arguments (the command driver); empty for a codex call
    time_limit_seconds: float
    changes_to_place: bool
    records: str
    instruction: str | None = None
    references: tuple[Reference, ...] = ()
    visible: tuple[str, ...] = ()
    statement_path: str | None = None  # where Shuttle copies the kept statement
    statement_shape: dict | None = None  # the fields the statement must hold, as Shuttle's contract writes them
    codex_model: str | None = None  # set with `codex_effort`: the call is the codex driver's, not the command driver's
    codex_effort: str | None = None


@dataclass
class Result:
    """What came back. Observed fields come from the record; `statement` is the executor's claim."""

    ending: str  # Shuttle's ending word, or "no_record"
    reason: str | None = None
    reason_text: str | None = None
    exit_code: int | None = None
    commit_before: str | None = None
    commit_after: str | None = None
    changed_nothing: bool | None = None
    files_added: int | None = None
    files_changed: int | None = None
    files_deleted: int | None = None
    record_path: str | None = None
    record_sha256: str | None = None
    reference_hashes: dict | None = None  # name -> sha256, as Shuttle saw the reference files
    statement_state: str | None = None
    statement_path: str | None = None
    statement_sha256: str | None = None
    statement_shape_hash: str | None = None  # of the shape Shuttle was given
    standard_output_path: str | None = None
    standard_output_sha256: str | None = None
    standard_output_state: str | None = None  # the record's state for the kept standard output: value, none, cannot tell or not built
    standard_error_path: str | None = None
    standard_error_sha256: str | None = None
    statement: dict | None = None  # parsed from the kept copy, only after its hash matched the record
    output_tail: str = ""
    stopped_by_cap: bool = False  # Treadle stopped Shuttle at the cap; the record, if any, is what Shuttle left
    everything_stopped: bool | None = None  # the record's `ending.everything_stopped`: True or False as it says, None when it gives no value
    tokens_in: int | None = None  # the receipt's token counts for the run, each a whole number from 0 to MOST_TOKENS, else None
    tokens_out: int | None = None
    tokens_cached: int | None = None


def ended_normally(result: Result) -> bool:
    """Did the run run to its own end (Shuttle's ending `ended_by_itself`), as opposed to any early stop or no record."""
    return result.ending == "ended_by_itself"


def never_started(result: Result) -> bool:
    """Did Shuttle say the run could not be started (Shuttle's ending `could_not_start`)."""
    return result.ending == "could_not_start"


@dataclass(frozen=True)
class Wanted:
    """A kept file the record names. The shell reads it once into a `Reading` and hands it back."""

    role: str  # "standard error", "standard output" or "statement"
    path: str
    sha256: str
    keep: int | None = None  # keep only this many bytes from the end
    limit: int | None = None  # refuse a file longer than this
    name: str | None = None  # a pick call's guarded read: the file's name in the sent records folder, never `path`
    parse: bool = True  # a statement is read as JSON; False when the kept file is only to be shown to be the one named


@dataclass
class Plan:
    """What a record says (`result`, kept files not yet judged) and the kept files it names."""

    result: Result
    wanted: tuple[Wanted, ...] = field(default_factory=tuple)


NOT_A_PLAIN_FILE = "not_a_plain_file"
LINKED = "linked"  # the name is a link
ABSENT = "absent"  # nothing is at the name
TOO_LARGE = "too_large"  # a read that was given a limit found more than the limit


@dataclass(frozen=True)
class Unreadable:
    """The shell could not read a kept file as a plain file: `NOT_A_PLAIN_FILE`, or the name of the error it met."""

    problem: str

    @property
    def reason(self) -> str:
        if self.problem == NOT_A_PLAIN_FILE:
            return "is not a plain file"
        if self.problem == LINKED:
            return "is a link"
        if self.problem == ABSENT:
            return "is not there"
        if self.problem == TOO_LARGE:
            return "is too large"
        return f"could not be read: {self.problem}"


class Reading:
    """What was read of one kept file, block by block: its hash, the bytes kept, whether it was too long."""

    def __init__(self, keep: int | None = None, limit: int | None = None):
        self._keep, self._limit = keep, limit
        self._digest = hashlib.sha256()
        self._kept = b""
        self._size = 0
        self.too_large = False

    def add(self, block: bytes) -> bool:
        """Take the next block. False says the file is over its limit and reading may stop."""
        self._size += len(block)
        if self._limit is not None and self._size > self._limit:
            self.too_large = True
            return False
        self._digest.update(block)
        self._kept = (self._kept + block)[-self._keep :] if self._keep is not None else self._kept + block
        return True

    @property
    def sha256(self) -> str:
        return self._digest.hexdigest()

    @property
    def kept(self) -> bytes:
        return self._kept


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def make_reference(name: str, path: str, data: bytes) -> Reference:
    return Reference(name, path, sha256_bytes(data), len(data))


# ---- requests ----


def shape_hash(shape: dict) -> str:
    """The hash of a statement shape, by the rule in Shuttle's contract: the SHA-256 of its canonical
    form (keys sorted, no space, text outside ASCII written as it is) encoded as UTF-8. A shape
    holds only text, lists and objects, for which this is RFC 8785. Raises ValueError for a text
    that cannot be written as UTF-8."""
    return sha256_text(json.dumps(shape, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def _refuse_wrong_parts(call: Call) -> None:
    """Refuse a call whose kind Shuttle would refuse for a part it lacks or must not carry, and a call that
    names its executor by halves: codex takes a model and an effort, no command, and only a role or the judge."""
    if (call.codex_model is None) != (call.codex_effort is None):
        raise ValueError("a codex call needs both a model and an effort")
    if call.codex_model is not None:
        if call.purpose not in STATEMENT_PURPOSES:
            raise ValueError(f"a {call.purpose} call cannot name the codex executor")
        if call.argv:
            raise ValueError("a codex call takes no command")
    parts = (
        ("a statement shape", call.statement_shape),
        ("a statement path", call.statement_path),
    )
    if call.purpose in STATEMENT_PURPOSES:
        for what, value in (*parts, ("an instruction", call.instruction)):
            if value is None:
                raise ValueError(f"a {call.purpose} call needs {what}")
    else:
        for what, value in parts:
            if value is not None:
                raise ValueError(f"a {call.purpose} call takes no {what.removeprefix('a ')}")


def _executor(call: Call) -> dict:
    if call.codex_model is not None:
        return {"name": "codex", "settings": {"model": call.codex_model, "effort": call.codex_effort}}
    return {"name": "command", "settings": {"command": call.argv[0], "arguments": list(call.argv[1:])}}


def build_document(call: Call) -> dict:
    """The Shuttle input document for one call. Refuses (ValueError) a purpose or request id it cannot
    send, a role or judge call without an instruction, a statement path or a statement shape, and a
    command call with a statement path or shape; and a codex call without both settings, with a command or
    for a command purpose. A codex document says `network` off, and nothing a caller gives can turn it on;
    a command document has no `network` key, which the command driver would refuse."""
    if call.purpose not in KIND_FOR_PURPOSE:
        raise ValueError(f"unknown purpose {call.purpose!r}; the purposes are {sorted(KIND_FOR_PURPOSE)}")
    if not REQUEST_ID.fullmatch(call.request_id):
        raise ValueError(f"request id {call.request_id!r} is not a plain name")
    _refuse_wrong_parts(call)
    document = {
        "format_version": ACCEPTED_INPUT_VERSION,
        "request_id": call.request_id,
        "records_location": str(call.records),
        "thread": call.thread,
        "round": call.round,
        "kind": KIND_FOR_PURPOSE[call.purpose],
        "time_limit_seconds": call.time_limit_seconds,
        "place": str(call.place),
        "executor": _executor(call),
        "changes_to_place": "allowed" if call.changes_to_place else "not",
    }
    if call.codex_model is not None:
        document["network"] = "off"
    if call.instruction is not None:
        document["instruction"] = call.instruction
        document["instruction_hash"] = sha256_text(call.instruction)
    if call.references:
        document["references"] = [
            {"name": r.name, "path": str(r.path), "hash": r.sha256, "size": r.size, "hash_source": "caller"}
            for r in call.references
        ]
    if call.visible:
        document["reach"] = {"visible": [str(p) for p in call.visible]}
    if call.statement_path is not None:
        document["statement_location"] = str(call.statement_path)
    if call.statement_shape is not None:
        document["statement_shape"] = call.statement_shape
    return document


def document_text(document: dict) -> str:
    return json.dumps(document, indent=2) + "\n"


def record_name(request_id: str) -> str:
    """The file name Shuttle gives the outcome record of a request."""
    return f"{request_id}.outcome.json"


def kept_name(request_id: str, role: str) -> str:
    """The name of a kept file of a call in its records folder, by the role the record gives it: `standard output`,
    `standard error` or `statement`."""
    return f"{request_id}.{role.replace(' ', '-')}.kept"


def cap_seconds(call: Call, given: float | None = None) -> float:
    """How long Treadle waits for one call: the one given, else the call's limit plus the margin. A codex role
    run also makes a closing call of its own after the limit, so its wait is longer by that call's limit."""
    if given is not None:
        return given
    closing = CODEX_CLOSING_SECONDS if call.codex_model is not None and call.purpose == "role" else 0
    return call.time_limit_seconds + closing + CALL_MARGIN_SECONDS


def refuse_reused_request(request_id: str, record_is_there: bool) -> None:
    """A request id is used once: a record already there would be taken for the new call's."""
    if record_is_there:
        raise ValueError(f"a record for request {request_id!r} is already there; a request id is used once")


def no_record(record_is_there: bool, capped: bool, cap: float, standard_error: str) -> Result | None:
    """The result of a call that left no record, or None when there is a record to read.

    Stopped at the cap, or ended with its first line of complaint."""
    if record_is_there:
        return None
    if capped:
        return Result(ending="no_record", stopped_by_cap=True, reason_text=f"Shuttle did not return within {cap:g} seconds and left no record")
    line = standard_error.strip().splitlines()[0] if standard_error.strip() else "no output"
    return Result(ending="no_record", reason_text=line[:300])


def record_unreadable(error_name: str) -> RecordRefused:
    return RecordRefused(RECORD_MISSING, f"the record could not be read: {error_name}")


# ---- records ----


class _RepeatedKey(ValueError):
    def __init__(self, key: str):
        super().__init__(f"the key {key!r} is there twice")
        self.key = key


def _no_repeated_key(pairs: list[tuple[str, object]]) -> dict:
    """The `object_pairs_hook` of every document this module reads: an object that holds a key twice is refused,
    at any depth, instead of the last one winning. The records and statements come from outside."""
    found: dict = {}
    for key, value in pairs:
        if key in found:
            raise _RepeatedKey(key)
        found[key] = value
    return found


def _json(data: bytes, what: str):
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_no_repeated_key)
    except _RepeatedKey as error:
        raise RecordRefused(NOT_JSON, f"the {what} is not valid JSON: it repeats the key {error.key[:40]!r}") from error
    except (ValueError, RecursionError) as error:
        raise RecordRefused(NOT_JSON, f"the {what} is not valid JSON: {type(error).__name__}") from error


def _pair(group: dict, name: str, types: tuple, where: str):
    """The value of one receipt field when its state is `value`, otherwise None.

    The field must be there, in Shuttle's `{state, value}` form, and a value must be of one of
    `types` (a bool is never taken for a number); anything else is `MALFORMED`.
    """
    pair = group.get(name)
    if not isinstance(pair, dict) or not isinstance(pair.get("state"), str) or "value" not in pair:
        raise RecordRefused(MALFORMED, f"the record has no field {where}.{name}")
    if pair["state"] != "value":
        return None
    value = pair["value"]
    if not isinstance(value, types) or (isinstance(value, bool) and bool not in types):
        raise RecordRefused(MALFORMED, f"the field {where}.{name} is not of the expected type")
    return value


def _count(receipt: dict, name: str) -> int | None:
    """One token count of the receipt's `executor_driver` group, or None.

    Taken only when its state is `value` and the value is a whole number (not a bool, not a decimal) from 0
    to `MOST_TOKENS`. Anything else, a group or pair that is missing included, is None and never a refusal:
    the counts are information, and no decision rests on them."""
    group = receipt.get("executor_driver")
    pair = group.get(name) if isinstance(group, dict) else None
    if not isinstance(pair, dict) or pair.get("state") != "value":
        return None
    value = pair.get("value")
    if type(value) is not int or not 0 <= value <= MOST_TOKENS:
        return None
    return value


def _group(receipt: dict, name: str) -> dict:
    group = receipt.get(name)
    if not isinstance(group, dict):
        raise RecordRefused(MALFORMED, f"the record has no {name} part")
    return group


def _kept(group: dict, name: str, where: str) -> tuple[str | None, str | None]:
    kept = _pair(group, name, (dict,), where)
    if kept is None:
        return None, None
    if not isinstance(kept.get("kept_at"), str) or not isinstance(kept.get("hash"), str):
        raise RecordRefused(MALFORMED, f"the field {where}.{name} does not name a kept file and its hash")
    return kept["kept_at"], kept["hash"]


def _refuse_other_shape(result: Result, sent: Call) -> None:
    """Refuse a record whose statement shape is not the one `sent` carried.

    A record with no hash is one of a run that never launched, and is taken; but a statement of the
    right shape with no hash does not say which shape it fitted, and is refused."""
    expected = None if sent.statement_shape is None else shape_hash(sent.statement_shape)
    if result.statement_shape_hash is None:
        if result.statement_state == "right_shape":
            raise RecordRefused(SHAPE_MISMATCH, "the record has a statement of the right shape but no hash of that shape")
    elif result.statement_shape_hash != expected:
        raise RecordRefused(SHAPE_MISMATCH, "the record's statement shape is not the one sent")


def judge_record(data: bytes, record_path: str | None = None, sent: Call | None = None) -> Plan:
    """Judge a record's bytes: its shape and version, never a kept file.

    Raises `RecordRefused` for a record that is too large or not JSON, one whose version is not
    the accepted one (refused before any other field is read), and one of the accepted version
    that lacks a field this module reads or has one of the wrong type; and, when `sent` is the call
    the record answers, one whose statement shape is not that call's. Returns what the record says
    and the kept files to read and judge (`finish`).
    """
    if len(data) > RECORD_CAP:
        raise RecordRefused(MALFORMED, "the record is too large")
    record = _json(data, "record")
    header = record.get("header") if isinstance(record, dict) else None
    version = header.get("record_version") if isinstance(header, dict) else None
    if type(version) is not int or version != ACCEPTED_RECORD_VERSION:
        raise RecordRefused(UNKNOWN_VERSION, f"record version {version!r}; this module reads {ACCEPTED_RECORD_VERSION}")
    receipt = record.get("receipt")
    if not isinstance(receipt, dict):
        raise RecordRefused(MALFORMED, "the record has no receipt object")
    ending, execution, executor = _group(receipt, "ending"), _group(receipt, "execution"), _group(receipt, "executor")
    ending_word = _pair(ending, "ending", (str,), "ending")
    if ending_word is None:
        raise RecordRefused(MALFORMED, "the record gives no ending")
    result = Result(
        ending=ending_word,
        reason=_pair(ending, "reason", (str,), "ending"),
        reason_text=_pair(ending, "reason_text", (str,), "ending"),
        everything_stopped=_pair(ending, "everything_stopped", (bool,), "ending") if "everything_stopped" in ending else None,
        exit_code=_pair(execution, "exit_code", (int,), "execution"),
        commit_before=_pair(execution, "fingerprint_before", (str,), "execution"),
        commit_after=_pair(execution, "fingerprint_after", (str,), "execution"),
        changed_nothing=_pair(execution, "changed_nothing", (bool,), "execution"),
        files_added=_pair(execution, "files_added", (int,), "execution"),
        files_changed=_pair(execution, "files_changed", (int,), "execution"),
        files_deleted=_pair(execution, "files_deleted", (int,), "execution"),
        record_path=record_path,
        record_sha256=sha256_bytes(data),
        reference_hashes=_pair(execution, "reference_hashes", (dict,), "execution"),
        statement_state=_pair(executor, "statement_state", (str,), "executor"),
        statement_shape_hash=_pair(executor, "statement_shape_hash", (str,), "executor"),
        tokens_in=_count(receipt, "tokens_in"),
        tokens_out=_count(receipt, "tokens_out"),
        tokens_cached=_count(receipt, "tokens_cached"),
    )
    if sent is not None:
        _refuse_other_shape(result, sent)
    result.standard_output_path, result.standard_output_sha256 = _kept(execution, "standard_output_kept", "execution")
    result.standard_output_state = execution["standard_output_kept"]["state"]  # `_kept` has shown the pair is well formed
    result.standard_error_path, result.standard_error_sha256 = _kept(execution, "standard_error_kept", "execution")
    wanted = []
    for role, path, sha in (
        ("standard error", result.standard_error_path, result.standard_error_sha256),
        ("standard output", result.standard_output_path, result.standard_output_sha256),
    ):
        if path is not None:
            wanted.append(Wanted(role, path, sha, keep=TAIL_BYTES))
    location = _pair(executor, "statement_location", (str,), "executor")
    result.statement_sha256 = _pair(executor, "statement_hash", (str,), "executor")
    if result.statement_state == "right_shape":
        if location is None or result.statement_sha256 is None:
            raise RecordRefused(MALFORMED, "the record has a statement of the right shape but not where it is kept, or its hash")
        result.statement_path = location
        wanted.append(Wanted("statement", location, result.statement_sha256, limit=STATEMENT_CAP))
    return Plan(result, tuple(wanted))


def _judged(want: Wanted, reading: "Reading | Unreadable") -> bytes:
    """The bytes kept of one file, once the file is shown to be the one the record names."""
    if not want.sha256:
        raise RecordRefused(KEPT_FILE_UNUSABLE, f"the record gives no hash for the kept {want.role}")
    if isinstance(reading, Unreadable):
        raise RecordRefused(KEPT_FILE_UNUSABLE, f"the kept {want.role} {reading.reason}")
    if reading.too_large:
        raise RecordRefused(KEPT_FILE_UNUSABLE, f"the kept {want.role} is too large")
    if reading.sha256 != want.sha256:
        raise RecordRefused(HASH_MISMATCH, f"the kept {want.role}'s hash is not the record's")
    return reading.kept


def finish(plan: Plan, readings: "dict[str, Reading | Unreadable]", capped: bool = False) -> Result:
    """Judge each kept file against the record's hash and return the result.

    `readings` holds one entry per `Wanted`, by role. Raises `RecordRefused` for a file that was not
    readable, is too large, or whose hash is not the record's; a kept statement that is not JSON
    or not an object is refused too. Nothing of a file is used before its hash is shown to match.
    """
    result = plan.result
    tails = []
    for want in plan.wanted:
        kept = _judged(want, readings[want.role])
        if want.role == "statement" and want.parse:
            statement = _json(kept, "kept statement")
            if not isinstance(statement, dict):
                raise RecordRefused(MALFORMED, "the kept statement is not an object")
            result.statement = statement
        elif want.role != "statement":
            tails.append(kept.decode("utf-8", errors="replace")[-OUTPUT_CAP:])
    result.output_tail = "".join(tails)[-OUTPUT_CAP:]
    result.stopped_by_cap = capped
    return result


# ---- the guard of one pick's call ----
#
# The decisions of `run_pick_call` (treadle.shell.shuttle): what a call that was refused or ended is
# called, the exit the pick takes and what the caller writes in the ledger. The shell gathers facts
# and hands them to these functions; none of them touches the world.

LOCAL_FAILURE, REFUSED, STOPPED, RECORD_REFUSED, ACCEPTED = "local_failure", "refused", "stopped", "record_refused", "accepted"

# The exit of the pick for a call.
EXIT_REFUSED_CALL = 1
EXIT_LOCAL = 4
EXIT_PENDING = None  # the pick goes on; the caller writes the resulting checkpoint

# What the caller writes in the ledger under a decision.
LEDGER_RUNNING_ONLY = "running_line_no_outcome"  # the running line if it is already written, and no outcome
LEDGER_PRIOR_RUNNING_ONLY = "prior_running_line_no_outcome"
LEDGER_ENDING_AND_OUTCOME = "ending_and_outcome"
LEDGER_CHECKPOINT = "caller_writes_checkpoint"

# Why a call could not be started.
REQUEST_OCCUPIED = "request_occupied"
OUTCOME_OCCUPIED = "outcome_occupied"
STATEMENT_COPY_OCCUPIED = "statement_copy_occupied"
FOLDER_UNUSABLE = "folder_unusable"
PROCESS_NOT_STARTED = "process_not_started"
NO_RECORD = "no_record"
CAP_EXPIRED = "cap_expired"

# The record kinds a refusal of a record read for a pick's call can be, in the order of the guard's table.
PICK_ROWS = (
    RECORD_TOO_LARGE, RECORD_MISSING, NOT_JSON, UNKNOWN_VERSION, MALFORMED, REQUEST_ID_DIFFERS, KIND_DIFFERS,
    THREAD_DIFFERS, ROUND_DIFFERS, REQUEST_RECORD_DIFFERS, EVIDENCE_ESCAPES, EVIDENCE_LINKED, EVIDENCE_NONREGULAR,
    EVIDENCE_MISSING, EVIDENCE_UNREADABLE, EVIDENCE_TOO_LARGE, EVIDENCE_HASH_DIFFERS, STATEMENT_ON_OTHER_ENDING,
    SHAPE_HASH_DIFFERS, SHAPE_HASH_MISSING,
)  # fmt: skip


# Where a verified file of a call is: in the documents folder (the request document) or in the records folder.
DOCUMENTS, RECORDS = "documents", "records"


@dataclass(frozen=True)
class Kept:
    """One file of a call shown to be the one it should be: in which folder, its name there and its sha256."""

    where: str  # DOCUMENTS or RECORDS
    name: str
    sha256: str


@dataclass(frozen=True)
class StdoutFacts:
    """What the shell saw reading a call's kept standard output, once its hash was shown to be the record's:
    how many bytes there were, and whether every block was the expected bytes at its place."""

    length: int
    matches: bool


@dataclass(frozen=True)
class PickVerdict:
    """What the guard says of one call: the decision, the pick's exit (None: the pick goes on), what the
    caller writes in the ledger, the kind and a line saying why, and the guarded result when there is one.

    `verified` lists the files of the call that were shown to be what they should be, whatever the decision
    (a refused call keeps the files that did verify); `stdout` is set only for a call read with an expected
    standard output, and only when the kept file was shown to be the record's."""

    decision: str
    exit_code: int | None
    ledger_write: str
    kind: str | None = None
    message: str = ""
    result: Result | None = None
    verified: tuple[Kept, ...] = ()
    stdout: StdoutFacts | None = None


def with_evidence(verdict: PickVerdict, verified: Sequence[Kept], stdout: StdoutFacts | None) -> PickVerdict:
    """The same verdict, carrying the files shown to be right and the standard output facts."""
    return PickVerdict(
        verdict.decision, verdict.exit_code, verdict.ledger_write, verdict.kind, verdict.message, verdict.result, tuple(verified), stdout
    )


def local_failure(kind: str, message: str) -> PickVerdict:
    """The call was not made, or its process could not be started: exit 4 and no outcome."""
    ledger_write = LEDGER_PRIOR_RUNNING_ONLY if kind == PROCESS_NOT_STARTED else LEDGER_RUNNING_ONLY
    return PickVerdict(LOCAL_FAILURE, EXIT_LOCAL, ledger_write, kind, message)


def refuse_start(request: bool | None, outcome: bool | None, statement_copy: bool | None) -> PickVerdict | None:
    """The refusal before launch, or None to go on. Each fact is whether the entry is there; None says it could not be looked at.

    A destination already occupied comes first, in the table's order, then a folder that could not be looked into."""
    for occupied, kind, what in (
        (request, REQUEST_OCCUPIED, "the request document"),
        (outcome, OUTCOME_OCCUPIED, "the outcome record"),
        (statement_copy, STATEMENT_COPY_OCCUPIED, "the statement copy"),
    ):
        if occupied:
            return local_failure(kind, f"{what} is already there; a request id is used once")
    if request is None or outcome is None or statement_copy is None:
        return local_failure(FOLDER_UNUSABLE, "a folder the call needs could not be looked into")
    return None


def records_folder_is_the_calls(call: Call, records_path: str) -> PickVerdict | None:
    """The records folder handed in must be the one the call's request names."""
    if str(call.records).rstrip("/") != records_path.rstrip("/"):
        return local_failure(FOLDER_UNUSABLE, "the records folder handed in is not the one the call names")
    return None


def statement_copy_name(statement_path: str | None, documents_path: str) -> str | None | state_folder.Refusal:
    """The name of the requested statement copy in the documents folder: None when the call asks for none,
    a refusal when the path is not a direct child of that folder."""
    if statement_path is None:
        return None
    relative = state_folder.relative_to(documents_path, str(statement_path))
    if isinstance(relative, state_folder.Refusal):
        return relative
    parts = state_folder.parts_of(relative)
    if isinstance(parts, state_folder.Refusal) or len(parts) != 1:
        return state_folder.Refusal(state_folder.UNSAFE, "leaves_folder", f"{statement_path!r} is not directly in the documents folder")
    return parts[0]


def no_record_verdict(result: Result, capped: bool) -> PickVerdict:
    """Shuttle left no record: stopped at the cap, or it returned without one."""
    if capped:
        return PickVerdict(STOPPED, EXIT_REFUSED_CALL, LEDGER_ENDING_AND_OUTCOME, CAP_EXPIRED, result.reason_text or "", result)
    return PickVerdict(REFUSED, EXIT_REFUSED_CALL, LEDGER_ENDING_AND_OUTCOME, NO_RECORD, result.reason_text or "", result)


def refused_verdict(refusal: RecordRefused) -> PickVerdict:
    return PickVerdict(RECORD_REFUSED, EXIT_REFUSED_CALL, LEDGER_ENDING_AND_OUTCOME, refusal.kind, str(refusal))


def accepted_verdict(result: Result) -> PickVerdict:
    return PickVerdict(ACCEPTED, EXIT_PENDING, LEDGER_CHECKPOINT, None, "", result)


def record_file_name(named_path: object, sent_records_path: str, expected_name: str) -> str | RecordRefused:
    """The name of a file a record names, if it is the one expected directly in the sent records folder.

    The path is judged as text, against the folder the request named: it must be that folder, a slash
    and `expected_name`, with no `.`, `..`, empty part, alias or other folder between. Never opened from here."""
    if not isinstance(named_path, str) or not named_path.startswith("/"):
        return RecordRefused(EVIDENCE_ESCAPES, f"the record names {named_path!r}, not an absolute path")
    folder = sent_records_path.rstrip("/") or "/"
    if not ledger.is_inside(named_path, folder) or named_path.rstrip("/") == folder:
        return RecordRefused(EVIDENCE_ESCAPES, "the record names a file outside the records folder sent")
    relative = named_path[len(folder.rstrip("/")) + 1 :]
    parts = state_folder.parts_of(relative)
    if isinstance(parts, state_folder.Refusal) or parts != (expected_name,):
        return RecordRefused(EVIDENCE_ESCAPES, f"the record names a file other than {expected_name!r} directly in the records folder sent")
    return expected_name


def check_request_record(data: bytes, sent: Call) -> RecordRefused | None:
    """Shuttle's copy of the request, when there is one: it must be a request record of the accepted version whose
    header names this call's request id, kind, thread and round, and whose input names the statement copy the call asked for.

    Every refusal is `REQUEST_RECORD_DIFFERS`, in this order: not a JSON object or no header object, another record
    type, another version, another identity, an input that cannot be read, another statement copy."""
    try:
        record = _json(data, "request record")
    except RecordRefused:
        record = None
    header = record.get("header") if isinstance(record, dict) else None
    if not isinstance(header, dict):
        return RecordRefused(REQUEST_RECORD_DIFFERS, "Shuttle's copy of the request is not one this module reads")
    if header.get("record_type") != "request":
        return RecordRefused(REQUEST_RECORD_DIFFERS, "Shuttle's copy of the request is not a request record")
    version = header.get("record_version")
    if type(version) is not int or version != ACCEPTED_RECORD_VERSION:
        return RecordRefused(REQUEST_RECORD_DIFFERS, "Shuttle's copy of the request is not of the accepted version")
    refusal = _identity_refusal(header, sent)
    if refusal:
        return RecordRefused(REQUEST_RECORD_DIFFERS, f"Shuttle's copy of the request: {refusal}")
    try:
        document = json.loads(record["input"], object_pairs_hook=_no_repeated_key) if isinstance(record.get("input"), str) else None
    except (ValueError, RecursionError):
        document = None
    if not isinstance(document, dict):
        return RecordRefused(REQUEST_RECORD_DIFFERS, "Shuttle's copy of the request is not one this module reads")
    asked = None if sent.statement_path is None else str(sent.statement_path)
    if document.get("statement_location") != asked:
        return RecordRefused(REQUEST_RECORD_DIFFERS, "Shuttle's copy of the request names another statement copy than the call's")
    return None


def request_record_unreadable(copy: Unreadable) -> RecordRefused | None:
    """Shuttle's copy of the request, not read: nothing there is no copy to check; anything else there (a link, a folder, a pipe, too large, unreadable) is refused."""
    if copy.problem == ABSENT:
        return None
    return RecordRefused(REQUEST_RECORD_DIFFERS, f"Shuttle's copy of the request {copy.reason}")


def _identity_refusal(header: dict, sent: Call) -> RecordRefused | None:
    for name, expected, kind in (
        ("request_id", sent.request_id, REQUEST_ID_DIFFERS),
        ("kind", KIND_FOR_PURPOSE.get(sent.purpose), KIND_DIFFERS),
        ("thread", sent.thread, THREAD_DIFFERS),
        ("round", sent.round, ROUND_DIFFERS),
    ):
        found = header.get(name)
        if type(found) is not type(expected) or found != expected:
            return RecordRefused(kind, f"the record's {name} is not the call's")
    return None


def judge_pick_record(data: bytes, record_path: str, sent: Call) -> Plan:
    """Judge the bytes of the record of a call this pick sent: `judge_record`'s checks, then the call's identity,
    then the names of the kept files. The kept files are read by the shell and judged by `finish_pick`.

    Raises `RecordRefused` in the order of the guard's table. The kept files are wanted by their expected
    names in the sent records folder (`Wanted.name`), never by a path in the record."""
    if len(data) > RECORD_CAP:
        raise RecordRefused(RECORD_TOO_LARGE, "the record is too large")
    plan = judge_record(data, record_path)
    record = _json(data, "record")
    refusal = _identity_refusal(record["header"], sent)
    if refusal:
        raise refusal
    executor = _group(record["receipt"], "executor")
    location = _pair(executor, "statement_location", (str,), "executor")
    state = plan.result.statement_state
    if plan.result.ending not in ENDINGS:
        raise RecordRefused(MALFORMED, f"the record's ending {plan.result.ending!r} is not one of Shuttle's")
    if state is not None and state not in STATEMENT_STATES:
        raise RecordRefused(MALFORMED, f"the record's statement state {state!r} is not one of Shuttle's")
    if state is None and location is not None:
        raise RecordRefused(MALFORMED, "the record names a kept statement but gives no statement state")
    if state is not None and sent.statement_shape is None:
        raise RecordRefused(MALFORMED, "the record has a statement for a call that sent no statement shape")
    wanted = []
    for want in plan.wanted:
        if want.role != "statement":
            wanted.append(_named(want, sent, kept_name(sent.request_id, want.role)))
    if location is not None:
        if plan.result.statement_sha256 is None:
            raise RecordRefused(MALFORMED, "the record names a kept statement but gives no hash for it")
        statement = Wanted("statement", location, plan.result.statement_sha256, limit=STATEMENT_CAP, parse=plan.result.statement_state == "right_shape")
        wanted.append(_named(statement, sent, kept_name(sent.request_id, "statement")))
    elif plan.result.statement_state == "right_shape":
        raise RecordRefused(MALFORMED, "the record has a statement of the right shape but no kept file")
    return Plan(plan.result, tuple(wanted))


def _named(want: Wanted, sent: Call, expected: str) -> Wanted:
    name = record_file_name(want.path, str(sent.records), expected)
    if isinstance(name, RecordRefused):
        raise name
    return Wanted(want.role, want.path, want.sha256, want.keep, want.limit, name, want.parse)


def evidence_is_verified(want: Wanted, reading: "Reading | Unreadable") -> bool:
    """Whether one kept file was read as a plain file, within its limit, and has the hash the record gives."""
    return _evidence_refusal(want, reading) is None


def request_record_verified(data: bytes, sent: Call) -> bool:
    """Whether Shuttle's copy of the request is one of this call's: `check_request_record` refuses nothing."""
    return check_request_record(data, sent) is None


def _evidence_refusal(want: Wanted, reading: "Reading | Unreadable") -> RecordRefused | None:
    if isinstance(reading, Unreadable):
        kind = {LINKED: EVIDENCE_LINKED, NOT_A_PLAIN_FILE: EVIDENCE_NONREGULAR, ABSENT: EVIDENCE_MISSING, TOO_LARGE: EVIDENCE_TOO_LARGE}.get(reading.problem, EVIDENCE_UNREADABLE)
        return RecordRefused(kind, f"the kept {want.role} {reading.reason}")
    if reading.too_large:
        return RecordRefused(EVIDENCE_TOO_LARGE, f"the kept {want.role} is too large")
    if not want.sha256 or reading.sha256 != want.sha256:
        return RecordRefused(EVIDENCE_HASH_DIFFERS, f"the kept {want.role}'s hash is not the record's")
    return None


def finish_pick(plan: Plan, readings: "dict[str, Reading | Unreadable]", sent: Call, capped: bool = False) -> Result:
    """Judge the kept files and the statement facts of a pick's call; returns the guarded result.

    Raises `RecordRefused` for the first row of the table that matches (`PICK_ROWS`): the worst problem of
    the kept files, in the table's order, then the statement rules."""
    problems = [(PICK_ROWS.index(r.kind), r) for want in plan.wanted if (r := _evidence_refusal(want, readings[want.role]))]
    if problems:
        raise sorted(problems, key=lambda found: found[0])[0][1]
    result = plan.result
    shaped = sent.statement_shape is not None
    expected = shape_hash(sent.statement_shape) if shaped else None
    left = any(w.role == "statement" for w in plan.wanted) or result.statement_state in ("right_shape", "wrong_shape")
    got = result.statement_shape_hash
    if shaped and result.ending != "ended_by_itself" and left:
        raise RecordRefused(STATEMENT_ON_OTHER_ENDING, "the call did not end by itself, and left a statement")
    if got is not None and got != expected:
        raise RecordRefused(SHAPE_HASH_DIFFERS, "the record's statement shape is not the one sent")
    if shaped and result.ending == "ended_by_itself" and got is None:
        raise RecordRefused(SHAPE_HASH_MISSING, "the call ended by itself but the record has no hash of the statement shape")
    if result.statement_state == "right_shape" and got is None:
        raise RecordRefused(MALFORMED, "the record has a statement of the right shape but no hash of that shape")
    return finish(plan, readings, capped)
