"""V0688 87-KS: an agent signs in with its own key, and its owner can switch the client secret off. On a REAL Postgres, through the
routes (services/agent_own_key, services/agent_sign_in, routers/agent_key, migration 0327).

- handing the key over takes the agent's token, its client secret and the proof that it has the key; the owner is told at once; one
  key is held at a time, whatever comes at the same moment;
- the sign-in with the key: each refusal of the order (another registry's address, too old, from the future, used twice, another key,
  a released key, a suspended agent, the client id and the DID of two agents), and nothing is counted or written for a refused one;
  one statement counts once with several workers and after a restart;
- a row of `agents` that has no sign-in of its own (identifiers.no_sign_in) has none with a key either;
- while this registry holds the key, it is the only key that gets a certificate, and SPIRE has no entry for the agent on any of the
  ways that make one;
- the secret is switched off only after a sign-in with the key has worked, and then nothing signs in with it: not the old one, and no
  administrator's new one. Switching it on again is the credential reset, and the key goes on working;
- releasing the key ends its sign-in, its certificates, the enrollment and the agent's tokens, for good; between that and the
  owner's reset nothing signs an agent in whose secret is off;
- each act is one row in the audit log, and no event is sent that says more than codes and ids.

Everything runs but SPIRE: the frame runner's socket is answered by tests/_own_key.Runner.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import time
import uuid

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry.services import agent_sign_in  # noqa: E402
from agentvault_registry.services import agent_spire as ih  # noqa: E402
from tests._own_key import KEY, jwk, jws  # noqa: E402
from tests.test_agent_own_key_v0688_db import (ENROLL, HERE, NAMED, NAMED_OTHER, OTHER, OWNERS, PASSWORD, SECRETS, STATUS, csr,  # noqa: E402,F401
                                               enroll, hashed, rows, shown, w)

TOKEN, HAND_OVER = "/api/v1/auth/agent/token", "/api/v1/agent/own-key"
OFF, RELEASE = "/api/v1/agents/{}/client-secret/off", "/api/v1/agents/{}/own-key/release"
RESET, ROTATE = "/api/v1/onboard/agents/{}/reset-credentials", "/api/v1/admin/agents/{}/rotate-credentials"
LOG = "SELECT actor_type, actor_id, action, target_id, severity, details FROM security_audit_logs ORDER BY timestamp, id"
UTC = dt.timezone.utc


def says(who, path=TOKEN, **over):
    """What a statement says, with what is given here in its place; None leaves a claim out."""
    now = int(time.time())
    claims = {"iss": who, "sub": who, "aud": HERE + path, "iat": now, "exp": now + 120, "jti": str(uuid.uuid4()), **over}
    return {k: v for k, v in claims.items() if v is not None}


async def sign_in(w, who=None, key=KEY, client=None, form=None, header=None, **over):
    statement = jws(says(who or w.did, **over), key, **(header or {}))
    return await (client or w.outside).post(TOKEN, data={"client_assertion_type": agent_sign_in.ASSERTION_TYPE,
                                                         "client_assertion": statement, **(form or {})})


async def with_the_secret(w, client_id="c-0", secret=SECRETS[0]):
    return await w.outside.post(TOKEN, data={"username": client_id, "password": secret})


async def hand_over(w, key=KEY, who="agent", secret=None, headers=None, proof=None, **over):
    did, right = (w.did, SECRETS[0]) if who == "agent" else (w.second, SECRETS[1])
    return await w.outside.post(HAND_OVER, headers=w.person[who] if headers is None else headers, json={
        "client_secret": right if secret is None else secret,
        "proof": proof or jws(says(did, HAND_OVER, **over), key, typ="own-key+jwt", jwk=jwk(key))})


async def owners(w, path, who="owner", did=None, **body):
    return await w.outside.post(path.format(did or w.did), headers=w.person[who], json={"password": PASSWORD, **body})


async def ready(w, off=False):
    """The agent has handed its key over and signed in with it once; with `off`, its owner has switched the secret off."""
    assert (await hand_over(w)).status_code == 201
    r = await sign_in(w)
    assert r.status_code == 200, r.text
    if off:
        assert (await owners(w, OFF)).status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def refused(r):
    """(status, type), with the one shape every refusal has."""
    d = r.json()
    assert d["detail"] == d["error"]["detail"] and d["type"].endswith("/" + d["error"]["type"]), r.text
    assert r.status_code != 401 or r.headers["www-authenticate"] == "Bearer"
    return r.status_code, d["error"]["type"]


def context(r):
    """What a program reads beside the words, without the headers every error names."""
    return {k: v for k, v in (r.json()["error"].get("context") or {}).items() if k != "headers"}


async def a_new_token(w, client_id="c-0", secret=SECRETS[0]):
    r = await with_the_secret(w, client_id, secret)
    assert r.status_code == 200, r.text
    w.person["agent"] = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return w.person["agent"]


async def works(w, headers):
    return (await w.outside.get(STATUS, headers=headers)).status_code == 200


async def the_agent(w, did=None):
    return (await rows(w, "SELECT * FROM agents WHERE did = :d", d=did or w.did))[0]


async def acts(w):
    """The audit log's rows: who, which act, on what, and the facts it keeps."""
    return [(r["actor_type"], r["action"], r["target_id"], json.loads(r["details"]).get("key_id")) for r in await rows(w, LOG)]


async def counted(w):
    return await rows(w, "SELECT agent_did, until FROM agent_sign_in_requests ORDER BY until")


# ── handing the key over ─────────────────────────────────────────────────────────────────────────────────────────

async def test_an_agent_hands_its_key_over_and_its_owner_is_told_at_once(w):
    began = dt.datetime.now(UTC)
    r = await hand_over(w)
    assert r.status_code == 201, r.text
    key = r.json()["own_key"]
    assert {k: key[k] for k in NAMED} == NAMED and r.json()["agent_did"] == w.did and r.json()["client_secret_off_at"] is None
    assert began.strftime("%Y-%m-%dT%H:%M:%SZ") <= key["held_at"] and key["signed_in_at"] is key["certificate_until"] is None
    assert r.json() == (await w.outside.get(OWNERS.format(w.did), headers=w.person["owner"])).json()
    assert await shown(w) == key                                                                 # and the agent reads it too
    await asyncio.sleep(0)
    (kind, to, notice), = w.notices
    assert (kind, to, notice["click"]) == ("security.agent_key_taken", [w.owner_id], f"/ui/#/agent/{w.did}?tab=access")
    assert NAMED["key_id"] in notice["message"] and w.did in notice["message"]
    assert await acts(w) == [("agent", "agent.own_key.taken", w.did, NAMED["key_id"])]
    again = await hand_over(w)
    assert again.status_code == 200 and again.json() == r.json()                                 # the same key: nothing new
    await asyncio.sleep(0)
    assert len(w.notices) == 1 and len(await acts(w)) == 1 and w.emitter.received == []
    assert (await with_the_secret(w)).status_code == 200                                         # the secret works as before


async def test_it_takes_the_secret_and_not_only_a_token(w):
    for secret in ("wrong", SECRETS[1], SECRETS[0] + " "):
        r = await hand_over(w, secret=secret)
        assert refused(r) == (403, "forbidden") and "client secret" in r.json()["detail"]
    for body in ({"proof": "x"}, {"client_secret": SECRETS[0]}, {"client_secret": SECRETS[0], "proof": "x", "key": "x"}):
        assert (await w.outside.post(HAND_OVER, headers=w.person["agent"], json=body)).status_code == 422
    for headers in ({}, w.person["owner"]):
        assert (await hand_over(w, headers=headers)).status_code == 401
    assert await rows(w) == [] and await acts(w) == [] and w.notices == []


async def test_a_proof_is_for_this_agent_this_key_and_this_address(w):
    good = says(w.did, HAND_OVER)
    head = {"typ": "own-key+jwt", "jwk": jwk()}
    now = time.time()
    for proof, kind in ((jws(good, OTHER, **head), "signed_request_signature"),                  # signed by another key than it carries
                        (jws(good, **{**head, "jwk": {**jwk(), "d": "AQ"}}), "signed_request_form"),
                        (jws({**good, "sub": w.second}, **head), "signed_request_names"),
                        (jws({**good, "iss": "c-1"}, **head), "signed_request_names"),
                        (jws({**good, "aud": HERE + TOKEN}, **head), "signed_request_address"),
                        (jws({**good, "aud": "https://other.example.org" + HAND_OVER}, **head), "signed_request_address"),
                        (jws({**good, "exp": now - 1, "iat": now - 100}, **head), "signed_request_time"),
                        (jws(says(w.did), kid=NAMED["key_id"]), "signed_request_form")):          # a sign-in is no proof
        assert refused(await hand_over(w, proof=proof)) == (400, kind), kind
    assert await rows(w) == [] and w.notices == []
    r = await sign_in(w, aud=HERE + HAND_OVER, header=head)                                      # and a proof is no sign-in
    assert refused(r) == (400, "signed_request_form")
    r = await hand_over(w, iss="c-0")
    assert r.status_code == 201                                                                  # either of its own names will do


async def test_one_key_is_held_until_its_owner_releases_it(w):
    assert (await hand_over(w)).status_code == 201
    r = await hand_over(w, OTHER)
    assert refused(r) == (409, "own_key_held") and context(r) == {"key_id": NAMED["key_id"]}
    assert (await owners(w, RELEASE)).status_code == 200
    assert (await hand_over(w)).status_code == 401                                               # its token ended with the key
    await a_new_token(w)
    assert refused(await hand_over(w)) == (409, "own_key_released")                              # never again
    r = await hand_over(w, OTHER)
    assert r.status_code == 201 and r.json()["own_key"]["key_id"] == NAMED_OTHER["key_id"]
    assert [(x["key_id"], x["ended_by"]) for x in await rows(w)] == [(NAMED["key_id"], "owner"), (NAMED_OTHER["key_id"], None)]
    assert (await hand_over(w, who="second")).status_code == 201                                 # a box may run two agents with one key


async def test_the_key_that_was_proven_is_the_one_that_is_held(w):
    """The id is a short name of the key; what is compared and kept is the whole public key."""
    async with w.mk() as s:
        await s.execute(text("INSERT INTO agent_own_keys (agent_did, alg, key_id, public_key, first_certificate_at, last_certificate_at, "
                             "certificate_until) VALUES (:d, 'ES256', :k, :p, now(), now(), now())"),
                        {"d": w.did, "k": NAMED["key_id"], "p": NAMED_OTHER["public_key"]})
        await s.commit()
    r = await hand_over(w)
    assert r.status_code == 201 and {k: r.json()["own_key"][k] for k in NAMED} == NAMED
    assert (await sign_in(w)).status_code == 200 and refused(await sign_in(w, key=OTHER)) == (401, "unauthorized")
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_own_keys SET public_key = :p"), {"p": NAMED_OTHER["public_key"]})
        await s.commit()
    await a_new_token(w)
    assert refused(await hand_over(w)) == (409, "own_key_held")


async def test_one_of_two_that_come_at_once_is_held(w):
    keys = [ec.generate_private_key(ec.SECP256R1()) for _ in range(5)]
    got = await asyncio.gather(*(hand_over(w, key) for key in keys))
    assert sorted(r.status_code for r in got) == [201] + [409] * 4
    held, = [r for r in await rows(w) if r["ended_at"] is None]
    assert held["key_id"] == next(r for r in got if r.status_code == 201).json()["own_key"]["key_id"]


async def test_a_secret_that_is_reset_meanwhile_hands_nothing_over(w, monkeypatch):
    """The agent's token was looked at before the owner's reset, its secret is looked at after."""
    from agentvault_registry import security
    real = security.admit_agent if hasattr(security, "admit_agent") else None
    assert real is not None, "the place a token is admitted at has another name now"
    proof, token = jws(says(w.did, HAND_OVER), typ="own-key+jwt", jwk=jwk()), w.person["agent"]

    async def then_a_reset(*a, **k):
        agent = await real(*a, **k) if asyncio.iscoroutinefunction(real) else real(*a, **k)
        async with w.mk() as s:
            await s.execute(text("UPDATE agents SET hashed_client_secret = :h WHERE did = :d"), {
                "h": security.hash_password("another"), "d": w.did})
            await s.commit()
        return agent
    monkeypatch.setattr(security, "admit_agent", then_a_reset)
    assert refused(await hand_over(w, headers=token, proof=proof)) == (403, "forbidden") and await rows(w) == []


@pytest.mark.parametrize("status", ["suspended", "revoked"])
async def test_an_agent_stopped_after_its_token_was_admitted_hands_no_key_over(w, monkeypatch, status):
    """The token was looked at before an administrator stopped the agent, the row is looked at after."""
    from agentvault_registry import security
    real = security.admit_agent if hasattr(security, "admit_agent") else None
    assert real is not None, "the place a token is admitted at has another name now"
    proof, token = jws(says(w.did, HAND_OVER), typ="own-key+jwt", jwk=jwk()), w.person["agent"]

    async def then_stopped(*a, **k):
        agent = await real(*a, **k) if asyncio.iscoroutinefunction(real) else real(*a, **k)
        async with w.mk() as s:
            await s.execute(text("UPDATE agents SET status = :s WHERE did = :d"), {"s": status, "d": w.did})
            await s.commit()
        return agent
    monkeypatch.setattr(security, "admit_agent", then_stopped)
    r = await hand_over(w, headers=token, proof=proof)
    assert refused(r) == (403, f"agent_{status}") and await rows(w) == []
    assert "own_key.taken" not in [a[1] for a in await acts(w)]


# ── signing in ───────────────────────────────────────────────────────────────────────────────────────────────────

async def test_it_signs_in_by_either_name_and_gets_what_the_secret_gets(w):
    from agentvault_registry import security
    assert (await hand_over(w)).status_code == 201
    secret = (await with_the_secret(w)).json()
    for over in ({}, {"who": "c-0"}, {"who": "c-0", "iss": w.did}, {"form": {"client_id": w.did}}, {"form": {"client_id": "c-0"}},
                 {"form": {"grant_type": "client_credentials", "scope": "x"}}, {"header": {"kid": NAMED["key_id"]}}, {"header": {"typ": "JWT"}},
                 {"header": {"typ": "client-authentication+jwt"}}, {"header": {"typ": "application/jwt"}}, {"aud": [HERE + TOKEN]},
                 {"iat": time.time() - 100.5, "exp": time.time() + 100.5}, {"nbf": int(time.time()) - 5}):
        r = await sign_in(w, **over)
        assert r.status_code == 200, (over, r.text)
        d = r.json()
        assert set(d) == set(secret) and {k: v for k, v in d.items() if k != "access_token"} == {
            k: v for k, v in secret.items() if k != "access_token"}
        mine, theirs = (security.jwt.decode(x["access_token"], options={"verify_signature": False}) for x in (d, secret))
        assert {**mine, "exp": 0, "iat": 0, "jti": 0} == {**theirs, "exp": 0, "iat": 0, "jti": 0}
        assert await works(w, {"Authorization": f"Bearer {d['access_token']}"})


async def test_the_first_sign_in_is_kept_and_the_latest_is_shown(w, monkeypatch):
    from agentvault_registry.crud import agent as agent_crud
    seen = []

    async def active(db, agent_id):
        seen.append(agent_id)
    monkeypatch.setattr(agent_crud, "update_agent_last_active", active)
    assert (await hand_over(w)).status_code == 201
    assert (await rows(w))[0]["signed_in_at"] is None
    seen.clear()
    assert (await sign_in(w)).status_code == 200
    assert seen == [(await the_agent(w))["id"]]                                                  # it is seen, as with the secret
    one, = await rows(w)
    assert one["signed_in_at"] == one["last_signed_in_at"] > one["held_at"]
    assert (await sign_in(w)).status_code == 200
    two, = await rows(w)
    assert two["signed_in_at"] == one["signed_in_at"] and two["last_signed_in_at"] > one["last_signed_in_at"]
    assert (await shown(w))["last_signed_in_at"] == two["last_signed_in_at"].strftime("%Y-%m-%dT%H:%M:%SZ")
    assert [a[1] for a in await acts(w)] == ["agent.own_key.taken", "agent.own_key.first_sign_in"]


async def nobody(w):
    """What somebody gets who may not know more: a wrong client secret's answer, to the letter."""
    r = await with_the_secret(w, secret="wrong")
    assert refused(r) == (401, "unauthorized")
    return r.status_code, r.json(), r.headers.get("www-authenticate")


async def test_who_does_not_hold_the_key_learns_nothing(w):
    """Another key, an agent without one, an agent nobody knows, and one that is suspended, whose key did not sign: one answer."""
    expected = await nobody(w)
    none_yet = await sign_in(w)
    await enroll(w)                                                                              # its certificate's key: noted, not handed over
    noted = await sign_in(w)
    assert (await hand_over(w)).status_code == 201
    answers = [none_yet, noted, await sign_in(w, key=OTHER), await sign_in(w, who="c-0", key=OTHER), await sign_in(w, who="did:theprotocol:nobody"),
               await sign_in(w, who="c-9"), await sign_in(w, who=w.second), await sign_in(w, header={"kid": NAMED_OTHER["key_id"]}),
               await sign_in(w, header={"kid": 5}), await sign_in(w, sub=None), await sign_in(w, sub=7), await sign_in(w, sub="x" * 256)]
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET status = 'suspended' WHERE did = :d"), {"d": w.did})
        await s.commit()
    answers.append(await sign_in(w, key=OTHER))
    for n, r in enumerate(answers):
        assert (r.status_code, r.json(), r.headers.get("www-authenticate")) == expected, (n, r.text)
    assert await counted(w) == [] and (await rows(w))[0]["signed_in_at"] is None


async def test_a_statement_for_another_address_is_refused(w):
    assert (await hand_over(w)).status_code == 201
    for aud in ("https://other.example.org" + TOKEN, HERE, HERE + "/", HERE + TOKEN + "/", HERE.replace("https", "http") + TOKEN,
                "http://registry.test" + TOKEN, [HERE + TOKEN, "https://other.example.org" + TOKEN], [], {"a": 1}, None, 7, HERE + HAND_OVER):
        r = await sign_in(w, aud=aud)
        assert refused(r) == (401, "signed_request_address") and HERE + TOKEN in r.json()["detail"], aud
        assert context(r) == {}, "a program is never told an address to sign for"
    assert await counted(w) == []


async def test_a_time_that_is_wrong_is_told_this_registrys(w):
    assert (await hand_over(w)).status_code == 201
    now = int(time.time())
    for over in ({"iat": now - 200, "exp": now - 1}, {"iat": now - 4000, "exp": now - 3800},                                # too old
                 {"iat": now + 3600, "exp": now + 3700}, {"iat": now + 75, "exp": now + 200}, {"nbf": now + 3600},             # from the future
                 {"iat": now, "exp": now + 301}, {"iat": now, "exp": now}, {"iat": now, "exp": now - 5}, {"iat": None}, {"exp": None},
                 {"iat": str(now)}, {"exp": True}, {"nbf": "now"}, {"iat": -5}, {"exp": 10 ** 400}, {"iat": -10 ** 400}, {"nbf": 10 ** 400}):
        r = await sign_in(w, **over)
        assert refused(r) == (401, "signed_request_time"), (over, r.text)
        here = dt.datetime.fromisoformat(context(r)["registry_time"])
        assert abs((here - dt.datetime.now(UTC)).total_seconds()) < 5 and list(context(r)) == ["registry_time"]
    assert await counted(w) == []
    assert (await sign_in(w, iat=now + 50, exp=now + 200)).status_code == 200                    # a clock that is a little ahead


async def test_the_client_id_and_the_did_of_two_agents_are_refused(w):
    assert (await hand_over(w)).status_code == 201
    assert (await hand_over(w, who="second")).status_code == 201                                 # both hold this very key
    for over in ({"form": {"client_id": "c-1"}}, {"form": {"client_id": w.second}}, {"iss": "c-1"}, {"iss": w.second}, {"iss": None},
                 {"who": "c-0", "iss": w.second}, {"form": {"client_id": ""}}):
        assert refused(await sign_in(w, **over)) == (401, "signed_request_names"), over
    assert await counted(w) == []


async def test_one_statement_counts_once(w):
    assert (await hand_over(w)).status_code == 201
    used = says(w.did)
    assert (await sign_in(w, **used)).status_code == 200
    assert refused(await sign_in(w, **used)) == (401, "signed_request_used")
    assert refused(await sign_in(w, **{**used, "exp": used["exp"] + 60, "iss": "c-0"})) == (401, "signed_request_used")      # its id counts
    for jti in (None, "", "x" * 256, 7, "é"):
        assert refused(await sign_in(w, jti=jti)) == (401, "signed_request_used"), jti
    assert len(await counted(w)) == 1
    assert (await hand_over(w, who="second")).status_code == 201
    assert (await sign_in(w, who=w.second, jti=used["jti"])).status_code == 200                  # each agent has its own


async def test_it_counts_once_with_several_workers_and_after_a_restart(w):
    """Two processes with an app and a pool of their own, as far as a test can have them: nothing is shared but the database."""
    from agentvault_registry.database import get_db
    assert (await hand_over(w)).status_code == 201
    engines = [create_async_engine(DB, pool_size=4) for _ in range(2)]
    makers = [async_sessionmaker(e, expire_on_commit=False) for e in engines]
    turn = iter(range(10 ** 6))

    async def another_worker():
        async with makers[next(turn) % 2]() as s:
            yield s
    w.app.dependency_overrides[get_db] = another_worker
    for _ in range(3):
        claims = says(w.did)
        got = await asyncio.gather(*(sign_in(w, **claims) for _ in range(8)))
        assert sorted(r.status_code for r in got) == [200] + [401] * 7
        assert {refused(r) for r in got if r.status_code != 200} == {(401, "signed_request_used")}
    for e in engines:
        await e.dispose()
    fresh = create_async_engine(DB)                                                              # the restart

    async def after_it():
        async with async_sessionmaker(fresh, expire_on_commit=False)() as s:
            yield s
    w.app.dependency_overrides[get_db] = after_it
    assert refused(await sign_in(w, **claims)) == (401, "signed_request_used")
    await fresh.dispose()


async def test_the_list_of_used_statements_stays_short(w):
    assert (await hand_over(w)).status_code == 201
    assert (await hand_over(w, who="second")).status_code == 201
    assert (await sign_in(w)).status_code == 200 and (await sign_in(w, who=w.second)).status_code == 200
    mine, theirs = sorted(await counted(w), key=lambda r: r["agent_did"] != w.did)
    ends = dt.datetime.now(UTC) + dt.timedelta(seconds=120 + agent_sign_in.KEPT_AFTER)
    assert abs((mine["until"] - ends).total_seconds()) < 10                                      # longer than it could be used again
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_sign_in_requests SET until = now() - interval '1 second'"))
        await s.commit()
    assert (await sign_in(w, exp=int(time.time()) + 200)).status_code == 200
    left = await counted(w)                                                                      # another agent's are its own to remove
    assert [r["agent_did"] for r in left] == [w.second, w.did] and left[1]["until"] > mine["until"]
    assert (await sign_in(w)).status_code == 200 and len(await counted(w)) == 3                  # one that could be used again stays


@pytest.mark.parametrize("status", ["suspended", "revoked"])
async def test_an_agent_its_registry_stopped_is_told_so(w, status):
    assert (await hand_over(w)).status_code == 201
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET status = :s WHERE did = :d"), {"s": status, "d": w.did})
        await s.commit()
    mine, theirs = await sign_in(w), await with_the_secret(w)
    assert refused(mine) == (403, f"agent_{status}") and mine.json() == theirs.json()            # word for word what its secret gets
    assert await counted(w) == [] and (await rows(w))[0]["signed_in_at"] is None


async def test_an_agent_that_is_at_home_at_another_registry_signs_in_there(w):
    expected = await nobody(w)
    await ready(w)
    before, log = await counted(w), await acts(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET is_federated_mirror = true WHERE did = :d"), {"d": w.did})
        await s.commit()
    r = await sign_in(w)
    assert refused(r) == (403, "forbidden") and r.json()["detail"] == (await with_the_secret(w)).json()["detail"]
    assert "does not sign in here" in r.json()["detail"]
    other = await sign_in(w, key=OTHER)
    assert (other.status_code, other.json(), other.headers.get("www-authenticate")) == expected      # only who holds the key is told so
    r = await owners(w, OFF)
    assert refused(r) == (409, "no_sign_in") and "the home of this agent is another registry" in r.json()["detail"]
    assert (await counted(w), await acts(w), (await the_agent(w))["secret_off_at"]) == (before, log, None)


async def test_an_account_the_registry_keeps_itself_takes_no_key(w):
    """Not even with the token the registry makes for its own acts in that account's name: that token is refused for such an account
    before the route is reached (the registry's own principals speak only for the rows they are named for), and the maker's switch-off of
    its secret meets the same answer as for an agent that is not theirs: such an account is nobody's to hold a key for."""
    from types import SimpleNamespace

    from agentvault_registry import security
    kept = "did:theprotocol:orgtreasury-acme"
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET did = :n WHERE did = :d"), {"n": kept, "d": w.second})
        await s.commit()
    w.second, before = kept, await the_agent(w, kept)
    own = security.create_access_token(data=security.agent_token_claims(SimpleNamespace(**before), act={"sub": "service:exchange-gateway"}))
    r = await hand_over(w, who="second", headers={"Authorization": f"Bearer {own}"})
    assert refused(r) == (401, "unauthorized") and r.json()["detail"].startswith("Agent token refused: this is an account the registry keeps itself"), r.text
    r = await owners(w, OFF, did=kept)
    assert (r.status_code, r.json()["detail"]) == (404, "No such agent"), r.text
    assert await rows(w) == [] and await acts(w) == [] and w.notices == [] and await the_agent(w, kept) == before


async def test_a_key_that_is_released_during_the_sign_in_gets_no_token(w, monkeypatch):
    assert (await hand_over(w)).status_code == 201
    real = agent_sign_in._count

    async def then_released(db, did, claims, now):
        await real(db, did, claims, now)
        async with w.mk() as s:
            await s.execute(text("UPDATE agent_own_keys SET ended_at = now(), ended_by = 'owner' WHERE agent_did = :d"), {"d": did})
            await s.commit()
    monkeypatch.setattr(agent_sign_in, "_count", then_released)
    r = await sign_in(w)
    assert refused(r) == (401, "own_key_released") and await counted(w) == []


async def test_a_registry_without_an_address_takes_no_statement(w, monkeypatch):
    from agentvault_registry.core import public_url
    assert (await hand_over(w)).status_code == 201
    monkeypatch.setattr(agent_sign_in, "own_addresses", lambda path: [])
    assert refused(await sign_in(w)) == (503, "registry_address_missing")
    assert public_url.own_addresses(TOKEN) == [HERE + TOKEN]


# ── certificates, while the key is held ──────────────────────────────────────────────────────────────────────────

async def test_the_held_key_is_the_only_one_that_gets_a_certificate(w):
    assert (await enroll(w))["status"] == "enrolled" and w.runner.entries == {ih._build_spiffe_id(w.did)}
    assert (await hand_over(w)).status_code == 201
    assert w.runner.entries == set()                                                             # SPIRE gives nobody a key for it now
    one, = await rows(w)
    assert one["held_at"] and one["first_certificate_at"]                                        # one record for both uses
    signed = len(w.runner.asked)
    for client in (w.outside, w.inside):
        for body in ({"json": {"csr": csr(w.did, OTHER)}}, {}):
            r = await client.post(ENROLL, headers=w.person["agent"], **body)
            assert refused(r) == (409, "own_key_held") and context(r) == {"key_id": NAMED["key_id"]}
    assert len(w.runner.asked) == signed                                                         # refused before anything is signed
    d = await enroll(w)
    assert (d["status"], d["delivery"], d["svid"]["own_key"]) == ("already_enrolled", "inline", NAMED) and w.runner.entries == set()
    again, = await rows(w)
    assert again["last_certificate_at"] > one["last_certificate_at"] and (again["id"], again["held_at"]) == (one["id"], one["held_at"])
    r = (await w.outside.get(STATUS, headers=w.person["agent"])).json()
    assert r["enrolled"] and r["spire_entry_exists"] is None


async def test_a_first_enrollment_with_the_held_key_makes_no_entry(w, monkeypatch):
    from agentvault_registry.services import spire_ops_client
    assert (await hand_over(w)).status_code == 201
    asked, call = [], w.runner.call
    monkeypatch.setattr(spire_ops_client, "call", lambda op, **k: (asked.append(op), call(op, **k))[1])
    d = await enroll(w)
    assert (d["status"], d["delivery"], d["svid"]["own_key"]) == ("enrolled", "inline", NAMED)
    assert "spire_entry_create" not in asked and w.runner.entries == set()
    agent = await the_agent(w)
    assert agent["mtls_enabled"] and agent["spiffe_id"] == ih._build_spiffe_id(w.did)
    assert [e["_method"] for e in w.emitter.received] == ["emit_agent_mtls_enrolled"]


@pytest.mark.parametrize("enrolled", [False, True])
@pytest.mark.parametrize("what", ["taken", "released"])
async def test_a_key_that_is_handed_over_or_released_while_a_certificate_is_made(w, monkeypatch, enrolled, what):
    """The certificate is not handed out, nothing is written, and no entry stays behind."""
    if enrolled:
        await enroll(w)
    if what == "released":
        assert (await hand_over(w)).status_code == 201
    before, loop = await the_agent(w), asyncio.get_running_loop()
    good = w.runner.good

    def meanwhile(fields):
        async def act():
            if what == "taken":
                assert (await hand_over(w, OTHER)).status_code == 201
            else:
                assert (await owners(w, RELEASE)).status_code == 200
        asyncio.run_coroutine_threadsafe(act(), loop).result(30)
        return good(fields)
    monkeypatch.setattr(type(w.runner), "good", staticmethod(meanwhile))
    r = await w.outside.post(ENROLL, json={"csr": csr(w.did)}, headers=w.person["agent"])
    assert refused(r) == (409, "own_key_held" if what == "taken" else "own_key_released") and "CERTIFICATE" not in r.text
    agent = await the_agent(w)
    if what == "taken":
        assert (agent["mtls_enabled"], agent["mtls_enrolled_at"]) == (before["mtls_enabled"], before["mtls_enrolled_at"])
    else:
        assert agent["mtls_enabled"] is False
    assert w.runner.entries == set()
    in_force = [r["key_id"] for r in await rows(w) if r["ended_at"] is None]
    assert in_force == ([NAMED_OTHER["key_id"]] if what == "taken" else [])


@pytest.mark.parametrize("change,answer", [
    ("status = 'suspended'", "Agent must be active to enroll (current status: suspended)"),
    ("mtls_revoked_at = now()", "An administrator revoked this agent's mTLS identity"),
])
async def test_a_renewal_hands_nothing_out_to_an_agent_stopped_while_its_certificate_is_made(w, monkeypatch, change, answer):
    """The request was admitted and signed; an administrator stopped the agent or revoked its identity in between."""
    assert (await hand_over(w)).status_code == 201
    await enroll(w)
    loop, good = asyncio.get_running_loop(), w.runner.good

    def meanwhile(fields):
        async def act():
            async with w.mk() as s:
                await s.execute(text(f"UPDATE agents SET {change} WHERE did = :d"), {"d": w.did})
                await s.commit()
        asyncio.run_coroutine_threadsafe(act(), loop).result(30)
        return good(fields)
    monkeypatch.setattr(type(w.runner), "good", staticmethod(meanwhile))
    r = await w.outside.post(ENROLL, json={"csr": csr(w.did)}, headers=w.person["agent"])
    assert r.status_code == 403 and answer in r.text and "CERTIFICATE" not in r.text and "svid" not in r.text
    assert w.runner.entries == set()
    assert [r["key_id"] for r in await rows(w) if r["ended_at"] is None] == [NAMED["key_id"]]       # the key is still the one held


async def test_no_way_to_enroll_it_makes_an_entry(w):
    """An administrator's two ways and a reinstatement: each enrolls the agent, none gives a key of SPIRE's making to a container."""
    from agentvault_registry.services import coordinated_suspension as cs
    assert (await hand_over(w)).status_code == 201
    name = ih._build_spiffe_id(w.did)
    for path in (f"/api/v1/admin/ironhand/enroll/{w.did}", f"/api/v1/admin/agents/{w.did}/force-mtls-enrol"):
        async with w.mk() as s:
            await s.execute(text("UPDATE agents SET mtls_enabled = false, spiffe_id = NULL WHERE did = :d"), {"d": w.did})
            await s.commit()
        r = await w.outside.post(path, headers=w.person["admin"])
        agent = await the_agent(w)
        assert r.status_code == 200 and (agent["mtls_enabled"], agent["spiffe_id"]) == (True, name), r.text
        assert w.runner.entries == set(), path
        r = await w.outside.post(path.replace(w.did, w.second), headers=w.person["admin"])       # an agent without a key: as before
        assert r.status_code == 200 and w.runner.entries == {ih._build_spiffe_id(w.second)}, r.text
        w.runner.entries.clear()
        async with w.mk() as s:
            await s.execute(text("UPDATE agents SET mtls_enabled = false, spiffe_id = NULL WHERE did = :d"), {"d": w.second})
            await s.commit()
    async with w.mk() as s:
        agent = await s.get(w.models.Agent, (await the_agent(w))["id"])
        assert await cs._ironhand_revoke(s, agent) == "revoked" and agent.spiffe_id == name
        assert await cs._ironhand_enroll(s, agent) == "enrolled" and w.runner.entries == set()
        await s.commit()


async def test_an_administrator_is_not_shown_its_entry_as_missing(w):
    async def missing():
        r = await w.outside.get("/api/v1/admin/ironhand/identities", headers=w.person["admin"])
        assert r.status_code == 200, r.text
        return r.json()["summary"]["db_enrolled"], r.json()["summary"]["missing_entries"]
    assert (await hand_over(w)).status_code == 201
    await enroll(w)
    await enroll(w, who="second")
    w.runner.entries.clear()
    assert await missing() == (2, 1)                                                             # the other agent's is


# ── switching the client secret off, and on again ────────────────────────────────────────────────────────────────

async def test_the_secret_goes_off_only_after_a_sign_in_with_the_key_has_worked(w):
    before = await the_agent(w)
    assert refused(await owners(w, OFF)) == (409, "no_own_key")
    await enroll(w)                                                                              # a certificate's key alone is no way to sign in
    assert refused(await owners(w, OFF)) == (409, "no_own_key")
    assert (await hand_over(w)).status_code == 201
    r = await owners(w, OFF)
    assert refused(r) == (409, "own_key_not_used_yet") and NAMED["key_id"] in r.json()["detail"]
    assert (await sign_in(w)).status_code == 200
    for who in ("stranger", "admin"):
        assert (await owners(w, OFF, who)).status_code == 404
    assert refused(await owners(w, OFF, password="wrong")) == (403, "forbidden")
    for headers in ({}, w.person["agent"]):
        assert (await w.outside.post(OFF.format(w.did), headers=headers, json={"password": PASSWORD})).status_code in (401, 403)
    after = await the_agent(w)
    assert (after["hashed_client_secret"], after["secret_off_at"]) == (before["hashed_client_secret"], None)
    r = await owners(w, OFF)
    assert r.status_code == 200 and r.json()["client_secret_off_at"] and r.json()["own_key"]["key_id"] == NAMED["key_id"]


async def test_while_it_is_off_only_the_key_signs_in(w):
    by_key = await ready(w)
    assert await works(w, w.person["agent"]) and await works(w, by_key)
    r = await owners(w, OFF)
    assert r.status_code == 200 and r.json() == (await w.outside.get(OWNERS.format(w.did), headers=w.person["owner"])).json()
    assert (await with_the_secret(w)).json() == (await nobody(w))[1]                             # the right one is a wrong one now
    assert not await works(w, w.person["agent"]) and not await works(w, by_key)                  # the tokens it had have ended
    d = await sign_in(w)
    assert d.status_code == 200 and await works(w, {"Authorization": f"Bearer {d.json()['access_token']}"})
    off = await the_agent(w)
    again = await owners(w, OFF)
    assert again.status_code == 200 and again.json()["client_secret_off_at"] == r.json()["client_secret_off_at"]
    assert (await the_agent(w))["hashed_client_secret"] == off["hashed_client_secret"]           # off already: nothing is done twice
    assert [a for a in await acts(w) if "secret" in a[1]] == [("developer", "developer.agent.secret_off", w.did, NAMED["key_id"])]
    assert w.emitter.received == []


async def test_while_it_is_off_nobody_makes_a_new_one_but_the_owner(w):
    await ready(w, off=True)
    before = await the_agent(w)
    r = await w.outside.post(ROTATE.format(w.did), headers=w.person["admin"])
    assert refused(r) == (409, "client_secret_off") and "owner" in r.json()["detail"]
    r = await w.outside.post("/api/v1/onboard/download-bundle", headers=w.person["owner"], json={
        "agent_did": w.did, "client_id": "c-0", "client_secret": SECRETS[0], "template_type": "minimal"})
    assert refused(r) == (409, "client_secret_off")
    assert await the_agent(w) == before and w.emitter.received == []
    r = await w.outside.post(ROTATE.format(w.second), headers=w.person["admin"])                 # an agent whose secret is on: as before
    assert r.status_code == 200 and (await with_the_secret(w, "c-1", r.json()["new_client_secret"])).status_code == 200


async def test_switching_it_on_again_is_the_reset(w):
    await ready(w, off=True)
    r = await owners(w, RESET)
    assert r.status_code == 200, r.text
    new = r.json()
    assert NAMED["key_id"] in new["warning"] and new["warning"].startswith("Store these credentials securely. They will not be shown again.")
    assert (await the_agent(w))["secret_off_at"] is None
    assert (await with_the_secret(w, new["client_id"], new["client_secret"])).status_code == 200
    assert (await with_the_secret(w)).status_code == (await with_the_secret(w, new["client_id"], SECRETS[0])).status_code == 401
    assert (await sign_in(w)).status_code == (await sign_in(w, who=new["client_id"])).status_code == 200                     # the machine goes on
    assert (await sign_in(w, who="c-0")).status_code == 401                                      # by its names of today
    assert [a[1] for a in await acts(w) if "secret" in a[1]] == ["developer.agent.secret_off", "developer.agent.secret_on"]
    assert (await owners(w, OFF)).status_code == 200                                             # and off again: the key has signed in


async def test_a_reset_of_an_agent_without_a_key_says_what_it_said(w):
    r = await owners(w, RESET)
    assert r.status_code == 200 and r.json()["warning"] == "Store these credentials securely. They will not be shown again."
    assert await acts(w) == []


async def test_a_second_factor_is_asked_for_and_nothing_is_done_before(w, monkeypatch):
    from agentvault_registry.services import stepup
    await ready(w)
    asked = []

    async def require(db, developer, **k):
        asked.append(k)
        return (k["totp_code"] == "123456" or k["challenge_id"] == "ch-1"), {"challenge_id": "ch-1"}
    monkeypatch.setattr(stepup, "require", require)
    before, keys = await the_agent(w), await rows(w)
    for path, act in ((OFF, "agent.secret_off"), (RELEASE, "agent.release_own_key")):
        for body in ({}, {"totp_code": "000000"}):
            r = await owners(w, path, **body)
            assert r.status_code == 401 and r.json() == {
                "error": "step_up_required", "message": "Confirm this on your phone, or send a current authenticator code.",
                "step_up": {"challenge_id": "ch-1"}}
        assert (await owners(w, path, password="wrong")).status_code == 403
        assert len(asked) == 2 and {(k["action_type"], k["action_ref"]) for k in asked} == {(act, w.did)}
        assert asked[0]["facts"]["agent_did"] == w.did and asked[0]["facts"]["consequence"]
        asked.clear()
    assert await the_agent(w) == before and await rows(w) == keys
    assert (await owners(w, OFF, totp_code="123456")).status_code == 200
    asked.clear()
    assert (await owners(w, RELEASE, challenge_id="ch-1")).status_code == 200
    assert "cannot sign in until you reset its credentials" in asked[0]["facts"]["consequence"]
    assert asked[0]["action_type"] in stepup.STEP_UP_ACTIONS and "agent.secret_off" in stepup.STEP_UP_ACTIONS


async def test_a_key_that_is_released_while_the_owner_confirms_leaves_the_secret_on(w, monkeypatch):
    """Two consoles: the release is done while the other one waits for the phone. Without a key the secret has to stay."""
    from agentvault_registry.services import stepup
    await ready(w)

    async def require(db, developer, **k):
        if k["action_type"] == "agent.secret_off":
            assert (await owners(w, RELEASE)).status_code == 200
        return True, None
    monkeypatch.setattr(stepup, "require", require)
    assert refused(await owners(w, OFF)) == (409, "no_own_key")
    assert (await the_agent(w))["secret_off_at"] is None and (await with_the_secret(w)).status_code == 200


async def test_a_revoked_agents_secret_is_left_alone(w):
    await ready(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET status = 'revoked' WHERE did = :d"), {"d": w.did})
        await s.commit()
    assert refused(await owners(w, OFF)) == (409, "agent_revoked")


# ── releasing the key ────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_released_key_is_the_end_of_both_uses(w):
    await enroll(w)
    by_key = await ready(w)
    w.emitter.received.clear()
    r = await owners(w, RELEASE)
    assert r.status_code == 200 and r.json() == {"agent_did": w.did, "own_key": None, "client_secret_off_at": None}
    again = await sign_in(w, header={"kid": NAMED["key_id"]})
    assert refused(again) == (401, "own_key_released") and context(again) == {"key_id": NAMED["key_id"]}
    assert (await sign_in(w, key=OTHER, header={"kid": NAMED["key_id"]})).json() == (await nobody(w))[1]         # its holder alone is told
    stale = await sign_in(w, header={"kid": NAMED["key_id"]}, iat=time.time() - 4000, exp=time.time() - 3900)
    assert refused(stale) == (401, "own_key_released")                                           # and that is all its holder is told
    assert (await sign_in(w)).json() == (await nobody(w))[1]                                     # and who names no key is asked for the held one
    assert not await works(w, by_key) and not await works(w, w.person["agent"])                  # its tokens ended, the secret's too
    assert await works(w, await a_new_token(w))                                                  # the secret is what it was
    r = await w.outside.post(ENROLL, json={"csr": csr(w.did)}, headers=w.person["agent"])
    assert refused(r) == (409, "own_key_released") and context(r) == {"key_id": NAMED["key_id"]}
    agent = await the_agent(w)
    assert (agent["mtls_enabled"], agent["spiffe_id"], agent["credential_epoch"]) == (False, None, 1)
    assert [(e["_method"], e["reason"]) for e in w.emitter.received] == [("emit_agent_mtls_revoked", "own_key_released")]
    assert (await acts(w))[-1] == ("developer", "developer.agent.release_own_key", w.did, NAMED["key_id"])
    assert refused(await owners(w, RELEASE)) == (409, "no_own_key")
    assert (await enroll(w, OTHER))["status"] == "enrolled"                                      # a new key is welcome


async def test_only_its_owner_releases_it(w):
    await ready(w)
    for who in ("stranger", "admin"):
        assert (await owners(w, RELEASE, who)).status_code == 404
    assert refused(await owners(w, RELEASE, password="wrong")) == (403, "forbidden")
    assert (await owners(w, RELEASE, did=w.second)).status_code == 409                           # this one has none
    assert (await rows(w))[0]["ended_at"] is None and (await sign_in(w)).status_code == 200


async def test_with_the_secret_off_a_release_is_followed_by_a_reset(w):
    """The way back when the chip is lost or the machine gets a new one, and its owner's alone: release the key, reset the
    credentials, hand the new key over with the new secret."""
    await ready(w, off=True)
    r = await owners(w, RELEASE)
    assert r.status_code == 200 and r.json()["client_secret_off_at"]                             # nothing signs the agent in now
    assert (await sign_in(w)).status_code == (await with_the_secret(w)).status_code == 401
    new = (await owners(w, RESET)).json()
    assert new["warning"] == "Store these credentials securely. They will not be shown again."
    token = (await with_the_secret(w, new["client_id"], new["client_secret"])).json()["access_token"]
    r = await hand_over(w, OTHER, secret=new["client_secret"], headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 201, r.text
    assert (await sign_in(w, key=OTHER)).status_code == 200 and (await owners(w, OFF)).status_code == 200
    assert (await sign_in(w, key=OTHER)).status_code == 200 and refused(await sign_in(w, header={"kid": NAMED["key_id"]}))[1] == "own_key_released"


async def test_between_the_release_and_the_reset_nothing_else_signs_it_in(w):
    """The secret was off and the key is released. Whoever has the old key, the old secret or a token of the agent gets nothing, the
    agent hands no key over, and nobody but its owner makes a way in."""
    had = [w.person["agent"], await ready(w), {"Authorization": f"Bearer {(await sign_in(w)).json()['access_token']}"}]
    assert (await owners(w, OFF)).status_code == 200
    had.append({"Authorization": f"Bearer {(await sign_in(w)).json()['access_token']}"})
    assert await works(w, had[-1])
    assert (await owners(w, RELEASE)).status_code == 200
    agent, keys, wrong = await the_agent(w), await rows(w), (await nobody(w))[1]
    for name in ("c-0", w.did):
        for form in ({}, {"grant_type": "password"}, {"client_id": name, "client_secret": SECRETS[0]}):
            r = await w.outside.post(TOKEN, data={"username": name, "password": SECRETS[0], **form})
            assert (r.status_code, r.json()) == (401, wrong)
        for key, header, kind in ((KEY, {}, "unauthorized"), (KEY, {"kid": NAMED["key_id"]}, "own_key_released"), (OTHER, {}, "unauthorized"),
                                  (OTHER, {"kid": NAMED_OTHER["key_id"]}, "unauthorized")):
            assert refused(await sign_in(w, who=name, key=key, header=header)) == (401, kind)
    for headers in had:
        assert not await works(w, headers)
        for key in (KEY, OTHER):
            assert (await hand_over(w, key, headers=headers)).status_code == 401
            assert (await w.outside.post(ENROLL, json={"csr": csr(w.did, key)}, headers=headers)).status_code == 401
    assert refused(await w.outside.post(ROTATE.format(w.did), headers=w.person["admin"])) == (409, "client_secret_off")
    for who in ("admin", "stranger"):
        assert (await owners(w, RESET, who)).status_code == 403
    assert (await owners(w, RESET, password="wrong")).status_code in (401, 403)
    assert await the_agent(w) == agent and await rows(w) == keys
    new = (await owners(w, RESET)).json()
    assert (await with_the_secret(w, new["client_id"], new["client_secret"])).status_code == 200


async def test_the_owner_of_a_suspended_agent_ends_its_key_for_good(w):
    """The suspension keeps the SPIFFE ID so that the reinstatement enrolls the agent again; a released key ends that too."""
    from agentvault_registry.services import coordinated_suspension as cs
    await enroll(w)
    await ready(w)
    async with w.mk() as s:
        agent = await s.get(w.models.Agent, (await the_agent(w))["id"])
        assert await cs._ironhand_revoke(s, agent) == "revoked"
        agent.status = "suspended"
        await s.commit()
    w.emitter.received.clear()
    assert (await owners(w, RELEASE)).status_code == 200
    assert (await the_agent(w))["spiffe_id"] is None and w.emitter.received == []                # the suspension told everybody
    async with w.mk() as s:
        assert await cs._ironhand_enroll(s, await s.get(w.models.Agent, (await the_agent(w))["id"])) == "not_enrolled"


# ── what leaves with the agent ───────────────────────────────────────────────────────────────────────────────────

async def test_nothing_an_agent_handed_over_outlives_it(w):
    from agentvault_registry.routers.account_deletion import anonymize_developer
    for who in ("agent", "second"):
        assert (await hand_over(w, who=who)).status_code == 201
    assert (await sign_in(w)).status_code == (await sign_in(w, who=w.second)).status_code == 200
    async with w.mk() as s:
        await s.execute(text("DELETE FROM agents WHERE did = :d"), {"d": w.second})
        await s.commit()
    assert {r["agent_did"] for r in await rows(w)} == {r["agent_did"] for r in await counted(w)} == {w.did}
    async with w.mk() as s:
        await anonymize_developer(s, await s.get(w.models.Developer, w.owner_id))
        await s.commit()
    assert await rows(w) == [] and (await the_agent(w))["status"] == "revoked"
    assert (await sign_in(w)).status_code == 401
