"""What Treadle lets a run see beyond its place and references: a decision on values.

An item names a support folder and some `may_see` folders, each relative to the item root (the
folder that holds the item file). The item and its tree are trusted owner input, but a path in it
is still checked: every component from the item root through the declared folder must be a plain
folder, the folder must not overlap anything Treadle protects, and the support folder must hold the
stand-in role's script as a regular file (a role with no script, a codex role, has none to check). What the shell found on disk comes in as `PathFacts`; this
module decides from the kinds and identities in them and never reads the disk.

`plan_reach` returns a `Plan` (the exact extra visible list, in the order the request carries it)
or a `Refusal` with exit code 3: the pick is not admitted and the ledger is left alone. Before each
run the shell finds the same facts again and `recheck_reach` compares them with the plan's: a
difference or a path that cannot be read again is a `Refusal` with exit code 4, a local failure
that leaves the prior committed state as it was.

The extra visible list holds the support and `may_see` folders and nothing else. The place and the
references are the request's own fields, and no cabinet folder or broader parent is added.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from treadle.core import commands, ledger

ADMISSION_EXIT = 3  # the pick is refused at admission; nothing is written to the ledger
LOCAL_EXIT = 4  # a run is refused; the prior committed state stays

# What the shell found at one component of a path, without following a link.
FOLDER, LINK, FILE, OTHER, MISSING, UNREADABLE = "folder", "link", "file", "other", "missing", "unreadable"

# The folders Shuttle never shows whole to a run: a declared folder that is one of them or holds
# one is refused (a folder inside `/tmp` is fine). The shell adds the account's home and runtime
# folders, which it asks the system for.
BOX_OWN = (("the box's temporary folder", "/tmp"), ("the box's process folder", "/proc"), ("the box's device folder", "/dev"))

# The steps of a pick that a run may change the place in. Starting facts, checks and the judge are
# read-only; a command step and a role step build.
CHANGES_TO_PLACE = {"facts": False, "check": False, "judge": False, "command_step": True, "role_step": True}


@dataclass(frozen=True)
class Refusal:
    exit_code: int
    code: str
    message: str


def _refuse(exit_code: int, code: str, message: str) -> Refusal:
    return Refusal(exit_code, code, ledger.one_line(message))


@dataclass(frozen=True)
class Component:
    """One name on a path, as found: its kind, and for a folder or a regular file its device and inode."""

    name: str
    kind: str
    identity: tuple[int, int] | None = None


@dataclass(frozen=True)
class Root:
    """The item root as established without following an unverified link: its real path and identity."""

    real: str
    identity: tuple[int, int]


@dataclass(frozen=True)
class Walk:
    """One declared path: its components from the item root, down to the first that is not a folder."""

    declared: str
    components: tuple[Component, ...]


@dataclass(frozen=True)
class PathFacts:
    """What the shell found. `script` is the script's name as a child of the first walk's folder (the
    support folder), or None when none was looked for or the walk did not reach a folder. `barred` is
    (what it is, its real path) for each folder the box will not show whole."""

    root: Root | None
    walks: tuple[Walk, ...]
    script: Component | None
    barred: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Plan:
    """An accepted reach. `declarations` and `script_name` are what the shell looks at again to recheck."""

    item_root: str
    declarations: tuple[str, ...]
    script_name: str | None
    root: Root | None  # None only when nothing was declared and no script is needed
    walks: tuple[Walk, ...]
    script: Component | None
    visible: tuple[str, ...]  # the exact extra visible folders, in order, with no repeat; may be empty
    support: str | None  # the checked support folder, or None
    script_path: str | None  # the checked script, a regular file directly in `support`


def declared_parts(declared: object) -> tuple[str, ...] | None:
    """The names of a declared path below the item root, with `.` and empty parts dropped; None when
    it is not relative text or has a `..` part. A `..` is never folded away, because the names it
    would cancel would then go unchecked; the shell walks these names and no others."""
    if not isinstance(declared, str) or declared.startswith("/") or "\x00" in declared:
        return None
    if declared == "":
        return None
    parts = [part for part in declared.split("/") if part not in ("", ".")]
    return None if ".." in parts else tuple(parts)


def declared_paths(support: str | None, may_see: Sequence[str]) -> tuple[str, ...]:
    """The folders to look at, the support folder first (the script is looked for in the first)."""
    return (*([support] if support is not None else []), *may_see)


def _join(root: str, parts: Sequence[str]) -> str:
    return "/".join([root.rstrip("/"), *parts]) or "/"


def _overlaps(real: str, roots: Collection[str]) -> str | None:
    """The root that holds `real` or is held by it, if any."""
    for root in sorted(roots):
        if ledger.is_inside(real, root) or ledger.is_inside(root, real):
            return root
    return None


def _check_walk(label: str, declared: str, walk: Walk | None, parts: Sequence[str]) -> Refusal | None:
    """The first problem with one declared folder's components, in the order of the table."""
    if walk is None or len(walk.components) > len(parts):
        return _refuse(ADMISSION_EXIT, "facts_missing", f"the facts for {label} {declared!r} were not established; nothing was checked, so it is refused")
    for component in walk.components:
        if component.kind == FOLDER and component.identity is not None:
            continue
        where = f"{label} {declared!r} at {component.name!r}"
        if component.kind == MISSING:
            return _refuse(ADMISSION_EXIT, "folder_missing", f"{where} is not there; make the folder or take it out of the item")
        if component.kind == LINK:
            return _refuse(ADMISSION_EXIT, "folder_linked", f"{where} is a link; name the real folder in the item")
        if component.kind in (FILE, OTHER):
            return _refuse(ADMISSION_EXIT, "not_a_folder", f"{where} is not a folder; name a folder in the item")
        return _refuse(ADMISSION_EXIT, "facts_missing", f"{where} could not be read, so what it is was not established; make it readable or take it out of the item")
    if len(walk.components) != len(parts):
        return _refuse(ADMISSION_EXIT, "facts_missing", f"the facts for {label} {declared!r} stop short of the folder; nothing was established, so it is refused")
    return None


def _check_script(name: object, support: str | None, facts: PathFacts) -> Refusal | None:
    if support is None:
        return _refuse(ADMISSION_EXIT, "support_absent", "the item names no support folder, which the script needs; name one in place.support")
    if not isinstance(name, str) or name in ("", ".", "..") or "/" in name or "\x00" in name:
        return _refuse(ADMISSION_EXIT, "script_absent", f"the script name {name!r} is not one plain file name; give the name of a file directly in the support folder")
    script = facts.script
    if script is None or script.name != name:
        return _refuse(ADMISSION_EXIT, "facts_missing", f"the facts for the script {name!r} were not established; nothing was checked, so it is refused")
    if script.kind == MISSING:
        return _refuse(ADMISSION_EXIT, "script_absent", f"the script {name!r} is not in the support folder; add it there")
    if script.kind == LINK:
        return _refuse(ADMISSION_EXIT, "script_linked", f"the script {name!r} is a link; the support folder must hold the file itself")
    if script.kind == FILE and script.identity is not None:
        return None
    if script.kind == UNREADABLE:
        return _refuse(ADMISSION_EXIT, "facts_missing", f"the script {name!r} could not be read, so what it is was not established; make it readable")
    return _refuse(ADMISSION_EXIT, "script_not_regular", f"the script {name!r} is not a regular file; the support folder must hold a regular file")


def plan_reach(
    item_root: str,
    worked_on_roots: Collection[str],
    protected_roots: Collection[str],
    support: str | None,
    may_see: Sequence[str],
    script_name: str | None,
    path_facts: PathFacts,
) -> Plan | Refusal:
    """The extra visible folders and the checked script path for one item, or the reason it is refused.

    `protected_roots` and `worked_on_roots` are real paths: the ledger, the state folder, the
    cabinet, the Treadle and Shuttle checkouts, and each worked-on repository or fixture. A declared
    folder that is one of them, holds one or lies inside one is refused. Each declared path is judged
    in the order given (the support folder, then `may_see`). Escapes (an empty path, an absolute one, or
    one with a `..` part) are judged for every declared path first, because such a path has nothing to
    look at; then, path by path, the first row of the table that matches wins (walk, then overlap).
    Then the script is judged.
    """
    declarations = declared_paths(support, may_see)
    labelled = [("support", support)] if support is not None else []
    labelled += [("may_see", path) for path in may_see]
    all_parts = [declared_parts(declared) for _, declared in labelled]
    for index, (label, declared) in enumerate(labelled):
        if declared == "":
            return _refuse(ADMISSION_EXIT, "declared_empty", f"{label} is an empty path, which names nothing; name a folder below the item root or take it out of the item")
        if all_parts[index] is None:
            return _refuse(ADMISSION_EXIT, "escapes_item_root", f"{label} {declared!r} is not a path below the item root; give a relative path that stays inside it")
    needs_root = bool(declarations) or script_name is not None
    root = path_facts.root
    if needs_root and root is None:
        return _refuse(ADMISSION_EXIT, "facts_missing", f"the item root {item_root!r} could not be established without following a link, so no path under it was checked")
    by_declared = {walk.declared: walk for walk in path_facts.walks}
    protected = sorted({*worked_on_roots, *protected_roots})
    real_paths: list[str] = []
    for index, (label, declared) in enumerate(labelled):
        parts = all_parts[index]
        problem = _check_walk(label, declared, by_declared.get(declared), parts)
        if problem is not None:
            return problem
        real = _join(root.real, parts)
        held = _overlaps(real, protected)
        if held is not None:
            return _refuse(ADMISSION_EXIT, "overlaps_protected", f"{label} {declared!r} ({real}) overlaps {held}, which stays out of a run's reach; name a folder that does not touch it")
        for what, bar in path_facts.barred:
            if ledger.is_inside(bar, real):
                return _refuse(ADMISSION_EXIT, "overlaps_protected", f"{label} {declared!r} ({real}) is or holds {what} ({bar}), which Shuttle never shows whole; name a folder inside it or elsewhere")
        real_paths.append(real)
    support_real = real_paths[0] if support is not None else None
    script_path = None
    if script_name is not None:
        problem = _check_script(script_name, support, path_facts)
        if problem is not None:
            return problem
        script_path = _join(support_real, [script_name])
    visible: list[str] = []
    for real in real_paths:
        if real not in visible:
            visible.append(real)
    return Plan(
        item_root=item_root,
        declarations=declarations,
        script_name=script_name,
        root=root,
        walks=tuple(by_declared[declared] for _, declared in labelled),
        script=path_facts.script if script_name is not None else None,
        visible=tuple(visible),
        support=support_real,
        script_path=script_path,
    )


def recheck_reach(plan: Plan, found: PathFacts) -> Refusal | None:
    """None when the facts found again are the plan's; else a refusal with exit code 4.

    A fact that cannot be read again (the root, a component, the script) refuses as "cannot be
    rechecked"; a fact that reads differently (a folder made another folder, a component that became a
    link or went missing) refuses as "changed"."""
    unreadable = (plan.root is not None and found.root is None) or any(c.kind == UNREADABLE for walk in found.walks for c in walk.components)
    if plan.script is not None:
        unreadable = unreadable or found.script is None or found.script.kind == UNREADABLE
    if unreadable or len(found.walks) != len(plan.walks):
        return _refuse(LOCAL_EXIT, "reach_not_rechecked", f"the folders approved for the run under {plan.item_root!r} could not be read again before the launch; the run was not started, and the prior committed state stays")
    if (plan.root is not None and found.root != plan.root) or found.walks != plan.walks or (plan.script is not None and found.script != plan.script):
        return _refuse(LOCAL_EXIT, "reach_changed", f"a folder or the script approved for the run under {plan.item_root!r} is not the one that was checked; the run was not started, and the prior committed state stays")
    return None


def substitute_support(command: Sequence[str], plan: Plan) -> list[str]:
    """The command with {support} replaced by the checked support path, the one the request shows."""
    return commands.substitute_support(command, plan.support)


def changes_to_place(step: str) -> bool:
    """Whether a run for this kind of step may change the place; raises ValueError for a step not named."""
    if step not in CHANGES_TO_PLACE:
        raise ValueError(f"unknown step {step!r}; the steps are {sorted(CHANGES_TO_PLACE)}")
    return CHANGES_TO_PLACE[step]
