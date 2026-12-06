"""What a pick keeps of one call to Shuttle: the stdout comparison and the call's inventory, as decisions on values.

Nothing here touches the disk, git, a lock, a process, the clock or the environment. The shell
(`treadle.shell.shuttle` reads the call's files, `treadle.shell.pick_inventory` writes the inventory)
hands this module what it saw and carries out what it returns.

**Standard output.** A starting fact may say what a command's standard output must be. The expected
text is compared as its UTF-8 bytes, exactly as the kept file streams, with nothing trimmed.
`compare_stdout_block` is called on each block the shell reads (the shell reads the whole file, once,
for the hash the record gives); `compare_stdout` turns the shell's facts (the length read and whether
every block matched), the record's state for the file and the expectation into one answer: True
(met), False (not met) or None (nothing was asked). Standard error and the bounded combined tail
(`Result.output_tail`) are never part of the comparison. A kept file that was not shown to have the
record's hash supplies no facts, so the comparison is never made on bytes the record does not vouch for.

| Expectation | Record's state for stdout | Answer |
|---|---|---|
| none (null) | any | None: skipped |
| bytes | `value`, hash shown, same length, every block matched | True |
| empty | `none` (the record says it looked and found nothing) | True: zero bytes |
| bytes | `value`, hash shown, anything else | False |
| not empty | `none` | False |
| bytes | `cannot tell`, `not built`, or `value` with no facts | False |

The comparison is made only for a call the guard accepted. A call the guard refused keeps the guard's
refusal (its exit and ending) whatever the expectation says; the table never turns a refused record into
a pending pick.

**Inventory.** `inventory.json` lists the files of one call that were shown to be right, so that the
ledger holds one pointer, `<request id>/inventory.json` and its sha256, and not the files. It is a UTF-8
JSON object `{"files": [{"path", "sha256"}, ...], "version": 1}`, sorted by path, with a path once
each and each path of the form the outcome shape's file definition gives (`relative_path`: 1 to 10
segments of letters, digits, `.`, `_` and `-`, none `.` or `..`). A path is relative to the pick's bulk
folder; the caller says where the call's documents and records folders are in it (`documents_at`,
`records_at`). A file is listed only when it was shown: the request document by reading it back as the
bytes written, a request record or outcome record by the guard's own checks, a kept file by its hash.

`settle` joins the guard's verdict, the comparison and what became of the inventory into one decision
for the caller, with the exits of the ticket's table: 1 (the call's ending, or `facts_not_met`), 4 (the
call could not be made or the inventory could not be kept: the prior committed state stays) and None
(the pick goes on).
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from treadle.core import ledger, pick_session, shuttle, state_folder
from treadle.core.shuttle import DOCUMENTS, RECORDS, Kept, PickVerdict, StdoutFacts

INVENTORY_NAME = "inventory.json"
INVENTORY_VERSION = 1
FACTS_NOT_MET = "facts_not_met"
EXIT_FACTS_NOT_MET = 1

# The record's states for a kept file.
VALUE, NONE = "value", "none"

# The path form of the outcome shape's `relative_path` (treadle/data/outcome-1.json); a test holds the two the same.
RELATIVE_PATH = re.compile(r"(?!\.\.?(?:/|$))[A-Za-z0-9._-]{1,100}(?:/(?!\.\.?(?:/|$))[A-Za-z0-9._-]{1,100}){0,9}")
SHA256 = re.compile(r"[0-9a-f]{64}")

# Why the inventory was not kept: each is a local failure, exit 4, and the prior committed state stays.
INVENTORY_NOT_WRITTEN = "inventory_not_written"
INVENTORY_POINTER_REFUSED = "inventory_pointer_refused"

# What the caller writes in the ledger under a decision.
LEDGER_POINTER = "inventory_pointer"
LEDGER_POINTER_AND_ENDING = "inventory_pointer_and_ending"
LEDGER_PRIOR_STATE = "prior_committed_state"


@dataclass(frozen=True)
class Refusal:
    """The inventory could not be made or kept. `kind` is `INVENTORY_NOT_WRITTEN` or `INVENTORY_POINTER_REFUSED`."""

    kind: str
    message: str


def _refuse(kind: str, message: str) -> Refusal:
    return Refusal(kind, ledger.one_line(message))


# ---- standard output ----


def expected_stdout_bytes(expected: object) -> bytes | None:
    """The bytes a starting fact expects of standard output: None for no expectation, else the text as UTF-8.

    Raises ValueError for a value that is not text, or text that cannot be written as UTF-8 (a lone surrogate):
    such an expectation can never be met, and the caller's item should not have named it."""
    if expected is None:
        return None
    if not isinstance(expected, str):
        raise ValueError(f"an expected standard output is text or null, not {type(expected).__name__}")
    try:
        return expected.encode("utf-8")
    except ValueError as error:
        raise ValueError("an expected standard output must be text that can be written as UTF-8") from error


def compare_stdout_block(expected: bytes, offset: int, matches: bool, block: bytes) -> tuple[int, bool]:
    """Compare the next block of the kept standard output with the expected bytes at `offset`.

    Returns the offset after the block and whether every block so far has matched. A block that runs past the
    end of the expected bytes, or differs from them, ends the match; later blocks never restore it."""
    end = offset + len(block)
    return end, matches and expected[offset:end] == block


def stdout_facts(want: shuttle.Wanted | None, reading: "shuttle.Reading | shuttle.Unreadable | None", length: int, matches: bool) -> StdoutFacts | None:
    """The comparison facts, when the kept standard output was read as the record's: a plain file, within its
    limit, with the hash the record gives. Otherwise None (a bad hash supplies no comparison)."""
    if want is None or reading is None or not shuttle.evidence_is_verified(want, reading):
        return None
    return StdoutFacts(length, matches)


def compare_stdout(expected: bytes | None, state: str | None, facts: StdoutFacts | None) -> bool | None:
    """Whether the call's standard output is what the starting fact expects: True, False, or None when nothing is expected.

    `state` is the record's state for the kept standard output (`Result.standard_output_state`); `facts` are the
    shell's, from `stdout_facts`. See the table in this module's docstring."""
    if expected is None:
        return None
    if state == VALUE:
        return facts is not None and facts.matches and facts.length == len(expected)
    if state == NONE:
        return len(expected) == 0
    return False


# ---- what was shown ----


def request_document_kept(name: str, written: bytes, found: "bytes | shuttle.Unreadable") -> Kept | None:
    """The request document, when what is in the documents folder now is the bytes Treadle wrote there."""
    if isinstance(found, bytes) and found == written:
        return Kept(DOCUMENTS, name, shuttle.sha256_bytes(found))
    return None


def request_record_kept(name: str, found: "bytes | shuttle.Unreadable", sent: shuttle.Call) -> Kept | None:
    """Shuttle's copy of the request, when it was read and is the accepted version, names this call's identity
    and the statement copy the call asked for."""
    if isinstance(found, bytes) and shuttle.request_record_verified(found, sent):
        return Kept(RECORDS, name, shuttle.sha256_bytes(found))
    return None


def outcome_record_kept(name: str, data: bytes, judged: bool) -> Kept | None:
    """The outcome record, when the guard judged it (accepted version, this call's identity and shape)."""
    return Kept(RECORDS, name, shuttle.sha256_bytes(data)) if judged else None


def kept_files_kept(wanted: Sequence[shuttle.Wanted], readings: "dict[str, shuttle.Reading | shuttle.Unreadable]") -> tuple[Kept, ...]:
    """Each kept file the record names that was read as a plain file within its limit and has the record's hash."""
    return tuple(
        Kept(RECORDS, want.name, want.sha256)
        for want in wanted
        if want.name is not None and want.role in readings and shuttle.evidence_is_verified(want, readings[want.role])
    )


# ---- the inventory ----


def entries_of(verified: Sequence[Kept], documents_at: str, records_at: str) -> list[dict] | Refusal:
    """The inventory's entries for the files shown to be right, a path once each.

    The same path with the same hash twice is one entry; one path with two hashes is refused.

    `documents_at` and `records_at` are the folders' paths below the pick's bulk folder. Each path is checked by
    `inventory_document`, not here."""
    folders = {DOCUMENTS: documents_at, RECORDS: records_at}
    seen: dict[str, str] = {}
    for kept in verified:
        path = f"{folders[kept.where]}/{kept.name}"
        if seen.setdefault(path, kept.sha256) != kept.sha256:
            return _refuse(INVENTORY_NOT_WRITTEN, f"one inventory path with two hashes: {path!r}")
    return [{"path": path, "sha256": seen[path]} for path in sorted(seen)]


def _check_entries(entries: object) -> Refusal | None:
    if not isinstance(entries, (list, tuple)):
        return _refuse(INVENTORY_NOT_WRITTEN, "the inventory's files are a list")
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
            return _refuse(INVENTORY_NOT_WRITTEN, f"an inventory entry is exactly a path and a sha256: {entry!r}")
        path, digest = entry["path"], entry["sha256"]
        if not isinstance(path, str) or not RELATIVE_PATH.fullmatch(path):
            return _refuse(INVENTORY_NOT_WRITTEN, f"an inventory path is 1 to 10 segments of letters, digits, . _ and -, with no . or .. segment: {path!r}")
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            return _refuse(INVENTORY_NOT_WRITTEN, f"an inventory sha256 is 64 lower-case hex characters: {digest!r}")
        if path in seen:
            return _refuse(INVENTORY_NOT_WRITTEN, f"an inventory names a file once: {path!r} is there twice")
        seen.add(path)
    return None


def inventory_document(entries: object) -> bytes | Refusal:
    """The bytes of `inventory.json` for these entries: canonical JSON, sorted by path, one line, no final newline.

    Refuses entries that are not a list of exactly a path and a sha256, a path of another form than the outcome
    shape's, a hash that is not 64 lower-case hex characters, and a path given twice."""
    refusal = _check_entries(entries)
    if refusal is not None:
        return refusal
    files = sorted(({"path": e["path"], "sha256": e["sha256"]} for e in entries), key=lambda e: e["path"])
    text = json.dumps({"files": files, "version": INVENTORY_VERSION}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def inventory_pointer(request_id: object, sha256: object) -> dict | Refusal:
    """The one thing the ledger holds of the inventory: `{path: <request id>/inventory.json, sha256}`.

    The request id must be in the form a pick's ids have (`pick_session.check_pick_id`), the path a safe relative
    path (`state_folder.parts_of`) and the hash 64 lower-case hex characters. The checkpoint (`pick_checkpoint`)
    owns the check of the evidence and the ledger's line rules; a test passes this pointer through `settled_line`."""
    if pick_session.check_pick_id(request_id) is not None or not isinstance(request_id, str):
        return _refuse(INVENTORY_POINTER_REFUSED, f"a request id here is 1 to 64 characters of a-z, 0-9 and -, the first not -: {request_id!r}")
    if not isinstance(sha256, str) or not SHA256.fullmatch(sha256):
        return _refuse(INVENTORY_POINTER_REFUSED, f"an inventory hash is 64 lower-case hex characters: {sha256!r}")
    path = f"{request_id}/{INVENTORY_NAME}"
    parts = state_folder.parts_of(path)
    if isinstance(parts, state_folder.Refusal):
        return _refuse(INVENTORY_POINTER_REFUSED, parts.message)
    pointer = {"path": path, "sha256": sha256}
    return pointer


# ---- the decision ----


@dataclass(frozen=True)
class CallDecision:
    """What the caller does after one call: the decision word (the guard's, or `facts_not_met`, or `local_failure`),
    the pick's exit (None: it goes on), the ending word when the pick ends, what it writes in the ledger, why, the
    inventory pointer when one was kept, and whether the standard output met its expectation (None: not asked)."""

    decision: str
    exit_code: int | None
    ending: str | None
    ledger_write: str
    kind: str | None = None
    message: str = ""
    pointer: dict | None = None
    met: bool | None = None


def settle(verdict: PickVerdict, equal: bool | None, kept: "dict | Refusal | None") -> CallDecision:
    """Join the guard's verdict, the stdout comparison and the inventory's fate into one decision.

    `kept` is the inventory pointer, or a `Refusal`, or None when no inventory was tried (the call was not
    made). First matching row wins:

    - the call was a local failure (not made, or Shuttle could not be started): exit 4, as the guard says;
    - the inventory was not kept (or its pointer is not of the form the checkpoint takes): exit 4, the prior committed state stays;
    - the guard refused the call or Shuttle left no record or was stopped: exit 1 with the guard's ending, the
      pointer to what did verify;
    - the standard output did not meet its expectation: exit 1, `facts_not_met`, the pointer and the ending;
    - otherwise the pick goes on (exit None), with the pointer, and `met` True or None."""
    if verdict.decision == shuttle.LOCAL_FAILURE:
        return CallDecision(verdict.decision, verdict.exit_code, None, verdict.ledger_write, verdict.kind, verdict.message)
    if kept is None or isinstance(kept, Refusal):
        kind = kept.kind if isinstance(kept, Refusal) else INVENTORY_NOT_WRITTEN
        message = kept.message if isinstance(kept, Refusal) else "no inventory was kept"
        return CallDecision(shuttle.LOCAL_FAILURE, shuttle.EXIT_LOCAL, None, LEDGER_PRIOR_STATE, kind, message)
    if verdict.decision != shuttle.ACCEPTED:
        return CallDecision(verdict.decision, verdict.exit_code, verdict.decision, LEDGER_POINTER_AND_ENDING, verdict.kind, verdict.message, kept)
    if equal is False:
        return CallDecision(FACTS_NOT_MET, EXIT_FACTS_NOT_MET, FACTS_NOT_MET, LEDGER_POINTER_AND_ENDING, FACTS_NOT_MET, "the standard output is not what the fact expects", kept, False)
    return CallDecision(shuttle.ACCEPTED, None, None, LEDGER_POINTER, None, "", kept, equal)
