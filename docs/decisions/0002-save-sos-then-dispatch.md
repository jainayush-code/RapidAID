# 2. Save the SOS first, then dispatch in a worker

**Status:** accepted, 25 December 2026

## Problem

Dispatch needs road times from another service, which can be slow. If that ran inside the
SOS request, a slow or crashed dispatch could lose the call for help.

## Options

1. **Dispatch inside the request.** The caller sees a unit at once, but waits on every
   dependency, and a crash may lose the request.
2. **Save, reply 202, and let a worker dispatch.** The database row is the queue.
3. **Save, then send to a message broker.** Adds a second system that must be up before
   anyone gets help.

## Decision

Option 2. A waiting row stays in the table until a unit is booked for it, so a crash loses
nothing. How several workers share the queue is decided in
[note 4](0004-one-active-dispatcher.md).

## What it costs

- The caller briefly sees "finding help" with no unit named.
- Workers poll the database, so there is a small delay and a constant light load.

## Revisit when

Polling becomes a measurable part of the time to first offer.
