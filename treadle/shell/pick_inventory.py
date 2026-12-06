"""The disk side of a call's inventory: keep `inventory.json` in the run's bulk folder, exactly once.

The core decides what the inventory holds and what the ledger gets of it (`treadle.core.pick_inventory`). This
module carries it out through the state-folder helper only: the file is made with `Folder.create_file`
(exclusive creation, no link followed, descriptor writes inside the helper), then read back and hashed, so the
pointer names the bytes that are on disk. Nothing is overwritten or reopened for writing: a name already there is
a refusal. The run's bulk folder is supplied, open, by the caller.
"""

from treadle.core import pick_inventory as core
from treadle.core import shuttle
from treadle.core.shuttle import Kept, Unreadable
from treadle.shell.shuttle import read_record_file
from treadle.shell.state_folder import Folder, StateFolderError


def write_inventory(run_folder: Folder, request_id: str, entries: object) -> dict | core.Refusal:
    """Keep `inventory.json` in the run's bulk folder; returns the ledger pointer or the refusal.

    Nothing is written when the entries or the pointer are refused. A file already there, or any failure to make, write
    or read it back, is a refusal, and the prior committed state stays; a file part written is left as it is."""
    data = core.inventory_document(entries)
    if isinstance(data, core.Refusal):
        return data
    pointer = core.inventory_pointer(request_id, shuttle.sha256_bytes(data))
    if isinstance(pointer, core.Refusal):
        return pointer
    try:
        run_folder.create_file(core.INVENTORY_NAME, data)
    except FileExistsError:
        return core.Refusal(core.INVENTORY_NOT_WRITTEN, "inventory.json is already there; it is made once and never replaced")
    except StateFolderError as error:
        return core.Refusal(core.INVENTORY_NOT_WRITTEN, f"inventory.json could not be made: {error}")
    back = read_record_file(run_folder, core.INVENTORY_NAME, len(data) + 1)
    if isinstance(back, Unreadable) or back != data:
        return core.Refusal(core.INVENTORY_NOT_WRITTEN, "inventory.json read back as other than what was written")
    return pointer


def keep_call(
    verdict: shuttle.PickVerdict, run_folder: Folder, request_id: str, documents_at: str, records_at: str, expected_stdout: str | None = None
) -> core.CallDecision:
    """Keep the inventory of one guarded call and say what the pick does next.

    A call that was not made (a local failure) keeps none. Otherwise the files shown to be right are listed, even for a
    refused call, and the standard output comparison (when the call was read with an expectation) is joined with the
    guard's verdict by the core. `expected_stdout` is the text the call was run with (`run_pick_call`'s)."""
    if verdict.decision == shuttle.LOCAL_FAILURE:
        return core.settle(verdict, None, None)
    entries = core.entries_of(verdict.verified, documents_at, records_at)
    kept = entries if isinstance(entries, core.Refusal) else write_inventory(run_folder, request_id, entries)
    state = verdict.result.standard_output_state if verdict.result is not None else None
    equal = core.compare_stdout(core.expected_stdout_bytes(expected_stdout), state, verdict.stdout)
    return core.settle(verdict, equal, kept)
