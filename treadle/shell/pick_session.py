"""A pick's session: the pick, its line-of-work lock and the writes that go with them.

Every decision (which pick ids may be generated, whether a running or final write is allowed,
the state lines themselves) is made by treadle.core.pick_session. This module wraps
treadle.shell.inflight.begin_pick, which takes the line's lock and starts the pick, and carries
out the writes the core allows, each one ledger transaction.

The session keeps the line's lock taken from the start through the final transaction and until it
is closed (leaving its `with` block, or the process ending). The ledger's own lock is held for one
transaction at a time.

Exit codes for a failure that escapes start_pick, by exit_for_start_error:
    3  the line is open (a pick is alive on it), held (it awaits a ruling), or its lock cannot be set up
    4  any other failure: a refused id, a damaged or unreadable ledger, a pick id already used, a failed write
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from treadle.core import pick_session as core
from treadle.core.inflight import DEFAULT_MAX_FIXES
from treadle.shell.inflight import InFlightRefused, LineHeld, LineOpen, Pick, begin_pick, newest_pick
from treadle.shell.ledger import Ledger, raise_if_refused

EXIT_LINE_REFUSED = 3
EXIT_FAILED = 4


@dataclass
class PickSession:
    """A started pick. Closing it (leaving its `with` block) lets the line's lock go.

    pick is the started Pick and abandoned the ids of the earlier picks the start abandoned.
    The ledger and state folder it was started with are kept for its later writes.
    """

    pick: Pick
    abandoned: tuple[str, ...]
    ledger: Ledger = field(repr=False)
    state: Path = field(repr=False)

    def __enter__(self) -> "PickSession":
        return self

    def __exit__(self, *exc) -> None:
        self.pick.release()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def start_pick(
    ledger: Ledger,
    state: Path,
    pick_id: str,
    item_id: str,
    repository: str,
    ticket: str,
    item: dict,
    *,
    max_fixes: int = DEFAULT_MAX_FIXES,
) -> PickSession:
    """Start a pick on the ticket's line of work, or raise.

    A generated id that fails core.check_pick_id raises FormRefused with code invalid_pick_id before
    anything is taken or written. Otherwise begin_pick does the rest, and what it raises goes on
    unchanged: LineOpen, LineHeld, InFlightRefused, a ledger error, and WriteRefused with code pick_exists
    when the id is already used (that start, and the abandonment it wrote, are rolled back).
    """
    raise_if_refused(core.check_pick_id(pick_id))
    started = begin_pick(
        ledger, state, pick_id, item_id=item_id, repository=repository, ticket=ticket, item=item, max_fixes=max_fixes
    )
    return PickSession(started, started.abandoned, ledger, state)


def _check_live(session: PickSession) -> None:
    """Raise unless the session may write now (see core.check_update)."""
    if not isinstance(session, PickSession):
        raise_if_refused(core.check_update(None, None, False, None))
    pick = session.pick
    latest = session.ledger.state(pick.pick)
    raise_if_refused(
        core.check_update(
            pick.pick,
            newest_pick(session.ledger, pick.line),
            pick.holds_lock(session.state),
            None if latest is None else latest.get("state"),
        )
    )


def append_running(session: PickSession, line: dict) -> None:
    """Commit one running line for the session's pick. The caller's facts go in line; the session sets the state word."""
    _check_live(session)
    text = raise_if_refused(core.running_line(line))
    with session.ledger.write(f"run {session.pick.pick}") as tx:
        tx.append_state(session.pick.pick, text)


def finish_pick(session: PickSession, outcome: dict, ending: str, fix_item: dict | None = None) -> None:
    """Commit the outcome, the fix item when there is one, and the ended line together. The pick takes no further line; the lock stays taken until close."""
    _check_live(session)
    ended = raise_if_refused(core.ended_line(ending, _now()))
    with session.ledger.write(f"end {session.pick.pick}") as tx:
        tx.write_outcome(session.pick.pick, outcome)
        if fix_item is not None:
            tx.write_fix_item(session.pick.pick, fix_item)
        tx.append_state(session.pick.pick, ended)


def exit_for_start_error(error: BaseException) -> int:
    """The exit code for a failure that escaped start_pick: 3 for a line that is open, held or cannot be locked, else 4."""
    if isinstance(error, (LineOpen, LineHeld, InFlightRefused)):
        return EXIT_LINE_REFUSED
    return EXIT_FAILED
