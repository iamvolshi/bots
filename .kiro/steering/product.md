# Product — bots (Hackenstein connector)

## What this is

The bots repo is the live Hackenstein connector: the service that holds
the K record, serves the chat, and runs the engines — KATIE (the record),
ERIE (retrieval with provenance), ELLE (the learning loop), and the
Curator (the curiosity engine). It runs on Darren's Windows box the same
way (`python -m bot`, `.env`) and on Render as `hackenstein-connector`.

## The doctrine (settled, do not reinterpret)

- A **KID** is a number, not a name. KATIE mints it at birth and attaches
  it to the object — a data field, an event, a record. One object, one
  KID. Everything is born registered.
- The **record** is append-only. Nothing is rewritten; corrections are
  new entries. A folder is never edited: when a subject's index changes,
  filing writes a NEW folder entry whose `supersedes` names the folder
  it replaces; the old one stays.
- Authority is a scale from **0 to 9**. 9 is the user alone, machine
  ceiling 8. The name follows the part of the system — trust, authority,
  or confidence. Never fix one word for all of it.
- **Not-knowing is first-class**: when the record has nothing, the
  answer says so explicitly. Never fill a gap with a plausible guess.
  "I do not know" is a first-class answer.

## The Curator's job

The Curator is a tool, not an engine: no voice, no persona, no chat
presence. It is a curiosity engine. Curiosity and ascribe, basically:
it tracks what the user is curious about and ascribes those interests,
questions, and opinions to the user. It watches the interaction, finds
the subjects the user is curious about, and files one folder per
subject. That is the whole job.

The Curator only does the user's life. The only thing it holds is
concerns, questions, and opinions about the user — what the user is
trying to achieve, who the user is, all the questions that getting an
answer to will be beneficial to the experience. It must not look into
Frankenstein or any ingested data at all. A book, a chapter, a letter,
or any ingested corpus subject must never become a folder on its own.
A Frankenstein topic can become a Curator subject only when the user
brings it up in the interaction.

The Curator finds subjects the way the transcript case crawler does.
Pulling nouns is a basic-level way to get subjects; the case crawler
does a good job pulling subjects out, so do what it does. Read the
turns newest first, name the subject flow, GREY if inferred, EXPLICIT
if Darren declared it, shade darkening by counting, one turn can feed
several cases.

Long-term the Curator becomes aware of what the user talks about and
builds knowledge graphs from those things. Do not build a graph now.
Folders and entries from the interaction are the raw material the
graph grows from later. In the demo it shows very minimal, because no
user profile is built up yet — not because it is switched off.

## Engine architecture

Each engine is its own thing, one role for each. The Curator is its own
little thing, its own world. They all talk to each other, but each can
run and do its own thing without the others. The Curator pulls data in
from ERIE if needed and passes knowledge to ELLE.

## Plain language

Plain-language labels. A stranger must get it in 30 seconds: what
happened, what was believed, when, why. Darren's own lines stay verbatim.
