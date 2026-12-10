# Treadle

The words for what Treadle takes, does and records. They are Treadle's own: another unit may use the same word for something else. Definitions follow the version 1 shapes (`treadle/data/item-1.json`, `outcome-1.json`) and the code. "Design; not yet built" marks what the shapes or Treadle's own text describe and no code here does yet. In particular, no code runs a pick yet.

## Language

### The work

**Item**:
A written piece of work, never changed once written: what is asked, where it starts, the starting facts, the steps, the cases, the checks and what is outside the work. It has its own id and names no vendor or model.

**Pick**:
The whole trip through Treadle for one item. It has an id and a folder in the ledger, and it is many runs: one for each starting fact, step and check it reaches, and the judge's if it gets that far.
_Avoid_: attempt (the outcome has a field of that name, which holds what is recorded of the pick as a whole)

**Run**:
One call to Shuttle. The word means what it means in Shuttle. The outcome's `runs` list has one entry per run.

**Outcome**:
The document of one pick, written to the ledger once: what was observed, kept apart from what was claimed. Shuttle's outcome record is a different thing, written about one run.

**Starting fact**:
A command in the item, with the exit code and, if wanted, the standard output it should give, to be checked before any step.

**Step**:
One piece of the item's work, in order: either a command or a role's work, never both.

**Role**:
A name for who does a piece of work, in place of a vendor or a model. An item names one for a role step; the judge is a role too, which no item names. Which model does a role's work is the routing file's business.

**Check**:
A command to be run after the steps, written in the item or inherited by it from an earlier item. Exit code 0 means it is met.

**Case**:
Something the work must meet, as the item writes it: a name, what is given, when, then, and the test that pins it.

**Judge**:
The role that gives a verdict on a pick, in the pick's last run, once every starting fact is met, every step has exited 0 and every check has run to its end; a failed check still goes to the judge. The shapes hold its verdict; running it is design; not yet built.
_Not the same as_: middle-path's Judge, which is a fresh session that settles one disputed finding.

**Verdict**:
The judge's answer, a claim and never an observation: `pass`, `fix`, `reshape`, `assumed`, `cannot_rule`, or `none` when no verdict could be read.
_Not the same as_: middle-path's Verdict, which is a Tester's judgment on one head, merge or amend.

### How a pick ends

**Ending**:
How a pick ended: `pass`, `fix`, `reshape`, `ejected`, `facts_not_met`, `step_failed`, `stopped`, `refused` or `record_refused`. The first three say the judge's verdict stood. A run also has an ending, always called Shuttle's ending (`no_record` when there is no record); the outcome records it under the same field name, `ending`, inside the run's entry.
_Not the same as_: middle-path's Ending, which is how a round stopped.

**Ejected**:
The ending of a pick the loop could not settle. `ejected_because` says why: `pass_over_failed_check` (a pass verdict although a check failed), `no_verdict` (no verdict could be read), `cannot_rule` (the judge says it cannot rule) or `assumed` (the verdict was `assumed`, which is not acted on).

**Ruling**:
A file in the ledger that frees a held line of work; ruling on a line is the owner's. The ledger can write a numbered ruling file under a pick, each once, and any such file, or a state line `ruled`, frees the line as of that pick. `python3 -m treadle rule` makes one, typed at a terminal, on the one pick that holds the line. It holds the schema word `ruling/1`, the pick, the decision (`release_fix`, `release_reshaped`, `accept` or `abandon`), the author, the time, the reason and the item it names, if any. Naming an item does not stop another running on the freed line.
_Not the same as_: middle-path's ruling, which is a Judge's answer on one disputed finding.

**Parent**:
The item that another item follows, named in the follower's `parent` field with a link and a reason.

**Link**:
How an item follows its parent: `fix`, `re-run` or `reshape`. These are words of the field, not terms of their own. The outcome's `linked_item` takes `fix` only.

**Fix item**:
An item that follows its parent with the link `fix`. A pick that ends `fix` writes it into its ledger folder as `fix-item.json`, in the same commit as the outcome. It starts from the parent's closing commit, inherits the earlier checks, and carries what the earlier pick observed apart from the judge's reasons, which are a claim. Writing it starts nothing.

### Lines of work

**Line of work**:
The ticket an item is for. A chain of items for one ticket shares one line. The item holds it in its `request` field, which is the line of work and is not a Shuttle request. The field is due a new name at the next shape version.

**Free**:
The state of a line of work whose lock is not taken and which awaits no ruling.

**Open**:
The state of a line of work whose lock is taken, which a living pick keeps. No new pick may start. Reading a line's status also takes the lock, for an instant.

**Held**:
The state of a line of work that awaits a ruling: after an ending of `ejected` or `reshape`, or once the `fix` endings since the last `pass` or ruling reach a limit (`TREADLE_MAX_FIXES`, 2 when unset). Only a `pass` or a ruling starts that count again. No new pick may start.
_Avoid_: "held" for a lock; a lock is taken

### Where things are

**Fixture**:
A folder of files, kept beside the items, that a first place can be made from. It has a repository name of its own, `fixture:<path>`.

**Place**:
Two things in Treadle, told apart here. An item's `place` field says where the work starts: a fixture, a repository with a starting commit, or an earlier outcome. A place on disk is a fresh folder made from one commit: for a pick, under the state folder and for one run; for the `place` command, at the folder the caller names. Shuttle's Place entry is the other: Shuttle's own word for the working copy a run is given.

**Working clone**:
A bare clone Treadle keeps under the state folder, one for each repository or fixture, from which places are made.

**Closing commit**:
The commit a run's record names for the place's files once the run ended. Treadle fetches it into the working clone under a reference of its own.

**Ledger**:
Treadle's private git repository of picks: for each, the item, the state lines, the outcome and any rulings.

**State folder**:
The folder, apart from the ledger, that holds working clones, places and line-of-work locks.

**State line**:
One line in a pick's append-only file of states: `started`, `running`, `ended`, `abandoned` or `ruled`. The last one is current. It is not a line of work.

**Abandoned**:
A pick that was started and never ended and whose line's lock is not taken. The next pick on the line writes that state to it.

**Lock**:
Two things in Treadle. The line-of-work lock is taken for as long as a pick lives, and decides whether it is alive. The ledger lock is taken for each write, and while the ledger is opened. Shuttle's Lock entry is the other: the lock of one run's own run area.

**Sweep**:
Removing the places under the state folder that the caller does not name as live. An entry whose name is not in the form of a place id is left and reported. Shuttle's Sweep entry is the other: it removes run areas.

**Request id**:
The id of one run's request to Shuttle. The outcome names runs by it.

### Shuttle's words

**Record** and **Kept file**:
As in Shuttle's `GLOSSARY.md`.

**Statement** and **kind**:
As in Shuttle's published contract, its `contract/` folder.
