"""A pick's places on disk: the effects of the decisions in `treadle.core.pick_places`.

Three operations, each for one run, whose place id is its request id:

    prepare_place    after the run's running line is committed: make the run's place
    preserve_closing after Shuttle returned: keep the closing commit in the working clone
    clean_place      after the settled line is committed: remove the run's place

Everything under the state folder goes through `treadle.shell.place` and so through the state-folder
helper; git runs there. This module reads the ledger's committed lines and hands them to the core.

A refusal or failure that stops the pick is raised as `PickPlacesError`; `exit_for_error` gives the exit
code: 1 for a record whose claim about the place cannot be verified, 4 for any other. `clean_place`
never raises for a place it cannot clean: it reports the place it left.
"""

from collections.abc import Mapping
from pathlib import Path

from treadle.core import pick_places as core
from treadle.core import place as place_core
from treadle.core.shuttle import Result, ended_normally
from treadle.shell import place
from treadle.shell.ledger import Ledger, LedgerError

EXIT_RECORD_REFUSED = core.EXIT_RECORD_REFUSED
EXIT_FAILED = core.EXIT_FAILED


class PickPlacesError(Exception):
    """A decision refused, or an effect failed. `refusal` is the core's account of why; `exit_code` the pick's exit."""

    def __init__(self, refusal: place_core.Refusal):
        super().__init__(refusal.message)
        self.refusal = refusal
        self.exit_code = core.exit_for(refusal)


def exit_for_error(error: BaseException) -> int:
    """The exit code for a failure that escaped one of these operations: its own, else 4."""
    return error.exit_code if isinstance(error, PickPlacesError) else EXIT_FAILED


def _check(refusal: place_core.Refusal | None) -> None:
    if refusal is not None:
        raise PickPlacesError(refusal)


def _local(what: str, error: BaseException) -> PickPlacesError:
    return PickPlacesError(core.local_failure(what, str(error)))


def _committed_lines(ledger: Ledger, pick_id: str) -> list[dict]:
    try:
        return ledger.lines(pick_id)
    except (LedgerError, OSError) as error:
        raise _local("the pick's committed lines cannot be read", error) from error


def prepare_place(
    ledger: Ledger,
    pick_id: str,
    request_id: str,
    state: Path,
    repository: str,
    source: Mapping | place_core.Source,
    item_root: Path,
    previous_commit: str | None,
    *,
    remote: str | None = None,
) -> tuple[Path, str]:
    """Make the place of the run `request_id`, and return it with its opening commit, or raise PickPlacesError.

    Nothing is made unless the pick's latest committed line is that run's unsettled running line. With no
    `previous_commit` the place is the pick's first, from `source` (the item's `place`, or an admitted `Source`: a fixture under
    `item_root`, a repository's commit, or an earlier outcome's closing commit, resolved against `repository`;
    `remote` replaces the repository's own remote). With one, it is the next place, from the closing commit the
    last run preserved in the working clone of `repository`, which must hold it.
    """
    lines = _committed_lines(ledger, pick_id)
    _check(core.check_running_line(lines[-1] if lines else None, request_id))
    _check(core.check_source(source, repository, previous_commit))
    try:
        if previous_commit is None:
            return place.first_place(state, request_id, core.place_of(source), item_root, repository, remote)
        return place.next_place(state, repository, request_id, previous_commit), previous_commit
    except FileExistsError as error:  # the place is there already: it is never reused, and never removed here
        raise PickPlacesError(core.place_exists(request_id)) from error
    except place.PlaceError as error:
        raise PickPlacesError(error.refusal) from error
    except OSError as error:
        raise _local("a place could not be made", error) from error


def preserve_closing(state: Path, repository: str, request_id: str, opening_commit: str, result: Result) -> str | None:
    """Keep the closing commit the record claims in the working clone, and return it; None when none is claimed on an early stop.

    The claim is judged by the core before and after the keep: the record's opening is the place's
    opening commit, a normal completion names a closing commit, the object is in the run's place, and
    the reference fetched for it leads to it. A claim that fails raises PickPlacesError of kind
    `record_refused` (exit 1). An existing reference that leads to another commit, git that does not
    run and a file that cannot be used raise it with exit 4; a keep repeated for the same commit succeeds.
    """
    before, after = result.commit_before, result.commit_after
    ended = ended_normally(result)
    claimed = isinstance(after, str) and place_core.check_commit(after) is None
    try:
        found = (core.PRESENT if place.place_has_commit(state, request_id, after) else core.ABSENT) if claimed else None
        _check(core.check_closing_claim(opening_commit, before, after, ended, found))
        if after is None:
            return None
        try:
            place.keep_closing(state, repository, request_id, request_id, after)
        except place.PlaceError as error:
            verification = core.keep_verification(error.refusal)
            if verification is not None:
                _check(core.check_closing_claim(opening_commit, before, after, ended, verification))
            raise PickPlacesError(error.refusal) from error
    except place.PlaceError as error:  # the place could not be asked
        raise PickPlacesError(error.refusal) from error
    except OSError as error:
        raise _local("the closing commit could not be kept", error) from error
    _check(core.check_closing_claim(opening_commit, before, after, ended, core.KEPT))
    return after


def clean_place(ledger: Ledger, pick_id: str, request_id: str, state: Path) -> tuple[str, str] | None:
    """Remove the run's place once its settled checkpoint is committed. None when removed, else (place id, reason).

    The reason is `no_settlement` (no settled checkpoint of this run is committed, or the lines cannot be
    read) or `removal_refused` (the helper refused). A place that is reported is left as it was, and nothing
    is written to the ledger either way.
    """
    try:
        lines = ledger.lines(pick_id)
    except (LedgerError, OSError):
        return (request_id, core.NO_SETTLEMENT)
    reason = core.cleanup_reason(lines, request_id)
    if reason is not None:
        return (request_id, reason)
    try:
        place.remove_place(state, request_id)
    except (place.PlaceError, OSError):
        return (request_id, core.REMOVAL_REFUSED)
    return None
