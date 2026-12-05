# Coding standards (Treadle)

Read `CODING_STANDARDS_SHARED.md` first. This file adds Treadle's own rules; where the two disagree, the shared file wins.

## Design

- **Layout.** A decision goes in `treadle/core/` and an effect in `treadle/shell/`. Only `treadle/__init__.py` and `treadle/__main__.py` sit at the package root; `__main__` is the command line and is not checked. The core is held free of effects by the shared check `tests/by_value/test_the_core_has_no_effects.py`, with Treadle's data in `tests/by_value/core_check_data.json` (the repository root, the core folder, the core modules the walk must find, and what a core module may use). The core folder holds only Python modules, folders named as Python names and their caches: a link, an extension module or any other file there fails the check. A name is added to that data file only after asking the question the check's docstring poses.
- **Handed-in objects.** The shell hands the core values and plans, never an object that reaches the world (a `Path`, a callable that runs a command, a hook). The check cannot see this; the reviewer looks for a core function that calls a method on a handed-in object whose result depends on the world, or that hands such an object on.

## Tests

- **The caller's environment.** A test that starts a process passes it `env=`, built from the caller's environment only with `treadle.core.ledger.git_environment(os.environ, os.devnull)`, which drops the caller's `GIT_` variables. `tests/by_value/test_no_test_passes_the_callers_environment.py` fails on a file under `tests/by_value/` that does otherwise.
