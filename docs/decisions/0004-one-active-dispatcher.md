# 4. One active dispatcher, with others on standby

**Status:** accepted, 25 December 2026

## Problem

Booking is safe with many dispatchers, but fairness is not. While one is measuring road times
for a P1, another could give the last free unit to a P3.

## Options

1. **Many workers, each claiming one incident.** More throughput, but P1 is only usually first.
2. **One active worker holding a PostgreSQL advisory lock.** Strict order. The lock belongs to a
   database connection, so it is freed the moment that worker dies and a standby takes over.
3. **A leader election service.** The same result with another system to run.

## Decision

Option 2. The active worker serves the whole queue in order, about twice a second. When no unit
is free it stops the round, so the next free unit goes to the front of the queue.

Booking keeps its own locks and does not rely on this one. If two workers ever overlap, order
could slip for a moment but nothing can be double booked. The tests race five at once.

## What it costs

- Bookings happen one after another, so one worker sets the limit on bookings per second.
- After a crash, a standby needs about a second to notice.

## Revisit when

Load tests show the queue growing while units are free. They did: see
[note 8](0008-rounds-of-bookings.md), which keeps one dispatcher but lets it serve several cases at
a time.
