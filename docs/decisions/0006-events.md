# 6. Save events with the change, then send them through Kafka

**Status:** accepted, 25 December 2026

## Problem

Notifications and reports must follow every change, but must never slow or endanger a booking.
Writing to PostgreSQL and to Kafka in one step is impossible: if one succeeds and the other
fails, an event is either lost or false.

## Options

1. **Send to Kafka after saving.** A crash in between loses the event for good.
2. **An outbox.** The event is a row saved in the same transaction. A relay sends it afterwards.
3. **Read PostgreSQL's change log with Debezium.** No polling, but another large system to run,
   and its events describe table rows and not what happened.

## Decision

Option 2. The relay sends in order and marks rows only after Kafka confirms, so every event
arrives **at least once**. Repeats are handled by the readers, which do it in two ways:

| | Notifications | Analytics |
|---|---|---|
| Repeats | One row per event and person | One row per event |
| Its place in the topic | Kept by Kafka, saved after the work | Kept in PostgreSQL, saved with the work |
| Why | More copies can share the work | The copy can be deleted and rebuilt from the first event |

A bad message is retried 5 times and then moved to a dead-letter topic, so it cannot block the
others. A database outage is waited out for as long as it takes, because every message would
fail. `python -m app.events.redrive` puts dead letters back after a fix.

Events carry numbers and codes only: no name, email, place or medical note.

## What it costs

- An event is sent a moment after the change, and a row is written and later deleted for each.
- Order is kept for each incident, not across incidents.
- After a failed send, a later event can arrive before an earlier one that is sent again. Both
  readers depend on the event's own time and ID, not on arrival order.

## Revisit when

The relay becomes the limit, or another team needs changes we do not publish as events.
