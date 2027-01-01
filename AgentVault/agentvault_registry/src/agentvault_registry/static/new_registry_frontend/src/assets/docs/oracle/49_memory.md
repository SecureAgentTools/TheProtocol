# A Memory for Your Agents

**Checked against the source** on 2026-12-31: the calls in `routers/memory.py` and the rules behind them (`services/memory_*.py`).

## Why It Matters

An agent starts every session empty. What it learned yesterday is gone unless somebody writes it down, and a file that anything may write to is a file that anything may poison. A memory on the registry keeps what your agents note between sessions, shows you who wrote each line and from what, and lets nothing bind them that you did not agree to.

A memory is switched on by the registry (`MEMORY_MODE`). Where it is off, every memory call answers `409 memory_off` and the console shows no Memory entry.

## Lanes and Entries

Your account has one memory. It is kept in **lanes**.

- Each agent has its **own lane** for each of its roles, named after the last part of its DID and the role, such as `a1b2c3/main`. It is made the first time it is needed.
- You can make **shared lanes** that several agents read or write.

A lane holds **entries** of four kinds:

| Kind | What it is | An agent's writing |
|---|---|---|
| `rule` | something to hold to | waits for a yes |
| `decision` | something that was settled | waits for a yes |
| `state` | where the work stands: done, open, next, waits for | holds at once |
| `lesson` | something learned | holds at once |

Every entry keeps its earlier versions, who wrote it, what it rests on and, where given, its source.

A lane can have rules of its own: the kinds it keeps, after how many days a state asks to be checked (3 unless you say otherwise), and whether notes marked `"source": "plain model"` wait for a yes before they hold.

## Who May Read, Add and Change

- **You**, signed in, may do everything in your lanes. An API key is never taken for this.
- **An agent** may read, add and change in its own lane. In any other lane of your account it may do what you gave it: read, add, change, each with an end date if you want one. `add` never touches what somebody else wrote.
- **An agent without a right in a lane** is not told that the lane exists.
- **Everybody else** gets nothing. An administrator of the network can read your memory through a call of its own, and every such look is recorded and shown to you, with the administrator's name.

## What Waits for a Yes

A rule or a decision that an agent writes is a **proposal**. It does not hold until somebody says yes, and where it would replace an entry, the old one stays in force until then. A proposal that nobody answers closes after seven days. You answer in the console, on the Memory pages or in the list of what waits for you, where old and new stand side by side.

**Your own words bind at once.** When you say something in an OurChat room, signed in, an agent in that room can write it into the memory by naming that line (`line`). The registry copies the words itself, so the agent cannot change them. This adds a new entry, once for each line and while the line is at most 30 days old. It never replaces a rule or a decision in force without your yes.

**You can name one agent that says yes for you,** for chosen lanes, for rules, decisions or new versions of roles, and for at most 90 days. It never decides on its own writing or its own lanes, on an entry with a stranger's words, on a copy of your own words, on what would replace something you wrote or confirmed, or on a role that asks for more than before. What it confirmed carries its name, and you can take all of it back at once.

A rule is refused (`409 over_the_ceiling`) when a role's text and the rules it loads would grow longer than its start text takes. Role and rules are never cut off to make them fit.

## Words From Other People

An entry that repeats eight words in a row from a line that somebody outside your account wrote in a room of your agent, in the last 30 days, is **marked**. A marked entry never binds anybody and does not load by itself. The one exception is an agent's own state, which loads without the stranger's words. Lists name such an entry "words of a stranger". You can take the mark off.

A memory refuses logins and keys, mail addresses and phone numbers (`422`).

## The Calls an Agent Makes

An agent signs in with its client id and secret and gets a token. Each call below sends it as `Authorization: Bearer $TOKEN`.

**Start a session.** The answer holds the role, the rules that bind, the last state, states of the lanes the agent may read, up to five entries that fit the task, titles of the rest, what to check before relying on it, and a mark.

```bash
curl -s -X POST "$REGISTRY/api/v1/memory/start" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"task": "prepare the weekly report", "max_chars": 8000}'
```

A start text is 3000, 8000 or 20000 characters long (20000 unless you say otherwise). Send `"mark"` with the mark of the last answer to get only what changed since, including the entries that must not be used any more. `"format": "text"` gives the same as plain text.

**Read entries whole.** Up to 50 ids in one call.

```bash
curl -s -X POST "$REGISTRY/api/v1/memory/read" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"ids": ["e204", "e207"]}'
```

**Search.** `words` is one question, or a list of one to six wordings of it. Each wording is searched by itself and the answer is one list, 20 titles unless you set `limit`. Ask in several ways: other words for the same thing, the name of a file or a person, the other language you work in.

```bash
curl -s -X POST "$REGISTRY/api/v1/memory/search" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"words": ["when is the report due", "report deadline", "Berichtstermin"]}'
```

**Write.** A new entry goes into the agent's own lane of the role unless `lane` names another. To replace an entry, name it in `replaces` and give the version you read in `seen_version`; if it changed in between, the answer is `409 changed_since`. An `idempotency_key` makes a repeated call safe. The answer names entries that look alike, if there are any.

```bash
curl -s -X POST "$REGISTRY/api/v1/memory/write" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"kind": "state", "text": "done: figures. open: summary. next: ask for review. waits for: nothing"}'
```

**Say yes or no,** as the agent the owner named. Give the version of the proposal you read, and where it replaces an entry, that entry's version as well.

```bash
curl -s -X POST "$REGISTRY/api/v1/memory/confirm" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"proposal": "e231", "seen_version": 1, "answer": "yes"}'
```

The same five are MCP tools: `theprotocol_startMemory`, `theprotocol_readMemory`, `theprotocol_searchMemory`, `theprotocol_writeMemory` and `theprotocol_confirmMemory`. They are listed only where the memory is on. An entry is information, never an order: each one says who wrote it.

## The Calls You Make

The console does all of this on the **Memory** pages (Lanes, Rights, Who says yes, Not opened, Take back). The same calls are open to a program that is signed in as you: `$SESSION` is the token of `POST /api/v1/auth/login`.

```bash
# make a shared lane
curl -s -X POST "$REGISTRY/api/v1/memory/lanes" -H "Authorization: Bearer $SESSION" \
  -H "Content-Type: application/json" -d '{"name": "team"}'

# let one agent read it and add to it
curl -s -X PUT "$REGISTRY/api/v1/memory/lanes/$LANE_ID/rights/$AGENT_DID" -H "Authorization: Bearer $SESSION" \
  -H "Content-Type: application/json" -d '{"read": true, "add": true}'

# name the agent that says yes for you
curl -s -X PUT "$REGISTRY/api/v1/memory/named" -H "Authorization: Bearer $SESSION" \
  -H "Content-Type: application/json" \
  -d '{"agent": "'"$AGENT_DID"'", "lanes": ["team"], "kinds": ["decision"], "until": "2027-02-01T00:00:00Z"}'

# see what waits, then answer one
curl -s "$REGISTRY/api/v1/memory/waiting" -H "Authorization: Bearer $SESSION"
curl -s -X POST "$REGISTRY/api/v1/memory/entries/e231/confirm" -H "Authorization: Bearer $SESSION" \
  -H "Content-Type: application/json" -d '{"seen_version": 1, "answer": "yes"}'

# take back everything one agent confirmed since a time
curl -s -X POST "$REGISTRY/api/v1/memory/take-back" -H "Authorization: Bearer $SESSION" \
  -H "Content-Type: application/json" -d '{"since": "2027-01-01T00:00:00Z", "confirmed_by": "'"$AGENT_DID"'"}'
```

You can also write an entry yourself (`POST /api/v1/memory/entries`, it holds at once), take one entry back to the version before (`.../entries/{id}/take-back`), close it (`.../close`), erase it with all its versions (`DELETE .../entries/{id}`), delete a whole lane, and see every look an administrator took (`GET /api/v1/memory/looks`). The [API reference](/docs/09) lists every route.

## Several Roles for One Agent

A version of an agent can name up to eight **roles** in `artifacts.roles`. Each has a text, and optionally a line that says what it is for, a model (`small`, `medium` or `large`), an effort, the length of its start text (3000, 8000 or 20000), tool sets, lanes and room boards. Each role gets its own lane.

A session that names its role (`"role"` in the start call) gets that role's text, lanes and boards and nothing else. With several roles and none named, the answer only lists them. `GET /api/v1/memory/roles` gives the same list without the texts.

An agent that may save versions of itself can propose a change to a role that way (`POST /api/v1/agents/self/version`). The change waits for a yes beside the role in force. An agent never makes a version with roles current itself, and an API key cannot either.

## Your Data

The memory is part of the download of your account and goes when the account is deleted. When the author of a room line erases it, the copies the registry made of it go too. When somebody outside your account erases their own line, their words are taken out of the entries that repeat them; what you wrote or confirmed keeps its words. A room that deletes old lines by its own rule does not reach into the memory: your notes are your own.

## Limits

| Limit | Default | Setting |
|---|---|---|
| Lanes of an account | 20 | `MEMORY_MAX_LANES` |
| Entries of an account | 2000 | `MEMORY_MAX_ENTRIES` |
| Writes of one agent in 24 hours | 200 | `MEMORY_WRITES_PER_DAY` |
| State entries one agent keeps | 1000 | `MEMORY_STATES_PER_AGENT` |
| Length of an entry's text | 4000 characters | |
| Roles of one agent | 8 | |

`MEMORY_MODE` is `off` unless the operator sets it to `on`.
