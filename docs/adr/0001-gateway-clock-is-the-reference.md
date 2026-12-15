# 1. The gateway clock is the time reference

## Status
Accepted

## Context
Bedside monitors keep their own clocks. Some drift by minutes; some send local time without an offset. On the night clocks fall back, a local time like 01:30 happens twice. Taking device time at face value moved readings into the wrong hour and merged two real hours into one.

## Decision
- The gateway's MSH-7 time is NTP-synced and always carries a UTC offset. It is the reference.
- **Local times without an offset** are localised with the interface's device time zone:
  - If a time is ambiguous, the instant nearest the gateway time is chosen and the reading is flagged `ambiguous_resolved`.
  - If a time does not exist (the hour skipped in spring), the observation is quarantined.
- **Drift.** In each file, each device's median of (gateway time − device time) is compared with the median across the gateway's devices. A device more than 120 s away is shifted by the difference and flagged `clock_shifted`.
- The raw device timestamp is always stored next to the corrected instant.

## Consequences
- Drift detection needs several devices per gateway. With one device there is nothing to compare against, and no shift is applied.
- The shift is estimated per file, so it can vary by a second or two between files. Duplicate detection allows for that (see ADR 2).
