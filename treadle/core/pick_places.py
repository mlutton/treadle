"""A pick's places: what Treadle decides about making a run's place, keeping its closing commit and cleaning up.

Nothing here touches the disk, git, a lock, the clock or a process. The shell (`treadle.shell.pick_places`)
hands this module values: the kinds it saw on a fixture's path, the pick's committed state lines, what
Shuttle's record claimed and what the shell found out about the claim. It returns None or a `Refusal`.

The place id is the run's request id, so each run's place is bound to its pick by the running line
committed before the place is made. A run's closing commit is kept in the working clone before a
produced commit is recorded or the place is deleted, and the next place is made from that kept commit.

Every refusal exits the pick with `exit_for(refusal)`: 1 for a record whose claim about the place cannot
be verified (the pick ends with that outcome), 4 for everything else (the committed ledger is as it was,
and no outcome is written).
"""

import re
from collections.abc import Mapping, Sequence

from treadle.core import ledger, pick_checkpoint, place, state_folder
from treadle.core.inflight import RUNNING

_SIZE = re.compile(r"[0-9]+")

EXIT_RECORD_REFUSED = 1
EXIT_FAILED = 4

# A refusal's kind. The state folder's and place's own kinds (form, unsafe, mismatch, failed) also reach the caller.
PREPARATION = "preparation_refused"
RECORD_REFUSED = "record_refused"

FIXTURE_NOT_A_FOLDER = "fixture_not_a_folder"
NO_RUNNING_LINE, LINE_NOT_RUNNING, LINE_OTHER_REQUEST = "no_running_line", "line_not_running", "line_names_another_request"
OPENING_DIFFERS, CLOSING_MISSING, CLOSING_INVALID = "opening_differs", "closing_missing", "closing_invalid"
CLOSING_ABSENT, CLOSING_UNVERIFIED, CLOSING_NOT_KEPT = "closing_absent", "closing_unverified", "closing_not_kept"
PLACE_EXISTS = "place_exists"
LOCAL_FAILURE = "local_failure"

# What the shell found out about a claimed closing commit. None: nothing was looked at.
PRESENT = "present"  # the object is in the run's place; it has not been kept yet
ABSENT = "absent"  # the object is not in the run's place
KEPT = "kept"  # fetched into the clone under Treadle's reference, and the reference leads to it
DIFFERS = "differs"  # fetched, but the reference does not lead to it

# Why a place was left after the run.
NO_SETTLEMENT = "no_settlement"  # no settled checkpoint of this run is committed
REMOVAL_REFUSED = "removal_refused"  # the helper refused, or the id is not one Treadle gives a place


def _refuse(kind: str, code: str, message: str) -> place.Refusal:
    return place.Refusal(kind, code, ledger.one_line(message))


def exit_for(refusal: place.Refusal) -> int:
    """The pick's exit code for a refusal: 1 for a record refused, 4 for any other."""
    return EXIT_RECORD_REFUSED if refusal.kind == RECORD_REFUSED else EXIT_FAILED


def local_failure(what: str, detail: str) -> place.Refusal:
    """Git could not be started, or a local file could not be read or written."""
    return _refuse(place.FAILED, LOCAL_FAILURE, f"{what}: {detail}")


def place_exists(place_id: str) -> place.Refusal:
    """A place id is used once."""
    return _refuse(place.MISMATCH, PLACE_EXISTS, f"the place {place_id} already exists; a place id is used once")


# Before a place is made


def check_fixture_segments(kinds: Sequence[str]) -> place.Refusal | None:
    """Every segment of a fixture's path, from the item root down, must be a plain folder.

    `kinds` is what the shell saw at each segment without following a link (folder, link, other,
    missing), in order, up to and including the first that is not a folder. Nothing here looks further.
    """
    if not kinds:
        return _refuse(place.FORM, FIXTURE_NOT_A_FOLDER, "a fixture has at least one path segment")
    for number, kind in enumerate(kinds, 1):
        if kind != state_folder.FOLDER:
            return _refuse(
                place.FORM,
                FIXTURE_NOT_A_FOLDER,
                f"fixture segment {number} of {len(kinds)} is not a plain folder: it is {kind!r} (a link, missing or other)",
            )
    return None


def check_running_line(line: object, request_id: object) -> place.Refusal | None:
    """The pick's latest committed line must be the running line of this request, not yet settled.

    `line` is the last committed state line of the pick, or None when there is none. A place is made
    only after the running line that names its request id is committed (01b's `running_line`).
    """
    if not isinstance(line, Mapping):
        return _refuse(PREPARATION, NO_RUNNING_LINE, "the pick has no committed line, so no run is running")
    if line.get("state") != RUNNING or line.get("settled") is not False:
        return _refuse(PREPARATION, LINE_NOT_RUNNING, f"the latest committed line is not an unsettled running line: state {line.get('state')!r}")
    if line.get("request_id") != request_id:
        return _refuse(PREPARATION, LINE_OTHER_REQUEST, f"the latest running line names request {line.get('request_id')!r}, not {request_id!r}")
    return None


def place_of(source: object) -> object:
    """The item's `place` object for a source given either as that object or as an admitted `place.Source`.

    A fixture source is `{"fixture": path}`; a repository source `{"repository": {"name", "commit"}}`. Anything
    else is returned as it is, for `check_source` to refuse.
    """
    if not isinstance(source, place.Source):
        return source
    if source.fixture is not None:
        return {"fixture": source.fixture}
    return {"repository": {"name": source.repository, "commit": source.commit}}


def check_source(source: object, repository: object, previous_commit: object) -> place.Refusal | None:
    """Can a place be made at all: a next place needs a preserved commit and the repository's form; a first place a readable source.

    `source` is the item's `place` object or an admitted `place.Source`, `repository` the line of work's form (an earlier outcome's
    place is resolved against it), `previous_commit` the commit the last run preserved, or None for a first place.
    """
    if previous_commit is not None:
        refusal = place.check_commit(previous_commit) or ledger.check_form("repository", repository)
        return _refuse(place.FORM, refusal.code, refusal.message) if refusal else None
    source = place_of(source)
    if not isinstance(source, Mapping):
        return _refuse(place.FORM, "bad_place", "place must be an object")
    resolved = place.source_of(source, repository if isinstance(repository, str) else None)
    return resolved if isinstance(resolved, place.Refusal) else None


# After a run


def check_closing_claim(
    opening_commit: object,
    record_before: object,
    record_after: object,
    ended_normally: object,
    verification: object,
) -> place.Refusal | None:
    """Is the record's claim about the place sound? None, or a refusal of kind `record_refused`.

    `record_before` and `record_after` are the record's opening and closing commits (None when it names
    none), `ended_normally` whether the run ran to its own end (`shuttle.ended_normally`), `verification` what the
    shell found out about the claimed closing commit (PRESENT, ABSENT, KEPT or DIFFERS; None when
    nothing was claimed or nothing was looked at yet). The first row that matches decides:

    1. the opening the record names is not the opening commit of the place;
    2. a normal completion with no closing id, or a closing id that is not a commit id;
    3. the claimed object is not in the place;
    4. the reference fetched for it does not lead to it;
    5. a closing id claimed and nothing found out about it (the shell did not look: never a pass).

    An early stop (any other ending) that claims no closing is not refused.
    """
    refusal = place.check_commit(opening_commit)
    if refusal:
        return _refuse(place.FORM, refusal.code, refusal.message)
    if record_before != opening_commit and (record_before is not None or record_after is not None or ended_normally is True):
        return _refuse(RECORD_REFUSED, OPENING_DIFFERS, f"the record opens at {record_before!r}, not the place's commit {opening_commit}")
    if record_after is None:
        if ended_normally is True:
            return _refuse(RECORD_REFUSED, CLOSING_MISSING, "the run ended by itself and the record names no closing commit")
        return None
    if place.check_commit(record_after):
        return _refuse(RECORD_REFUSED, CLOSING_INVALID, f"the record's closing commit is not a commit id: {record_after!r}")
    if verification == ABSENT:
        return _refuse(RECORD_REFUSED, CLOSING_ABSENT, f"the closing commit {record_after} is not a commit in the place")
    if verification == DIFFERS:
        return _refuse(RECORD_REFUSED, CLOSING_NOT_KEPT, f"the reference kept for {record_after} does not lead to it")
    if verification not in (PRESENT, KEPT):
        return _refuse(RECORD_REFUSED, CLOSING_UNVERIFIED, f"the closing commit {record_after} was not checked")
    return None


def object_state(answer: object, commit: object) -> str | None:
    """PRESENT or ABSENT from git's one-line answer to `cat-file --batch-check` for a claimed commit; None for any other line.

    The answer is `<id> missing`, or `<id> <type> <size>`. A commit is PRESENT; an object of another type
    (a tree, a blob, a tag) is ABSENT, because the claimed commit is not a commit in the place. Text that is
    not that shape is not an answer about this commit: the shell reports it as a failure, never as an absent object.
    """
    if not isinstance(answer, str):
        return None
    words = answer.split(" ")
    if words == [commit, "missing"]:
        return ABSENT
    if len(words) != 3 or words[0] != commit or not _SIZE.fullmatch(words[2]) or not words[1].isalpha():
        return None
    return PRESENT if words[1] == "commit" else ABSENT


def claims_closing(record_after: object) -> bool:
    """Does the record name a closing commit (in the form of a commit id) for the shell to look for in the place?"""
    return isinstance(record_after, str) and place.check_commit(record_after) is None


def keep_failure(
    opening_commit: object, record_before: object, record_after: object, ended_normally: object, refusal: place.Refusal
) -> place.Refusal:
    """The refusal a failed keep is reported as.

    A reference that does not lead to the closing commit means the claim cannot be verified: the
    claim check refuses it as a record refusal (exit 1). Any other refusal (an existing reference
    that leads elsewhere, git that did not run, a file that could not be used) is reported as it is, a failure (exit 4).
    """
    if refusal.code == place.HEAD_DIFFERS:
        return check_closing_claim(opening_commit, record_before, record_after, ended_normally, DIFFERS) or refusal
    return refusal


def cleanup_reason(lines: object, request_id: object) -> str | None:
    """Why the current place must be left, or None when it may be removed.

    `lines` is the pick's committed state lines, oldest first. The place may go only when this run's
    latest committed line is its settled checkpoint (01b's `is_settled_checkpoint`) and the id is one
    Treadle gives a place (the place module's `plan_removal`).
    """
    latest = None
    if isinstance(lines, Sequence) and not isinstance(lines, (str, bytes)):
        for line in lines[::-1]:
            if isinstance(line, Mapping) and line.get("state") == RUNNING and line.get("request_id") == request_id:
                latest = line
                break
    if not pick_checkpoint.is_settled_checkpoint(latest, request_id):
        return NO_SETTLEMENT
    if isinstance(place.plan_removal(request_id, state_folder.FOLDER), place.Refusal):
        return REMOVAL_REFUSED
    return None
