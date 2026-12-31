# Running a pick

[Back to Treadle](../README.md)

[The pick command](#the-pick-command) · [Admitting a pick](#admitting-a-pick) · [Fix items](#fix-items) · [Ruling on a held line](#ruling-on-a-held-line)

Before running an item, choose the programs that will do the work and the locations that will hold the result.

| Setting | What it names |
| --- | --- |
| `TREADLE_CABINET` | Role routing and reference files for the builder and judge |
| `TREADLE_SHUTTLE` | The Shuttle checkout that executes each call |
| `TREADLE_LEDGER` | The private Git history of items, outcomes and rulings |
| `TREADLE_STATE` | Working copies, locks and bulk evidence |

The cabinet's layout and the fields of `routing.json` are described under [Calling Shuttle and routing roles](implementation.md#calling-shuttle-and-routing-roles). The repository holds no ready-made cabinet: the `routing.json` under `experiments/` has an older format that `pick` refuses.

Treadle reads Shuttle record version 17 and no other. A newer Shuttle that writes a later version has its record refused, and nothing checks this before the run. The tests hold Treadle to Shuttle's contract at commit [`7e30801`](https://github.com/mlutton/shuttle/tree/7e30801f96611b76cc9d9b7a67b36a61389818e7).

## The pick command

```
python3 -m treadle pick <item file>
```

It runs one pick of an item from its first call to its committed outcome. It
reads four settings from the environment: `TREADLE_LEDGER`, `TREADLE_STATE`,
`TREADLE_CABINET` and `TREADLE_SHUTTLE`; the cabinet may also hold
`repositories.json`, and `TREADLE_MAX_FIXES` may set the fix limit (see
[Ruling on a held line](picks.md#ruling-on-a-held-line)). What each must be is under [Admitting a pick](picks.md#admitting-a-pick).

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

Each run's `observed` holds `tokens_in`, `tokens_out` and `tokens_cached` as Shuttle's
receipt gives them for that run: whole numbers from 0 to 2**53, copied and never summed.
`tokens_in` includes `tokens_cached` (input tokens include cached tokens). Each is `null`
where the receipt has no value for it (a command run, a run with no record or a refused
record) or a value Treadle does not take; a count of the wrong kind never changes how the
pick ends.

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
