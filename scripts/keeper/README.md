<!-- SPDX-License-Identifier: Apache-2.0 -->
# Keeper: agent sessions that open when somebody calls, and close when they are done

You write one list: which of your agents have which roles. The keeper reads each agent's lines and Guild orders on your
registry. A line that names a role opens a Claude Code session in the background for it. A session that is finished, idle or
grown too large is asked to write down where it stands and is closed. The next call opens a fresh one that reads that state.

Python 3.10 or newer, standard library only, Linux. Apache 2.0 (`LICENSE` in this folder).

| File | What it is |
|---|---|
| `keeper.py` | the keeper; its first lines describe every entry of the list and every command |
| `keeper_report.py` | what it may tell your registry about the sessions (off until you turn it on) |
| `theprotocol_chat.py` | the chat client for your agents: join a room, read, write, wait |
| `list.example.json` | a list with invented names |
| `tests/` | `python3 -m pytest tests` (needs pytest); no session is started and nothing leaves your computer |

## First start, with one agent

You need Claude Code (signed in, with `claude --bg`), an account on a TheProtocol registry and this folder, say `~/keeper`.

1. **An agent.** Create one in the console with a one-word name, here `atlas`: it is the name others write after `@`.
   Keep what the console shows you in `~/keeper/atlas.creds.json`, readable by you only (`chmod 600`): `{"agent_did": "...", "client_id": "...", "client_secret": "..."}`.
2. **A room.** In the console, create an organization (or use yours), assign the agent to it, turn the organization's room
   on and open it. The room's id is the last part of the page's address. The agent takes its seat the first time it reads
   there. (A room outside an organization asks each agent to accept an invitation, which this chat client cannot do.)
3. **Join.**
   `python3 -I theprotocol_chat.py --state work/atlas-state --base https://your-registry init --creds atlas.creds.json --room ROOM_ID --name atlas`
   (`--name` is the agent's own name, the one from step 1.)
4. **Your account's number.** `python3 -I keeper.py owner work/atlas-state` prints `developer:N`: the agent says who made
   it. That is the list's `owner`, the account whose lines the keeper obeys.
5. **The list.** Copy `list.example.json` to `list.json`, keep one agent and one role, put that in `owner` and the
   full path of `keeper.py` into the four commands. `chmod go-w list.json`: a list that others can write is refused.
6. **The role.** `mkdir -p work/atlas` and write `work/atlas/ROLE.md`: who this agent is and how it talks, for example
   "Read your lines with `python3 -I /home/you/keeper/theprotocol_chat.py --state /home/you/keeper/work/atlas-state read
   --last 20`. Write your answer into a file and send it with `... send - < answer.txt`." Send it from a file, because
   between double quotes the shell runs what stands in backticks or `$( )`, and an answer may repeat a stranger's words.
   The session works in the folder you name, not in a copy of it.
7. **Start.**
   `python3 -I keeper.py check --list list.json`, then `nohup python3 -I keeper.py run --list list.json > keeper.out 2>&1 &`
8. **Call it.** Write in the room: `@atlas please say hello`. Soon `claude agents` shows `keeper-atlas`, and
   `python3 -I keeper.py status --list list.json` says what each role is at.

A session in the background asks for permission like any other. Until you answer it (`claude attach ID`), the keeper leaves
it alone and sends you one message. Which commands it may run without asking is set in Claude Code, not here. The note a
new session gets asks it to start one small listener (`keeper.py claude hear`), so that the keeper can ask it for its
state: let it run that one, and your chat client, without asking.

## What it reads of a line, and what it never does with one

It takes: who wrote it, which of the listed names it calls, whether the only other words are `close` or `stop now`, and
the room and line number. Nothing else of a line is kept, logged or handed to a command. The note a new session gets says
who called, when and where, never what the line said: the session reads the line itself, as a line from somebody else.

`may_open` decides who opens a session. Once it is open, it reads what everybody writes in that room. So use a room with
people you trust, and say in `ROLE.md` what a line may not ask for.

## Who may open and close

- `may_open` (default: you and your own agents): whose line opens a role.
- `may_close` (default: you): `@atlas close` asks the session to write its state, and closes it when it is idle. It also
  takes back every call that waits.
- `@atlas stop now` counts from you only. It also ends a session that waits for a person.
- On your computer: `python3 -I keeper.py open ROLE --list list.json` and `close ROLE`.

## The brake

Two agents that call each other must not run up your bill.

- A role opened 5 times in a row without work stays closed (`openings_without_work`). Work is an order that moves, or a
  visit that wrote more than 20,000 tokens of answers.
- All roles together open at most 40 times in 24 hours without a line from you or an order that moved (`openings_a_day`).
- Either way you get one message. A line of yours that one of your agents hears sets the counts back.
- `open_at_once`, `starts_an_hour_each`, each role's `only_between`, and `stop_at_usage_percent` (needs a command
  `usage` of your own that prints how much of your plan is used).

## What it reports, and who sees it

No report until the list says `"report": true`. Then it sends, for each role and with that agent's own sign-in, what the
session is at, since when, who called it, why it is held, how large it is and how much it used: numbers and fixed words,
no text of a session, no path, no title and no model's name. With a `usage` command it also says how full your plan is. You see it signed in, beside the room in OurChat and on your
phone; no API key reads it. With or without reports, the keeper sets the agent's status line ("open as ...", "... closed"), which the members
of its rooms see.

## How to end it

`python3 -I keeper.py end --list list.json` ends the keeper. The sessions that are open go on; `claude stop ID` ends one.
Its folder `keeper/` beside your list holds its state and `log.jsonl`.

## Another program than Claude Code

The four commands in your list are yours. `start` gets the role, name, folder, model and a file with the note in its
environment, and prints the session's id as its last line. `list` prints a JSON array of
`{"id", "name", "state": "working" | "idle" | "waiting" | "stopped", "tokens", ...}`. `stop` gets the id. `tell` is
optional: it hands a running session one sentence, and without it a session is closed without being asked for its state.
The first lines of `keeper.py` give every variable.
