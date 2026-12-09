"""V0682 82-S1 (D33 B, F23's first half): a TEG starts from the last licence verdicts it kept, not from nothing.

A TEG copies its registry's licence verdicts every TEG_LICENCE_REFRESH_SECONDS (core/licence_gate) and, before its
first copy, refuses nobody. So for up to a minute after every TEG start (and for as long as its registry cannot be
read), a frame whose licence the registry refuses could still cross. The TEG now keeps the copy it holds in its own
database (system_config, key federation_licence_verdicts) whenever the copy changes, and loads it at start, before it
serves (main.py's lifespan): a refused frame stays refused from the first request. Nothing else changes: the first good
read of the registry replaces the kept copy, a failed read keeps it, a missing or unreadable copy starts as before, and
this frame's own trust domain is never refused.

Integration test (real Postgres) against a THROWAWAY database (DATABASE_URL), never a production schema. A "restart" is
this module's state as at import, then what the lifespan does before it serves. Runner style (python
tests/test_licence_verdicts_kept_v0682.py) for the CI job's "<passed>/<total> passed".

RED on 6867c2cc9: nothing is kept, so after a restart a refused frame crosses until the registry is read, and the
lifespan and the loop name no kept copy. The controls (no copy kept: nobody refused until the first read; an unreadable
copy starts as before; the own domain is never refused) pass on both.
"""
import asyncio
import inspect
import json
import os
import signal
import sys
import time

sys.path.insert(0, "/app")

OWN = "sandbox-a.theprotocol.cloud"
PEER = "sandbox-b.theprotocol.cloud"
os.environ["SPIRE_TRUST_DOMAIN"] = OWN
os.environ.pop("TEG_FEDERATION_LICENCE_MODE", None)

from sqlalchemy import create_engine                                              # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402

from src.teg_core_service.database.models import Base, SystemConfig               # noqa: E402
from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
import src.teg_core_service.core.licence_gate as lg                               # noqa: E402

KEY = "federation_licence_verdicts"
PEER_ID = f"spiffe://{PEER}/service/sbx-beta-registry"
OWN_ID = f"spiffe://{OWN}/service/sbx-alpha-registry"

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)


def payload(refused=(PEER,), mode="enforce", local=OWN):
    return {"mode": mode, "local_trust_domain": local, "refused": list(refused),
            "verdicts": {PEER: "revoked" if PEER in refused else "licensed"}}


def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


def kept():
    db = SessionLocal()
    try:
        value = db.query(SystemConfig.value).filter(SystemConfig.key == KEY).scalar()
        return None if value is None else json.loads(value)
    finally:
        db.close()


def put_kept(value):
    db = SessionLocal()
    try:
        db.query(SystemConfig).filter(SystemConfig.key == KEY).delete()
        db.add(SystemConfig(key=KEY, value=value))
        db.commit()
    finally:
        db.close()


def restart():
    """A new worker: the module's state as at import, then what the lifespan does before the TEG serves."""
    lg._STATE.clear()
    lg._STATE.update(mode="off", local="", refused=frozenset(), verdicts={}, loaded_at=0.0, last_error="")
    lg._WARNED.clear()
    start = getattr(lg, "load_stored_verdicts", None)
    if start is not None:
        start()


def cycle(answer):
    """One cycle of the refresh loop, with the registry answering `answer` (an exception: the read fails)."""
    async def fetch():
        if isinstance(answer, Exception):
            raise answer
        return answer
    step = getattr(lg, "refresh_and_keep", None)
    if step is not None:
        return asyncio.run(step(fetch=fetch))
    return asyncio.run(lg.refresh_once(fetch=fetch))


def refused(spiffe_id):
    return lg.refusal(spiffe_id) is not None


# ------------------------------------------------------------------------------------------------ the scenarios
def test_a_restart_starts_from_the_kept_copy():
    fresh_db()
    restart()
    assert cycle(payload()) is True and refused(PEER_ID)
    k = kept()
    assert k is not None and k["refused"] == [PEER] and k["mode"] == "enforce", k
    restart()                                          # the registry has not been read since
    assert refused(PEER_ID), "a refused frame crosses after a restart until the registry is read"
    s = lg.status()
    assert s["mode"] == "enforce" and s["refused"] == [PEER] and s.get("source") == "stored" and s.get("stored_at"), s


def test_a_failed_read_after_a_restart_keeps_the_kept_copy():
    fresh_db()
    restart()
    cycle(payload())
    restart()
    assert cycle(OSError("registry unreachable")) is False
    assert refused(PEER_ID) and lg.status().get("source") == "stored"


def test_the_first_good_read_replaces_the_kept_copy_and_is_kept():
    fresh_db()
    restart()
    cycle(payload())
    restart()
    assert cycle(payload(refused=())) is True
    assert not refused(PEER_ID) and lg.status().get("source") == "registry"
    assert kept()["refused"] == []
    restart()
    assert not refused(PEER_ID), "the restored licence was not kept"


def test_a_copy_is_kept_only_when_it_changes():
    fresh_db()
    restart()
    cycle(payload())
    first = kept()
    time.sleep(0.01)
    cycle(payload())
    assert kept() == first, "an unchanged copy was written again"
    cycle(payload(refused=()))
    assert kept() != first and kept()["refused"] == []


def test_control_without_a_kept_copy_nobody_is_refused_until_the_first_read():
    fresh_db()
    restart()
    assert not refused(PEER_ID) and lg.effective_mode() == "off"


def test_control_an_unreadable_kept_copy_starts_as_before():
    fresh_db()
    for bad in ("not json", json.dumps({"mode": "enforce"}), json.dumps(["x"])):
        put_kept(bad)
        restart()
        assert not refused(PEER_ID) and lg.effective_mode() == "off", bad


def test_control_the_own_domain_is_never_refused_from_the_kept_copy():
    fresh_db()
    put_kept(json.dumps(payload(refused=(OWN, PEER))))
    restart()
    assert not refused(OWN_ID)


def test_an_unreachable_database_at_start_starts_as_before():
    fresh_db()
    restart()
    cycle(payload())

    class _Gone:
        def __call__(self):
            raise OSError("database unreachable")

    saved = lg._session_factory
    lg._session_factory = lambda: _Gone()
    try:
        restart()                                      # must not raise
        assert not refused(PEER_ID) and lg.effective_mode() == "off"
        assert cycle(payload()) is True and refused(PEER_ID), "a copy that cannot be kept still applies"
    finally:
        lg._session_factory = saved


def test_the_lifespan_loads_the_kept_copy_before_it_starts_the_loop():
    import src.teg_core_service.main as main
    src = inspect.getsource(main.lifespan)
    assert "load_stored_verdicts" in src, "the lifespan never loads the kept copy"
    assert src.index("load_stored_verdicts") < src.index("_licence_refresh_loop()"), "the copy loads after the loop starts"
    assert "refresh_and_keep" in inspect.getsource(lg.refresh_loop), "the loop never keeps the copy it reads"


TESTS = [
    test_a_restart_starts_from_the_kept_copy,
    test_a_failed_read_after_a_restart_keeps_the_kept_copy,
    test_the_first_good_read_replaces_the_kept_copy_and_is_kept,
    test_a_copy_is_kept_only_when_it_changes,
    test_control_without_a_kept_copy_nobody_is_refused_until_the_first_read,
    test_control_an_unreadable_kept_copy_starts_as_before,
    test_control_the_own_domain_is_never_refused_from_the_kept_copy,
    test_an_unreachable_database_at_start_starts_as_before,
    test_the_lifespan_loads_the_kept_copy_before_it_starts_the_loop,
]


def _alarm(signum, frame):
    raise TimeoutError("scenario exceeded 60 s (a hang is the failure)")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    for t in TESTS:
        signal.alarm(60)
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
