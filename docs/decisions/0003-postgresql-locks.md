# 3. Lock in PostgreSQL, not in Redis

**Status:** accepted, 25 December 2026

## Problem

Two requests must never book the same ambulance or bed, even during a crash.

## Options

1. **A Redis lock with an expiry.** Fast, but the lock and the data live in different
   systems. A paused worker can outlive its lock and still write.
2. **PostgreSQL row locks and unique indexes.** The lock and the change commit together or
   not at all.

## Decision

Option 2. The booking transaction locks the incident, then the ambulance, then the bed,
always in that order. Partial unique indexes on active assignments are the final guard: if
the code is wrong, the second booking fails instead of succeeding.

No lock is held during a call to another service.

## What it costs

- The database limits booking speed.
- Lock order must be kept everywhere, or transactions can deadlock.

## Revisit when

Load tests show lock waits, not travel-time lookups, limiting bookings.
