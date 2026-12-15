# 2. What makes two readings the same

## Status
Accepted

## Context
Gateways re-send messages after network problems. The obvious key, (encounter, signal, device, observed_at), missed re-sends from a drifting device: the drift estimate differed by two seconds between the original and the re-sent file, so the corrected times differed too.

## Decision
Two readings are the same if encounter, signal and device match, and either:
- their corrected times are equal; or
- their raw device timestamps are equal and their corrected times are within 30 minutes of each other.

The file that is already in force wins. If the values differ, the later reading is kept out and a `reading_conflict` row is written.

## Consequences
- Re-sends are absorbed whatever the drift estimate was.
- The 30-minute limit keeps apart the two different instants behind one ambiguous local time, which are an hour apart.
- The join stays index-driven, because a ±30 minute range on `observed_at` comes first in the predicate.
