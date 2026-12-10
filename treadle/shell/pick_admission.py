"""Admission of a pick: the effects. Every decision is `treadle.core.pick_command`.

`admit_pick(argv, environ)` reads what the core needs, in the order the dependencies allow, hands it all to
`check_admission` and, only when that admits, opens the ledger (the one write; a new ledger folder gets its
marker commit). A fix item is the exception: it is read against a ledger that is there already, before the other
rows, and admission makes none. A refusal is returned, never raised. A ledger that cannot be used for another reason than its settings or
location (a failed or damaged one) is not a refusal: it raises, and the boundary reports it with exit 4. An unexpected error and a stop signal are not caught: the
command's boundary reports them (exit 4), and nothing has been started.

`start_admitted_pick(admitted, pick_id)` calls `start_pick` once for the id it is given. It takes no lock of
its own: `start_pick` takes the line's lock, checks the line and commits the start.

What is read, and how:
- the item file: its real path, then its folder opened without following a link and the file read with a cap;
- the two source checkouts and each repository in the mapping: what is at the path (no link followed at its end),
  then git's answers for root, HEAD and status (`treadle.shell.checkout_facts`);
- the cabinet, by `load_cabinet`; `repositories.json` in it by the cabinet's own plain-file reader, after the
  folder's entry kind says whether it is there at all.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from treadle.core import inflight as inflight_core
from treadle.core import ledger as ledger_core
from treadle.core import pick_command as core
from treadle.core import pick_fix as fix_core
from treadle.core import pick_reach as reach_core
from treadle.core import pick_routing as routing_core
from treadle.shell import pick_reach, pick_routing, schema, state_folder
from treadle.shell.checkout_facts import look_at_checkout, treadle_checkout
from treadle.shell.ledger import Ledger, Settings, SettingsRefused, check_locations
from treadle.shell.pick_session import PickSession, start_pick


@dataclass(frozen=True)
class Admitted:
    """An admitted pick: the values the core admitted and the ledger, already open, that the start writes to."""

    values: core.Admission
    ledger: Ledger
    state: Path


# Looking at paths


def read_item(path: str) -> bytes | core.Refusal:
    """The item file's bytes, read once from a plain file below a folder opened without following a link."""
    real = str(state_folder.real_path(path))
    parent, _, name = real.rpartition("/")
    try:
        with state_folder.open_state(parent or "/") as folder:
            data = pick_routing.read_regular(folder, name, core.ITEM_CAP)
    except state_folder.StateFolderError:
        data = None
    if data is None:
        return core.refuse("item_unreadable", f"the item cannot be read as a plain file of at most {core.ITEM_CAP} bytes: {path}")
    return data


# The cabinet's repository mapping


def read_repositories(cabinet: str) -> core.RepositoriesFile:
    """What is at `repositories.json` in the accepted cabinet: absent, a plain file's bytes, or unusable."""
    try:
        with state_folder.open_state(cabinet) as folder:
            kind = folder.kind(core.MAPPING_FILE)
            if kind == core.MISSING:
                return core.RepositoriesFile(core.ABSENT, None)
            data = pick_routing.read_regular(folder, core.MAPPING_FILE, core.MAPPING_CAP) if kind == "other" else None
    except state_folder.StateFolderError:
        data = None
    if data is None:
        return core.RepositoriesFile(core.UNUSABLE, None)
    return core.RepositoriesFile(core.PRESENT, data)


def _repositories(cabinet: str) -> core.Repositories | core.Refusal:
    judged = core.parse_repositories(read_repositories(cabinet))
    if isinstance(judged, core.Refusal):
        return judged
    found = {name: look_at_checkout(path, False) for name, path in judged.entries}
    return core.check_repositories(judged, found)


# The reach plans


def _plans(core_item: core.Judged, item_root: str, worked_on: tuple[str, ...], protected: tuple[str, ...], routing):
    """One reach plan for each script a used role runs, one with no script for the codex roles, or the first refusal."""
    support, may_see = core.reach_declarations(core_item.document)
    declarations = reach_core.declared_paths(support, may_see)
    plans = []
    for script in core.scripts_to_plan(routing, core_item.roles):
        facts = pick_reach.reach_path_facts(item_root, declarations, script)
        plan = reach_core.plan_reach(item_root, worked_on, protected, support, list(may_see), script, facts)
        if isinstance(plan, reach_core.Refusal):
            return plan
        plans.append(plan)
    return tuple(plans)


# The parent of a fix item


def _from_parent(item: core.Judged, environ: Mapping[str, str], treadle: str) -> tuple[core.Judged, Ledger] | core.Refusal:
    """A fix item held to the ledger: the settings and their location, a ledger that is there already, the item against
    the parent's stored fix item and outcome, and the chain's checks. Nothing is written."""
    settings = _locate(environ, (), treadle)
    if isinstance(settings.read, ledger_core.Refusal):
        return core.as_refusal(settings.read)
    if isinstance(settings.located, core.Refusal):
        return settings.located
    if isinstance(settings.max_fixes, ledger_core.Refusal):
        return core.as_refusal(settings.max_fixes)
    try:
        book = Ledger.open_existing(Settings.from_environment(environ), checkout=Path(treadle))
    except SettingsRefused as error:
        return _refusal_of(error)
    parent = fix_core.parent_pick(item.document)
    if isinstance(parent, fix_core.Refusal):
        return core.as_refusal(parent)
    refused = fix_core.check_released(item.document, parent, book.fix_item(parent), book.outcome_text(parent))
    if refused is not None:
        return core.as_refusal(refused)
    chain, seen, pick = [], set(), parent
    while pick is not None:
        step = fix_core.ancestor(pick, seen, book.item(pick), book.outcome(pick))
        if isinstance(step, fix_core.Refusal):
            return core.as_refusal(step)
        seen.add(pick)
        chain.append(step[0])
        pick = step[1]
    resolved = fix_core.resolve_checks(item.document, item.sha256, chain)
    if isinstance(resolved, fix_core.Refusal):
        return core.as_refusal(resolved)
    judged = core.on_chain(item, book.lines(parent)[0]["repository"], resolved.document, resolved.origins)
    return judged if isinstance(judged, core.Refusal) else (judged, book)


# The admission


def _refusal_of(error: SettingsRefused) -> core.Refusal:
    return core.refuse(error.code or "ledger_refused", str(error))


def _locate(environ: Mapping[str, str], worked_on: tuple[str, ...], checkout: str) -> core.SettingsFacts:
    read = ledger_core.read_settings(environ)
    if isinstance(read, ledger_core.Refusal):
        return core.SettingsFacts(read, None)
    try:
        ledger_real, state_real = check_locations(Settings.from_environment(environ), worked_on=[Path(root) for root in worked_on], checkout=Path(checkout))
    except SettingsRefused as error:
        return core.SettingsFacts(read, _refusal_of(error))
    return core.SettingsFacts(read, core.Located(str(ledger_real), str(state_real)), inflight_core.read_max_fixes(environ))


def admit_pick(argv: list[str], environ: Mapping[str, str]) -> Admitted | core.Refusal:
    """Admit the pick named by `argv` (`["pick", item file]`) under the settings in `environ`, or return the refusal."""
    return admit_at(argv, environ, treadle_checkout())


def admit_at(argv: list[str], environ: Mapping[str, str], treadle: str) -> Admitted | core.Refusal:
    """`admit_pick` for a Treadle checkout given by its path, so a test can stand one in."""
    path = core.check_argv(argv)
    if isinstance(path, core.Refusal):
        return path
    item_real = str(state_folder.real_path(path))
    item_root = item_real.rpartition("/")[0] or "/"
    item = core.judge_item(_item_read(path))
    if isinstance(item, core.Refusal):
        return item
    opened = None
    if item.admitted.source is None:  # a fix item
        found = _from_parent(item, environ, treadle)
        if isinstance(found, core.Refusal):
            return found
        item, opened = found
    shuttle_setting = environ.get(core.SHUTTLE_SETTING)
    own_facts = look_at_checkout(treadle, False)
    shuttle_facts = look_at_checkout(shuttle_setting, True)
    cabinet_setting = environ.get(routing_core.CABINET_SETTING)
    forbidden = core.cabinet_forbidden(treadle, shuttle_setting, ())
    cabinet = pick_routing.load_cabinet(cabinet_setting, forbidden, item.roles)
    repositories = None
    worked_on = tuple(  # a fixture's folder needs neither the cabinet nor the mapping
        str(state_folder.real_path(root)) for root in core.worked_on_candidates(item.admitted.source, core.Repositories(()), item_root)
    )
    if not isinstance(cabinet, routing_core.Refusal):
        repositories = _repositories(cabinet.path)
        if isinstance(repositories, core.Repositories):
            worked_on = tuple(
                str(state_folder.real_path(root)) for root in core.worked_on_candidates(item.admitted.source, repositories, item_root)
            )
            again = routing_core.check_cabinet_location(
                cabinet_setting, cabinet.path, True, core.cabinet_forbidden(treadle, shuttle_setting, worked_on)
            )
            if again is not None:
                cabinet = again
    settings = _locate(environ, worked_on, treadle)
    if isinstance(settings.located, core.Located) and not isinstance(cabinet, (routing_core.Refusal, core.Refusal)):
        cabinet = core.cabinet_apart(settings.located, cabinet.path) or cabinet
    reach = None
    if (
        isinstance(settings.located, core.Located)
        and not isinstance(cabinet, (routing_core.Refusal, core.Refusal))
    ):
        protected = core.protected_roots(settings.located, cabinet.path, own_facts.real, shuttle_facts.real)
        reach = _plans(item, item_root, worked_on, protected, cabinet.routing)
    roots = core.RootFacts(own_facts, shuttle_facts, shuttle_setting, repositories)
    result = core.check_admission(argv, settings, item, roots, cabinet, reach, item_root, worked_on)
    if isinstance(result, core.Refusal):
        return result
    if opened is None:  # a first item may make the ledger; a fix item's is open already and its location was checked
        try:
            opened = Ledger.open(Settings.from_environment(environ), worked_on=[Path(root) for root in worked_on], checkout=Path(treadle))
        except SettingsRefused as error:
            return _refusal_of(error)
    return Admitted(result, opened, Path(result.located.state_path))


def _item_read(path: str) -> core.ItemRead | core.Refusal:
    data = read_item(path)
    if isinstance(data, core.Refusal):
        return data
    return core.ItemRead(data, schema.load_schema(core.ITEM_VERSION))


def start_admitted_pick(admitted: Admitted, pick_id: str) -> PickSession:
    """Start the pick under `pick_id`: one call of `start_pick`, which takes the line's lock and commits the start."""
    values = admitted.values
    return start_pick(
        admitted.ledger,
        admitted.state,
        pick_id,
        values.item.item_id,
        values.item.source.repository,
        values.item.line_of_work,
        dict(values.document),
        max_fixes=values.max_fixes,
    )
