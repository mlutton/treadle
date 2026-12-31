# Treadle

Treadle turns a written coding task into a reviewable outcome. Give it an **item** describing the starting conditions, the work and the checks. One attempt is a **pick**. Someone reviewing that pick can see which checks passed, what the builder claimed, and why the judge reached its verdict.

## Follow one item

The [slugify item](samples/slugify/item.json) asks a builder to turn `Hello World` into `hello-world`. It first requires the tests to fail against the starting code. After the work, it runs the tests again and checks that the stub was removed. If a judge says “pass” while a check failed, Treadle records the contradiction and ends the pick as `ejected`.

![Treadle verifies the starting facts. Unmet facts end the pick as facts_not_met. When the facts hold, Treadle carries out the steps, runs the checks, asks the judge to assess the evidence, and records the outcome.](docs/images/pick.svg)

Each fact, step, check and judge call runs through [Shuttle](https://github.com/mlutton/shuttle), which records what happened in that one run. Treadle decides what runs next and keeps the history across runs. A fix can produce a linked follow-up item. Starting that item takes a new pick.

Treadle reads Shuttle record version 17 and no other. A newer Shuttle that writes a later version has its record refused, and nothing checks this before the run. The tests hold Treadle to Shuttle's contract at commit [`7e30801`](https://github.com/mlutton/shuttle/tree/7e30801f96611b76cc9d9b7a67b36a61389818e7).

## Try the sample

Treadle supports Python 3.12, 3.13 and 3.14 and uses the standard library. From the checkout, this command reads the item and prints `valid` without starting a pick.

```sh
python3 -m treadle validate item samples/slugify/item.json
```

The slugify sample cannot be picked with a stand-in, because it names no support folder to hold a stand-in's script. Picking it as written needs the builder and the judge routed to Codex, a paid model. The other samples are version 0 items, which `pick` refuses.

To execute an item, the [pick guide](docs/picks.md) describes the required settings, how to select a stand-in or a paid Codex role, and where to find the outcome. The item and outcome formats are versioned and still evolving.

## Commands

Each is run as `python3 -m treadle <command>`.

- `validate` checks that an item or outcome file has its shape ([local commands](docs/implementation.md#local-commands)).
- `place` makes a fresh Git place from a version 0 item's fixture ([local commands](docs/implementation.md#local-commands)).
- `pick` runs one pick of an item and commits its outcome ([the pick command](docs/picks.md#the-pick-command)).
- `rule` is the owner's ruling, typed at a terminal, that frees a held line of work ([ruling on a held line](docs/picks.md#ruling-on-a-held-line)).

## Read further

| Question | Where to look |
| --- | --- |
| What can stop a pick, and who releases held work? | [Pick outcomes, fixes and rulings](docs/picks.md) |
| How does a pick keep evidence between runs? | [Ledger, checkpoints and working copies](docs/ledger.md) |
| Where are the decisions implemented? | [Implementation guide](docs/implementation.md) · [Glossary](GLOSSARY.md) |
| How do I check a change? | [Contributor checks](docs/checks.md) · [Coding standards](CODING_STANDARDS.md) |

## Rehearsal against Shuttle

The [live rehearsal](docs/checks.md#rehearsal-against-shuttle) exercises whole picks through Shuttle with scripts playing the builder and judge.
