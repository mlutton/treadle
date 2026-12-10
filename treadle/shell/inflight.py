"""A pick in flight: the line-of-work lock and the ledger writes that go with it.

Every decision (is this line free, open or held; what is abandoned; what lines to
write; the lock's file name) is made by treadle.core.inflight. This module opens
the lock file (through treadle.shell.state_folder), takes an exclusive flock on it without waiting, reads the ledger
for the core, and carries out the plan in one ledger write.

The process takes the lock for the whole pick: the kernel lets it go when
the process dies, SIGKILL included, which is how an abandoned pick shows. The
lock file's descriptor is closed on exec, so a command the
pick starts cannot keep a dead pick's line open; a fork that does not exec would
inherit it, so a pick must not fork without exec. The stored pid and start time
are never read back to decide anything.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from treadle.core import inflight as core
from treadle.core.ledger import Refusal
from treadle.shell import state_folder
from treadle.shell.ledger import LedgerError, Ledger, raise_if_refused


class LineOpen(LedgerError):
    """A pick is open and alive on the line."""


class LineHeld(LedgerError):
    """The line awaits a ruling."""


class InFlightRefused(LedgerError):
    """A value given for a pick was refused, or the lock could not be set up."""


def _ok(result):
    if isinstance(result, Refusal):
        if result.kind == core.LINE_OPEN:
            raise LineOpen(result.message)
        if result.kind == core.LINE_HELD:
            raise LineHeld(result.message)
        if result.kind == core.BAD_FACT:
            raise InFlightRefused(result.message)
        raise_if_refused(result)
    return result


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _refused(error: state_folder.StateFolderError) -> InFlightRefused:
    return InFlightRefused(error.refusal.message)


LOCK_ATTEMPTS = 3


def try_lock(state: Path, line: str, _after_open: Callable[[], None] | None = None) -> int | None:
    """Take the line's lock without waiting. Return its descriptor, or None if another has taken it.

    After the flock the lock file at the path must still be the file locked (core.same_file); if it was
    removed or replaced in between, that lock is worthless, so try again, and refuse after LOCK_ATTEMPTS.
    _after_open is for tests: it runs between opening the file and locking it.
    """
    name = _ok(core.lock_file_name(line))
    try:
        with state_folder.open_state(state) as root, root.descend(core.LOCKS) as locks:  # made if missing, never a link
            for _ in range(LOCK_ATTEMPTS):
                fd = locks.open_file(name, os.O_RDWR | os.O_CREAT)
                try:
                    if _after_open is not None:
                        _after_open()
                    if not state_folder.try_flock(fd):
                        os.close(fd)
                        return None
                    held, at_path = state_folder.identity(fd), locks.identity_of(name)
                except BaseException:
                    os.close(fd)
                    raise
                if core.same_file(held, at_path):
                    return fd
                os.close(fd)
    except state_folder.StateFolderError as error:
        raise _refused(error) from error
    raise InFlightRefused("the lock file keeps being removed or replaced; no lock was taken")


def views_of(ledger: Ledger) -> list[core.PickView]:
    """Every pick as the core reads it, from the ledger's last commit."""
    return [
        core.PickView(pick, order, tuple(ledger.lines(pick)), len(ledger.rulings(pick)))
        for order, pick in enumerate(ledger.pick_order())
    ]


def newest_pick(ledger: Ledger, line: str) -> str | None:
    """The pick the ledger started last on the line, or None if it has none."""
    on_line = core.picks_on_line(line, views_of(ledger))
    return on_line[-1].pick if on_line else None


@dataclass
class Pick:
    """A pick that has started. Its line's lock stays taken until released."""

    pick: str
    line: str
    abandoned: tuple[str, ...]
    _fd: int | None = field(repr=False)

    def holds_lock(self, state: Path) -> bool:
        """Is the lock this pick took still the lock at the line's path? False once released, removed or replaced."""
        if self._fd is None:
            return False
        name = _ok(core.lock_file_name(self.line))
        try:
            with state_folder.open_state(state) as root, root.descend(core.LOCKS) as locks:
                return core.same_file(state_folder.identity(self._fd), locks.identity_of(name))
        except state_folder.StateFolderError as error:
            raise _refused(error) from error

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "Pick":
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def begin_pick(
    ledger: Ledger,
    state: Path,
    pick: str,
    *,
    item_id: str,
    repository: str,
    ticket: str,
    item: dict,
    max_fixes: int = core.DEFAULT_MAX_FIXES,
    pid: int | None = None,
    clock: Callable[[], str] = _now,
) -> Pick:
    """Start a pick on the ticket's line of work, or raise.

    Raises LineOpen if a pick is alive on the line, LineHeld if the line awaits a
    ruling. Picks of the line that were started and never ended are written as
    abandoned, in the same ledger write that starts this one. The lock stays
    taken in the returned Pick.
    """
    line = ticket  # a line of work is its item's ticket
    fd = try_lock(state, line)
    try:
        plan = _ok(
            core.plan_pick(
                line, fd is not None, views_of(ledger), os.getpid() if pid is None else pid, clock(), max_fixes
            )
        )
        with ledger.write(f"start {pick}") as tx:
            for abandon in plan.abandon:
                tx.append_state(abandon.pick, abandon.state)
            tx.start_pick(
                pick, item_id=item_id, repository=repository, ticket=ticket, line=line, item=item, state=plan.start
            )
    except BaseException:
        if fd is not None:
            os.close(fd)
        raise
    return Pick(pick, line, tuple(a.pick for a in plan.abandon), fd)


def line_report(
    ledger: Ledger, state: Path, line: str, max_fixes: int = core.DEFAULT_MAX_FIXES
) -> tuple[str, tuple[str, ...]]:
    """The line's status (free, open or held) and the picks it shows as abandoned.

    Looks at the lock for an instant: a pick that starts in that instant may be
    refused once, and the caller starts it again.
    """
    fd = try_lock(state, line)
    held = fd is None
    if fd is not None:
        os.close(fd)
    views = views_of(ledger)
    status = core.line_status(line, held, views, max_fixes)
    return status, tuple(v.pick for v in core.abandoned_picks(line, views, held))
