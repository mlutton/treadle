"""The effects of calling Shuttle: write the request, start Shuttle, stop it at the cap, read its files.

Every decision is in `treadle.core.shuttle`: what a request holds, how long to wait, what a
record and the files it keeps must be, and every refusal. This module does what the core cannot,
and hands the core what it saw: it writes the request, starts `python3 -m shuttle run` (the one
place Treadle starts Shuttle), stops it past the cap, and reads each file once, without following
a link. A call names Shuttle's command driver or its codex driver, as
the core wrote it; a codex call makes Shuttle start a paid model.

A pick's call (`run_pick_call`) takes the records and documents folders already open
(`treadle.shell.state_folder.Folder`): the request is made exclusively in the documents folder and
every file is read from its folder by name, never by a path in a record. `read_record` is the
evidence-only reader and checks no identity of the call.
"""

import os
import signal
import stat
import subprocess
import sys
from pathlib import Path

from treadle.core import pick_inventory as inventory
from treadle.core import shuttle as core
from treadle.core.shuttle import Call, Reading, RecordRefused, Reference, Result, Unreadable
from treadle.core.state_folder import Refusal
from treadle.shell.state_folder import Folder, StateFolderError

BLOCK = 1 << 16


def make_reference(name: str, path: Path) -> Reference:
    return core.make_reference(name, str(path), Path(path).read_bytes())


def read_kept(path: str, keep: int | None = None, limit: int | None = None) -> Reading | Unreadable:
    """Read a file once, in blocks, and say what was read. A link, or anything but a plain file, is unreadable."""
    reading = Reading(keep, limit)
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return Unreadable(core.NOT_A_PLAIN_FILE)
            for block in iter(lambda: handle.read(BLOCK), b""):
                if not reading.add(block):
                    break
    except OSError as error:
        return Unreadable(type(error).__name__)
    return reading


def read_record(path: Path) -> Result:
    """Read one outcome record and the files it keeps; raises `RecordRefused` as the core decides."""
    return _finish(core.judge_record(_record_bytes(Path(path)), str(path)), capped=False)


def _finish(plan: core.Plan, capped: bool) -> Result:
    readings = {want.role: read_kept(want.path, want.keep, want.limit) for want in plan.wanted}
    return core.finish(plan, readings, capped)


def _stop(process: subprocess.Popen, grace_seconds: float) -> str:
    """Stop the Shuttle process Treadle started: ask first (SIGTERM, which Shuttle handles), force after the grace.

    Returns its standard error. Only the process group Treadle made for it is signalled.
    """
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        stderr = process.communicate(timeout=grace_seconds)[1]
    except subprocess.TimeoutExpired:
        stderr = None
    # Whatever of the group is left (Shuttle ended, or did not) is forced now.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return stderr if stderr is not None else process.communicate()[1]


def create_request(documents: Folder, name: str, data: bytes) -> Path:
    """Write a request document exclusively, in a folder already open; returns its path.

    A name already there, a link included, raises FileExistsError and nothing is replaced."""
    documents.create_file(name, data)
    return documents.place(name)


def read_record_file(folder: Folder, name: str, limit: int) -> bytes | Unreadable:
    """The bytes of one regular file of an open folder, read without following a link, or why they were not read.

    `Unreadable.problem` is `ABSENT`, `LINKED`, `NOT_A_PLAIN_FILE`, `TOO_LARGE` (more than `limit` bytes) or the
    name of what failed. A file over the limit is not read to the end."""
    reading = _read_child(folder, name, None, limit)
    return reading if isinstance(reading, Unreadable) else reading.kept


def _read_child(folder: Folder, name: str, keep: int | None, limit: int | None, observe=None) -> Reading | Unreadable:
    """Read one file of an open folder into a `Reading`; `observe`, if given, sees each block first."""
    reading = Reading(keep, limit)

    def take(block: bytes) -> bool:
        if observe is not None:
            observe(block)
        return reading.add(block)

    try:
        folder.read_regular(name, take)
    except StateFolderError as error:
        code = error.refusal.code
        return Unreadable({"absent": core.ABSENT, "linked": core.LINKED, "not_regular": core.NOT_A_PLAIN_FILE}.get(code, code))
    return Unreadable(core.TOO_LARGE) if reading.too_large else reading


def _occupied(folder: Folder, name: str) -> bool | None:
    """Is anything at the name, a link or a folder included; None when the folder could not be looked into."""
    try:
        return folder.identity_of(name) is not None
    except StateFolderError:
        return None


def _wait(document: Path, shuttle: Path, cap: float, grace_seconds: float) -> tuple[bool, str]:
    """Start Shuttle on a document and wait for it; past the cap, stop it. Returns whether it was capped, and its standard error."""
    process = subprocess.Popen(
        [sys.executable, "-m", "shuttle", "run", str(document)],
        cwd=shuttle,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    capped = False
    try:
        _, stderr = process.communicate(timeout=cap)
    except subprocess.TimeoutExpired:
        capped = True
        stderr = _stop(process, grace_seconds)
    finally:
        if process.poll() is None:  # Treadle is itself being interrupted: do not leave Shuttle behind
            _stop(process, grace_seconds)
    return capped, stderr


def run_pick_call(
    call: Call,
    shuttle: Path,
    records: Folder,
    documents: Folder,
    cap_seconds: float | None = None,
    grace_seconds: float = core.STOP_GRACE_SECONDS,
    expected_stdout: str | None = None,
) -> core.PickVerdict:
    """Guard one call to Shuttle for a pick: write its request, run it, and read what it left, deciding as the core does.

    `records` and `documents` are open, pre-made folders (`state_folder.Folder`); the call's records folder must be `records`.
    The request is made exclusively and every file is read from its folder by name, without following a link. A call
    refused before launch, a Shuttle that left no record and a record the core refuses come back as verdicts
    (`core.PickVerdict`), never raised; a call that cannot be made at all (`ValueError` from the core) is the caller's mistake and is raised.

    `expected_stdout` is a starting fact's expected standard output (None: nothing is compared). The verdict carries the
    files shown to be right (`verified`: the request document read back as the bytes written, and what `read_pick_record`
    shows) and, for an expectation, the facts of the stdout comparison (`stdout`)."""
    expected = inventory.expected_stdout_bytes(expected_stdout)
    cap = core.cap_seconds(call, cap_seconds)
    document = core.build_document(call)
    written = core.document_text(document).encode("utf-8")
    if call.statement_shape is not None:
        core.shape_hash(call.statement_shape)  # a shape that cannot be hashed is the caller's mistake, found before Shuttle runs
    request_name, outcome_name = f"{call.request_id}.json", core.record_name(call.request_id)
    wrong = core.records_folder_is_the_calls(call, records.path)
    if wrong:
        return wrong
    copy_name = core.statement_copy_name(call.statement_path, documents.path)
    copy_there = False if copy_name is None else None if isinstance(copy_name, Refusal) else _occupied(documents, copy_name)
    refused = core.refuse_start(_occupied(documents, request_name), _occupied(records, outcome_name), copy_there)
    if refused:
        return refused
    try:
        request = create_request(documents, request_name, written)
    except FileExistsError:
        return core.local_failure(core.REQUEST_OCCUPIED, "the request document is already there; a request id is used once")
    except StateFolderError as error:
        return core.local_failure(core.FOLDER_UNUSABLE, str(error))
    try:
        capped, stderr = _wait(request, shuttle, cap, grace_seconds)
    except OSError as error:
        return core.local_failure(core.PROCESS_NOT_STARTED, f"Shuttle could not be started: {type(error).__name__}")
    verdict = read_pick_record(call, records, capped, cap, stderr, expected)
    there = inventory.request_document_kept(request_name, written, read_record_file(documents, request_name, core.RECORD_CAP))
    return core.with_evidence(verdict, (*([there] if there else []), *verdict.verified), verdict.stdout)


def read_pick_record(call: Call, records: Folder, capped: bool, cap: float, standard_error: str, expected: bytes | None = None) -> core.PickVerdict:
    """The verdict on what a call left in its records folder (which may be nothing).

    The verdict also lists the files that were shown to be right, whether or not the call was refused: Shuttle's copy
    of the request (when it names this call), the outcome record (when the guard judged it) and each kept file whose
    hash is the record's. With `expected` (the standard output a starting fact asks for), the kept standard output is
    also compared with it as it is read, block by block, and the facts go on the verdict (`StdoutFacts`)."""
    name = core.record_name(call.request_id)
    request_copy_name = f"{call.request_id}.request.json"
    data = read_record_file(records, name, core.RECORD_CAP)
    copy = read_record_file(records, request_copy_name, core.RECORD_CAP)
    shown = [kept for kept in (inventory.request_record_kept(request_copy_name, copy, call),) if kept]
    if isinstance(data, Unreadable):
        if data.problem == core.ABSENT:
            verdict = core.no_record_verdict(core.no_record(False, capped, cap, standard_error), capped)
        else:
            kind = core.RECORD_TOO_LARGE if data.problem == core.TOO_LARGE else core.RECORD_MISSING
            verdict = core.refused_verdict(RecordRefused(kind, f"the record {data.reason}"))
        return core.with_evidence(verdict, shown, None)
    record_path = f"{str(call.records).rstrip('/')}/{name}"
    seen = [0, True]  # the shell's running figures for the core's block comparison: offset, matches so far
    readings: dict = {}
    plan = None

    def observe(block: bytes) -> None:
        seen[0], seen[1] = inventory.compare_stdout_block(expected, seen[0], seen[1], block)

    try:
        plan = core.judge_pick_record(data, record_path, call)
        shown.insert(0, inventory.outcome_record_kept(name, data))
        refusal = core.check_request_record(copy, call) if isinstance(copy, bytes) else core.request_record_unreadable(copy)
        if refusal:
            raise refusal
        for want in plan.wanted:
            watch = observe if expected is not None and want.role == "standard output" else None
            readings[want.role] = _read_child(records, want.name, want.keep, want.limit, watch)
        verdict = core.accepted_verdict(core.finish_pick(plan, readings, call, capped))
    except RecordRefused as refusal:
        verdict = core.refused_verdict(refusal)
    if plan is not None:
        shown.extend(inventory.kept_files_kept(plan.wanted, readings))
    stdout = None
    if plan is not None and expected is not None:
        want = next((w for w in plan.wanted if w.role == "standard output"), None)
        stdout = inventory.stdout_facts(want, readings.get("standard output"), seen[0], seen[1])
    return core.with_evidence(verdict, shown, stdout)


def _record_bytes(record: Path) -> bytes:
    try:
        with record.open("rb") as handle:
            return handle.read(core.RECORD_CAP + 1)
    except OSError as error:
        raise core.record_unreadable(type(error).__name__) from error
