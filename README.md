# Process Revision Gate

Software review gate for **already reviewed and structured** evidence in manuals,
specifications and process documents. It will not choose between two current
revisions, merge model IDs, invent a missing unit, or emit an approved value
from conflicting records. It does not read PDFs, verify cited documents,
approve procedures, or control equipment. Example values are fictional.

## Run locally

Python 3.9 or newer; no dependencies, accounts, network, or model.

```sh
python gate.py audit example.json
python gate.py query example.json --model MOCK-A --parameter shadow-index --as-of 2026-12-02
python gate.py query example.json --model MOCK-B --parameter shadow-index --as-of 2026-12-02
python -m unittest -v
```

The first two commands exit **1** and retain both R2 source records without a
top-level value. The third exits **0** with `8.00 kPa`; MOCK-A's conflicting
records cannot change MOCK-B. **2** means the input is malformed or unavailable.
The audit checks every revision, including expired ones. The date query checks
the effective revision at that date plus dangling references for the requested
model/parameter. It does not inherit a missing field from an older revision.
Use `--revision R1` with a date in R1's effective period to reproduce history.

## Evidence format

Root object: `schema` (integer 1), `revisions`, `records`. At most 1 MiB and
4096 combined entries. A revision has `model`, `revision`, `from`, `until`
(ISO dates; `null` means no end). Windows include the start and exclude the end.
A record has `model`, `revision`, `parameter`, `value`, `unit`, `source`.
Identifiers are case-sensitive ASCII tokens, not fuzzy matching. Value, unit,
and source are printable nonempty strings. A source can be a user-defined
reference such as `p2:t1:r2:c3`; this tool does not authenticate it.
Record labels and raw values are returned as evidence; don't share sensitive
reports. Same labels may be reused across different revisions if appropriate.

Exact raw equality is intentional: `3.0` differs from `3.00`, and `bar`
differs from `kPa` even if a conversion would produce equivalent values. This
is an agreement check, not a unit converter. Equal repeated records do not
produce a conflict and remain visible. Overlap reports provide one witness
pair for each overlapping start, not the quadratic list of every possible pair.

API: `audit(document)` and `decide(document, model, parameter, as_of, revision=None)`.
Unlike a keyword lookup or first matching table row, this requires an unambiguous
effective revision and checks the entire in-scope evidence set before returning
a value. Pair it with your own licensed parser or validated data entry process.
No measured market-wide superiority is claimed. MIT · walker512.
