# Checking a change and rehearsing a pick

[Back to Treadle](../README.md)

[Checking a change](#checking-a-change) · [Rehearsal against Shuttle](#rehearsal-against-shuttle)

## Checking a change

Run `./checks/all.sh` before handing a change off. It is the one command, takes no arguments and runs from anywhere. It stops at the first failing stage and ends with `check: passed` or `check: failed: <stage>`. Its stages, each under a file-size limit, an address-space limit and a time budget:

- `imports`: every module under `treadle/` imports, and every import written inside a function resolves.
- `core`: the core has no effects (the shared check `tests/by_value/test_the_core_has_no_effects.py`, with Treadle's data in `tests/by_value/core_check_data.json`).
- `tests`: the whole suite, `python3 -m unittest discover -s tests/by_value`.
- `tests on X.Y`: the whole suite again for each other version in `checks/python-versions`.

Every listed version must be installed: `pythonX.Y` on `PATH`, or one that `uv python find` finds (`uv python install X.Y`). A missing one ends the check with exit 2 before any stage. `PYTHON` names the interpreter for the first pass.

Exit 0 means it passed, 1 that a stage failed, 2 that it could not run. The hosted job (`.github/workflows/check.yml`) runs the same file for every pull request, in one job per listed version, each running only its own (`TREADLE_CHECK_ONE_PYTHON=1`).

A test that starts a process passes it `env=`, built from the caller's environment only with `treadle.core.ledger.git_environment(os.environ, os.devnull)` (also named in `treadle.core.place`), which drops the caller's `GIT_` variables. `tests/by_value/test_no_test_passes_the_callers_environment.py` fails on a file under `tests/by_value/` that does otherwise; its header says what it does not follow.

The commit hooks in `.githooks/` are switched on once per clone, with two lines:

```
git config core.hooksPath .githooks
git config treadle.privateScan <path to the private-text scan>
```

They refuse a commit (a merge commit included, through `pre-merge-commit`) when `user.email` is not a GitHub no-reply address or the commit's author or committer differs from it, when the scan fails on the staged content of an added, copied, modified, renamed or type-changed file or symlink (read from the index), or when it fails on the commit message. Of the staged entries only a deletion, which has no new content, passes without a scan. A staged file that cannot be read is refused, and so are a staged object that is not a blob, a staged submodule, which is not scanned, and any status, mode or blob id the hook has no rule for (an unmerged entry, for one). The scan refuses binary and non-UTF-8 content, so a staged file of that kind is refused. With `treadle.privateScan` unset, or not an executable file, every commit is refused. The hooks do not cover `git commit --no-verify`, nor commits made by rebase or cherry-pick, which run no `pre-commit` hook for the commits they make.

## Rehearsal against Shuttle

The other pick tests use a stand-in for Shuttle. `tests/by_value/test_pick_shuttle_rehearsal_live.py` runs two whole picks, one with a command step and one with a role step, through a real Shuttle checkout's command driver, with scripts playing the builder and the judge. It starts short-lived systemd user scopes and no model. It is opt-in:

```
SHUTTLE_CHECKOUT=<absolute path of a Shuttle checkout> python3 -B -m unittest discover -s tests/by_value -p 'test_pick_shuttle_rehearsal_*.py' -v
```

The checkout must be at its root, with no link in the path, and clean by the pick command's own admission rule ([Admitting a pick](picks.md#admitting-a-pick)): an ignored file such as a linter's cache below a source folder refuses it, so a fresh clone is the simple way. Its `contract/` must equal the pinned copy in `tests/data/shuttle-contract/`.

The host needs git, `systemd-run`, `systemctl`, `bwrap`, a systemd user manager reachable through `XDG_RUNTIME_DIR`, and the tests run by an interpreter under `/usr`. With `SHUTTLE_CHECKOUT` set, a wrong checkout or a missing need fails the live tests, naming it, except an interpreter outside `/usr`, which skips them.

With `SHUTTLE_CHECKOUT` unset or empty the live tests skip, as does the test that compares the pinned copy with a checkout. The offline cases still run and the skips count in `Ran N`, so the check passes; the hosted job runs this way. With it set, `./checks/all.sh` runs the live tests in each pass whose interpreter is under `/usr`.
