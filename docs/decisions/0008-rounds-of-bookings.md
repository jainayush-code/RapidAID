# 8. Book in rounds: search together, choose in order, book together

**Status:** accepted, 25 December 2026. Changes how [note 4](0004-one-active-dispatcher.md) works,
but keeps its promise.

## Problem

One dispatcher served one case at a time, so that a P1 always came first. The load test showed
the price. Each booking is more than a dozen short questions to the database, and nearly all of the time
is spent waiting for the answers.

## Options

1. **Several dispatchers.** Faster, but a P3 could take the last unit while another copy is still
   searching for a P1.
2. **Rounds.** Search for up to 25 cases side by side, choose for all of them in memory, and book
   them side by side.

## Decision

Option 2. Only choosing needs an order, and it takes no time, so it is done strictly in queue
order: first the units, then the beds. The queue is read again before every round.

Row locks and unique indexes remain the final guard, because drivers and callers can still
change things in the middle of a round.

## What it costs

- A P1 that arrives during a round waits for that round to end, a fraction of a second.
- Anything cases compete for must be shared out in memory too. Beds were forgotten at first, and
  a test caught it: see the [engineering log](../engineering-log.md).
