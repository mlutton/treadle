"""The disk side of a pick's reach: find what is at each declared path, and find it again before a run.

`reach_path_facts` hands the core the facts it decides from (`treadle.core.pick_reach`). The item root
is made real once and its real path is walked from `/` without following a link, so the identity it
reports is the folder's own; each declared path is then walked from that folder's descriptor, one
name at a time, with no link followed. A name that is missing, a link, not a folder or unreadable ends
the walk and is reported as what it is. Nothing is created, written or removed. `recheck_reach` finds
the same facts again for an accepted plan and lets the core compare them.
"""

import os
import pwd
import stat

from treadle.core import pick_reach as core

_FOLDER_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_folder(name: str, parent: int | None) -> int:
    """A descriptor for the folder `name` under `parent` (or for an absolute path), no link followed."""
    return os.open(name, _FOLDER_FLAGS, dir_fd=parent)


def _identity(descriptor: int) -> tuple[int, int]:
    found = os.fstat(descriptor)
    return (found.st_dev, found.st_ino)


def _look(name: str, parent: int):
    return os.stat(name, dir_fd=parent, follow_symlinks=False)


def _real(path: str) -> str:
    return os.path.realpath(path)


def _open_root(item_root: str) -> tuple[int, core.Root] | None:
    """The item root's folder, opened by its real path with no link followed, and its identity; None
    when it cannot be established. The root may be named through links (a trusted input); the real
    path is checked to lead to the very folder the name led to."""
    try:
        named = os.open(item_root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return None
    held = None
    try:
        wanted = _identity(named)
        real = _real(item_root)
        held = _open_folder("/", None)
        for part in [p for p in real.split("/") if p]:
            below = _open_folder(part, held)
            os.close(held)
            held = below
        if _identity(held) != wanted:
            raise OSError("the real path does not lead to the item root")
    except OSError:
        if held is not None:
            os.close(held)
        return None
    finally:
        os.close(named)
    return held, core.Root(real, wanted)


def _walk(declared: str, base: int) -> tuple[core.Walk, int | None]:
    """The components of one declared path from `base`, and a descriptor for its folder when every
    one is a folder (the caller closes it). The walk stops at the first one that is not."""
    parts = core.declared_parts(declared)
    components: list[core.Component] = []
    if parts is None:
        return core.Walk(declared, ()), None
    try:
        held = _open_folder(".", base)
    except OSError:
        return core.Walk(declared, (core.Component(".", core.UNREADABLE),)), None
    for part in parts:
        try:
            found = _look(part, held)
        except FileNotFoundError:
            components.append(core.Component(part, core.MISSING))
            break
        except OSError:
            components.append(core.Component(part, core.UNREADABLE))
            break
        if stat.S_ISLNK(found.st_mode):
            components.append(core.Component(part, core.LINK))
            break
        if not stat.S_ISDIR(found.st_mode):
            kind = core.FILE if stat.S_ISREG(found.st_mode) else core.OTHER
            components.append(core.Component(part, kind))
            break
        try:
            below = _open_folder(part, held)
        except OSError:
            components.append(core.Component(part, core.UNREADABLE))
            break
        if _identity(below) != (found.st_dev, found.st_ino):
            os.close(below)
            components.append(core.Component(part, core.UNREADABLE))
            break
        os.close(held)
        held = below
        components.append(core.Component(part, core.FOLDER, (found.st_dev, found.st_ino)))
    else:
        return core.Walk(declared, tuple(components)), held
    os.close(held)
    return core.Walk(declared, tuple(components)), None


def _script(name: str, folder: int) -> core.Component:
    """The script as a child of the support folder, no link followed."""
    try:
        found = _look(name, folder)
    except FileNotFoundError:
        return core.Component(name, core.MISSING)
    except OSError:
        return core.Component(name, core.UNREADABLE)
    if stat.S_ISLNK(found.st_mode):
        return core.Component(name, core.LINK)
    if stat.S_ISREG(found.st_mode):
        return core.Component(name, core.FILE, (found.st_dev, found.st_ino))
    return core.Component(name, core.OTHER)


def _barred() -> tuple[tuple[str, str], ...]:
    """The folders the box never shows whole: its own, and the account's home and runtime folders as
    the system gives them for this user, never from the caller's environment."""
    account = pwd.getpwuid(os.getuid())
    return (
        *core.BOX_OWN,
        ("the home folder", _real(account.pw_dir)),
        ("the runtime folder", _real(f"/run/user/{os.getuid()}")),
    )


def reach_path_facts(item_root: str, declarations: tuple[str, ...] | list[str], script_name: str | None) -> core.PathFacts:
    """What is at each declared path under the item root, and at the script in the first declared folder.

    A declared path that leaves the item root is given an empty walk (the core refuses it before
    it reads one). The script is looked for only when a name is given and the first walk reached its
    folder."""
    try:
        barred = _barred()
    except (KeyError, OSError):  # the account's folders cannot be found, so nothing can be judged
        return core.PathFacts(None, (), None, core.BOX_OWN)
    opened = _open_root(item_root)
    if opened is None:
        return core.PathFacts(None, (), None, barred)
    base, root = opened
    walks: list[core.Walk] = []
    script = None
    try:
        for index, declared in enumerate(declarations):
            walk, folder = _walk(declared, base)
            walks.append(walk)
            if folder is not None:
                if index == 0 and script_name is not None:
                    script = _script(script_name, folder)
                os.close(folder)
    finally:
        os.close(base)
    return core.PathFacts(root, tuple(walks), script, barred)


def recheck_reach(plan: core.Plan) -> core.Refusal | None:
    """None when every folder and the script of an accepted plan are as they were checked."""
    found = reach_path_facts(plan.item_root, plan.declarations, plan.script_name)
    return core.recheck_reach(plan, found)
