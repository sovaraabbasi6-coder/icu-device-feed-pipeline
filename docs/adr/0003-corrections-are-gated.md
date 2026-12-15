# 3. Corrected files pass a release gate

## Status
Accepted

## Context
Vendors re-send "corrected" files to fix units or values. Replacing data blindly once removed an encounter's readings, because the correction had been cut from a partial export. A corrected file is also no reason to change extracts that researchers have already received.

## Decision
- Before a corrected file replaces anything, it is compared with the original, encounter by encounter.
- It is **held** if it drops an encounter, changes an encounter's reading count by more than 20%, or quarantines more than the original.
- Otherwise it is **applied** in one transaction: the original is marked superseded, never deleted, and gaps are recomputed.
- A held file needs a named reviewer and a note to release.
- Extract manifests pin the source files that were in force, so an extract can be reproduced exactly after later corrections.

## Consequences
- Storage grows with superseded readings. They are needed both for audit and for reproducing extracts.
- The thresholds are configuration (`config/interfaces.yaml`) and can be tuned per site.
