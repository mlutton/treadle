# Ledger, checkpoints and working copies

[Back to Treadle](../README.md)

[The ledger](#the-ledger) · [The pick session](#the-pick-session) · [A pick's places](#a-picks-places)

A pick keeps its small, reviewable history in Git. The larger files from each run live separately. An inventory connects the two so a reader can verify which evidence an outcome refers to.

```mermaid
flowchart TD
    A["One Shuttle call returns"] --> B["Check the receipt and kept files"]
    B --> C["State folder: store the inventory of file paths and hashes"]
    C --> D["Ledger: commit the checkpoint with inventory path and hash"]
```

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

## A pick's places

`treadle/core/pick_places.py` decides, on values, what a run's place needs; `treadle/shell/pick_places.py` carries it out. The place id is the run's request id. `prepare_place(ledger, pick_id, request_id, state, repository, source, item_root, previous_commit, *, remote=None)` makes the place only when the pick's latest committed line is that run's unsettled running line; it makes the first place from `source` (the item's `place` object or an admitted `Source`) when `previous_commit` is None, else the next place from the commit the last run preserved, and returns the place and its opening commit. `preserve_closing(state, repository, request_id, opening_commit, result)` keeps the closing commit the record claims in the working clone (by its id, whether or not Shuttle left a freeze reference, and also when the place changed nothing) and returns it, or None when an early stop claims none. `clean_place(ledger, pick_id, request_id, state)` removes the place only once that run's settled checkpoint is committed, and returns None or `(place id, reason)` with the reason `no_settlement` or `removal_refused`; it writes nothing to the ledger. The caller's order is: running line committed, place made, run, closing preserved, settled line committed, place cleaned. A record whose claim about the place fails (the opening differs, a normal completion with no closing id, an object not in the place, a reference that does not lead to it) raises `PickPlacesError` of kind `record_refused` with exit 1; every other refusal or failure, an existing keep reference that leads elsewhere included, has exit 4 (`exit_for_error`). A failed claim leaves the place on disk. The fixture-segment decision (`check_fixture_segments`) is shared with `first_place`.
