"""The effects of the cabinet: read it once, without following a link, and read a reference again before it is sent.

The decisions are `treadle.core.pick_routing`. This module finds out what is at the cabinet and gives the
core what it saw: whether the setting names a readable folder, the routing file's bytes, and for each role
the files below `roles/<role>` and `models/<model>`. The cabinet is outside the state folder, so the
state-folder helper's own folders are not used for it, but its opener is: every part of a path is opened
without following a link, relative to the descriptor above, and a folder on another mount is refused.

A file is read in one go, up to its cap, from a descriptor opened without following a link; what is not a
plain file is unusable. The bytes read are the bytes hashed.
"""

import os
import stat
from collections.abc import Iterable

from treadle.core import pick_routing as core
from treadle.core import shuttle
from treadle.core.pick_routing import Cabinet, Refusal
from treadle.core.state_folder import FOLDER, LINK, MISSING
from treadle.shell import state_folder
from treadle.shell.state_folder import Folder, StateFolderError


def read_regular(folder: Folder, name: str, cap: int) -> bytes | None:
    """The bytes of a plain file in an open folder, or None if it is missing, a link, not a plain file or over the cap."""
    try:
        descriptor = folder.open_file(name, os.O_RDONLY | os.O_NONBLOCK)
    except StateFolderError:
        return None
    try:
        handle = os.fdopen(descriptor, "rb")
    except OSError:
        os.close(descriptor)
        return None
    with handle:
        try:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            data = handle.read(cap + 1)
        except OSError:
            return None
    return data if len(data) <= cap else None


def _below(root: Folder, relative: str) -> tuple[str, Folder | None]:
    """The folder at a cabinet-relative path: its state (OK, MISSING, LINKED or UNUSABLE) and the open folder if OK."""
    current = root.descend()
    try:
        for part in relative.split("/"):
            kind = current.kind(part)
            if kind == MISSING:
                return core.MISSING, None
            if kind == LINK:
                return core.LINKED, None
            if kind != FOLDER:
                return core.UNUSABLE, None
            below = current.descend(part, make=False)
            current.close()
            current = below
        opened, current = current, None
        return core.OK, opened
    except StateFolderError:
        return core.UNUSABLE, None
    finally:
        if current is not None:
            current.close()


def _list(folder: Folder, prefix: str, depth: int, budget: list[int]) -> list[core.Seen]:
    """Everything below an open folder, as the core is told: a link, a file read, a folder that could not be entered."""
    seen: list[core.Seen] = []
    try:
        entries = folder.entries()
    except StateFolderError:
        return [core.Seen(prefix, core.FOLDER_UNUSABLE)]
    for name, kind in entries:
        path = f"{prefix}/{name}"
        budget[0] += 1
        if budget[0] > core.MAX_REFERENCE_ENTRIES:
            return [*seen, core.Seen(path, core.FOLDER_UNUSABLE)]
        if kind == LINK:
            seen.append(core.Seen(path, core.LINKED))
        elif kind == FOLDER:
            if depth >= core.MAX_REFERENCE_DEPTH:
                seen.append(core.Seen(path, core.FOLDER_UNUSABLE))
                continue
            try:
                below = folder.descend(name, make=False)
            except StateFolderError:
                seen.append(core.Seen(path, core.FOLDER_UNUSABLE))
                continue
            with below:
                seen += _list(below, path, depth + 1, budget)
        else:
            data = read_regular(folder, name, core.REFERENCE_CAP)
            seen.append(core.Seen(path, core.UNUSABLE) if data is None else core.Seen(path, core.OK, data))
    return seen


def _gather(root: Folder, routing: core.Routing, role: str) -> tuple[dict[str, str], list[core.Seen]]:
    """What is at a role's two folders: the state of each and everything below the usable ones."""
    states: dict[str, str] = {}
    seen: list[core.Seen] = []
    budget = [0]
    for relative in core.folders_for(routing, role):
        state, folder = _below(root, relative)
        states[relative] = state
        if folder is not None:
            with folder:
                seen += _list(folder, relative, 1, budget)
    return states, seen


def load_cabinet(
    path: str | None, forbidden_roots: Iterable[tuple[str, str]], used_roles: Iterable[str]
) -> Cabinet | Refusal:
    """Admit the cabinet named by the setting `path`, or return the refusal (exit 3, nothing written).

    `forbidden_roots` is (what it is, its path) for each worked-on local repository, Treadle's checkout and
    Shuttle's. `used_roles` are the roles the item's steps name; the judge is added.
    """
    named = path if isinstance(path, str) and path.startswith("/") else None
    real = str(state_folder.real_path(named)) if named is not None else ""
    readable = False
    if named is not None:
        try:
            state_folder.open_state(real).close()
            readable = True
        except StateFolderError:
            readable = False
    forbidden = [(what, str(state_folder.real_path(root))) for what, root in forbidden_roots]
    refusal = core.check_cabinet_location(path, real, readable, forbidden)
    if refusal is not None:
        return refusal
    roles = core.roles_to_resolve(used_roles)
    try:
        root = state_folder.open_state(real)  # the cabinet may have gone since it was looked at
    except StateFolderError:
        return core.check_cabinet_location(path, real, False, ())
    with root:
        routing = core.check_routing(read_regular(root, core.ROUTING_FILE, core.ROUTING_CAP), roles)
        if isinstance(routing, Refusal):
            return routing
        references = {}
        for role in roles:
            states, seen = _gather(root, routing, role)
            found = core.check_references(real, states, seen)
            if isinstance(found, Refusal):
                return found
            references[role] = found
    return Cabinet(real, routing, references)


def _read_again(reference: shuttle.Reference) -> str | None:
    """The hash of a reference's file now, or None when it cannot be read again without following a link."""
    parent, _, name = reference.path.rpartition("/")
    if not parent.startswith("/") or str(state_folder.real_path(parent)) != parent:
        return None
    try:
        with state_folder.open_state(parent) as folder:
            data = read_regular(folder, name, core.REFERENCE_CAP)
    except StateFolderError:
        return None
    return None if data is None else shuttle.sha256_bytes(data)


def recheck_references(references: Iterable[shuttle.Reference]) -> Refusal | None:
    """Read each reference again, immediately before a role call is sent; refuse the run (exit 4) if one differs."""
    sent = list(references)
    return core.check_reference_hashes(
        {reference.name: reference.sha256 for reference in sent},
        {reference.name: _read_again(reference) for reference in sent},
    )
