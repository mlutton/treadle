# treadle

One item in, one pick, one outcome out.

An item is a written piece of work: what is asked, the place it is done in, the
steps, and the checks. A pick does the item once and writes an outcome that keeps
what was observed apart from what was claimed. Treadle is a caller of
Shuttle: it hands each step to Shuttle and
reads what comes back. One trip through Treadle for one item is called a pick.
A pick has many runs, each one call to Shuttle: for the starting facts, the
steps, the checks and the judge. [`GLOSSARY.md`](GLOSSARY.md) defines Treadle's
words.

This is early. Nothing here is stable: the shapes of an item and of an outcome
are at version 1 and may change.

## What is here

- `treadle/data/item-1.json` and `treadle/data/outcome-1.json`: the two shapes at version 1, held as data. A step is a command or a role's work; a place is exactly one of a fixture, a repository with a starting commit, or an earlier outcome. `item.json` and `outcome.json` are version 0, kept for the code that still reads them.
- `treadle/core/shapes.py`: which version judges a document (by its `schema` field; the latest when it says nothing known).
- `treadle/core/schema.py` and `treadle/shell/schema.py`: the one parser that reads those files and judges a document against one. The core reads a document's bytes and judges it, on values; the shell reads a shape's data file.
- `treadle/core/commands.py` and `treadle/shell/commands.py`: the `{support}` placeholder in an item's commands. The core replaces it; the shell makes the path absolute.
- `treadle/core/shuttle.py` and `treadle/shell/shuttle.py`: the one place that builds Shuttle requests and reads Shuttle's records. The core decides, as plain functions on values: what a request holds (for the command driver or the codex driver, a codex request always with the network off), how long to wait for a call (a codex role run gets 60 seconds more, for the closing call Shuttle makes), what a record and the files it keeps must be, and every refusal. It reads record version 14 and writes input version 2. A role or judge request carries the shape of the statement expected; a record whose shape hash is not that of the shape sent is refused. It raises one error, `RecordRefused`, with a `kind`, for a record that is missing, not JSON, of an unknown version, of the wrong shape or of another statement shape, or a kept file that is unusable or whose hash is not the record's. `tests/data/shuttle-contract/` is a copy of Shuttle's published contract that the tests hold the module to, and `tests/data/shuttle/make_records.py` makes the saved records again. The shell carries out the effects: it writes the request, starts Shuttle, stops it past the cap (a request to stop first, then force) and reads each file once.
- `treadle/core/pick_routing.py` and `treadle/shell/pick_routing.py`: the cabinet (`TREADLE_CABINET`: `routing.json`, `roles/<role>/`, `models/<model>/`) and what each role is routed to. The core decides, on values: whether the cabinet's place is allowed (absolute, readable, no link in its path, not overlapping a worked-on repository, Treadle's checkout or Shuttle's), whether `routing.json` is exactly version 1 with a `roles` object of entries (`adapter` `stand-in` with `script`, `vendor`, `model`, `effort`, `time_limit_seconds`; or `adapter` `codex` with `vendor`, `model`, `executor_model`, `effort`, `time_limit_seconds` and no script), what each entry starts, the reference files of a role (each regular file below `roles/<role>/` and `models/<model>/`, named from its cabinet-relative path without its final suffix, the parts joined by a dash, in the form `[a-z0-9-]{1,40}` with no two alike), the route and provenance of a role (the same for the judge and a builder), and the check of a reference's bytes before a role call. The shell reads the cabinet once without following a link and reads each reference again just before it is sent. A cabinet that is not admitted is a refusal with exit 3; a reference that changed after admission stops that role run with exit 4.
- `treadle/core/pick_judge.py`: the judge's statement and verdict, as plain functions on values. `judge_shape()` is the shape asked for (a word `verdict`: pass, fix, reshape, assumed or cannot_rule; `reasons`, a list of nonblank text that may be empty), `judge_instruction(item, checks)` the instruction (the ask, the cases, what is outside, and each check's observed exit code and verified output tail), and `judge_call` the call, routed like any role and not allowed to change the place. `read_judge(result, checks)` reads an accepted result into the verdict, the reasons and how the pick ends: the verdict is read from the `verdict` field and nothing else, and a pass over a check that was not met is ejected as `pass_over_failed_check`. The stand-in judge is `tests/data/pick-stand-ins/judge.py`: it takes the notice Shuttle appends (never the instruction) and a steering file beside it, and writes the steered statement.
- `treadle/core/pick_builder.py`: a role step's statement, as plain functions on values. `builder_shape()` is the shape asked for (a text `summary`; `evidence` and `remaining_work`, lists of text that may be empty), `builder_instruction(item)` the instruction (the ask, the cases, what is outside, and the item's additional context), and `builder_call` the call, with the step's time limit and allowed to change the place. The stand-in builder is `tests/data/pick-stand-ins/builder.py`, steered like the stand-in judge.
- `treadle/core/pick.py`: the pick's transitions, as one function on values. `next_action(item, progress, event)` says which call comes next (starting facts, steps, checks, then the judge once; a `Run` with its phase word, kind and run id), how the pick ends (an `End` with the ending, the pick's exit, `stopped_at`, `ejected_because` and the judge's reading) or that nothing ends and nothing is written (a `LocalFailure`, exit 4). The event is what the shell learned from one call: one optional local refusal, the seam's verdict and the standard output answer. The module's docstring lists the rows, first match wins. It touches no file and names no word of Shuttle's.
- `treadle/core/pick_inventory.py` and `treadle/shell/pick_inventory.py`: what a pick keeps of one Shuttle call. The guarded read (`run_pick_call`, `read_pick_record`) takes an optional expected standard output and compares it, as the kept file streams and before any trimming, with the expected UTF-8 bytes (`compare_stdout_block` on each block, `compare_stdout` for the answer from the record's state for the file: met, not met, or none asked); the answer needs the file's hash shown to be the record's, and standard error and the bounded combined tail are never part of it. The verdict also lists the files shown to be right (the request document read back as written, Shuttle's request record with its header identity and version, the outcome record once judged, each kept file by its hash), refused call or not. `inventory.json` (`{"files": [{"path", "sha256"}], "version": 1}`, sorted by path, paths relative to the pick's bulk folder) is made once in the run's bulk folder through `Folder.create_file` and read back; the ledger gets only `{path: <request id>/inventory.json, sha256}`. `settle` joins the guard's verdict, the comparison and the inventory's fate into the exit: 1 with the call's ending or `facts_not_met`, 4 when the call was not made or the inventory could not be kept, or none (the pick goes on).
- `treadle/core/place.py` and `treadle/shell/place.py`: working clones and places. In the state folder, `clones/` holds one bare clone per repository form (`repo:<owner>/<name>` or `fixture:<path>`) and `places/` one fresh place per run. A place is made by `git init` and a fetch of one commit, never by cloning a clone, so it shows no reference and no commit of another pick. After a run the closing commit the record names is fetched, by its id, into the clone under `refs/treadle/run/<run id>`, and the reference is checked to lead to that commit. A finished place is deleted, and places an abandoned pick left are swept; removal stays inside `places/` and never follows a link. The core decides (forms, folders, reference names, the guard, what to remove); the shell runs git and removes.
- `treadle/core/pick_reach.py` and `treadle/shell/pick_reach.py`: what a run may see beyond its place and references. An item's support folder and `may_see` folders are resolved under the item root; every component from the root through each folder must be a plain folder (no link, nothing missing or unreadable), none may overlap the ledger, state folder, cabinet, Treadle or Shuttle checkouts or a worked-on root in either direction, nor be or hold the box's own folders (`/tmp`, `/proc`, `/dev`) or the user's home or runtime folder, and the support folder must hold each stand-in role's script as a regular file directly inside it (a codex role has no script). The shell opens the root by its real path and each name below it without following a link, and reports kinds and identities; the core refuses at admission (exit 3) or, when the same facts read differently or cannot be read again before a run, refuses the run (exit 4). The extra visible list holds the support and `may_see` folders only, and is left out when empty.
- `treadle/core/state_folder.py` and `treadle/shell/state_folder.py`: the one way Treadle works under its state folder (`TREADLE_STATE`: `clones/`, `places/`, `locks/`). The core decides: whether a name is one plain entry name, whether a path stays inside the folder, what a found entry means, what a removal may enter, which lock failure means the lock is taken. The shell does the effects. The state folder's own path is made absolute once, with any link in it resolved; from there every part of it, and every folder below it, is opened without following a link, relative to the descriptor of the one above, and a folder on another device or mount than the state folder's is refused (so Treadle needs the mount id readable, from `/proc`, for every operation under the state folder, and refuses the operation when it is not; a deliberate separate mount for `clones/`, `places/` or `locks/` is refused too). Files are opened without following a link, and removal works on a descriptor, with a device and mount check, and unlinks a link as itself. Its operations raise a `StateFolderError` with a fixed `kind` and code and a one-line message; the one exception is making a name that is already there, which raises `FileExistsError` so a place id is never reused. Git still runs by path in clones and places. `tests/by_value/test_the_shell_leaves_the_state_folder_to_the_helper.py` reads every other shell module. A module may import only the modules on its list; `os`, `os.path`, `pathlib`, `shutil`, `tempfile`, `fcntl` and the built-in `open` need an entry for that module, with a reason (the entries, and the list of calls below, are data files in `tests/by_value/shell_guard_data/`, one JSON file for each shell module, named for it, such as `treadle.shell.ledger.json`; a new module's entries go in a new file of that name, and the test's docstring says what a file holds); an entry for a name its module does not import, or would not be refused anything without, fails the test. In every module, with an entry or not, each call that reaches the file system must be on an exact list, with a reason its path is not under the state folder (or saying that nothing yet holds it there). Path methods are judged by name on any receiver, so an ordinary `.open()`, `.replace()` or `.copy()` on something else needs a listed call too. It guards against plain and aliased use in shell code; it is not the boundary against a hostile path, which is the helper's own refusals at run time. Its header says what else it does not claim.
- `treadle/shell/pick_command.py` and `treadle/core/pick_loop.py`: the pick command ("The pick command", below) and its loop. The core decides what each call is made of, which refusal goes on, the exit of each way the command ends and the lines it prints; the shell carries the pick out, call by call, and commits it.
- A command that says whether a file has the shape:

```
python3 -m treadle validate item|outcome <file>
```

It prints `valid` and exits 0 when the file has the shape, prints one line per
problem and exits 1 when it does not, and exits 2 when the file cannot be read as JSON.

Python 3.12 or later, standard library only. The supported versions, 3.12, 3.13 and 3.14, are listed in `checks/python-versions`. Check:

```
./checks/all.sh
```

(The tests alone: `python3 -m unittest discover -s tests/by_value`.)

Make a fresh Git place from an item's fixture and print its base commit (the version 0 item; it makes the fixture's commit in a temporary clone, then the place by init and a fetch):

```
python3 -m treadle place <item file> <folder>
```

The destination folder must not exist. The example items and fixtures are in
`samples/`.

## The pick command

```
python3 -m treadle pick <item file>
```

It runs one pick of an item from its first call to its committed outcome. It
reads four settings from the environment: `TREADLE_LEDGER`, `TREADLE_STATE`,
`TREADLE_CABINET` and `TREADLE_SHUTTLE`; the cabinet may also hold
`repositories.json`, and `TREADLE_MAX_FIXES` may set the fix limit (see
"Ruling on a held line"). What each must be is under "Admitting a pick" below.

Exit codes:

- 0: the outcome is committed, the pick was judged a pass and the path was printed.
- 1: the outcome is committed, the pick ended any other way and the path was printed.
- 2: the arguments are wrong; nothing was started.
- 3: the pick was refused before it started: the item, a setting or another input is refused, or the line of work cannot be taken (it is open or held, a value for it is refused, or its lock cannot be set up).
- 4: a local failure: the command could not carry on or could not report. What was committed stays. It covers, among others, a failure of the ledger, the state folder or a place; a reference, a reach folder or Shuttle's checkout that changed after the pick started; a call to Shuttle that could not be made; an outcome that could not be committed; a stop signal; and an outcome that is committed but whose path could not be printed.

On standard output it prints one line, only for exit 0 and 1: the outcome file's
path relative to the ledger. On standard error, besides the one line that says
why it refused or failed, it prints `Abandoned pick: <pick id>` for each earlier
unfinished pick on the line that the start abandoned, and `Place left: <place id>
<reason>` for each place it did not remove. The reasons are `no_settlement`,
`removal_refused`, `uncertain_history` and `active_elsewhere`. A standard error
that cannot be written does not change the exit code.

SIGINT, SIGTERM and SIGHUP while the command's handlers are installed give exit
4, and a started Shuttle run is stopped. A SIGHUP that was already ignored when
the command started, as under `nohup`, stays ignored. Before
the handlers are installed, and after the earlier handlers are put back (even with the
outcome already committed), the signal ends the process itself.

A step done by a role is sent to Shuttle with the role's and its model's
reference files, an instruction made from the item, and the step's time limit;
the run may change the place. Its exit code alone says whether the step passed.
Its statement is kept as `claimed` and decides nothing about the step or a check.
A statement longer than 16384 characters as JSON text, or one with text that
cannot be written as UTF-8, is not copied into the outcome, which then says so
in a `not_copied` marker; the kept file holds it. The judge's statement is
treated the same way, and so is each of its reasons by itself, and a run's
`reason` and `reason_text` (these two also when blank). An outcome still over
the ledger's 524288 bytes has whole texts replaced by markers until it fits or
none is left to replace: first the judge's claim, then the other claims and
every `reason` and `reason_text`, largest first, last the judge's reasons as one
list. The verdict and the ending are never changed. Text from the item, the
cabinet or the routing file is not cut, so an outcome that is too big or
unwritable because of it is still refused at the write. A kept statement of more
than 1000000 bytes is refused as evidence, as for any run: the pick ends
`record_refused`. No step may name the role `judge`.

**A cabinet that routes a role to `codex` makes `pick` start a paid model.** The
command takes no argument for this: the item names a role, and that role's
routing entry in the cabinet says what runs it. `stand-in` runs a script of the
item's support folder through Shuttle's command driver. `codex` asks Shuttle for
its codex driver with `executor_model` and `effort`; `model` stays the name of
the cabinet's `models/<model>/` folder. `effort` is lower-case letters, and
`none` is passed to the tool like any other word. The judge may be routed to
`codex` too, and may not change the place either way. The outcome's `routed_to`
holds `vendor`, `model` and `effort`; the adapter and `executor_model` are
covered by `routing_entry_sha256`, and Shuttle's kept record holds what ran.
Commands (facts, command steps and checks) always run on the command driver. An
item whose command uses `{support}` while it names no support folder is refused
at admission, before any run.

A codex run cannot commit in its place. Shuttle makes the closing commit, which
Treadle keeps in its working clone as `refs/treadle/run/<run id>` and records as
`commit_after`. Nothing is pushed and no branch is made.

What Treadle does not control in a codex run:

- Shuttle copies the caller's Codex `config.toml` and login into the run area,
  where the model's commands run.
- The tool loads `AGENTS.md` from the place, and loads the skills, plugins and
  servers that `config.toml` names; it starts those servers itself, outside the
  sandbox that `network` off belongs to.
- `network` off is the tool's own sandbox setting; Shuttle's box does not cut
  the network.
- A later command check therefore runs code the model wrote with the host's
  network.

Treadle's tests use a stand-in Shuttle, so none of them shows Treadle reading a
record of a real codex run.

Limits for now: the route adapters are `stand-in` and `codex`. The item's `outside` text is advice written into
the instructions of role steps and of the judge; nothing checks it.

## Coding standards

Two files hold the rules for code. Read `CODING_STANDARDS_SHARED.md` first: it is the standards every repository shares, copied from one source and not edited here. `CODING_STANDARDS.md` holds Treadle's own rules; where the two disagree, the shared file wins. The core check described below is shared in the same way.

## Where a decision goes and where an effect goes

A decision goes in `treadle/core/`: a plain function on values that returns a value, a named refusal or a plan of effects, and touches no disk, git, process, lock, environment or clock. An effect goes in `treadle/shell/`: it carries a plan out, reports what happened and decides nothing the core could decide. Test every decision and refusal in the core on values, with no folder made and no process started; test effects in the shell on real disk, a few.

`tests/by_value/test_the_core_has_no_effects.py` holds the core to this by reading its source. It is the check shared by every repository, copied from one source and never edited here; its docstring states every rule it applies and what it does not claim. What is Treadle's own is its data file beside it, `tests/by_value/core_check_data.json`: the repository root as a path from that folder (`../..`), the core folder (`treadle/core`), the core modules the walk must find (the check refuses to run if one is missing), the one list of standard library modules and names a core module may use, the built-ins it may use, and the dunder and underscore exceptions with their reasons. A new import or name fails until it is added to that file, after asking the question the check's docstring poses. There is no list of exceptions for modules. The core folder may hold only Python modules, folders named as Python names and their caches: a link, an extension module or any other file under it fails the check.

What the check does not claim (the shared check's docstring says the same): it judges what a core module imports and names, not what its code does with an object it is handed. A core function given a `Path` that calls `path.read_text()`, or given a callable or hook that runs a command, passes. A reviewer looks for exactly that: a core function that calls a method on a handed-in object whose result depends on the world (the disk, a process, the clock, the environment, a lock), or that hands such an object on. The shell hands the core values and plans, never an object that reaches the world. The check does close the routes through the standard library, a core module's own imports, built-ins not on its list, imports below the top of a module or renamed, underscore and frame attributes, `match` class patterns and `treadle` chains that leave the core.

Every module is in the layout. Only `treadle/__init__.py` and `treadle/__main__.py` sit at the package root; `__main__` is the command line and is not checked.

## The ledger

`treadle/shell/ledger.py` is the one way Treadle writes or reads its record of picks.
Every decision it makes (forms, size caps, refused locations, what a write may hold,
the text of each entry, what a restore may touch) is a plain function on values in
`treadle/core/ledger.py`, which touches no disk, git, lock or environment; the shell
resolves paths, takes the lock, carries out the plan, commits and raises.
It is a private git repository named by the `TREADLE_LEDGER` setting, with a
state folder named by `TREADLE_STATE`; Treadle refuses to go on without both,
and refuses either one inside the repository worked on, inside Treadle's
checkout, inside another git working folder, or inside the other. Each pick has
one folder: the item (written once), an append-only file of state lines, the
outcome (written once), the fix item of a `fix` ending (`fix-item.json`, written
once, in the outcome's own commit) and one file per ruling. Each write is one commit, made
under a lock; a failed commit raises and the folder is put back to the last
commit. Nothing is pushed. Only pointers and hashes belong in it, never source.

## The pick session

`treadle/shell/pick_session.py` gives a pick a session. `start_pick(ledger, state, pick_id, item_id, repository, ticket, item)` takes an already-opened ledger, refuses a generated pick id outside `[a-z0-9][a-z0-9-]{0,63}` (`FormRefused`, code `invalid_pick_id`), then calls `begin_pick`: it takes the line-of-work lock and commits the item, the started line and the abandonment of earlier unfinished picks on the line in one transaction. It returns a `PickSession` (`pick`, `abandoned`; leaving its `with` block lets the lock go). `append_running(session, line)` commits a running line and `finish_pick(session, outcome, ending)` commits the opaque outcome and the ended line together, while the lock is still taken; ending is terminal. A write is refused (`WriteRefused`, code `invalid_pick_update`) unless the argument is the live session, its lock is still the taken one, its pick is the newest on the line, and its last state is started or running. `exit_for_start_error(error)` gives 3 for `LineOpen`, `LineHeld` and `InFlightRefused` and 4 for anything else. An id already used reaches the caller as `WriteRefused` with code `pick_exists`, the start and its abandonment rolled back; the retry is the caller's. `LedgerError` carries the refusal's `code` (None when built from a message alone). The decisions are in `treadle/core/pick_session.py`, on values.

`treadle/core/pick_checkpoint.py` decides a run's two state lines, on values; the shell writes them with `append_running`, which sets the state word, so neither line names one. `running_line(previous, phase, request_id)` gives the line committed before a run: `phase` (fact, step, check or judge), `request_id`, `settled: false`, `evidence: null`, `commits: []`. It is allowed only after the started line or after the settled line of a run with another request id. `settled_line(previous, phase, request_id, evidence, closing, changed, returned)` gives the same run's line with `settled: true`, once the latest line is that run's unsettled running line: `evidence` is null or `{path, sha256}` with the path under the request id, and `commits` holds `closing` only when there is one and the place changed. It returns None, so nothing is written and the run stays unsettled, when `returned` is false. `is_settled_checkpoint(line, request_id)` says whether a committed line proves that run's return. A bad phase, request id, evidence pointer or commit, a mismatched latest line or a line over the ledger's size limit is a refusal. A commit claimed by two picks is found only by `Ledger.pick_for_commit`, which raises `LedgerDamaged` (`commit_claimed_twice`).

## Admitting a pick

`treadle/core/pick_command.py` decides, on values, whether `python3 -m treadle pick <item file>` may start a pick, and `treadle/shell/pick_admission.py` (with `treadle/shell/checkout_facts.py` for what is at a checkout) reads what it needs. `admit_pick(["pick", item file], environ)` returns an `Admitted` (the core's `Admission`, and the ledger already open) or a `Refusal` with a fixed `code` and exit 2 (arguments) or 3 (an input); an unexpected error or a stop signal is not caught, so the command's boundary can report it with exit 4. The first matching row wins, in the order the module's docstring lists: arguments, the item (JSON, `item/1` only, then `pick_ids.check_item`), the ledger and state settings, their location, the fix limit setting, the cabinet (which may not hold or be inside the ledger or the state folder), the reach plan (one for each script of a used role, the judge's included, and one with no script for the codex roles), `TREADLE_SHUTTLE` (absolute, existing, the root of a git checkout holding `shuttle/__main__.py`), Treadle's own checkout, a readable HEAD for each checkout, a clean tree for each (an untracked file counts, and so does any ignored file that is not known to be harmless: an interpreter cache, anything below a top folder whose name starts with a dot such as `.venv`, or a top-level file with no import suffix), and the optional `repositories.json` in the cabinet. That file is an object of `repo:<owner>/<name>` keys and absolute paths of existing git checkout roots, with no link in any path; a checkout may have changes. Only the entry for the item's repository is used, as the local source and the worked-on root; a fixture's worked-on root is its folder below the item's. Nothing is compared with Shuttle's contract files. The ledger is opened last, with the worked-on roots and no git ceiling, so a refused admission makes no ledger. `start_admitted_pick(admitted, pick_id)` calls `start_pick` once, with the repository of the admitted source as the pick's repository.

## Fix items

When the judge's verdict is `fix`, the pick writes the next item beside its outcome: `picks/<pick id>/fix-item.json` in the ledger. Standard error says `Fix item: picks/<pick id>/fix-item.json`, or `No fix item: <reason>` when none could be made, in which case the outcome is committed all the same with `linked_item` null. The item carries each check that was not met as observed (name, exit code, end of its output) and the judge's reasons, a claim, in `parent.reason`. Nothing starts by itself.

To run one, copy `fix-item.json` into the folder that holds the parent's item file, where its relative `support` and `may_see` folders resolve, and run `python3 -m treadle pick <that file>`. It needs no ruling while its line is free. Its `checks` may be added to and its `additional_context` changed; every other field must be as written, or the pick is refused with exit 3. A check may not use a name an earlier item of the chain uses. The checks run are the oldest item's first, down to the added ones, and the outcome names for each the item it came from and that item's sha256. The place is made from the parent's closing commit, which is kept in the working clone. The ledger must already exist: running a fix item makes none.

Admission differs from a first item's: after the item's own rows come the ledger and state settings and their location, then the ledger that is there already and the parent pick in it, and then the other rows below. `treadle/core/pick_fix.py` holds these decisions, on values.

## Ruling on a held line

A line of work is held after a pick ends `ejected` or `reshape`, or once its `fix` endings since the last `pass` or ruling reach the fix limit. The limit is `TREADLE_MAX_FIXES`, a number from 1 to 99 written plainly; unset means 2, and any other value is refused by `pick` and by `rule`. A ruling frees the line, and is made on the one pick that holds it:

```
python3 -m treadle rule <pick id> release-fix --reason <text>
python3 -m treadle rule <pick id> release-reshaped <item file> --reason <text>
python3 -m treadle rule <pick id> accept --reason <text>
python3 -m treadle rule <pick id> abandon --reason <text>
```

`release-fix` is for a holding pick that ended `fix` and wrote a fix item. `release-reshaped` names an item file whose `parent.link` is `reshape`, whose `parent.item` is the ruled pick's item and whose `request` is the held line; `pick` then runs that file. `accept` and `abandon` name no item. A ruling records the item it names and does not stop another item running on the freed line.

The command reads `TREADLE_LEDGER`, `TREADLE_STATE`, `TREADLE_RULER` (the author, one printable line of at most 200 characters; no argument gives it) and `TREADLE_MAX_FIXES`. It makes no ledger. Standard input must be a terminal: it says on standard error which line and pick it is about to rule on and why the line is held, and you type the pick id. Exit codes: 0 the ruling is committed; 2 wrong arguments; 3 refused, nothing written; 4 a local failure, a stop signal at the prompt included.

The terminal and the typed id make a ruling a deliberate act, not a proof of who made it. The command cannot tell who typed: a program running as the same user can open a pseudo-terminal or write the ledger directly.

Nor is the fix limit recorded in the ledger. It is read on each call, so a `pick` run with a higher `TREADLE_MAX_FIXES` starts on a line that `fix` endings held under a lower one, with no ruling: whoever sets the environment of `pick` sets the limit. A hold after `ejected` or `reshape` does not depend on it.

`treadle/core/rule.py` decides, on values; `treadle/shell/rule.py` is the only code that writes a ruling.

## A pick's places

`treadle/core/pick_places.py` decides, on values, what a run's place needs; `treadle/shell/pick_places.py` carries it out. The place id is the run's request id. `prepare_place(ledger, pick_id, request_id, state, repository, source, item_root, previous_commit, *, remote=None)` makes the place only when the pick's latest committed line is that run's unsettled running line; it makes the first place from `source` (the item's `place` object or an admitted `Source`) when `previous_commit` is None, else the next place from the commit the last run preserved, and returns the place and its opening commit. `preserve_closing(state, repository, request_id, opening_commit, result)` keeps the closing commit the record claims in the working clone (by its id, whether or not Shuttle left a freeze reference, and also when the place changed nothing) and returns it, or None when an early stop claims none. `clean_place(ledger, pick_id, request_id, state)` removes the place only once that run's settled checkpoint is committed, and returns None or `(place id, reason)` with the reason `no_settlement` or `removal_refused`; it writes nothing to the ledger. The caller's order is: running line committed, place made, run, closing preserved, settled line committed, place cleaned. A record whose claim about the place fails (the opening differs, a normal completion with no closing id, an object not in the place, a reference that does not lead to it) raises `PickPlacesError` of kind `record_refused` with exit 1; every other refusal or failure, an existing keep reference that leads elsewhere included, has exit 4 (`exit_for_error`). A failed claim leaves the place on disk. The fixture-segment decision (`check_fixture_segments`) is shared with `first_place`.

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

The checkout must be at its root, with no link in the path, and clean by the pick command's own admission rule ("Admitting a pick"): an ignored file such as a linter's cache below a source folder refuses it, so a fresh clone is the simple way. Its `contract/` must equal the pinned copy in `tests/data/shuttle-contract/`.

The host needs git, `systemd-run`, `systemctl`, `bwrap`, a systemd user manager reachable through `XDG_RUNTIME_DIR`, and the tests run by an interpreter under `/usr`. With `SHUTTLE_CHECKOUT` set, a wrong checkout or a missing need fails the live tests, naming it, except an interpreter outside `/usr`, which skips them.

With `SHUTTLE_CHECKOUT` unset or empty the live tests skip, as does the test that compares the pinned copy with a checkout. The offline cases still run and the skips count in `Ran N`, so the check passes; the hosted job runs this way. With it set, `./checks/all.sh` runs the live tests in each pass whose interpreter is under `/usr`.
