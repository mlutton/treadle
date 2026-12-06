"""A run's checkpoints: the running line written before a run and the settled line written after it.

Nothing here touches the disk, git, a lock, the clock or a process. The shell hands this module
values: the pick's committed state lines (oldest first), the run's phase and request id, and what
it observed after Shuttle returned. This module returns a Refusal, or the line to commit, or None
where nothing is to be written.

A run has two lines, both about that run only. The running line (settled false, evidence null, no
commits) is committed before the run's place is made. The settled line is the same run's running
line with settled true, committed after Shuttle has returned and the record was read: evidence is
the inventory's pointer or None, commits holds the run's closing commit when there is a verified
one and the place changed, else nothing. A run whose return is not established gets no settled
line and stays unsettled.

The lines carry no state word: 01a's `append_running` sets `state: running` itself and refuses a
line that names its own state. The state word is added here only to measure a line against the
ledger's size limit, in the form `append_running` will write.

`pick_session` also has a `running_line(line)`, which adds the state word. This module's
`running_line(previous, phase, request_id)` is a different function in a different module; later
tickets cite this one as "01b's running_line", so the name stays. Import it as
`pick_checkpoint.running_line`, never by bare name next to the other.
"""

import re
from collections.abc import Mapping, Sequence

from treadle.core import ledger, pick_session
from treadle.core.inflight import RUNNING, STARTED

PHASES = ("fact", "step", "check", "judge")

INVALID_PHASE, INVALID_REQUEST_ID, INVALID_EVIDENCE, INVALID_COMMIT, INVALID_FACT = (
    "invalid_phase",
    "invalid_request_id",
    "invalid_evidence",
    "invalid_commit",
    "invalid_checkpoint_fact",
)
RUNNING_OUT_OF_ORDER, SETTLEMENT_MISMATCH = "running_out_of_order", "settlement_mismatch"

_SHA256 = re.compile(r"[0-9a-f]{64}")
_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,100}")
MAX_EVIDENCE_PARTS = 10


def _refuse(kind: str, code: str, message: str) -> ledger.Refusal:
    return ledger.Refusal(kind, code, ledger.one_line(message))


def _check_phase(phase: object) -> ledger.Refusal | None:
    if not isinstance(phase, str) or phase not in PHASES:
        return _refuse(ledger.FORM, INVALID_PHASE, f"a phase is one of {', '.join(PHASES)}: {phase!r}")
    return None


def _check_request_id(request_id: object) -> ledger.Refusal | None:
    if pick_session.check_pick_id(request_id) is not None:
        return _refuse(
            ledger.FORM,
            INVALID_REQUEST_ID,
            f"a request id is 1 to 64 characters of a-z, 0-9 and -, the first not -: {request_id!r}",
        )
    return None


def _check_evidence(evidence: object, request_id: str) -> ledger.Refusal | None:
    """None for no evidence, or for {path, sha256} where the path sits under this run's request id."""
    if evidence is None:
        return None
    bad = _refuse(
        ledger.FORM,
        INVALID_EVIDENCE,
        f"evidence is null or {{path, sha256}}, the path <request id>/... and the hash 64 lower-case hex: {evidence!r}",
    )
    if not isinstance(evidence, dict) or set(evidence) != {"path", "sha256"}:
        return bad
    path, digest = evidence["path"], evidence["sha256"]
    if not isinstance(path, str) or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        return bad
    parts = path.split("/")
    if len(parts) < 2 or len(parts) > MAX_EVIDENCE_PARTS or parts[0] != request_id:
        return bad
    if not all(_SEGMENT.fullmatch(part) and part not in (".", "..") for part in parts):
        return bad
    return None


def _check_closing(closing: object) -> ledger.Refusal | None:
    if closing is None:
        return None
    if ledger.check_form("commit", closing) is not None:
        return _refuse(ledger.FORM, INVALID_COMMIT, f"a closing commit is 40 lower-case hex characters or null: {closing!r}")
    return None


def _last(previous: object) -> Mapping | None:
    if not isinstance(previous, Sequence) or isinstance(previous, (str, bytes)) or not previous:
        return None
    last = previous[-1]
    return last if isinstance(last, Mapping) else None


def is_settled_checkpoint(line: object, request_id: object) -> bool:
    """True when line is the running line of the run request_id, settled: the committed proof of that run's return."""
    return (
        isinstance(line, Mapping)
        and line.get("state") == RUNNING
        and line.get("settled") is True
        and isinstance(request_id, str)
        and line.get("request_id") == request_id
        and line.get("phase") in PHASES
    )


def _is_unsettled_for(line: Mapping, phase: str, request_id: str) -> bool:
    return (
        line.get("state") == RUNNING
        and line.get("settled") is False
        and line.get("request_id") == request_id
        and line.get("phase") == phase
    )


def _fits(line: dict, previous: Sequence) -> ledger.Refusal | None:
    """None if the line, as append_running will write it, is within the ledger's line limits."""
    text = ledger.line_text({**line, "state": RUNNING}, len(previous))
    return text if isinstance(text, ledger.Refusal) else None


def running_line(previous: object, phase: object, request_id: object) -> dict | ledger.Refusal:
    """The running line to commit before a run, or a refusal.

    previous is the pick's committed state lines, oldest first. A run may begin after the started line
    or after the settled line of a run with a different request id.
    """
    refusal = _check_phase(phase) or _check_request_id(request_id)
    if refusal is not None:
        return refusal
    assert isinstance(phase, str) and isinstance(request_id, str)
    last = _last(previous)
    after_started = last is not None and last.get("state") == STARTED
    after_settled = (
        last is not None
        and is_settled_checkpoint(last, last.get("request_id"))
        and last.get("request_id") != request_id
    )
    if not (after_started or after_settled):
        return _refuse(
            ledger.WRITE,
            RUNNING_OUT_OF_ORDER,
            f"run {request_id} may begin only after the started line or the settled line of another run",
        )
    assert isinstance(previous, Sequence)
    line = {"phase": phase, "request_id": request_id, "settled": False, "evidence": None, "commits": []}
    return _fits(line, previous) or line


def settled_line(
    previous: object,
    phase: object,
    request_id: object,
    evidence: object,
    closing: object,
    changed: object,
    returned: object,
) -> dict | ledger.Refusal | None:
    """The settled line to commit after a run, a refusal, or None when return is not established.

    previous is the pick's committed state lines, oldest first; its latest line must be the unsettled
    running line of this run (same request id and phase). evidence is the inventory pointer
    {path, sha256} or None. closing is the run's verified closing commit or None, changed whether the
    place changed, returned whether Shuttle's return and safe termination are established. The line
    names the closing commit under commits only when there is one and the place changed.
    """
    refusal = (
        _check_phase(phase)
        or _check_request_id(request_id)
        or _check_evidence(evidence, request_id if isinstance(request_id, str) else "")
        or _check_closing(closing)
    )
    if refusal is not None:
        return refusal
    if not isinstance(changed, bool) or not isinstance(returned, bool):
        return _refuse(ledger.FORM, INVALID_FACT, "changed and returned are each true or false")
    assert isinstance(phase, str) and isinstance(request_id, str)
    last = _last(previous)
    if last is None or not _is_unsettled_for(last, phase, request_id):
        return _refuse(
            ledger.WRITE,
            SETTLEMENT_MISMATCH,
            f"the latest line is not the unsettled running line of run {request_id} in phase {phase}",
        )
    if not returned:
        return None
    assert isinstance(previous, Sequence)
    commits = [closing] if isinstance(closing, str) and changed else []
    line = {"phase": phase, "request_id": request_id, "settled": True, "evidence": evidence, "commits": commits}
    return _fits(line, previous) or line
