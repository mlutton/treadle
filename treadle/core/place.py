"""What Treadle decides about working clones and places, as plain functions on values.

Nothing here touches the disk, git, a clock or the environment. A function is given values (a
repository form, a place's fields, what the shell saw) and returns a value, a `Refusal`, or the
arguments git is to be run with. The shell (`treadle.shell.place`) runs git, makes and removes
folders, and reports; it decides nothing that is decided here. A path is carried as text.

Layout of the state folder, which the ledger's settings name:

    clones/repo/<owner>/<name>.git      a bare working clone for `repo:<owner>/<name>`
    clones/fixture/<path>.git           a bare working clone for `fixture:<path>`
    places/<place id>                   one fresh place for one run

A place is made by `git init` and a fetch of one commit; never by cloning a working clone, so it
sees no reference and no commit of another pick. After a run the closing commit the record
names is fetched into the clone under `refs/treadle/run/<run id>`, by that commit's id and by no
other path, and the reference is checked to lead to that commit.
"""

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from treadle.core import ledger, state_folder

FORM, UNSAFE, MISMATCH, FAILED = "form", "unsafe", "mismatch", "failed"

CLONES = "clones"
PLACES = "places"
RUN_REFERENCE = "refs/treadle/run/"
START_REFERENCE = "refs/treadle/start/"

# Codes of the guard's two refusals, named here so a caller can tell them from a failure of git.
HEAD_DIFFERS = "head_is_not_closing_commit"
REFERENCE_REUSED = "run_id_reused"

PLACE_ID = re.compile(r"[a-z0-9-]{1,80}")
COMMIT = ledger.COMMIT

# A fixture has no history of its own: its first commit is made with these, so the same files
# always give the same commit.
FIXTURE_DATE = "2000-01-01T00:00:00Z"
FIXTURE_MESSAGE = "base"
FIXTURE_ENVIRONMENT = {
    "GIT_AUTHOR_DATE": FIXTURE_DATE,
    "GIT_COMMITTER_DATE": FIXTURE_DATE,
}
# What git is run with beyond the ledger's options: no rewriting of files, and protocol version 2,
# which is what lets a commit that hangs off no reference be fetched by its id.
GIT_OPTIONS = (
    *ledger.GIT_OPTIONS,
    "-c", "core.autocrlf=false",
    "-c", "core.fileMode=true",
    "-c", "core.symlinks=true",
    "-c", "protocol.version=2",
)


git_environment = ledger.git_environment  # the caller's GIT_ variables dropped, git's own config off


Refusal = state_folder.Refusal  # one refusal type for the state folder and for places

def refuse(kind: str, code: str, message: str) -> Refusal:
    return Refusal(kind, code, ledger.one_line(message))


# Names and forms


def check_commit(commit: object) -> Refusal | None:
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        return refuse(FORM, "bad_commit", f"a commit must be 40 lower-case hex characters: {commit!r}")
    return None


def check_place_id(place_id: object) -> Refusal | None:
    if not isinstance(place_id, str) or not PLACE_ID.fullmatch(place_id):
        return refuse(FORM, "bad_place_id", f"a place id must be 1 to 80 characters of a-z, 0-9 and -: {place_id!r}")
    return None


def clone_folder(repository: object) -> str | Refusal:
    """The bare clone's folder under the state folder, for a repository in its fixed form."""
    refusal = ledger.check_form("repository", repository)
    if refusal:
        return refuse(FORM, refusal.code, refusal.message)
    kind, _, rest = str(repository).partition(":")
    return f"{CLONES}/{'repo' if kind == 'repo' else 'fixture'}/{rest}.git"


def remote_for(repository: object) -> str | Refusal:
    """Where a `repo:` form is fetched from. A fixture has no remote: its files are the source."""
    refusal = ledger.check_form("repository", repository)
    if refusal:
        return refuse(FORM, refusal.code, refusal.message)
    kind, _, rest = str(repository).partition(":")
    if kind != "repo":
        return refuse(FORM, "no_remote", f"{repository} has no remote")
    return f"https://github.com/{rest}.git"


def place_folder(place_id: object) -> str | Refusal:
    return check_place_id(place_id) or f"{PLACES}/{place_id}"


def run_reference(run_id: object) -> str | Refusal:
    """The reference Treadle keeps a run's closing commit under. The id is a checked form, never prose."""
    return check_place_id(run_id) or f"{RUN_REFERENCE}{run_id}"


def start_reference(commit: object) -> str | Refusal:
    """The reference that keeps a fixture's first commit in its clone, named by the commit's id."""
    return check_commit(commit) or f"{START_REFERENCE}{commit}"


# What a place is made from


@dataclass(frozen=True)
class Source:
    """Where a first place comes from. `repository` is the clone's form; `fixture` is set for a fixture."""

    repository: str
    commit: str | None  # None for a fixture: its commit is made from its files
    fixture: str | None = None


def source_of(place: Mapping, outcome_repository: str | None = None) -> Source | Refusal:
    """Read an item's `place`: exactly one of a fixture, a repository with a commit, an earlier outcome.

    An earlier outcome names a closing commit but no repository; the caller gives the repository of
    the line of work as `outcome_repository`.
    """
    if not isinstance(place, Mapping):
        return refuse(FORM, "bad_place", "place must be an object")
    given = [name for name in ("fixture", "repository", "outcome") if place.get(name) is not None]
    if len(given) != 1:
        return refuse(FORM, "bad_place", f"place must give exactly one of fixture, repository and outcome; it gives {given or 'none'}")
    name = given[0]
    if name == "fixture":
        form = f"fixture:{place['fixture']}"
        refusal = ledger.check_form("repository", form)
        return refuse(FORM, refusal.code, refusal.message) if refusal else Source(form, None, str(place["fixture"]))
    if name == "repository":
        value = place["repository"]
        if not isinstance(value, Mapping):
            return refuse(FORM, "bad_place", "place.repository must be an object")
        refusal = ledger.check_form("repository", value.get("name")) or check_commit(value.get("commit"))
        if refusal:
            return refuse(FORM, refusal.code, refusal.message)
        return Source(value["name"], value["commit"])
    value = place["outcome"]
    if not isinstance(value, Mapping):
        return refuse(FORM, "bad_place", "place.outcome must be an object")
    refusal = check_commit(value.get("closing_commit")) or (
        ledger.check_form("repository", outcome_repository) if outcome_repository is not None else
        refuse(FORM, "no_repository", "an earlier outcome needs the repository of its line of work")
    )
    if refusal:
        return refuse(FORM, refusal.code, refusal.message)
    return Source(str(outcome_repository), value["closing_commit"])


# The git commands


def init_args() -> tuple[str, ...]:
    return ("init", "--quiet", "--template=", "--object-format=sha1", "--initial-branch=main")


def init_clone_args() -> tuple[str, ...]:
    return ("init", "--quiet", "--bare", "--template=", "--object-format=sha1", "--initial-branch=main")


def place_commands(clone: str, commit: str) -> tuple[tuple[str, ...], ...] | Refusal:
    """The git commands, run inside a new folder, that make a place from one commit of a clone."""
    refusal = check_commit(commit)
    if refusal:
        return refusal
    return (
        init_args(),
        ("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--", clone, commit),
    )


def checkout_args(commit: str) -> tuple[str, ...]:
    return ("checkout", "--quiet", "--detach", commit)


def fetch_closing_args(place: str, run_id: str, closing: str) -> tuple[str, ...] | Refusal:
    """Run in the clone: fetch the closing commit, by its id, from the place into Treadle's reference."""
    reference = run_reference(run_id)
    if isinstance(reference, Refusal):
        return reference
    refusal = check_commit(closing)
    if refusal:
        return refusal
    return ("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--", place, f"{closing}:{reference}")


def check_head(head: str | None, closing: str) -> Refusal | None:
    """The guard: what the reference (or a place's head) leads to must be the closing commit."""
    if head != closing:
        return refuse(
            MISMATCH,
            HEAD_DIFFERS,
            f"the head is {head!r}, not the closing commit {closing}",
        )
    return None


def git_failure(command: str, stderr: str) -> Refusal:
    return refuse(FAILED, "git_failed", f"git {command} failed: {stderr.strip()}")


# Removal


Removal = state_folder.Removal


def plan_removal(name: object, kind: str) -> Removal | Refusal:
    """Remove one entry of the places folder, by a checked name.

    `kind` is what the shell saw, without following a link, relative to the open places folder:
    folder, link, other or missing. A link is removed as a link; what it points at is never touched.
    """
    refusal = check_place_id(name)
    if refusal:
        return refusal
    return state_folder.plan_removal(name, kind)


parse_mount_id = state_folder.parse_mount_id  # decided with the state folder's removal
plan_entry = state_folder.plan_entry
relative_to = state_folder.relative_to


def refusal_for(refusal: Refusal, folder: str) -> Refusal:
    """A state-folder refusal, as the place module reports it: a folder that could not be opened names which one.

    `folder` is `places` or `clones`; its code becomes `cannot_open_places` or `cannot_open_clones`.
    """
    if refusal.code == "cannot_open":
        return Refusal(refusal.kind, f"cannot_open_{folder}", refusal.message)
    return refusal


def check_reference_unused(existing: str | None, closing: str, reference: str) -> Refusal | None:
    """A run id is used once, but a keep that crashed after its fetch may be repeated.

    `existing` is what the reference leads to now, or None when it does not exist. It is accepted
    only if it already leads to exactly the closing commit; any other commit is refused.
    """
    if existing is None or existing == closing:
        return None
    return refuse(MISMATCH, REFERENCE_REUSED, f"{reference} already leads to {existing}; a run id is used once")


@dataclass(frozen=True)
class Sweep:
    remove: tuple[Removal, ...]
    left: tuple[str, ...]  # named alive by the caller, or not a name Treadle gives a place


def plan_sweep(entries: Iterable[tuple[str, str]], keep: Collection[str]) -> Sweep:
    """Which entries of the places folder to remove: every one not in `keep`.

    `keep` is every live place, all lines of work; the caller must give it. `entries` are
    (name, kind). A name that is not in the form Treadle gives a place is left alone and reported.
    """
    remove, left = [], []
    for name, kind in sorted(entries):
        if name in keep or check_place_id(name):
            left.append(name)
            continue
        plan = plan_removal(name, kind)
        if isinstance(plan, Refusal):
            left.append(name)
        else:
            remove.append(plan)
    return Sweep(tuple(remove), tuple(left))
