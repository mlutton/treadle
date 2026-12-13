# A copy of Shuttle's contract

Copied from Shuttle's `contract/` folder at commit `7e30801f96611b76cc9d9b7a67b36a61389818e7`:
`request.schema.json`, `outcome.schema.json`, `lock.json`, `samples/shapes/` and
`samples/outcomes/`, byte for byte. `tests/by_value/test_shuttle_contract.py` holds Treadle to
this copy. Do not edit these files: when Shuttle raises a version, copy them again from the new
commit, name it here, and run `tests/data/shuttle/make_records.py`.

The copy does not notice that Shuttle has moved on. With `SHUTTLE_CHECKOUT` naming a Shuttle
checkout, one test compares the copy with the checkout's files; without it, that test is skipped.
The [live rehearsal](../../../docs/checks.md#rehearsal-against-shuttle) also needs the two to match.
