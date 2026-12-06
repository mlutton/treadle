"""A pick's session: which pick ids may be generated, and when a running or final write is allowed.

Nothing here touches the disk, git, a lock, the clock or a process. The shell hands this
module values: the pick's id, the pick the ledger shows newest on its line, whether the lock
is still taken, the state of the pick's last line, a line the caller wants written and the
time. It returns a Refusal, or the state line to write.

A session may write a running line or the final transaction only while it is live (it is a
pick session), the lock of its line is still taken, the pick is its own (the newest on its
line), and the last state of the pick is started or running. Ending is terminal: after an
ended line nothing more is written for the pick.
"""

import re

from treadle.core.inflight import ENDED, IN_FLIGHT_STATES, RUNNING
from treadle.core.ledger import FORM, WRITE, Refusal, one_line

# A generated pick id: 1 to 64 characters of a-z, 0-9 and -, the first not a hyphen. Narrower than the
# ledger's own form for a pick (check_form "pick"), so every id that passes is also accepted there.
PICK_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")

INVALID_PICK_ID, INVALID_PICK_UPDATE, INVALID_RUNNING_LINE, INVALID_ENDING = (
    "invalid_pick_id",
    "invalid_pick_update",
    "invalid_running_line",
    "invalid_ending",
)


def _refuse(kind: str, code: str, message: str) -> Refusal:
    return Refusal(kind, code, one_line(message))


def check_pick_id(value: object) -> Refusal | None:
    """None if value is a generated pick id, else a refusal with code invalid_pick_id."""
    if not isinstance(value, str) or not PICK_ID.fullmatch(value):
        return _refuse(
            FORM,
            INVALID_PICK_ID,
            f"a generated pick id is 1 to 64 characters of a-z, 0-9 and -, the first not -: {value!r}",
        )
    return None


def check_update(
    pick_id: object, target_id: object, lock_taken: object, latest_state: object
) -> Refusal | None:
    """May a running line or the final transaction be written for this session's pick?

    pick_id is the id of the pick the session holds (None when what was handed in is not a pick
    session), target_id the pick the ledger shows newest on the session's line, lock_taken whether
    the session's lock is still the taken one, latest_state the state word of the pick's last line.
    The first failing check refuses, in this order: session, pick, lock, state.
    """
    if not isinstance(pick_id, str):
        return _refuse(WRITE, INVALID_PICK_UPDATE, "this is not a live pick session")
    if pick_id != target_id:
        return _refuse(WRITE, INVALID_PICK_UPDATE, f"{pick_id} is not the pick this session's line shows newest")
    if lock_taken is not True:
        return _refuse(WRITE, INVALID_PICK_UPDATE, f"the lock of the line of {pick_id} is no longer taken")
    if not isinstance(latest_state, str) or latest_state not in IN_FLIGHT_STATES:
        return _refuse(
            WRITE, INVALID_PICK_UPDATE, f"{pick_id} is neither started nor running, so it takes no more lines: {latest_state!r}"
        )
    return None


def running_line(line: object) -> dict | Refusal:
    """The state line for a running update: the caller's facts with the state word set. A line that names its own state is refused."""
    if not isinstance(line, dict) or "state" in line:
        return _refuse(FORM, INVALID_RUNNING_LINE, "a running line is an object that leaves the state word to the session")
    return {**line, "state": RUNNING}


def ended_line(ending: object, now: object) -> dict | Refusal:
    """The state line that ends a pick. Its ending is opaque here: any one-line text."""
    if not isinstance(ending, str) or not ending or not ending.isprintable():
        return _refuse(FORM, INVALID_ENDING, f"an ending is a one-line text: {ending!r}")
    if not isinstance(now, str) or not now or not now.isprintable():
        return _refuse(FORM, INVALID_ENDING, "the time is a one-line text")
    return {"state": ENDED, "ending": ending, "at": now}
