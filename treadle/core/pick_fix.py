"""Fix items: the item a `fix` verdict writes, what a released one must match, and the checks it runs.

Nothing here touches the disk, git, a lock, the clock or a process. The shell hands this module the parent item,
the outcome, the check output tails, and what it read from the ledger; this module hands back documents or a
`Refusal`.

A fix item follows its parent by the link `fix`. It carries what the earlier pick observed (`earlier_observed`,
each check that was not met) apart from the judge's reasons (`parent.reason`, a claim). It names the parent's
outcome by hash and the parent's closing commit as its place; the outcome names the item by id only. Its own
`checks` are empty when written: the checks it runs are the ancestors', oldest first, and then any a person adds.
"""

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256

from treadle.core import ledger, pick_ids

FIX = "fix"
ID_LENGTH = 40  # the most characters of an item id (item/1)
NO_REASON = "the judge gave no reason"
REASON_NOT_COPIED = "not_copied: {} characters; the parent's outcome holds them"
FREE_FIELDS = ("checks", "additional_context")  # what a person may change in a fix item before running it


@dataclass(frozen=True)
class Refusal:
    code: str
    message: str  # one line


def _refuse(code: str, message: str) -> Refusal:
    return Refusal(code, ledger.one_line(message))


# Writing one


def link_for(parent: Mapping, ending: str) -> dict | None:
    """The outcome's `linked_item` for a pick of `parent` that ends so: the fix item's id on `fix`, else None."""
    if ending != FIX:
        return None
    return {"id": fix_id(parent), "link": FIX}


def fix_id(parent: Mapping) -> str:
    """`<root>-f<sequence>`: the root is the oldest item of the chain, cut so the id is at most 40 characters, and the
    sequence is the fix item's own, the parent's plus 1."""
    inherited = parent["inherits_checks_from"]
    root = inherited[-1] if inherited else parent["id"]
    suffix = f"-f{parent['sequence'] + 1}"
    return root[: max(0, ID_LENGTH - len(suffix))] + suffix


def _reason(reasons: Sequence[str]) -> str:
    joined = "\n".join(reasons)
    if not joined.strip():
        return NO_REASON
    return joined if len(joined) <= ledger.MAX_TEXT_CHARS else REASON_NOT_COPIED.format(len(joined))


def _observed(checks: Sequence[Mapping], tails: Mapping[str, str | None]) -> list[dict]:
    return [
        {"name": check["name"], "phase": "check", "exit_code": check["exit_code"], "output_tail": tails.get(check["request_id"]) or ""}
        for check in checks
        if not check["met"]
    ]


def _document(parent: Mapping, outcome: Mapping, pick_id: str, outcome_sha256: str, closing_commit: str, tails: Mapping) -> dict:
    return {
        "schema": parent["schema"],
        "id": outcome["linked_item"]["id"],
        "request": parent["request"],
        "sequence": parent["sequence"] + 1,
        "parent": {"item": parent["id"], "link": FIX, "reason": _reason(outcome["judge"]["reasons"])},
        "ask": parent["ask"],
        "place": {
            "fixture": None,
            "repository": None,
            "outcome": {"path": f"{pick_id}/{ledger.OUTCOME_FILE}", "sha256": outcome_sha256, "closing_commit": closing_commit},
            "support": parent["place"]["support"],
        },
        "may_see": parent["may_see"],
        "starting_facts": [],
        "steps": parent["steps"],
        "cases": parent["cases"],
        "checks": [],
        "inherits_checks_from": [parent["id"], *parent["inherits_checks_from"]],
        "earlier_observed": _observed(outcome["checks"], tails),
        "outside": parent["outside"],
        "additional_context": parent["additional_context"],
    }


def _unwritable(document: Mapping) -> str | None:
    """Why the ledger would not take the document, or None."""
    try:
        written = ledger.document_text(document)
    except ValueError as error:  # a text that cannot be written as UTF-8
        return f"it cannot be written: {error}"
    return written.message if isinstance(written, ledger.Refusal) else None


def make_fix_item(
    parent: Mapping,
    outcome: Mapping,
    pick_id: str,
    closing_commit: str | None,
    tails: Mapping[str, str | None],
    item_shape: Mapping,
) -> tuple[dict, dict | None, str | None]:
    """The outcome to commit, the fix item to commit with it, and why there is none.

    `parent` is the item as released and `outcome` the assembled outcome, whose `linked_item` is already set, so that
    the outcome's size rule counted it. `closing_commit` is the judge run's, `tails` each run's output tail by request
    id. When no fix item can be made the outcome comes back with `linked_item` None, no item, and the reason: a pick
    that ran always commits its outcome."""

    def without(why: str) -> tuple[dict, None, str]:
        return {**outcome, "linked_item": None}, None, ledger.one_line(why)

    if closing_commit is None:
        return without("the judge's run left no closing commit to start from")
    why = _unwritable(outcome)
    if why is not None:
        return without(f"the outcome cannot be written with it: {why}")
    written = ledger.document_text(outcome)
    item = _document(parent, outcome, pick_id, sha256(written.encode()).hexdigest(), closing_commit, tails)
    admitted = pick_ids.check_item(item, item_shape)
    if isinstance(admitted, pick_ids.Refusal):
        return without(admitted.message)
    why = _unwritable(item)
    if why is not None:
        return without(why)
    return dict(outcome), item, None


# Running one


def parent_pick(item: Mapping) -> str | Refusal:
    """The pick that the item's `place.outcome.path` names: `<pick id>/outcome.json`."""
    path = item["place"]["outcome"]["path"]
    pick, _, name = path.partition("/")
    if name != ledger.OUTCOME_FILE or ledger.check_form("pick", pick) is not None:
        return _refuse("outcome_path", f"place.outcome.path must be <pick id>/{ledger.OUTCOME_FILE}: {path}")
    return pick


def _written(value: object) -> str:
    return json.dumps(value, sort_keys=True)


def check_released(item: Mapping, pick: str, stored: Mapping | None, outcome_text: str | None) -> Refusal | None:
    """None when the released item is the fix item the pick wrote, else the first of these that fails: the ledger holds
    that pick's fix item; every field except `checks` and `additional_context` is as stored; the committed outcome has
    the sha256 the item names."""
    if stored is None:
        return _refuse("no_fix_item", f"the ledger holds no fix item for the pick {pick}; no pick was started: run the {ledger.FIX_ITEM_FILE} a pick wrote")
    differing = sorted(
        name
        for name in set(item) | set(stored)
        if name not in FREE_FIELDS and (name not in item or name not in stored or _written(item[name]) != _written(stored[name]))
    )
    if differing:
        free = " and ".join(FREE_FIELDS)
        return _refuse("not_the_fix_item", f"the item is not the fix item of {pick}: it differs in {', '.join(differing)}; only {free} may differ")
    named = item["place"]["outcome"]["sha256"]
    if outcome_text is None or sha256(outcome_text.encode()).hexdigest() != named:
        return _refuse("outcome_differs", f"the outcome of {pick} in the ledger does not have the sha256 the item names; no pick was started: the ledger was changed after it wrote the item")
    return None


@dataclass(frozen=True)
class Ancestor:
    """An earlier pick of the chain: its item as released and the sha256 its outcome gives that item."""

    item: Mapping
    item_sha256: str


def ancestor(pick: str, seen: Collection[str], item: Mapping | None, outcome: Mapping | None) -> tuple[Ancestor, str | None] | Refusal:
    """One step back along the chain: what the pick gives, and the pick before it (None after a first item).

    `seen` are the picks already walked; one that comes again is refused, as is a pick with no item or outcome."""
    if pick in seen:
        return _refuse("chain_repeats", f"the chain of fix items comes back to the pick {pick}; no pick was started: the ledger is not as Treadle wrote it")
    if item is None or outcome is None or not isinstance(outcome.get("item_sha256"), str):
        return _refuse("chain_broken", f"the ledger does not hold the item and outcome of the earlier pick {pick}; no pick was started: use the ledger that holds the whole chain")
    before = None
    if item["place"]["outcome"] is not None:
        before = parent_pick(item)
        if isinstance(before, Refusal):
            return before
    return Ancestor(item, outcome["item_sha256"]), before


@dataclass(frozen=True)
class Resolved:
    """The item as the pick runs it, and for each of its checks the (item id, item sha256) it came from."""

    document: Mapping
    origins: tuple[tuple[str, str], ...]


def resolve_checks(item: Mapping, item_sha256: str, chain: Sequence[Ancestor]) -> Resolved | Refusal:
    """The item with the ancestors' checks before its own. `chain` is nearest first, so the oldest runs first.

    A check of the item's own may not restate an inherited one: a name used by any ancestor, or twice by the item
    itself, is refused."""
    used = {check["name"] for earlier in chain for check in earlier.item["checks"]}
    for check in item["checks"]:
        if check["name"] in used:
            return _refuse("check_restated", f"a fix item may not restate a check: the name {check['name']!r} is already used; give the added check another name")
        used.add(check["name"])
    checks, origins = [], []
    for source, digest in (*((earlier.item, earlier.item_sha256) for earlier in chain[::-1]), (item, item_sha256)):
        for check in source["checks"]:
            checks.append(check)
            origins.append((source["id"], digest))
    return Resolved({**item, "checks": checks}, tuple(origins))
