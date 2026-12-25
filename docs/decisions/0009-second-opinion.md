# 9. A second opinion on severity that can only raise it

**Status:** accepted, 26 December 2026

## Problem

A caller presses three answers and one kind. Frightened people press the wrong ones, and then write
in the note what matters: "her face is drooping". The fixed rules never read that note.

## Options

1. **Ask more questions.** Safer rules, but every question delays the call for help.
2. **Look for words in the note.** Free, instant, works offline. Understands nothing.
3. **Ask a language model.** Understands, also in Hindi, but is slow, costs money, can be down and
   can be wrong.

## Decision

2 and 3, with different places in the system.

- **The word list runs while the SOS is saved.** It takes microseconds and depends on nothing.
- **The language model is asked afterwards, by a program of its own.** Dispatch has already begun.
  Slow, down, wrong or switched off, it never delays or loses a call.
- **Neither can lower a severity.** Only a dispatcher can, with a reason, and is then never
  overruled.
- **Any service with the common chat interface works.** Address, model and key are settings.

The note is text from a stranger, so it may contain instructions. The model therefore has no power
worth abusing: it can answer with a level and one word from a fixed list, and nothing else is
accepted. The worst a trick can do is make the caller's own case look more serious, which a caller
can do anyway by pressing "not breathing".

Only the note and the kind of call are sent. Never who, where or when. On the public demo it is
switched off, and notes are not even kept.

## Results

[How it was measured, and the numbers](../triage.md). In short: on plain wording the word list
finds nearly everything. When people describe danger in a roundabout way it finds almost nothing.

## What it costs

- More P1 cases than there really are. A false alarm can take an advanced unit from someone.
- With the language model on, medical notes leave the system. A real service would need a contract
  about that, and consent.
