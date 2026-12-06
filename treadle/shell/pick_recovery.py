"""Recovery of abandoned places on disk: the effects of the decisions in `treadle.core.pick_recovery`.

`recover_abandoned_places` reads the ledger's committed lines of every pick first, hands them to the core, and
only then removes, one id at a time, the places the core says may go. It writes nothing to the ledger and never
sweeps. The caller holds the line lock while it runs.
"""

from treadle.core import inflight
from treadle.core import pick_places as places_core
from treadle.core import pick_recovery as core
from treadle.shell import place
from treadle.shell.ledger import Ledger, LedgerError

NOT_THERE = "not_there"  # the refusal code for a place that is already gone: that place is clean

_UNREADABLE = (LedgerError, OSError, ValueError, RecursionError)


def recover_abandoned_places(ledger: Ledger, state: object, abandoned_ids: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    """Remove the places of the abandoned picks whose runs the ledger proves settled. Return the places left.

    The result is (place id, reason) sorted by id, each id once. A place removed, or already gone, is not in it.
    A pick id that is not a generated pick id is reported as `<invalid>`. When any read of the ledger fails nothing
    is removed and each abandoned pick is reported `uncertain_history`. One removal that fails does not stop the
    others. With nothing to remove no call is made to the helper, which would make `places/` when it is missing.
    """
    ids = tuple(dict.fromkeys(abandoned_ids))
    try:
        views, others = _read(ledger, ids)
        history_read = True
    except _UNREADABLE:
        views, others, history_read = (), (), False
    removals, left = core.plan_abandoned_places(ids, views, others, history_read)
    reports = dict(left)
    for place_id in removals:
        try:
            place.remove_place(state, place_id)
        except place.PlaceError as error:
            if error.refusal.code != NOT_THERE:
                reports[place_id] = places_core.REMOVAL_REFUSED
        except OSError:
            reports[place_id] = places_core.REMOVAL_REFUSED
    return tuple(sorted(reports.items()))


def _read(ledger: Ledger, ids: tuple[str, ...]) -> tuple[tuple[inflight.PickView, ...], tuple[tuple[str, dict], ...]]:
    """Every pick's committed lines: a view for each abandoned pick, the last line of each other pick that has one."""
    views, others = [], []
    for order, pick in enumerate(ledger.picks()):
        lines = ledger.lines(pick)
        if pick in ids:
            views.append(inflight.PickView(pick, order, tuple(lines)))
        elif lines:
            others.append((pick, lines[-1]))
    return tuple(views), tuple(others)
