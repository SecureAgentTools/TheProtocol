<!-- SPDX-License-Identifier: Apache-2.0 -->
# The memory on a command line, in a harness and for a plain model

These programs are under the Apache 2.0 licence (`LICENSE` in this folder).

Two programs, Python's standard library only. They use the registry's memory calls (`/api/v1/memory/...`), so the registry's
memory has to be on.

## Who signs in

A role signs in as its own agent. Put the agent's three values into a file only you can read, mode 600, by default
`~/.theprotocol-memory/agent.json`:

```json
{"registry": "https://registry.example", "client_id": "...", "client_secret": "..."}
```

The address is https (plain http only to this computer). An agent with several roles names one with `--role`; with none named
the programs print the roles and stop.

## The calls

```
python3 memory.py start --role writer --task "the autumn catalogue"
python3 memory.py search --role writer "price list" "when do prices change"
python3 memory.py read --role writer e3
python3 memory.py write --role writer --kind state --replaces e2 --seen 1 "done: ... open: ... next: ..."
python3 memory.py send
```

## In a harness

```
python3 memory.py hook-settings --role writer
```

prints the lines for Claude Code's settings: the brief is loaded when a session starts, resumes, is cleared or is shortened.
A harness without start hooks reads the brief as a file, written before its start:

```
python3 memory.py file --role writer --out MEMORY_BRIEF.md
```

## A plain model

```
python3 runner.py --role researcher --model-url http://127.0.0.1:8080/v1 --model NAME "the question"
```

Any server that speaks the common chat format will do. `--window` is the model's context window (default 4,000 tokens); a
quarter stays free for the answer. Role and rules go in whole, or nothing is asked (exit 3). `--no-memory` asks the question
alone, to compare. A key for the model goes into `$MODEL_API_KEY` or `--key-file`; it is never sent to the registry.

After the answer the runner asks the model for notes and keeps one state (`--no-notes` keeps nothing). Its state takes the
place of its own last one only: a state that a session or a person wrote stays as it is, with the runner's beside it, because
a small model leaves things out. With `--lessons` it also keeps at most three lessons, never a rule or a decision. That is off
unless asked for, because a small model writes much filler, and a lesson stays where others find it.

## Without a connection

The last brief is used, with its age. A state or lesson that could not be sent waits in a file of yours under
`~/.theprotocol-memory/` and is sent once, at the next call that reaches the registry. Where the entry it was to replace has
changed meanwhile, both are kept. What the registry refuses for good is moved to `refused/` and named.

## Exit codes

0 done; 1 refused or set up wrongly (the words say what); 2 name a role; 3 role and rules do not fit the window; 4 not reached.
The hook always ends with 0: it never fails a session's start, and what is wrong stands in the text it prints.

## Tests

```
python3 -m pytest scripts/memory/tests
```
