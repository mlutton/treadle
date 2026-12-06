"""Working clones and places on disk: the effects of the decisions in `treadle.core.place`.

This module runs git (isolated from the caller's global config and hooks) and reports. Everything it
does under the state folder (open, make, list, remove) goes through `treadle.shell.state_folder`; it
decides nothing the core could decide.
"""

import os
import subprocess
import tempfile
from collections.abc import Collection, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from treadle.core import pick_places
from treadle.core import place as core
from treadle.shell import state_folder


class PlaceError(Exception):
    """A decision refused, or an effect failed. `refusal` is the core's own account of why."""

    def __init__(self, refusal: core.Refusal):
        super().__init__(refusal.message)
        self.refusal = refusal


def _ok(result):
    if isinstance(result, core.Refusal):
        raise PlaceError(result)
    return result


@contextmanager
def _place_errors(folder: str = core.PLACES):
    """The state folder's refusals, as this module's own error. `folder` is the one being opened: places or clones."""
    try:
        yield
    except state_folder.StateFolderError as error:
        raise PlaceError(core.refusal_for(error.refusal, folder)) from error


def _git(cwd: str | Path, *args: str, extra: Mapping[str, str] | None = None, stdin: str | None = None, quiet: bool = False) -> str:
    """The one place git is run. The caller's GIT_ variables, global config and hooks are dropped."""
    env = core.git_environment(os.environ, os.devnull)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.update(extra or {})
    try:
        done = subprocess.run(
            ["git", *core.GIT_OPTIONS, *args],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL if stdin is None else None,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as error:  # git is not there, or cwd is
        raise PlaceError(core.git_failure(args[0], str(error))) from error
    if done.returncode != 0:
        raise PlaceError(core.git_failure(args[0], done.stderr))
    if quiet and done.stderr.strip():  # a command that answers on stdout and warns on stderr did not fully answer
        raise PlaceError(core.git_failure(args[0], done.stderr))
    return done.stdout.strip()


def _git_succeeds(cwd: str | Path, *args: str) -> bool:
    try:
        _git(cwd, *args)
    except PlaceError:
        return False
    return True


# Working clones


def ensure_clone(state: Path, repository: str) -> Path:
    """The bare working clone for a repository form, made empty if it is new."""
    relative = _ok(core.clone_folder(repository))
    with _place_errors(core.CLONES):
        with state_folder.open_state(state) as root:
            *parents, name = relative.split("/")
            with root.descend_path("/".join(parents)) as parent:
                made = parent.make_child(name)  # a link or a file in the way is refused
                clone = parent.place(name)
    if made:
        _git(clone, *core.init_clone_args())  # safe to repeat if another process got here too
    return clone


def has_commit(clone: Path, commit: str) -> bool:
    _ok(core.check_commit(commit))
    try:
        _git(clone, "cat-file", "-e", f"{commit}^{{commit}}")
    except PlaceError:
        return False
    return True


def snapshot_fixture(state: Path, clone: Path, fixture: Path) -> str:
    """Commit a fixture folder's files into its clone, with fixed dates, and return the commit.

    The same files always give the same commit. The commit is kept under a reference named by
    its own id. The fixture is read in place, never changed.
    """
    fixture = state_folder.real_path(fixture)
    state = state_folder.real_path(state)
    with _place_errors(core.CLONES):
        relative = _ok(core.relative_to(str(state), str(clone)))
        # reached from the open state folder, so its device and mount are the reference and no link is followed
        with state_folder.open_state(state) as root, root.descend_path(relative, make=False) as held:
            scratch = held.make_scratch("index-")  # its own name: runs do not share an index
            try:
                env = {
                    **core.FIXTURE_ENVIRONMENT,
                    "GIT_INDEX_FILE": str(held.place(scratch) / "index"),
                    "GIT_WORK_TREE": str(fixture),
                }
                _git(clone, "-c", "core.bare=false", "add", "--force", "--all", extra=env)
                tree = _git(clone, "write-tree", extra=env)
                commit = _git(clone, "commit-tree", tree, "-m", core.FIXTURE_MESSAGE, extra=env)
            finally:
                held.remove(scratch)
    _git(clone, "update-ref", _ok(core.start_reference(commit)), commit)
    return commit


# Places


def make_place(state: Path, clone: Path, place_id: str, commit: str) -> Path:
    """A fresh place: init, then fetch the one commit from the clone, then check it out.

    The place shows no reference, and no commit that is not an ancestor of this one.
    """
    clone = state_folder.real_path(clone)
    _ok(core.check_place_id(place_id))
    with _open_places(state) as places:  # made if missing, never a link
        folder = places.place(place_id)
        commands = _ok(core.place_commands(str(clone), commit))
        with _place_errors():
            places.make(place_id)  # fails if the place exists: a place is never reused
    try:
        for command in commands:
            _git(folder, *command)
        _git(folder, *core.checkout_args(commit))
        _ok(core.check_head(_git(folder, "rev-parse", "HEAD"), commit))
    except BaseException:
        try:
            remove_place(state, place_id)
        except (PlaceError, OSError):
            pass  # the first failure is the one to report
        raise
    return folder


def first_place(state: Path, place_id: str, place: Mapping, items: Path, outcome_repository: str | None = None, remote: str | None = None) -> tuple[Path, str]:
    """The first place of a pick, from an item's `place`. Returns the place and its commit.

    A fixture is read from `items / path` and committed into its own clone. A repository's
    commit is fetched into its clone from `remote` (the repository's own remote when not given)
    if the clone does not hold it. An earlier outcome's closing commit must already be in the clone.
    """
    items = state_folder.real_path(items)
    source = _ok(core.source_of(place, outcome_repository))
    clone = ensure_clone(state, source.repository)
    if source.fixture is not None:
        fixture, kinds = items, []
        for segment in source.fixture.split("/"):  # a link at any segment is refused, not only the last
            fixture = fixture / segment
            with _place_errors():
                kinds.append(state_folder.kind_of(fixture))
            if kinds[-1] != "folder":
                break
        refusal = pick_places.check_fixture_segments(kinds)
        if refusal:
            raise PlaceError(refusal)
        commit = snapshot_fixture(state, clone, fixture)
    else:
        commit = source.commit
        if not has_commit(clone, commit):
            if "outcome" in place and place["outcome"] is not None:
                raise PlaceError(core.refuse(core.MISMATCH, "closing_commit_missing", f"the clone does not hold {commit}"))
            _git(clone, "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--", remote or _ok(core.remote_for(source.repository)), f"{commit}:{_ok(core.start_reference(commit))}")
            _ok(core.check_head(_git(clone, "rev-parse", "--verify", f"{core.START_REFERENCE}{commit}^{{commit}}"), commit))
    return make_place(state, clone, place_id, commit), commit


def place_object_check(state: Path, place_id: str, commit: str) -> str:
    """Git's one-line answer (`<id> missing`, or `<id> <type> <size>`) to whether the run's place holds the commit.

    A missing object is an answer and exits 0; git that fails (not started, no repository, an unreadable
    store) raises PlaceError, so a fault in the place is never read as a missing object.
    """
    _ok(core.check_place_id(place_id))
    _ok(core.check_commit(commit))
    with _open_places(state) as places:  # places must be a real folder, not a link
        folder = places.place(place_id)
    # GIT_DIR: the place's own repository or nothing, never a parent folder's; quiet: an unreadable or corrupt object is no answer
    return _git(folder, "cat-file", "--batch-check", stdin=f"{commit}\n", extra={"GIT_DIR": ".git"}, quiet=True)


def keep_closing(state: Path, repository: str, place_id: str, run_id: str, closing: str) -> str:
    """After a run: fetch the closing commit the record names into the clone under Treadle's own reference.

    It is fetched by its id, from the place, whether or not Shuttle left a reference there. The
    reference is then read back and must lead to that commit; if not, nothing goes on. Returns the
    reference's name.
    """
    clone = ensure_clone(state, repository)
    _ok(core.check_place_id(place_id))
    with _open_places(state) as places:  # places must be a real folder, not a link
        place = places.place(place_id)
    args = _ok(core.fetch_closing_args(str(place), run_id, closing))
    reference = _ok(core.run_reference(run_id))
    existing = _git(clone, "for-each-ref", "--format=%(objectname)", reference) or None
    _ok(core.check_reference_unused(existing, closing, reference))
    _git(clone, *args)
    try:
        _ok(core.check_head(_git(clone, "rev-parse", "--verify", f"{reference}^{{commit}}"), closing))
    except PlaceError:
        if existing is None:  # the reference was made by this keep; one that was already there stays
            _git_succeeds(clone, "update-ref", "-d", reference)
        raise
    return reference


def next_place(state: Path, repository: str, place_id: str, closing: str) -> Path:
    """The place for the next run: init and a fetch of the closing commit, from the clone."""
    clone = ensure_clone(state, repository)
    if not has_commit(clone, closing):
        raise PlaceError(core.refuse(core.MISMATCH, "closing_commit_missing", f"the clone does not hold {closing}"))
    return make_place(state, clone, place_id, closing)


# Removal


def _open_places(state: Path) -> state_folder.Folder:
    """The state folder's `places/` folder (made if missing) as an open folder; never a link."""
    with _place_errors():
        with state_folder.open_state(state) as root:
            return root.descend(core.PLACES)


def _remove_in(places: state_folder.Folder, name: str) -> None:
    """Remove one named entry of the open places folder; any failure is a PlaceError."""
    _ok(core.check_place_id(name))
    with _place_errors():
        places.remove(name)


def remove_place(state: Path, place_id: str) -> None:
    """Remove one place. It stays inside `places/`, and a link is unlinked, never followed."""
    with _open_places(state) as places:
        _remove_in(places, place_id)


@dataclass(frozen=True)
class SweepReport:
    removed: tuple[str, ...]
    left: tuple[str, ...]  # kept alive, or not a name Treadle gives a place
    failed: tuple[tuple[str, str], ...]  # (name, why): one stuck place does not stop the others


def sweep(state: Path, keep: Collection[str]) -> SweepReport:
    """Remove every place not named in `keep`. The caller passes every live place, of every line of work.

    Which places belong to which pick is for the pick command to tie; this removes what it is not told to keep.
    """
    with _open_places(state) as places:
        with _place_errors():
            entries = places.entries()
        plan = core.plan_sweep(entries, keep)
        removed, failed = [], []
        for removal in plan.remove:
            try:
                _remove_in(places, removal.name)
                removed.append(removal.name)
            except PlaceError as error:
                failed.append((removal.name, error.refusal.message))
        return SweepReport(tuple(removed), plan.left, tuple(failed))


# The first command: a place from an item's fixture


def make_fixture_place(fixture: Path, folder: Path) -> str:
    """Make a place at `folder` from a fixture folder and return its base commit (the `place` command).

    If a step fails after `folder` was made, it is removed through the helper; if the helper cannot, it is
    left, and the first failure is the one raised.
    """
    with _place_errors():
        exists, is_folder = state_folder.kind_of(folder) != "missing", state_folder.kind_of(state_folder.real_path(fixture)) == "folder"
    if exists:
        raise FileExistsError(f"place already exists: {folder}")
    fixture = state_folder.real_path(fixture)
    if not is_folder:
        raise ValueError(f"fixture is not a folder: {fixture}")
    if state_folder.real_path(folder).is_relative_to(fixture):
        raise ValueError("place must be outside the fixture")
    with tempfile.TemporaryDirectory() as scratch:
        clone = state_folder.real_path(scratch) / "clone.git"  # real: its parts are opened without following a link
        clone.mkdir()
        _git(clone, *core.init_clone_args())
        commit = snapshot_fixture(state_folder.real_path(scratch), clone, fixture)
        folder.mkdir()
        try:
            for command in _ok(core.place_commands(str(clone), commit)):
                _git(folder, *command)
            _git(folder, *core.checkout_args(commit))
        except BaseException:
            try:
                with state_folder.open_state(folder.parent) as parent:
                    parent.remove(folder.name)
            except state_folder.StateFolderError:
                pass  # the first failure is the one to report
            raise
    return commit


def make_place_from_item(item_file: Path, folder: Path) -> str:
    """The `place` command: read an item/0 file, make its fixture's place, return the base commit."""
    from treadle.shell import schema

    item, problem = schema.load_document(item_file.read_bytes())
    if problem is None:
        problem = "\n".join(schema.judge(item, schema.load_schema("item")))
    if problem:
        raise ValueError(problem)
    return make_fixture_place(item_file.parent / item["place"]["fixture"], folder)
