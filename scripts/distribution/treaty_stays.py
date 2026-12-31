#!/usr/bin/env python3
"""87-TS (V0687), the host side: WHAT STAYS. Before and after a run the other network's three databases are read for what belongs to THIS network:
its trust domain, the name prefix of the suite's throwaway agents, and (after the run) the DIDs of those agents. A table of the other network that
holds more rows mentioning any of them after the run than before must be on the list in `treaty_stays_allowed.json`, with one reason for the table;
a row left in any other table is a FAILURE. A table that could not be read (a timeout, a missing table) is NOT MEASURED, never a pass.

    treaty_stays.py snapshot --network nt261219x91a --needle sandbox-a.theprotocol.cloud --needle treatysuite- --out before.json
    treaty_stays.py judge --before before.json --after after.json [--allowed treaty_stays_allowed.json]
    treaty_stays.py dids --from sbx-alpha --since 2026-12-20T09:00:00Z      the DIDs of the suite's throwaway agents on this network's registry

The databases are read inside their own postgres containers (`docker exec`; the user and database name are the container's own environment, read
by the shell inside it and printed nowhere); each table is asked `SELECT count(*) FROM t WHERE t::text ILIKE ANY (needles)`. Read only; sandbox
containers only.

WHAT of ours stays (session-lead, 2026-12-20): the tables say WHERE something stays, the run also says WHAT. The run's account, agent and organization
on each side carry values nothing else carries (a name, an e-mail, a display name, one free text); after the run each value is searched WHOLE in the
other network's three databases, every column of every table, JSON columns included:

    treaty_stays.py values --network nt261219x91a --values-file fixtures_a.json --out hits_a.json
    treaty_stays.py judge-values --hits hits_a.json [--allowed treaty_stays_hits_allowed.json]

A hit is a table, a column and the kind of value found there. What may be there: the agent's DID, the registry's name, amounts, times, the references
of the payment (those are not fixture values: the tables check above covers them). What may not: a person's name or e-mail, an account id, a free text
nobody sent across on purpose. A hit that is not on the list in `treaty_stays_hits_allowed.json` is a FAILURE. The control: the same search over the
fixtures' OWN network must find the planted values (name and e-mail by their columns, the free text inside a JSON column), or nothing it says counts.
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # `python3 -I` leaves the script's folder off the path
from treaty_walk import Refused, SANDBOX_NAME_RE  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ALLOWED = os.path.join(HERE, "treaty_stays_allowed.json")
DB_CONTAINERS = {"registry": "{p}-db", "ledger": "{p}-teg-db", "store": "{p}-es-db"}
NEEDLE_RE = re.compile(r"^[A-Za-z0-9._:@-]{3,120}$")
BATCH = 25
TABLE_MS = int(os.environ.get("TS_TABLE_MS", "900000"))                # one table alone may take 15 minutes (the event store of a busy sandbox)
STATEMENT_MS = int(os.environ.get("TS_STATEMENT_MS", "240000"))     # a busy box scans the event store slowly: 60 s was too short (2026-12-20)
PASS, FAILED, NOT_MEASURED = "ok", "failed", "not_measured"
DEFAULT_HITS_ALLOWED = os.path.join(HERE, "treaty_stays_hits_allowed.json")
FIXTURE_KINDS = ("account_name", "account_email", "account_display", "account_text", "account_id",
                 "agent_name", "agent_display", "agent_text", "agent_id",
                 "org_name", "org_slug", "org_text", "org_id")
VALUE_RE = re.compile(r"^[^\"'\\\r\n\x00]{8,200}$")      # a fixture value: long enough to be told from an amount, no quote or backslash


def sandbox(container):
    if not SANDBOX_NAME_RE.match(container or ""):
        raise Refused(f"{container!r} is not a sandbox container: the stays check is sandbox only")


def like(needle, strict=True):
    """The LIKE pattern for a needle. A tables-check needle is a plain token (`strict`); a fixture value was already passed by VALUE_RE, so spaces
    and punctuation are fine and only the LIKE wildcards are escaped."""
    if strict and not NEEDLE_RE.match(needle or ""):
        raise ValueError(f"{needle!r} is not a plain needle (letters, digits and . _ : @ -)")
    return "%" + needle.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%") + "%"


def psql(container, sql, timeout=330, statement_ms=None):
    """Rows (lists of text) of one statement run by the container's own psql as its own database user. The statement travels in the environment of
    this one exec (base64), the user and database are read by the shell inside the container."""
    sandbox(container)
    script = ('psql -X -q -At -F "|" -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "SET statement_timeout=' + str(statement_ms or STATEMENT_MS)
              + '" -c "$(echo "$TS_SQL" | base64 -d)"')
    cmd = ["docker", "exec", "-e", "TS_SQL=" + base64.b64encode(sql.encode()).decode(), container, "sh", "-c", script]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip().splitlines()[-1][:200] if (r.stderr or "").strip() else f"exit {r.returncode}")
    return [ln.split("|") for ln in r.stdout.splitlines() if ln.strip() and ln.strip() != "SET"]


def list_tables(container, run=psql):
    return sorted(row[0] for row in run(container, "SELECT tablename FROM pg_tables WHERE schemaname='public'"))


def apart(table, condition):
    """The line on which the rows of `table` that do not meet the list's condition are counted: it is never on the list."""
    return f"{table} (rows without: {condition})"


def count_tables(container, needles, run=psql, only=None):
    """{table: int | None}: rows of each public table whose text form holds a needle; None when the table could not be read. `only` ({table: condition})
    counts apart, for a table the list keeps only some rows of, the rows that do not meet the condition."""
    pats = ", ".join("'" + like(n).replace("'", "''") + "'" for n in needles)
    out = {}
    tables = list_tables(container, run)
    for i in range(0, len(tables), BATCH):
        part = tables[i:i + BATCH]
        sql = " UNION ALL ".join(f"SELECT '{t}', count(*) FROM \"{t}\" WHERE \"{t}\"::text ILIKE ANY (ARRAY[{pats}])" for t in part)
        try:
            for name, n in run(container, sql):
                out[name] = int(n)
        except Exception:  # noqa: BLE001 - one table at a time, so one bad table does not hide the rest
            for t in part:
                try:
                    rows = run(container, f"SELECT count(*) FROM \"{t}\" WHERE \"{t}\"::text ILIKE ANY (ARRAY[{pats}])")
                    out[t] = int(rows[0][0])
                except Exception:  # noqa: BLE001
                    out[t] = None
    for t, condition in (only or {}).items():
        if t not in out:
            continue
        try:
            rows = run(container, f"SELECT count(*) FROM \"{t}\" WHERE \"{t}\"::text ILIKE ANY (ARRAY[{pats}]) AND NOT coalesce(({condition}), false)")
            out[apart(t, condition)] = int(rows[0][0])
        except Exception:  # noqa: BLE001
            out[apart(t, condition)] = None
    return out


def snapshot(prefix, needles, run=psql, only=None):
    return {db: count_tables(tpl.format(p=prefix), needles, run, (only or {}).get(db)) for db, tpl in DB_CONTAINERS.items()}


def check_values(values):
    """{kind: value} -> ({kind: value} that can be searched whole, {kind: why} that cannot). A value shorter than 8 characters (an integer
    account id) cannot be told from an amount or a time by a text search: it is named as not measured, never dropped."""
    good, bad = {}, {}
    for kind, value in (values or {}).items():
        if kind.split("#")[0] not in FIXTURE_KINDS:                  # `agent_name#2`: the run's second agent
            raise ValueError(f"{kind!r} is not a fixture kind ({', '.join(FIXTURE_KINDS)})")
        if value is None or str(value) == "":
            bad[kind] = "the run made no such value"
        elif not VALUE_RE.match(str(value)):
            bad[kind] = ("too short to be told from an amount or a time by a text search" if len(str(value)) < 8
                         else "holds a quote, a backslash or a line break, which the search does not carry")
        else:
            good[kind] = str(value)
    for k1, v1 in good.items():
        for k2, v2 in good.items():
            if k1 != k2 and v2.lower() in v1.lower() and v1.lower() != v2.lower():
                raise ValueError(f"the {k1} holds the {k2}: one hit would read as two kinds; give every value its own letters")
    return good, bad


def _pat(value):
    return "'" + like(value, strict=False).replace("'", "''") + "'"


def columns_of(container, table, run=psql):
    rows = run(container, "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name='" + table.replace("'", "''")
               + "' ORDER BY ordinal_position")
    return [r[0] for r in rows]


def search_values(container, values, run=psql, unread=None):
    """[{table, column, kind, count}] where a fixture value stands whole: a first pass over every table with all values at once (a batch that does not
    finish is asked again one table at a time, with up to TS_TABLE_MS each), then, for the tables with a hit, the kinds that hit, then the columns of
    those. A table that still could not be read is appended to `unread` (never counted as zero hits). Raises when the table list cannot be read."""
    good, _ = check_values(values)
    if not good:
        return []
    unread = unread if unread is not None else []
    kinds = sorted(good)                         # the keys: `kind` or `kind#n`; a hit names the kind
    pats = {k: _pat(good[k]) for k in kinds}
    any_pat = ", ".join(pats[k] for k in kinds)
    tables = list_tables(container, run)
    hit_tables = []
    for i in range(0, len(tables), BATCH):
        part = tables[i:i + BATCH]
        sql = " UNION ALL ".join(f'SELECT \'{t}\', count(*) FROM "{t}" WHERE "{t}"::text ILIKE ANY (ARRAY[{any_pat}])' for t in part)
        try:
            for name, n in run(container, sql):
                if int(n) > 0:
                    hit_tables.append(name)
        except Exception:  # noqa: BLE001 - one table at a time, so one slow table does not hide the rest
            for t in part:
                one = f'SELECT \'{t}\', count(*) FROM "{t}" WHERE "{t}"::text ILIKE ANY (ARRAY[{any_pat}])'
                try:
                    for name, n in run(container, one, timeout=TABLE_MS // 1000 + 60, statement_ms=TABLE_MS):
                        if int(n) > 0:
                            hit_tables.append(name)
                except Exception:  # noqa: BLE001
                    unread.append(t)
    hits = []
    slow = {"timeout": TABLE_MS // 1000 + 60, "statement_ms": TABLE_MS}
    for t in hit_tables:
        try:
            kind_sql = " UNION ALL ".join(f'SELECT \'{k}\', count(*) FROM "{t}" WHERE "{t}"::text ILIKE {pats[k]}' for k in kinds)
            hit_kinds = [k for k, n in run(container, kind_sql, **slow) if int(n) > 0]
            cols = columns_of(container, t, run)
            per_kind = {}
            for k in hit_kinds:
                col_sql = " UNION ALL ".join(f'SELECT \'{c}\', count(*) FROM "{t}" WHERE "{t}"."{c}"::text ILIKE {pats[k]}' for c in cols)
                per_kind[k] = [(c, int(n)) for c, n in run(container, col_sql, **slow) if int(n) > 0]
        except Exception:  # noqa: BLE001 - the table holds a value and could not say which: a hit all the same, never a pass
            hits.append({"table": t, "column": "(not attributed: the table could not be read again in time)", "kind": "unattributed", "count": 1, "key": ""})
            continue
        for k, found in per_kind.items():
            if not found:           # the row text holds it, no single column does (a value split across columns): say so, never lose it
                hits.append({"table": t, "column": "(no single column)", "kind": k.split("#")[0], "count": 1, "key": k})
            for c, n in found:
                hits.append({"table": t, "column": c, "kind": k.split("#")[0], "count": n, "key": k})
    return hits


def control_search(prefix, run=psql):
    """The control of the value search, over the network that is being searched: it reads one agent card the registry holds (a name that passes the
    search's own rules, and its DID), searches both whole with the same code, and the name must be found in `agent_cards.name` (a plain column) and in
    `agent_cards.card_data` (a JSON column). (ok, why, hits). A search that cannot find a value that is there says nothing about a value that is not."""
    rows = run(f"{prefix}-db", "SELECT agent_did, name FROM agent_cards WHERE agent_did IS NOT NULL AND length(name) BETWEEN 8 AND 100 "
                               "AND name !~ '[\"''\\\\]' ORDER BY created_at LIMIT 1")
    if not rows:
        return False, "the registry holds no agent card to run the control on", []
    did, name = rows[0]
    hits = search_values(f"{prefix}-db", {"agent_name": name, "agent_text": did}, run)
    found = [(t, c) for t, c in (("agent_cards", "name"), ("agent_cards", "card_data")) if control_found(hits, "agent_name", t, c)]
    if len(found) == 2:
        return True, "the control found a known name in a plain column and in a JSON column", hits
    return False, f"the control did not find a name that is there in agent_cards.name and agent_cards.card_data (found in {found or 'neither'})", hits


def search_network(prefix, values, run=psql):
    """The value search over one network's three databases: {"network", "searched", "not_searched", "found", "unread"}; a database that could not be read at
    all is None in `found`."""
    good, bad = check_values(values)
    found, unread = {}, {}
    for db, tpl in DB_CONTAINERS.items():
        unread[db] = []
        try:
            found[db] = search_values(tpl.format(p=prefix), good, run, unread=unread[db])
        except Exception as e:  # noqa: BLE001
            found[db] = None
            unread[db] = [f"{type(e).__name__}: {str(e)[:120]}"]
    return {"network": prefix, "searched": len(good), "not_searched": bad, "found": found, "unread": unread}


def values_artifact(prefix, values, not_made=None, allowed=None, run=psql):
    """What the one page reads for one direction: the run's own values of the OTHER side searched in `prefix`'s databases, judged, with the control over the
    same network. {"searched", "rows", "control": [ok, why]}. A value the run could not make is named as not searched, never as clean."""
    res = search_network(prefix, values, run)
    not_searched = dict(res["not_searched"])
    for kind, why in (not_made or {}).items():
        not_searched[kind] = f"not made on the other side: {why}"
    try:
        ok, why, _hits = control_search(prefix, run)
    except Exception as e:  # noqa: BLE001
        ok, why = False, f"the control could not run: {type(e).__name__}: {str(e)[:120]}"
    rows = judge_values(res["found"], not_searched, allowed, res["unread"])
    return {"searched": res["searched"], "rows": rows, "control": [ok, why]}


def load_hits_allowed(path=DEFAULT_HITS_ALLOWED):
    """{(db, table, column, kind): reason}. One reason per hit that may be there, at least 20 characters."""
    if not os.path.exists(path):
        return {}
    out = {}
    for row in json.load(open(path)):
        key = (row["db"], row["table"], row["column"], row["kind"])
        if row["kind"] not in FIXTURE_KINDS:
            raise ValueError(f"{row}: {row['kind']!r} is not a fixture kind")
        if not row.get("reason") or len(row["reason"]) < 20:
            raise ValueError(f"{row}: a hit on the list needs its reason")
        if key in out:
            raise ValueError(f"{key} is on the list twice")
        out[key] = row["reason"]
    return out


def judge_values(found, not_searched=None, allowed=None, unread=None):
    """found = {db: [hit, ...]} (one search per database, or None for a database that could not be read). Every hit not on the list is FAILED; a
    database that could not be read and a value that could not be searched are NOT MEASURED."""
    allowed = allowed or {}
    rows = []
    for db in sorted(found):
        if found[db] is None:
            rows.append({"db": db, "table": "", "column": "", "kind": "", "count": 0, "verdict": NOT_MEASURED, "why": "the database could not be read"})
            continue
        for h in found[db]:
            key = (db, h["table"], h["column"], h["kind"])
            if key in allowed:
                rows.append(dict(h, db=db, verdict=PASS, why=allowed[key]))
            else:
                rows.append(dict(h, db=db, verdict=FAILED, why=f"a {h['kind']} of this run stands whole in {db}.{h['table']}.{h['column']} of the other network "
                                                               f"({h['count']} row(s)) and the list does not say it may"))
    for db in sorted(unread or {}):
        for t in (unread or {})[db]:
            rows.append({"db": db, "table": t, "column": "", "kind": "", "count": 0, "verdict": NOT_MEASURED,
                         "why": f"{db}.{t} could not be read in the time given: no value was looked for there"})
    for kind, why in sorted((not_searched or {}).items()):
        rows.append({"db": "", "table": "", "column": "", "kind": kind, "count": 0, "verdict": NOT_MEASURED, "why": f"{kind}: {why}"})
    return rows


def render_values(rows, searched=0):
    ok = [r for r in rows if r["verdict"] == PASS]
    bad = [r for r in rows if r["verdict"] in (FAILED, NOT_MEASURED)]
    lines = [f"WHAT OF OURS STAYS: {searched} fixture value(s) searched whole in the other network's three databases: {len(ok)} hit(s) on the list, "
             f"{sum(r['verdict'] == FAILED for r in bad)} FAILED, {sum(r['verdict'] == NOT_MEASURED for r in bad)} NOT MEASURED"]
    for r in ok:
        lines.append(f"  on the list: {r['db']}.{r['table']}.{r['column']} holds the {r['kind']}: {r['why']}")
    for r in bad:
        lines.append(f"  {r['verdict'].upper().replace('_', ' ')}: {r['why']}")
    return "\n".join(lines)


def control_found(hits, kind, table, column):
    """The control of the search: over the fixtures' OWN network the planted `kind` must be found in `table`.`column`. True when it was."""
    return any(h["kind"] == kind and h["table"] == table and h["column"] == column and h["count"] > 0 for h in hits or [])


def load_allowed(path=DEFAULT_ALLOWED):
    if not os.path.exists(path):
        return {}
    out = {}
    for row in json.load(open(path)):
        if not row.get("reason") or len(row["reason"]) < 20:
            raise ValueError(f"{row}: a table on the list needs its reason")
        out[(row["db"], row["table"])] = row["reason"]
    return out


def load_only(path=DEFAULT_ALLOWED):
    """{db: {table: condition}} of the entries that keep only some rows of their table (`only`): a row there that does not meet the condition stays red."""
    out = {}
    if os.path.exists(path):
        for row in json.load(open(path)):
            if row.get("only"):
                out.setdefault(row["db"], {})[row["table"]] = row["only"]
    return out


def judge(before, after, allowed=None):
    """[{db, table, before, after, verdict, why}] for every table that changed or could not be read."""
    allowed = allowed or {}
    rows = []
    for db in sorted(set(before) | set(after)):
        b, a = before.get(db) or {}, after.get(db) or {}
        for t in sorted(set(b) | set(a)):
            nb, na = b.get(t), a.get(t)
            if nb is None or na is None:
                rows.append({"db": db, "table": t, "before": nb, "after": na, "verdict": NOT_MEASURED,
                             "why": "the table could not be read" if (t in b and t in a) else "the table is in one snapshot only"})
            elif na > nb:
                if (db, t) in allowed:
                    rows.append({"db": db, "table": t, "before": nb, "after": na, "verdict": PASS, "why": allowed[(db, t)]})
                else:
                    rows.append({"db": db, "table": t, "before": nb, "after": na, "verdict": FAILED,
                                 "why": f"{na - nb} row(s) mentioning this network were left in a table that is not on the list"})
    return rows


def exit_code(rows, snapshots_ok=True):
    return 0 if snapshots_ok and not any(r["verdict"] in (FAILED, NOT_MEASURED) for r in rows) else 1


def render(rows, before=None):
    left = [r for r in rows if r["verdict"] == PASS]
    bad = [r for r in rows if r["verdict"] in (FAILED, NOT_MEASURED)]
    n_tables = sum(1 for v in (before or {}).values() for t in v if " (rows without: " not in t)
    lines = [f"WHAT STAYS: {n_tables} tables of the other network's three databases read before and after: {len(left)} table(s) left rows on the list, "
             f"{sum(r['verdict'] == FAILED for r in bad)} FAILED, {sum(r['verdict'] == NOT_MEASURED for r in bad)} NOT MEASURED"]
    for r in left:
        lines.append(f"  on the list: {r['db']}.{r['table']} {r['before']} -> {r['after']}: {r['why']}")
    for r in bad:
        lines.append(f"  {r['verdict'].upper().replace('_', ' ')}: {r['db']}.{r['table']} {r['before']} -> {r['after']}: {r['why']}")
    return "\n".join(lines)


def dids_of_throwaways(prefix, since_iso, run=psql):
    """DIDs of the suite's throwaway agents (name `treatysuite-...`) created on this network's registry since `since_iso`."""
    if not re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ?$", since_iso or ""):
        raise ValueError("since must be an ISO time like 2026-12-20T09:00:00Z")
    rows = run(f"{prefix}-db", f"SELECT agent_did FROM agent_cards WHERE name LIKE 'treatysuite-%' AND created_at >= '{since_iso.rstrip('Z')}+00' "
                               f"AND agent_did IS NOT NULL")
    return sorted(r[0] for r in rows if r and r[0])


def main(argv=None):
    ap = argparse.ArgumentParser(description="87-TS: what stays in the other network's databases")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s1 = sub.add_parser("snapshot")
    s1.add_argument("--network", required=True)
    s1.add_argument("--needle", action="append", required=True)
    s1.add_argument("--out", required=True)
    s2 = sub.add_parser("judge")
    s2.add_argument("--before", required=True)
    s2.add_argument("--after", required=True)
    s2.add_argument("--allowed", default=DEFAULT_ALLOWED)
    s4 = sub.add_parser("values")
    s4.add_argument("--network", required=True)
    s4.add_argument("--values-file", required=True, help="JSON {kind: value} of the run's fixtures on the OTHER side")
    s4.add_argument("--out", required=True)
    s5 = sub.add_parser("judge-values")
    s5.add_argument("--hits", required=True)
    s5.add_argument("--allowed", default=DEFAULT_HITS_ALLOWED)
    s3 = sub.add_parser("dids")
    s3.add_argument("--from", dest="frm", required=True)
    s3.add_argument("--since", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "snapshot":
            snap = snapshot(a.network, a.needle)
            json.dump({"network": a.network, "needles": a.needle, "tables": snap}, open(a.out, "w"))
            print(f"snapshot of {sum(len(v) for v in snap.values())} tables -> {a.out}")
            return 0
        if a.cmd == "values":
            vals = json.load(open(a.values_file))
            res = search_network(a.network, vals)
            found = res["found"]
            json.dump(res, open(a.out, "w"))
            print(f"searched {res['searched']} value(s) in {a.network}: {sum(len(v or []) for v in found.values())} hit(s) -> {a.out}")
            return 0
        if a.cmd == "judge-values":
            d = json.load(open(a.hits))
            rows = judge_values(d["found"], d.get("not_searched"), load_hits_allowed(a.allowed), d.get("unread"))
            print(render_values(rows, d.get("searched", 0)))
            return exit_code(rows)
        if a.cmd == "dids":
            print("\n".join(dids_of_throwaways(a.frm, a.since)))
            return 0
        before, after = json.load(open(a.before)), json.load(open(a.after))
        rows = judge(before["tables"], after["tables"], load_allowed(a.allowed))
        print(render(rows, before["tables"]))
        return exit_code(rows)
    except Refused as e:
        print("REFUSED:", e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
