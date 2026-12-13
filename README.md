# Treadle

Treadle turns a written coding task into a reviewable outcome. Give it an **item** describing the starting conditions, the work and the checks. One attempt is a **pick**. Someone reviewing that pick can see which checks passed, what the builder claimed, and why the judge reached its verdict.

## Follow one item

The [slugify item](samples/slugify/item.json) asks a builder to turn `Hello World` into `hello-world`. It first requires the tests to fail against the starting code. After the work, it runs the tests again and checks that the stub was removed. If a judge says “pass” while a check failed, Treadle records the contradiction and ends the pick as `ejected`.

```mermaid
flowchart TD
    A["Item: task, starting facts and checks"] --> B["Verify the starting facts"]
    B -->|Met| C["Carry out the steps"]
    B -->|Unmet| F["Record facts_not_met"]
    C --> D["Run the item's checks"]
    D --> E["Ask the judge to assess the evidence"]
    E --> G["Record the outcome in the ledger"]
```

Each fact, step, check and judge call runs through [Shuttle](https://github.com/mlutton/shuttle), which records what happened in that one run. Treadle decides what runs next and keeps the history across runs. A fix can produce a linked follow-up item. Starting that item takes a new pick.

## Try the sample

Treadle supports Python 3.12, 3.13 and 3.14 and uses the standard library. From the checkout, this command reads the item and prints `valid` without starting a pick.

```sh
python3 -m treadle validate item samples/slugify/item.json
```

To execute an item, the [pick guide](docs/picks.md) describes the required settings, how to select a stand-in or a paid Codex role, and where to find the outcome. The item and outcome formats are versioned and still evolving.

## Read further

| Question | Where to look |
| --- | --- |
| What can stop a pick, and who releases held work? | [Pick outcomes, fixes and rulings](docs/picks.md) |
| How does a pick keep evidence between runs? | [Ledger, checkpoints and working copies](docs/ledger.md) |
| Where are the decisions implemented? | [Implementation guide](docs/implementation.md) · [Glossary](GLOSSARY.md) |
| How do I check a change? | [Contributor checks](docs/checks.md) · [Coding standards](CODING_STANDARDS.md) |

## Rehearsal against Shuttle

The [live rehearsal](docs/checks.md#rehearsal-against-shuttle) exercises whole picks through Shuttle with scripts playing the builder and judge.
