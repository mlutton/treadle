"""What Treadle decides about work under its state folder, as plain functions on values.

Nothing here touches the disk. The shell (`treadle.shell.state_folder`) opens, makes, lists and
removes; it asks this module what a name may be, what a relative path is made of, what to do with
a folder that was found, and what a removal may enter. A path is carried as text.

The state folder is the one the ledger's settings name (`TREADLE_STATE`). Under it, `clones/`,
`places/`, `locks/` and
`bulk/` (what each run of a pick keeps) are Treadle's own; nothing else is assumed. Every refusal is a `Refusal`
with a fixed `kind`, a `code` and a one-line message.
"""

import re
from dataclasses import dataclass

from treadle.core import ledger

UNSAFE, FAILED = "unsafe", "failed"
BULK = "bulk"  # below the state folder: `bulk/<pick id>/<run id>/` holds a run's records, documents and inventory

NAME_BYTES = 255  # the longest name a folder entry may have on the file systems Treadle runs on
MODE_TYPE_MASK = 0o170000
MODE_FOLDER = 0o040000
MODE_LINK = 0o120000
OWNER_RWX = 0o700

# What the shell found at a name: missing, or what the entry is.
MISSING, FOLDER, LINK, OTHER = "missing", "folder", "link", "other"


@dataclass(frozen=True)
class Refusal:
    kind: str
    code: str
    message: str


def _refuse(kind: str, code: str, message: str) -> Refusal:
    return Refusal(kind, code, ledger.one_line(message))


# Names and paths


def check_name(name: object) -> Refusal | None:
    """One entry name: a single, plain path component. Never empty, `.`, `..`, or holding a slash or NUL."""
    if not isinstance(name, str) or name in ("", ".", ".."):
        return _refuse(UNSAFE, "bad_name", f"not a name Treadle may use in the state folder: {name!r}")
    if "/" in name or "\0" in name or len(name.encode("utf-8", "surrogateescape")) > NAME_BYTES:
        return _refuse(UNSAFE, "bad_name", f"not a name Treadle may use in the state folder: {name!r}")
    return None


def parts_of(relative: object) -> tuple[str, ...] | Refusal:
    """The names a path relative to a folder is made of, or a refusal if it is not inside that folder.

    An absolute path, a `..` anywhere, an empty path and an empty or `.` part are refused: a path
    that goes through one is not a path inside the folder, whatever it would resolve to.
    """
    if not isinstance(relative, str) or relative == "":
        return _refuse(UNSAFE, "leaves_folder", f"a path inside the state folder must be a non-empty text: {relative!r}")
    if relative.startswith("/"):
        return _refuse(UNSAFE, "leaves_folder", f"a path inside the state folder must not be absolute: {relative!r}")
    parts = tuple(relative.split("/"))
    for part in parts:
        if part == "..":
            return _refuse(UNSAFE, "leaves_folder", f"a path inside the state folder must not go up: {relative!r}")
        refusal = check_name(part)
        if refusal:
            return refusal
    return parts


def relative_to(folder: str, path: str) -> str | Refusal:
    """The path below `folder` that `path` is, as text for `parts_of`; a refusal if `path` is not strictly inside it."""
    prefix = folder.rstrip("/") + "/"
    if not isinstance(path, str) or not path.startswith(prefix) or path == prefix:
        return _refuse(UNSAFE, "leaves_folder", f"{path!r} is not inside the state folder {folder!r}")
    relative = path[len(prefix):]
    refusal = parts_of(relative)
    return refusal if isinstance(refusal, Refusal) else relative


def kind_of_mode(mode: int) -> str:
    """What an entry is, from its mode as `lstat` gives it (a link is not followed): folder, link or other."""
    kind = mode & MODE_TYPE_MASK
    return FOLDER if kind == MODE_FOLDER else LINK if kind == MODE_LINK else OTHER


def plan_child(kind: str, path: str) -> str | Refusal:
    """What to do with a folder the caller wants at `path`: "make" it if missing, "use" it if it is a real folder.

    A link or a file is refused: it is never followed and never replaced.
    """
    if kind == MISSING:
        return "make"
    if kind == FOLDER:
        return "use"
    return _refuse(UNSAFE, "not_a_folder", f"{path} must be a real folder, not a {kind}")


def open_failure(path: str, errno_name: str | None, why: str) -> Refusal:
    """Why a folder could not be opened: a link or a non-folder, or whatever the system said."""
    if errno_name in ("ELOOP", "ENOTDIR"):
        return _refuse(UNSAFE, "not_a_folder", f"{path} must be a real folder, not a link or a file")
    return _refuse(FAILED, "cannot_open", f"{path} could not be opened: {why}")


LOCK_HELD_ERRNOS = frozenset({"EWOULDBLOCK", "EAGAIN", "EACCES"})  # what flock says when another has taken the lock


def lock_is_held(errno_name: str | None) -> bool:
    """Does this failure of a no-wait lock mean another has taken it, as against the lock failing for some other cause?"""
    return errno_name in LOCK_HELD_ERRNOS


def failure(code: str, name: str, what: str, why: object) -> Refusal:
    """An effect that failed on a name: for example `failure("not_removed", name, "removed", error)`."""
    return _refuse(FAILED, code, f"{name} could not be {what}: {why}")


# Removal


@dataclass(frozen=True)
class Removal:
    name: str
    action: str  # "tree": a real folder, removed entry by entry; "unlink": a link or file, removed itself


def plan_removal(name: object, kind: str) -> Removal | Refusal:
    """Remove one entry of an open folder, by a checked name.

    `kind` is what the shell saw, without following a link, relative to the open folder: folder,
    link, other or missing. A link is removed as a link; what it points at is never touched.
    """
    refusal = check_name(name)
    if refusal:
        return refusal
    if kind == MISSING:
        return _refuse(UNSAFE, "not_there", f"{name} is not there")
    return Removal(str(name), "tree" if kind == FOLDER else "unlink")


def parse_mount_id(fdinfo: str) -> int | None:
    """The `mnt_id` line of a descriptor's /proc fdinfo text, or None when it is not there."""
    for line in fdinfo.splitlines():
        name, _, value = line.partition(":")
        if name == "mnt_id" and value.strip().isdigit():
            return int(value)
    return None


def plan_entry(
    kind: str, device: int, root_device: int, mount_id: int | None, root_mount_id: int | None
) -> str | Refusal:
    """What to do with an entry met while removing a folder's content: "descend" into a folder, or "unlink" anything else.

    A folder on another device, or on another mount (a bind mount has the same device), is never
    entered. If a mount id could not be read, the folder is not entered either.
    """
    if kind != FOLDER:
        return "unlink"
    if device != root_device:
        return _refuse(UNSAFE, "other_device", "a folder on another device is under the state folder; it is not entered")
    if mount_id is None or root_mount_id is None:
        return _refuse(UNSAFE, "mount_unknown", "the mount of a folder under the state folder could not be read; it is not entered")
    if mount_id != root_mount_id:
        return _refuse(UNSAFE, "other_mount", "a folder on another mount is under the state folder; it is not entered")
    return "descend"


def check_same_entry(seen: tuple[int, int], now: tuple[int, int], name: str) -> Refusal | None:
    """The entry opened must be the one looked at: the same device and inode, else it was swapped in between."""
    if seen != now:
        return _refuse(UNSAFE, "swapped", f"{name} changed while it was being removed")
    return None


def needs_owner_access(mode: int) -> int | None:
    """The mode a folder must have to be emptied (the owner's read, write and search), or None if it has it."""
    if mode & OWNER_RWX != OWNER_RWX:
        return (mode & 0o7777) | OWNER_RWX
    return None


# Scratch names


SCRATCH_PREFIX = re.compile(r"[a-z][a-z0-9-]{0,30}")
SCRATCH_ATTEMPTS = 100


def scratch_name(prefix: str, token: str) -> str | Refusal:
    """A scratch folder's name from a checked prefix and a random token the shell drew."""
    if not SCRATCH_PREFIX.fullmatch(prefix) or not re.fullmatch(r"[0-9a-f]{12}", token):
        return _refuse(UNSAFE, "bad_name", f"not a scratch name: {prefix!r} {token!r}")
    return f"{prefix}{token}"
