"""Recovery of abandoned places: which places of abandoned picks may go, decided on values.

When a pick starts, the picks it found left behind are abandoned (`pick_session`). A run of such a pick
may have left its place on disk. The place id is the run's request id, so the places to look at are the
request ids of the running lines of each abandoned pick. This module is given those picks' committed
lines and the last line of every other pick, and says which ids may be removed and which are left, with
a reason for each one left. It touches nothing: the shell (`treadle.shell.pick_recovery`) reads the
ledger first, calls this, and removes the ids it names.

A place goes only when the ledger proves the run settled. The rules, first match wins, for each candidate:

1. The history could not be read: nothing is removed and every abandoned pick is reported `uncertain_history`.
2. The id is not owned by its pick (not `<pick id>-r<n>`, the form `make_run_id` gives), the pick's last
   line is not `abandoned`, or two abandoned picks' lines name the id: `uncertain_history`.
3. Another pick, not abandoned in this call, has the id in its last line, a running line: `active_elsewhere`.
   Another abandoned pick of the same call protects nothing.
4. The newest running line of the pick with that id is not a settled checkpoint: `no_settlement`.
5. The id is not a place name (`place.check_place_id` refuses it): `removal_refused`. An owned id always
   passes, so this only holds the line if the two grammars drift apart.
6. Otherwise the id may be removed.

After a removal that failed, `removal_failure_reason` says what to report: nothing when the helper said
the place was not there (already clean), else `removal_refused`.

An id or pick id that is not a generated pick id is reported as the literal `<invalid>`, never as given;
all of them are one entry. Reports are sorted by id as plain strings, each id once.
"""

import re
from collections.abc import Mapping, Sequence

from treadle.core import pick_checkpoint, pick_session, place
from treadle.core.inflight import ABANDONED, RUNNING
from treadle.core.pick_places import NO_SETTLEMENT, REMOVAL_REFUSED

UNCERTAIN_HISTORY = "uncertain_history"  # the ledger cannot prove whose the place is, or could not be read
ACTIVE_ELSEWHERE = "active_elsewhere"  # another pick that is still going names this place
INVALID = "<invalid>"  # what an id that is not a generated pick id is reported as

NOT_THERE = "not_there"  # the helper's refusal code for a place that is already gone

_RUN_SUFFIX = re.compile(r"-r[1-9][0-9]*")  # what `make_run_id` appends to a pick id


def _label(value: object) -> str:
    """The id as reported: itself when it is a generated pick id, else the one literal."""
    return value if isinstance(value, str) and pick_session.check_pick_id(value) is None else INVALID


def _owned(request_id: object, pick: object) -> bool:
    """True when request_id is `<pick>-r<n>` for this pick, n a positive whole number without a leading zero."""
    return (
        isinstance(pick, str)
        and isinstance(request_id, str)
        and pick_session.check_pick_id(pick) is None
        and pick_session.check_pick_id(request_id) is None
        and request_id.startswith(pick)
        and _RUN_SUFFIX.fullmatch(request_id[len(pick) :]) is not None
    )


def _running_ids(lines: object) -> list:
    """The request id of each running line, oldest first. A line that names none gives None."""
    if not isinstance(lines, Sequence) or isinstance(lines, (str, bytes)):
        return []
    return [line.get("request_id") for line in lines if isinstance(line, Mapping) and line.get("state") == RUNNING]


def _newest_running(lines: Sequence, request_id: str) -> object:
    for line in lines[::-1]:
        if isinstance(line, Mapping) and line.get("state") == RUNNING and line.get("request_id") == request_id:
            return line
    return None


def _last(lines: object) -> object:
    return lines[-1] if isinstance(lines, Sequence) and not isinstance(lines, (str, bytes)) and lines else None


def _is_pair(entry: object) -> bool:
    return isinstance(entry, Sequence) and not isinstance(entry, (str, bytes)) and len(entry) == 2


def plan_abandoned_places(
    abandoned_ids: Sequence,
    abandoned_views: Sequence,
    other_last_lines: Sequence,
    history_read: bool,
) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    """(ids to remove, reports of the ids left), the reports as (id, reason) sorted by id, each id once.

    `abandoned_ids`: the picks the session reported abandoned. `abandoned_views`: an `inflight.PickView` for
    each of them that has lines, with all its committed lines, oldest first. `other_last_lines`: (pick id, last
    line) for every other pick in the ledger, ended ones included. `history_read`: False when any read of the
    ledger failed; then nothing is removed and each abandoned pick is reported `uncertain_history`.
    """
    abandoned = {pick for pick in abandoned_ids if isinstance(pick, str)}
    if not history_read:
        return (), tuple(sorted({(_label(pick), UNCERTAIN_HISTORY) for pick in abandoned_ids}))

    views = [view for view in abandoned_views if isinstance(view.pick, str) and view.pick in abandoned]
    claimed_by: dict[str, set] = {}
    for view in views:
        for request_id in _running_ids(view.lines):
            claimed_by.setdefault(request_id if isinstance(request_id, str) else INVALID, set()).add(view.pick)

    active = {
        last.get("request_id")
        for entry in other_last_lines
        if _is_pair(entry) and not (isinstance(entry[0], str) and entry[0] in abandoned)
        for last in (entry[1],)
        if isinstance(last, Mapping) and last.get("state") == RUNNING and isinstance(last.get("request_id"), str)
    }

    left: dict[str, str] = {}
    removable: set[str] = set()
    for view in views:
        last = _last(view.lines)
        abandoned_last = isinstance(last, Mapping) and last.get("state") == ABANDONED
        for request_id in _running_ids(view.lines):
            label = _label(request_id)
            if (
                not abandoned_last
                or not _owned(request_id, view.pick)
                or len(claimed_by.get(request_id, ())) > 1
            ):
                left.setdefault(label, UNCERTAIN_HISTORY)
            elif request_id in active:
                left.setdefault(label, ACTIVE_ELSEWHERE)
            elif not pick_checkpoint.is_settled_checkpoint(_newest_running(view.lines, request_id), request_id):
                left.setdefault(label, NO_SETTLEMENT)
            elif isinstance(place.check_place_id(request_id), place.Refusal):
                left.setdefault(label, REMOVAL_REFUSED)
            else:
                removable.add(request_id)
    return tuple(sorted(removable - left.keys())), tuple(sorted(left.items()))


def removal_failure_reason(code: object) -> str | None:
    """What to report for a removal that failed: None when the place was already gone, else `removal_refused`.

    `code` is the helper's refusal code, or None for a failure that carries none (an OS error).
    """
    return None if code == NOT_THERE else REMOVAL_REFUSED
