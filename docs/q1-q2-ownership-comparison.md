# Q1–Q2 FPI ownership comparison

## Purpose

Compare quarter-end equity shareholding snapshots for **30 June 2026 (Q1 FY27)**
and **30 September 2026 (Q2 FY27)**. This is an ownership-change research
dimension, not a daily transaction tape and not proof of when or how shares
were acquired.

## Current evidence status

The integrated ownership branch contains a validated Q2 snapshot:

- `data/snapshots/shareholding_ownership/shareholding_ownership_2026-09-30_12edc6090af623b9.csv`

The Q1 snapshot for `2026-06-30` was not present in the branch when this
comparison was implemented. The comparison therefore **cannot yet publish Q1→Q2
stock-level changes or ranked increases/decreases**. Do not substitute the
30 June filing master, an older quarter, a current shareholder register, or
market-wide FPI flows for the missing normalized Q1 ownership snapshot.

## Implementation

`src/fii_engine/quarterly_ownership_comparison.py` compares two normalized
ownership CSVs produced by the existing shareholding ingestion/fallback process.

- Joins by exact ISIN only; never by symbol or company-name similarity.
- Requires both quarter rows to be identity-verified and filing status parsed.
- Validates the reporting date in every input row.
- Rejects duplicate ISINs within a quarter snapshot.
- Keeps FPI Category I, Category II and total FPI as separate fields.
- Keeps `foreign_institutions_total_shares` separate; it is a broader foreign
  institutions measure and must not be relabelled as FPI.
- Compares both shares and ownership percentage points. The descriptive
  direction is `both_up`, `both_down`, `mixed_or_denominator_effect`, `unchanged`, or
  `not_comparable`.
- Missing numeric components remain blank/N/A. No carry-forward, zero-fill, or
  inferred ownership change.
- REIT unitholding is excluded; it is a different instrument and denominator.
- Q1-only and Q2-only ISINs remain visible in the output but are not comparable.

## Run

```bash
python -m fii_engine.quarterly_ownership_comparison \
  --q1 data/snapshots/shareholding_ownership/shareholding_ownership_2026-06-30.csv \
  --q2 data/snapshots/shareholding_ownership/shareholding_ownership_2026-09-30_12edc6090af623b9.csv
```

The default output is written to `reports/quarterly/` as a CSV plus a JSON
manifest containing both input hashes, coverage counts, direction counts and
interpretation boundaries. The command intentionally fails if the Q1 file is
missing; no synthetic empty quarter is created.

## Interpretation

A security with both reported FPI share quantity and FPI ownership percentage
rising is a **quarter-on-quarter ownership increase**, not automatically
confirmed net FPI buying. Share count and percentage can diverge because of
capital changes, denominator changes, corporate actions, or reporting
differences. Use disclosed named transactions as separate corroboration.
Market-wide FPI cash flows, participant OI, and stock-level derivatives
activity do not satisfy this stock-specific ownership test.

No scoring or ranking is enabled by this comparator. Promote this dimension
only after the Q1 source snapshot is collected, hash-verified, parsed, and
identity-reconciled at quarter end, and after the comparison's output coverage
is independently reviewed.
