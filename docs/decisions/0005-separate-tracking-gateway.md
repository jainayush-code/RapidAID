# 5. Live tracking is a separate program that may fail

**Status:** accepted, 25 December 2026

## Problem

Tracking holds a connection for every driver and every open screen, and takes 500 position
reports a second at the target size. Booking needs few connections and must never wait.

## Decision

A separate gateway holds all live connections. It shares the code and image of the API but
runs, scales and restarts alone.

- **Positions** go to Redis at once and to PostgreSQL in one batch every 5 seconds. Dispatch
  reads PostgreSQL, so it works without Redis or the gateway.
- **One picture a second** is read from the database and sent to everyone. Ten screens cost the
  same queries as one. Callers get only their own trip, cut from the same picture.
- **"Your trip changed"** is the only message a driver gets, with no details. The screen then
  asks the API. A lost message causes a short delay, never a wrong screen.
- **Screens repair themselves.** Silence counts as a lost connection. They say so, reconnect
  after a random wait, and meanwhile ask the API directly.

## What it costs

- The map may be about 2 seconds old, and the position dispatch uses about 5.
- The whole city is sent every second, even if little changed. At 2,000 units that is a large
  message, so sending only changes may be needed later.
- If the gateway is killed, up to 5 seconds of positions are lost. A normal restart saves them.

## Revisit when

Building and sending the picture takes a large part of its second. In the load test, with 3,200
units and up to 3,000 open incidents, there was still room.
