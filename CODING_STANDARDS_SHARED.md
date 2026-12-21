# Coding standards (shared)

This file is copied from one source and is not edited in place: a change goes to the source and is copied out again, so every repository holds identical bytes. Read it before the repository's own `CODING_STANDARDS.md`, which may add a rule or make one stricter, never loosen or contradict one here. Where the two disagree, this file wins.

The Design section is read before building: a builder's brief points at it and the builder shapes the code by it. The rest is read at review, not while building. The reviewer cites a rule by its bold name. These apply to new and changed code; older code is brought in line when it is next touched.

## Design

- **Functional core.** Every decision lives in a pure function: its arguments are its only inputs and its return value is its only effect. "May this note be created?" is a decision. Files, the clock, the environment, the network and processes belong to the shell.
- **Humble object.** The code that touches the world (parsing arguments, reading and writing files, running git, printing, exiting) is a thin shell around the core. It gathers the facts, hands them to the core, and acts on the answer. A decision found in the shell moves to the core.
- **Time is an event and a value.** A timer only fires: it carries nothing and calls one function. That function reads the state as it is now, takes the present time as an argument, and decides what is due. Nothing counts firings or remembers the last one, so a missed or repeated firing changes nothing. Test the decision by value with a given time; of the timer, test only that it calls the function.
- **Fail closed.** A guard that cannot establish the fact it guards on refuses. A refusal is one line on standard error that names what was not done, what could not be established, and what would fix it. A guard that sorts a known set of cases (git statuses, file modes, allowed repositories) names the cases it lets through and refuses the rest; a case it does not recognise is refused, never passed. A guard over open input, such as a command line, names what it refuses; when it cannot read the input it may let it through instead of refusing, and its documentation says which way it fails.
- **One meaning per exit code.** Each code a script returns means one thing, and the script's docstring lists them.
- **Verification place.** The ticket or brief for a change says where its evidence will be re-run: the place the work will actually run, or a similar place when the ticket says why that is enough. The choice is made at design, from the size of the change and what a failure could damage. Before merge, someone other than the builder re-runs the evidence there and reports the suite's last line.

## Tests

- **Behaviour only.** The core is tested by value. The shell is tested through the command line, running the real file, its failure paths included. A test asserts what a caller can see: output, exit code, files. How many real-process tests there are, and what they prove: **In-process by table**.
- **In-process by table.** A decision (a pure function of its input, such as a row's verdict or an allow-or-refuse answer) is tested in-process: one table of cases, run in one process, each case compared with its expected answer. Tests that start a real process are few, one per path through the shell, and prove the wiring. This does not loosen **Behaviour only**: the shell is still tested by running the real file, its failure paths included.
- **Red first.** Each new test of changed behaviour fails on the base commit, and the reviewer runs it there and sees it fail. A test that pins unchanged behaviour says so in its name or docstring.

## Changes

- **Printed numbers.** Every number in a commit message, pull request or document was printed by a command, and the text says which command and at which commit.

## Review

- **Hunt the wrong answer.** The reviewer names the inputs and states tried in search of one where the change gives the wrong answer, including the ones that held.
- **Findings are typed.** A review holds its rule answers, the cases it tried, its findings and its verdict, and nothing else. Each finding is a defect, a new use case, or a note. A defect gives a concrete input or state and the wrong result. Only a defect, or a requirement of the spec that is not met, holds a merge. Whoever writes the fix brief reproduces a finding before it goes in.
- **Same class twice means redesign.** A second defect of the same class in the same piece of code sends the work back to design. The redesign starts from a table of the cases, each one a test of the core.
- **Third round means name the pattern.** At the third review round on the same change, the session stops before briefing another fix and writes one line on the ticket naming what the findings of all rounds so far have in common (with no ticket, in the session's report). If they share a cause, the work goes back to design, as **Same class twice means redesign** says. If they do not, the line says so and the work carries on. Rounds are counted for the required reviewer: an added review (a Codex review, a light pass) is not a round, and reviewers briefed together on one commit make one round. Earned by Treadle's commit hook, where four rounds looked like four defects and were one class.
- **Done when every rule is answered.** The review is complete when each rule in this file and in the repository's own standards file has been applied to the whole change and is reported once: broken, with its case; held; or not applicable. The verdict is "ready to merge" or "not ready: <reason>". It covers the exact commit that was read, and a later commit is read again.
