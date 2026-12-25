# 1. One modular backend, not many microservices

**Status:** accepted, 25 December 2026

## Problem

Booking changes an incident, an ambulance and a bed together. If each lived in its own
service, a failure halfway could leave a bed held for a patient with no ambulance.

## Options

1. **One service per area.** Independent scaling, but a booking needs a saga with undo steps.
2. **One codebase with strict modules.** A booking is one database transaction.

## Decision

Option 2. Code is grouped by business area (`incidents`, `dispatch`, `hospitals` and so on).
Only parts that scale or fail differently run as separate processes: the tracking gateway,
the dispatch workers and the event consumers. They share this codebase and image.

## What it costs

- The core scales as one unit.
- Modules can become tangled, because nothing but discipline and review keeps them apart.

## Revisit when

Two teams need to release separately, or one module needs a different database.
