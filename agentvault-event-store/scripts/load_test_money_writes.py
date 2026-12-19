"""86-E0 (ES-0): a load test of the event store's money-write path, at rising rates, against a COPY of a store.

WHAT IT MEASURES. The store's own consumer code (`services.kafka_consumer._process_batch`: the sorted advisory locks per money
DID, the bulk INSERT with its triggers, the commit) fed LedgerBalanceChanged events at an offered rate, the way the Kafka
consumer feeds it: an open-loop arrival stream, each worker taking what is waiting (up to the batch size) and writing it in
one transaction. Each worker is its OWN OS PROCESS with its own pool, as the store's `uvicorn --workers N` runs them, so the
Python cost per event is paid per process as it is in production. The five write-path series of 86-E0 are read from the
processes' own registries, and the same quantities are timed from outside (the client side), so the two can be compared.

WHAT IT NEVER TOUCHES. A live store. The driver refuses to run unless the database carries the table `e0_copy_marker`, which
only the restored copy has (the live stores do not), so a mistaken DATABASE_URL stops here. No Kafka broker is involved: the
queue is in memory, the broker's own latency is not part of the reading (the design's lag trigger reads the broker, this reads
the store's side of it).

EVENTS. Net-zero transfers in the shape the TEG's outbox sends (kind "transfer", two entries, or three with the fee collector),
keyed by a deterministic idempotency key, between accounts of the copy that hold a balance. Some receivers are the hot system
accounts every real batch touches. 2 % of events are redelivered later (same id, same key) and 1 % twice in one batch, so the
ON CONFLICT path is part of the load. Because every event nets to zero, the copy's supply delta must stay 0.0 before, during
(one statement, sampled mid-step) and after; the run stops at the first reading that is not.

Run (inside the event store image, the copy's source mounted):
  python scripts/load_test_money_writes.py --ladder 25,50,100 --seconds 30 --workers 2 --out /out/ladder.json
"""
import argparse
import asyncio
import json
import logging
import math
import os
import random
import subprocess
import sys
import time
import uuid
from collections import deque, namedtuple
from datetime import datetime, timezone
from decimal import Decimal, getcontext

getcontext().prec = 60
TP = namedtuple("TP", "topic partition")
TOPIC = "theprotocol.events.financial"
HOT_ACCOUNTS = ["teg:system:fee_collector", "did:theprotocol:teg_system_fx_reserve"]
SERIES = {
    "txn": ("eventstore_kafka_batch_transaction_seconds", {}),
    "insert": ("eventstore_write_step_seconds", {"step": "insert"}),
    "pool": ("eventstore_db_pool_checkout_seconds", {}),
    "lag": ("eventstore_kafka_consumer_lag_seconds", {"topic": TOPIC}),
}
TRIGGERS = {"batch_p95_s": 0.250, "lag_p95_s": 5.0}


def quantile(sorted_vals, q):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def hist_quantile(buckets, q):
    """histogram_quantile over {le(float): cumulative count} (the way Prometheus reads it)."""
    les = sorted(buckets)
    total = buckets[les[-1]] if les else 0
    if total <= 0:
        return None
    rank = q * total
    prev_le, prev_c = 0.0, 0.0
    for le in les:
        c = buckets[le]
        if c >= rank:
            if math.isinf(le):
                return prev_le
            if c == prev_c:
                return le
            return prev_le + (le - prev_le) * (rank - prev_c) / (c - prev_c)
        prev_le, prev_c = le, c
    return prev_le


def registry_buckets(name, labels):
    from prometheus_client import REGISTRY
    out = {}
    for fam in REGISTRY.collect():
        if fam.name != name:
            continue
        for s in fam.samples:
            if s.name == name + "_bucket" and all(s.labels.get(k) == v for k, v in labels.items()):
                out[float(s.labels["le"])] = s.value
    return out


def registry_value(name, labels):
    from prometheus_client import REGISTRY
    return REGISTRY.get_sample_value(name, labels or None) or 0.0


# ------------------------------------------------------------------------------------------------ the worker process

def make_event(run, n, accounts, senders, rnd):
    kind3 = rnd.random() < 0.33
    sender = rnd.choice(senders)
    receiver = rnd.choice(HOT_ACCOUNTS[1:]) if rnd.random() < 0.25 else rnd.choice(accounts)
    if receiver == sender:
        receiver = accounts[(accounts.index(receiver) + 1) % len(accounts)]
    amt = Decimal(rnd.randint(1, 1000)) * Decimal("0.000001")
    if kind3:
        fee = (amt * Decimal("0.005")).quantize(Decimal("0.000000000000000001"))
        entries = [(sender, -(amt + fee)), (receiver, amt), (HOT_ACCOUNTS[0], fee)]
    else:
        entries = [(sender, -amt), (receiver, amt)]
    key = f"ledger-tx-e0load-{run}-{n}"
    return {
        "id": str(uuid.uuid4()), "event_type": "LedgerBalanceChanged", "aggregate_id": key, "aggregate_type": "Ledger",
        "idempotency_key": key, "source_service": "teg-balance-outbox", "version": 1,
        "timestamp": datetime.now(timezone.utc).isoformat(), "metadata": {"e0_load": run},
        "data": {"net": "0E-18", "ref": str(uuid.uuid4()), "kind": "transfer", "txid": 10_000_000_000 + n, "unit": "SBXA",
                 "frame": "teg-layer",
                 "entries": [{"agent_did": d, "delta_liquid": format(v, "f"), "delta_staked": "0"} for d, v in entries]},
    }


async def worker_main(cfg):
    from sqlalchemy import text
    from src.database.connection import AsyncSessionLocal
    from src.services import kafka_consumer as kc

    kc.KAFKA_BATCH_SIZE = cfg["batch_size"]
    failures = []

    class H(logging.Handler):
        def emit(self, record):
            if "Batch failed" in record.getMessage():
                failures.append(record.getMessage())

    logging.getLogger("src.services.kafka_consumer").addHandler(H())

    rnd = random.Random(cfg["seed"])
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(text("SELECT agent_did, liquid_balance FROM materialized_balances"))).all()
    pool = [r[0] for r in rows if not r[0].startswith("teg:system") and "teg_system" not in r[0]]
    rich = [r[0] for r in rows if r[1] is not None and Decimal(str(r[1])) > 5 and r[0] in set(pool)]
    accounts = rnd.sample(pool, min(3000, len(pool)))
    senders = rnd.sample(rich, min(1500, len(rich)))
    assert len(senders) > 50, "too few accounts hold a balance in the copy"

    run, wid = cfg["run"], cfg["wid"]
    rate = cfg["rate"] / cfg["workers"]
    start, warm, secs = cfg["start_epoch"], cfg["warmup"], cfg["seconds"]
    t_meas, t_end = start + warm, start + warm + secs
    deadline = t_end + cfg["drain_max"]
    queue = deque()
    state = {"produced": 0, "committed": 0, "win_committed": 0, "stored": 0, "batches": 0, "dups_skipped": 0, "peak_queue": 0, "gen_done": False}
    batch_dts, batch_sizes, lags, lag_records_max = [], [], [], [0]
    Msg = namedtuple("Msg", "offset timestamp")

    class FakeConsumer:
        def highwater(self, tp):
            return state["produced"]

    fake = FakeConsumer()
    redeliver = []
    await asyncio.sleep(max(0.0, start - time.time()))

    async def generator():
        n = wid * 10_000_000
        tick = 0.005
        base = time.time()
        sent = 0
        while time.time() < t_end:
            due = int((time.time() - base) * rate)
            while sent < due:
                ev = make_event(run, n, accounts, senders, rnd)
                n += 1
                sent += 1
                now = time.time()
                queue.append((ev, now, state["produced"], True))
                state["produced"] += 1
                if rnd.random() < 0.02:
                    redeliver.append((ev, now + rnd.uniform(0.2, 2.0)))
                if rnd.random() < 0.01:
                    queue.append((ev, now, state["produced"], False))
                    state["produced"] += 1
            while redeliver and redeliver[0][1] <= time.time():
                ev, _ = redeliver.pop(0)
                queue.append((ev, time.time(), state["produced"], False))
                state["produced"] += 1
            state["peak_queue"] = max(state["peak_queue"], len(queue))
            await asyncio.sleep(tick)
        state["gen_done"] = True

    snap0 = {}

    async def consumer():
        while True:
            if not queue:
                if state["gen_done"] or time.time() > deadline:
                    return
                await asyncio.sleep(0.001)
                continue
            if time.time() > deadline:
                return
            take = []
            while queue and len(take) < cfg["batch_size"]:
                take.append(queue.popleft())
            t0 = time.perf_counter()
            stored = await kc._process_batch([t[0] for t in take])
            dt = time.perf_counter() - t0
            now = time.time()
            batch = {TP(TOPIC, 0): [Msg(t[2], t[1] * 1000.0) for t in take]}
            kc._observe_lag(batch, fake)
            lag_records_max[0] = max(lag_records_max[0], registry_value("eventstore_kafka_consumer_lag_records", {"topic": TOPIC}))
            if take[0][1] >= t_meas:      # measured: the batch began waiting after the warm-up ended
                batch_dts.append(dt)
                batch_sizes.append(len(take))
                state["batches"] += 1
                state["stored"] += len(stored)
                for ev, arrived, _off, first in take:
                    if first and arrived >= t_meas:
                        lags.append(now - arrived)
                state["committed"] += len(take)
                if now <= t_end:     # committed inside the measured window: the rate the store SUSTAINED (the drain after it is not)
                    state["win_committed"] += len(take)

    async def readers():
        n = cfg["readers"]
        if not n:
            return
        reads = [0]

        async def one():
            while time.time() < t_end:
                async with AsyncSessionLocal() as s:
                    await s.execute(text("SELECT liquid_balance, staked_balance FROM materialized_balances WHERE agent_did = :d"),
                                    {"d": rnd.choice(accounts)})
                reads[0] += 1
        await asyncio.gather(*(one() for _ in range(n)))
        state["reads"] = reads[0]

    async def baseline():
        await asyncio.sleep(max(0.0, t_meas - time.time()))
        for k, (name, labels) in SERIES.items():
            snap0[k] = registry_buckets(name, labels)

    tasks = [asyncio.create_task(baseline()), asyncio.create_task(generator()), asyncio.create_task(consumer()),
             asyncio.create_task(readers())]
    await asyncio.gather(*tasks)
    series = {}
    for k, (name, labels) in SERIES.items():
        now_b = registry_buckets(name, labels)
        series[k] = {str(le): now_b.get(le, 0) - snap0.get(k, {}).get(le, 0) for le in now_b}
    drained = not queue
    return {
        "wid": wid, "produced": state["produced"], "committed": state["committed"], "win_committed": state["win_committed"], "stored": state["stored"],
        "batches": state["batches"], "backlog_at_end": len(queue), "drained": drained, "peak_queue": state["peak_queue"],
        "batch_failures": len(failures), "reads": state.get("reads", 0), "lag_records_max": lag_records_max[0],
        "batch_dts": batch_dts, "batch_sizes": batch_sizes, "lags": lags, "series": series,
    }


# ------------------------------------------------------------------------------------------------ the orchestrator

async def supply_delta(session):
    from sqlalchemy import text
    row = (await session.execute(text(
        "SELECT s.tokens_issued, s.tokens_destroyed, COALESCE(s.transit_net, 0), "
        "(SELECT COALESCE(SUM(liquid_balance + staked_balance), 0) FROM materialized_balances), "
        "(SELECT COUNT(*) FROM materialized_balances WHERE liquid_balance < 0 OR staked_balance < 0) "
        "FROM supply_summary s WHERE s.id = 1"))).first()
    issued, destroyed, transit, circ, neg = (Decimal(str(row[0])), Decimal(str(row[1])), Decimal(str(row[2])), Decimal(str(row[3])), int(row[4]))
    return (issued - destroyed + transit) - circ, neg


def load_gate():
    try:
        return float(open("/proc/loadavg").read().split()[0])
    except Exception:
        return 0.0


def merge_series(per_worker, key):
    out = {}
    for w in per_worker:
        for le, c in w["series"][key].items():
            out[float(le)] = out.get(float(le), 0) + c
    return out


async def run_step(args, label, rate, seconds, workers, readers):
    from src.database.connection import AsyncSessionLocal
    run = f"{args.run}-{label}"
    start = time.time() + 6.0
    procs = []
    for wid in range(workers):
        cfg = {"run": run, "wid": wid, "rate": rate, "workers": workers, "seconds": seconds, "warmup": args.warmup,
               "start_epoch": start, "batch_size": args.batch_size, "readers": readers // workers if readers else 0,
               "drain_max": args.drain_max, "seed": hash((args.run, label, wid)) & 0xFFFFFFFF}
        procs.append(subprocess.Popen([sys.executable, os.path.abspath(__file__), "--worker", json.dumps(cfg)],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    mid = start + args.warmup + seconds / 2
    await asyncio.sleep(max(0.0, mid - time.time()))
    async with AsyncSessionLocal() as s:
        d_mid, neg_mid = await supply_delta(s)
    outs = await asyncio.get_event_loop().run_in_executor(None, lambda: [p.communicate(timeout=seconds + args.drain_max + 120) for p in procs])
    res = []
    for p, (o, e) in zip(procs, outs):
        if p.returncode != 0:
            raise RuntimeError(f"worker failed rc={p.returncode}: {e[-800:]}")
        res.append(json.loads(o.strip().splitlines()[-1]))
    dts = sorted(x for w in res for x in w["batch_dts"])
    sizes = sorted(x for w in res for x in w["batch_sizes"])
    lags = sorted(x for w in res for x in w["lags"])
    committed = sum(w["committed"] for w in res)
    out = {
        "label": label, "offered_per_s": rate, "workers": workers, "readers": readers, "seconds": seconds,
        "committed": committed, "stored_new": sum(w["stored"] for w in res),
        "sustained_per_s": round(sum(w["win_committed"] for w in res) / seconds, 1), "achieved_per_s": round(committed / seconds, 1),
        "batches": sum(w["batches"] for w in res), "batch_size_p50": quantile(sizes, 0.5), "batch_size_p95": quantile(sizes, 0.95),
        "batch_size_max": sizes[-1] if sizes else None,
        "client_batch_p50_s": quantile(dts, 0.5), "client_batch_p95_s": quantile(dts, 0.95), "client_batch_p99_s": quantile(dts, 0.99),
        "client_batch_max_s": dts[-1] if dts else None,
        "lag_p50_s": quantile(lags, 0.5), "lag_p95_s": quantile(lags, 0.95), "lag_p99_s": quantile(lags, 0.99),
        "lag_max_s": lags[-1] if lags else None,
        "lag_records_max": max(w["lag_records_max"] for w in res), "peak_queue": max(w["peak_queue"] for w in res),
        "backlog_at_end": sum(w["backlog_at_end"] for w in res), "drained": all(w["drained"] for w in res),
        "batch_failures": sum(w["batch_failures"] for w in res), "reads_per_s": round(sum(w["reads"] for w in res) / seconds, 1),
    }
    for k in SERIES:
        b = merge_series(res, k)
        out[f"store_{k}_p50_s"] = hist_quantile(b, 0.5)
        out[f"store_{k}_p95_s"] = hist_quantile(b, 0.95)
        out[f"store_{k}_p99_s"] = hist_quantile(b, 0.99)
        out[f"store_{k}_count"] = b[max(b)] if b else 0
    async with AsyncSessionLocal() as s:
        d_end, neg_end = await supply_delta(s)
    out["delta_mid"], out["delta_end"] = str(d_mid), str(d_end)
    out["negative_accounts_end"] = neg_end
    out["tripped"] = bool(
        (out["client_batch_p95_s"] or 0) > TRIGGERS["batch_p95_s"] or (out["lag_p95_s"] or 0) > TRIGGERS["lag_p95_s"]
        or out["backlog_at_end"] > 0 or out["sustained_per_s"] < 0.95 * rate)
    return out


async def orchestrate(args):
    from sqlalchemy import text
    from src.database.connection import AsyncSessionLocal, engine
    async with AsyncSessionLocal() as s:
        try:
            marker = (await s.execute(text("SELECT source FROM e0_copy_marker LIMIT 1"))).scalar_one_or_none()
        except Exception:
            marker = None
        if not marker:
            print("REFUSED: this database carries no e0_copy_marker, so it is not the load-test copy", file=sys.stderr)
            sys.exit(3)
        d0, neg0 = await supply_delta(s)
        events0 = (await s.execute(text("SELECT count(*) FROM events"))).scalar_one()
    print(f"copy: {marker}; events {events0}; delta before {d0}; negative accounts {neg0}", flush=True)
    if d0 != 0:
        print("REFUSED: the copy's delta is not 0 before the run", file=sys.stderr)
        sys.exit(4)
    results = {"started": datetime.now(timezone.utc).isoformat(), "copy": marker, "events_before": events0, "delta_before": str(d0),
               "triggers": TRIGGERS, "batch_size": args.batch_size, "steps": []}
    plan = []
    for r in [float(x) for x in args.ladder.split(",") if x]:
        plan.append((f"r{int(r)}w{args.workers}", r, args.seconds, args.workers, args.readers))
    for spec in [x for x in args.extra.split(",") if x]:
        label, rate, secs, w, rd = spec.split(":")
        plan.append((label, float(rate), float(secs), int(w), int(rd)))
    consecutive = 0
    for label, rate, secs, w, rd in plan:
        if load_gate() > 40:
            print(f"STOP: host load {load_gate()} is above the gate (40)", flush=True)
            results["stopped"] = "load gate"
            break
        step = await run_step(args, label, rate, secs, w, rd)
        results["steps"].append(step)
        print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in step.items() if not k.startswith("store_")}), flush=True)
        if step["delta_mid"] != "0E-18" and Decimal(step["delta_mid"]) != 0 or Decimal(step["delta_end"]) != 0:
            print(f"STOP: the supply delta left 0 ({step['delta_mid']} / {step['delta_end']})", flush=True)
            results["stopped"] = "delta"
            break
        consecutive = consecutive + 1 if step["tripped"] and label.startswith("r") else 0
        if consecutive >= 2 and args.stop_after_trips:
            print("STOP: two steps in a row tripped a trigger", flush=True)
            results["stopped"] = "two trips"
            break
    async with AsyncSessionLocal() as s:
        d1, neg1 = await supply_delta(s)
        events1 = (await s.execute(text("SELECT count(*) FROM events"))).scalar_one()
    results.update({"events_after": events1, "delta_after": str(d1), "negative_accounts_after": neg1, "finished": datetime.now(timezone.utc).isoformat()})
    await engine.dispose()
    if args.out:
        with open(args.out, "w") as f:
            json.dump(results, f, indent=1)
    print(f"events {events0} -> {events1}; delta after {d1}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker")
    ap.add_argument("--ladder", default="")
    ap.add_argument("--extra", default="", help="label:rate:seconds:workers:readers,...")
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--warmup", type=float, default=4)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--readers", type=int, default=0)
    ap.add_argument("--batch-size", type=int, default=200)
    ap.add_argument("--drain-max", type=float, default=20)
    ap.add_argument("--stop-after-trips", action="store_true")
    ap.add_argument("--run", default=time.strftime("%H%M%S"))
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.worker:
        cfg = json.loads(args.worker)
        out = asyncio.run(worker_main(cfg))
        print(json.dumps(out))
        return
    asyncio.run(orchestrate(args))


if __name__ == "__main__":
    main()
