"""V0685 85-WI part A (D6-601): the policy document's reputation settings reach the EigenTrust++ engine.

The document declared `reputation.eigentrust.*` and `reputation.epoch_duration_hours` and the engine ran on module
constants whatever it said. Now `run_epoch` reads the frame's resolved document once per epoch (`frame_policy.load`),
the worker reads the interval once per cycle, the environment variables still win, and a setting that is not a safe
number is not used.

The proof of "a frame whose document holds today's settings sees no change" is a golden vector: the five scores below
were produced by the UNMODIFIED engine (AgentVault v0684/cut1 43a92ea8f) on this fixture, and the new engine must
reproduce them to 1e-12 with no document row, with a partial row, and with the factory reputation section written out.
The "a changed document changes it" half moves each setting and watches the vector, the iteration count or the result's
own record of what it ran with. No network, no database: a fake session answers the queries by table name.

Fix round (lead's review of 89f4a4b04): the network declares limits for four of these settings and locks three more.
The engine and the policy writer both hold a document to the limits (every frame); a FEDERATED frame computes with the
network's three locked values whatever its document says and its writer refuses any other. The tests of "the document
reaches the engine" run as a standalone frame (FEDERATION_ENABLED=false), where the locked three are the frame's own
choice; the federated behaviour has its own section, and the golden vector is proven in both modes.
"""
from __future__ import annotations

import ast
import asyncio
import copy
import logging
import pathlib
import types

import pytest

from agentvault_registry.background_tasks import eigentrust_worker as worker
from agentvault_registry.core import base_network_params as bnp
from agentvault_registry.crud import crud_enforcement as ce
from agentvault_registry.crud.crud_enforcement import DEFAULT_POLICY_JSON
from agentvault_registry.services import eigentrust_engine as eng
from agentvault_registry.services import frame_policy as fp

DIDS = ["did:a:alice", "did:a:bob", "did:a:carol", "did:a:dave", "did:a:erin"]
# from, to, local_trust, tx_volume, satisfactory. Two agents move few large amounts (alice, bob), two move many small ones
# (carol, dave), one sits between (erin): their feature vectors differ enough for the similarity cutoff to matter.
PAIRS = [
    (0, 2, 5.0, 500.0, 6), (1, 0, 4.0, 400.0, 5),
    (2, 3, 2.0, 5.0, 3), (2, 4, 1.0, 5.0, 2), (2, 1, 1.5, 5.0, 2), (2, 0, 1.0, 5.0, 1),
    (3, 2, 3.0, 4.0, 4), (3, 4, 2.0, 4.0, 3), (3, 1, 1.0, 4.0, 2),
    (4, 0, 3.5, 30.0, 4), (4, 2, 2.5, 30.0, 3),
]
PREV = {d: 0.2 for d in DIDS}
PREV["did:a:alice"] = 0.5

# produced by the unmodified engine on this fixture (the cut before 85-WI): first epoch, then an epoch over PREV
GOLDEN_FIRST = [1.0, 0.4770055183920154, 0.5202155789251485, 0.17612948465065065, 0.25453844593929714]
GOLDEN_FIRST_ITERATIONS = 20
GOLDEN_SECOND = [1.0, 0.3768062681830933, 0.1619703595762552, 0.1318503993208664, 0.2128712274754609]
GOLDEN_SECOND_ITERATIONS = 19


class _Result:
    def __init__(self, rows=None, scalar=None):
        self._rows, self._scalar = rows or [], scalar

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def scalar(self):
        return self._scalar

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class FakeDB:
    """Answers the queries run_epoch and frame_policy.load make, by the table the statement names."""

    def __init__(self, policy_json=None, prev=None, policy_raises=False):
        self.policy_json, self.prev, self.policy_raises = policy_json, prev or {}, policy_raises
        self.added = []

    async def execute(self, stmt):
        text = str(stmt)
        if "FROM registry_enforcement_policies" in text:
            if self.policy_raises:
                raise RuntimeError("the policy table is unreadable")
            if self.policy_json is None:
                return _Result()
            return _Result(rows=[types.SimpleNamespace(policy_json=self.policy_json, version=2, modified_at=None,
                                                       modified_by="test", is_active=True)])
        if "count(" in text and "local_trust_scores" in text:
            return _Result(scalar=len(PAIRS))
        if "FROM local_trust_scores" in text:
            return _Result(rows=[types.SimpleNamespace(from_did=DIDS[i], to_did=DIDS[j], local_trust=lt, tx_volume=vol,
                                                       satisfactory=sat) for i, j, lt, vol, sat in PAIRS])
        if "FROM global_trust_vectors" in text and "WHERE" not in text:
            return _Result(rows=[types.SimpleNamespace(agent_did=d, global_trust=v, epoch=7) for d, v in self.prev.items()])
        return _Result()

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        return None


async def _epoch(policy_json=None, prev=None, **kw):
    db = FakeDB(policy_json=policy_json, prev=prev, **kw)
    out = await eng.run_epoch(db)
    by_did = {g.agent_did: g.global_trust for g in db.added}
    return out, [by_did[d] for d in DIDS]


def _factory_reputation():
    return copy.deepcopy(DEFAULT_POLICY_JSON["reputation"])


def _doc(**eigentrust):
    rep = _factory_reputation()
    rep["eigentrust"].update(eigentrust)
    return {"reputation": rep}


def _same(got, want):
    assert got == pytest.approx(want, rel=1e-12, abs=1e-12)


def _moved(got, want):
    assert max(abs(a - b) for a, b in zip(got, want)) > 1e-3, (got, want)


@pytest.fixture(autouse=True)
def _no_engine_env(monkeypatch):
    monkeypatch.delenv(eng.ENV_EPOCH_DECAY, raising=False)
    monkeypatch.delenv(eng.ENV_EPOCH_HOURS, raising=False)
    # the default for this file: a frame that runs on its own; the federated tests set FEDERATION_ENABLED themselves
    monkeypatch.setenv("FEDERATION_ENABLED", "false")


# ---------------------------------------------------------------------------------------------------------
# no change: the settings a frame runs on today give today's vector
# ---------------------------------------------------------------------------------------------------------

def test_the_factory_document_equals_the_engines_own_constants():
    """The guard under every parity claim below: if the factory document and the constants drift apart, a frame
    with no document of its own would silently change."""
    r = DEFAULT_POLICY_JSON["reputation"]
    e = r["eigentrust"]
    assert e["teleportation_alpha"] == eng.ALPHA
    assert e["cosine_similarity_threshold"] == eng.SIMILARITY_THRESHOLD
    assert e["volume_weight_exponent"] == eng.VOLUME_WEIGHT_EXP
    assert e["epoch_decay"] == 0.95 and eng.EPOCH_DECAY == 0.95
    assert e["max_iterations"] == eng.MAX_ITERATIONS
    assert e["convergence_epsilon"] == eng.CONVERGENCE_EPSILON
    assert r["epoch_duration_hours"] == 1


@pytest.mark.parametrize("label,policy", [
    ("no policy row at all", None),
    ("a partial row with no reputation section", {"fees": {}, "governance": {}}),
    ("the factory reputation section written out", {"reputation": _factory_reputation()}),
])
@pytest.mark.parametrize("federation", ["false", "true", ""])
async def test_a_frame_on_todays_settings_computes_todays_vector(label, policy, federation, monkeypatch):
    monkeypatch.setenv("FEDERATION_ENABLED", federation)      # standalone, federated, and unset (federated)
    out, first = await _epoch(policy)
    _same(first, GOLDEN_FIRST)
    assert out["iterations"] == GOLDEN_FIRST_ITERATIONS and out["converged"] is True
    out2, second = await _epoch(policy, prev=PREV)
    _same(second, GOLDEN_SECOND)
    assert out2["iterations"] == GOLDEN_SECOND_ITERATIONS


async def test_an_unreadable_policy_table_leaves_the_epoch_on_the_constants():
    out, first = await _epoch(_doc(teleportation_alpha=0.9), policy_raises=True)
    _same(first, GOLDEN_FIRST)
    assert out["params"]["alpha"] == eng.ALPHA


async def test_the_result_records_what_the_epoch_ran_with():
    out, _ = await _epoch(None)
    assert out["params"] == {"alpha": 0.15, "similarity_threshold": 0.3, "volume_weight_exp": 0.3, "epoch_decay": 0.95,
                             "max_iterations": 100, "convergence_epsilon": 1e-6}


# ---------------------------------------------------------------------------------------------------------
# a changed document changes the computation (each setting, on the vector or on the iteration record)
# ---------------------------------------------------------------------------------------------------------

async def test_the_teleportation_alpha_of_the_document_moves_the_vector():
    out, vec = await _epoch(_doc(teleportation_alpha=0.5))
    _moved(vec, GOLDEN_FIRST)
    assert out["params"]["alpha"] == 0.5


async def test_the_similarity_threshold_of_the_document_moves_the_vector():
    out, vec = await _epoch(_doc(cosine_similarity_threshold=0.99))
    _moved(vec, GOLDEN_FIRST)
    assert out["params"]["similarity_threshold"] == 0.99


async def test_the_volume_exponent_of_the_document_moves_the_vector():
    out, vec = await _epoch(_doc(volume_weight_exponent=0.0))
    _moved(vec, GOLDEN_FIRST)
    assert out["params"]["volume_weight_exp"] == 0.0


async def test_the_epoch_decay_of_the_document_moves_the_vector_once_there_are_previous_scores():
    out, vec = await _epoch(_doc(epoch_decay=0.5), prev=PREV)
    _moved(vec, GOLDEN_SECOND)
    assert out["params"]["epoch_decay"] == 0.5
    # the first epoch has no previous vector, so the decay cannot show there: it is the second epoch that proves it
    _, first = await _epoch(_doc(epoch_decay=0.5))
    _same(first, GOLDEN_FIRST)


async def test_the_iteration_bound_and_the_epsilon_of_the_document_reach_the_loop():
    # the network's floor on the bound (50) is above what this fixture needs, so the bound's way into the loop is
    # shown through the params the document produces and the loop's use of them
    out, _ = await _epoch(_doc(max_iterations=50))
    assert out["params"]["max_iterations"] == 50 and out["iterations"] == GOLDEN_FIRST_ITERATIONS
    db = FakeDB()
    cut = await eng.run_epoch(db, params=eng.EngineParams(max_iterations=3))
    assert cut["iterations"] == 3 and cut["converged"] is False
    # the loosest epsilon the network allows (1e-4) stops the loop earlier than the factory 1e-6
    loose, _ = await _epoch(_doc(convergence_epsilon=1e-4))
    assert loose["params"]["convergence_epsilon"] == 1e-4
    assert loose["iterations"] < GOLDEN_FIRST_ITERATIONS and loose["converged"] is True


# ---------------------------------------------------------------------------------------------------------
# the environment wins, and a setting that is not a safe number is not used
# ---------------------------------------------------------------------------------------------------------

def test_the_decay_variable_wins_over_the_document(monkeypatch):
    class Doc:
        def get(self, path, default=None):
            return {eng.PATH_DECAY: 0.9}.get(path, default)
    assert eng.engine_params(Doc()).epoch_decay == 0.9
    monkeypatch.setenv(eng.ENV_EPOCH_DECAY, "0.5")
    assert eng.engine_params(Doc()).epoch_decay == 0.5
    monkeypatch.setenv(eng.ENV_EPOCH_DECAY, "not a number")
    assert eng.engine_params(Doc()).epoch_decay == 0.9      # an unreadable variable is no variable


@pytest.mark.parametrize("path,bad", [
    (eng.PATH_ALPHA, "0.5"), (eng.PATH_ALPHA, 1.0), (eng.PATH_ALPHA, -0.1), (eng.PATH_DECAY, True), (eng.PATH_MAX_ITER, True),
    (eng.PATH_ALPHA, float("nan")), (eng.PATH_ALPHA, float("inf")),
    (eng.PATH_SIMILARITY, 1.5), (eng.PATH_VOLUME_EXP, -1), (eng.PATH_DECAY, 2),
    (eng.PATH_MAX_ITER, 0), (eng.PATH_MAX_ITER, 10 ** 9), (eng.PATH_EPSILON, 0), (eng.PATH_EPSILON, 5),
])
def test_a_setting_that_is_not_a_safe_number_is_not_used(path, bad, caplog):
    class Doc:
        def get(self, p, default=None):
            return bad if p == path else default
    with caplog.at_level(logging.WARNING, logger=eng.logger.name):
        got = eng.engine_params(Doc())
    assert got == eng.EngineParams()
    assert path in caplog.text


def test_an_integral_float_iteration_bound_is_accepted():
    class Doc:
        def get(self, p, default=None):
            return 50.0 if p == eng.PATH_MAX_ITER else default
    assert eng.engine_params(Doc()).max_iterations == 50


# ---------------------------------------------------------------------------------------------------------
# the interval: the variable, then the document, then one hour; read each cycle by the worker
# ---------------------------------------------------------------------------------------------------------

def _hours_doc(value):
    class Doc:
        def get(self, p, default=None):
            return value if p == eng.PATH_EPOCH_HOURS else default
    return Doc()


def test_epoch_hours_follow_the_variable_then_the_document_then_one_hour(monkeypatch):
    assert eng.epoch_hours(None) == 1.0
    assert eng.epoch_hours(_hours_doc(6)) == 6.0
    assert eng.epoch_hours(_hours_doc(2.5)) == 2.5
    monkeypatch.setenv(eng.ENV_EPOCH_HOURS, "3")
    assert eng.epoch_hours(_hours_doc(6)) == 3.0
    monkeypatch.setenv(eng.ENV_EPOCH_HOURS, "")
    assert eng.epoch_hours(_hours_doc(6)) == 6.0


@pytest.mark.parametrize("bad", [0, -1, "2", True, 10000, float("nan"), 0.01, 0.5, 0.99, 24.01, 25, 720])
def test_an_unsafe_interval_in_the_document_is_one_hour(bad):
    assert eng.epoch_hours(_hours_doc(bad)) == 1.0


async def test_the_worker_asks_the_document_for_its_interval(monkeypatch):
    class Ctx:
        def __init__(self, db):
            self.db = db

        async def __aenter__(self):
            return self.db

        async def __aexit__(self, *a):
            return False

    doc = {"reputation": {**_factory_reputation(), "epoch_duration_hours": 4}}
    monkeypatch.setattr(worker, "get_db_context", lambda: Ctx(FakeDB(policy_json=doc)))
    assert await worker._epoch_seconds() == 4 * 3600
    monkeypatch.setenv(eng.ENV_EPOCH_HOURS, "2")
    assert await worker._epoch_seconds() == 2 * 3600
    monkeypatch.delenv(eng.ENV_EPOCH_HOURS)
    monkeypatch.setattr(worker, "get_db_context", lambda: Ctx(FakeDB(policy_json=None)))
    assert await worker._epoch_seconds() == 3600
    # a database that cannot be reached leaves the boot answer, not a crashed worker
    def boom():
        raise RuntimeError("no database")
    monkeypatch.setattr(worker, "get_db_context", boom)
    assert await worker._epoch_seconds() == worker._EPOCH_SECONDS


def test_the_worker_loop_sleeps_on_the_interval_it_just_read_not_on_the_boot_constant():
    tree = ast.parse(pathlib.Path(worker.__file__).read_text())
    loop = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "run_forever")
    names = {n.id for n in ast.walk(loop) if isinstance(n, ast.Name)}
    assert "_EPOCH_SECONDS" not in names and "_EPOCH_HOURS" not in names, \
        "run_forever sleeps on the import-time constant again: the document's interval would never be read"
    assert "_epoch_seconds" in names


# =========================================================================================================
# FIX ROUND F4: the network's declared limits and locks, in the engine and in the writer
# =========================================================================================================

LIMITED = [  # (document path, a value the network's limit refuses, a value on the edge it allows)
    (eng.PATH_SIMILARITY, [0.0, 0.1, 0.19, 0.199999], 0.2),
    (eng.PATH_MAX_ITER, [1, 10, 49, 49.9], 50),
    (eng.PATH_EPSILON, [0.9, 0.5, 0.001, 1.01e-4], 1e-4),
    (eng.PATH_EPOCH_HOURS, [0.5, 0.99, 24.5, 25], 1),
]


class _Doc:
    def __init__(self, **by_path):
        self._by_path = by_path

    def get(self, path, default=None):
        return self._by_path.get(path, default)


def _put(doc, path, value):
    cur = doc
    keys = path.split(".")
    for k in keys[:-1]:
        cur = cur.setdefault(k, {})
    cur[keys[-1]] = value
    return doc


def test_the_limits_the_engine_holds_are_exactly_the_ones_the_network_declares():
    declared = {k for k in bnp.BOUNDED_PARAMS if k.startswith("reputation.eigentrust.") and k.endswith(("_min", "_max"))}
    assert set(bnp.LIMIT_KEYS) == declared, "a limit the network declares for the engine is not read by it"
    assert set(bnp.setting_bounds()) == {eng.PATH_SIMILARITY, eng.PATH_MAX_ITER, eng.PATH_EPSILON, eng.PATH_EPOCH_HOURS}
    assert bnp.setting_bounds()[eng.PATH_MAX_ITER] == {"min": 50, "max": None}
    assert bnp.setting_bounds()[eng.PATH_EPSILON] == {"min": None, "max": 1e-4}
    assert bnp.setting_bounds()[eng.PATH_SIMILARITY] == {"min": 0.20, "max": None}
    assert bnp.setting_bounds()[eng.PATH_EPOCH_HOURS] == {"min": 1, "max": 24}


def test_the_engines_own_constants_sit_inside_the_limits():
    assert eng.MAX_ITERATIONS >= 50 and eng.CONVERGENCE_EPSILON <= 1e-4 and eng.SIMILARITY_THRESHOLD >= 0.2


@pytest.mark.parametrize("path,refused,edge", LIMITED, ids=[p for p, _, _ in LIMITED])
@pytest.mark.parametrize("federation", ["false", "true"])
def test_a_value_outside_the_networks_limit_is_not_used_by_the_engine(monkeypatch, path, refused, edge, federation, caplog):
    monkeypatch.setenv("FEDERATION_ENABLED", federation)
    for bad in refused:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=eng.logger.name):
            if path == eng.PATH_EPOCH_HOURS:
                assert eng.epoch_hours(_Doc(**{path: bad})) == 1.0
            else:
                assert eng.engine_params(_Doc(**{path: bad})) == eng.EngineParams()
        assert path in caplog.text, (path, bad)


@pytest.mark.parametrize("path,refused,edge", LIMITED, ids=[p for p, _, _ in LIMITED])
def test_the_value_on_the_edge_of_the_networks_limit_is_used(path, refused, edge):
    if path == eng.PATH_EPOCH_HOURS:
        assert eng.epoch_hours(_Doc(**{path: edge})) == float(edge)
        assert eng.epoch_hours(_Doc(**{path: 24})) == 24.0
    else:
        got = eng.engine_params(_Doc(**{path: edge}))
        field = {eng.PATH_SIMILARITY: "similarity_threshold", eng.PATH_MAX_ITER: "max_iterations",
                 eng.PATH_EPSILON: "convergence_epsilon"}[path]
        assert getattr(got, field) == edge


@pytest.mark.parametrize("path,refused,edge", [x for x in LIMITED if x[0] != eng.PATH_EPOCH_HOURS],
                         ids=[p for p, _, _ in LIMITED if p != eng.PATH_EPOCH_HOURS])
@pytest.mark.parametrize("federation", ["false", "true"])
def test_the_writer_refuses_what_the_networks_limit_refuses_and_accepts_the_edge(monkeypatch, path, refused, edge, federation):
    monkeypatch.setenv("FEDERATION_ENABLED", federation)
    for bad in refused:
        doc = _put(copy.deepcopy(DEFAULT_POLICY_JSON), path, bad)
        for problems in (ce.validate_policy_json(doc), fp.validate_document(doc)):
            msg = [p for p in problems if path in p]
            assert msg and "outside what the network allows" in msg[0], (path, bad, problems)
    assert fp.validate_document(_put(copy.deepcopy(DEFAULT_POLICY_JSON), path, edge)) == []


@pytest.mark.parametrize("bad", [True, "0.5", float("nan"), float("inf"), 10 ** 400, [1]])
def test_the_writer_refuses_a_limited_setting_that_is_not_a_number_the_engine_can_use(bad):
    for path in (eng.PATH_SIMILARITY, eng.PATH_MAX_ITER, eng.PATH_EPSILON):
        doc = _put(copy.deepcopy(DEFAULT_POLICY_JSON), path, bad)
        assert any(path in p for p in ce.validate_policy_json(doc)), (path, bad)


def test_the_writer_and_the_engine_agree_on_every_value_of_every_limited_setting():
    """The one guard against the two drifting apart: for each value, the writer refuses it exactly when the engine will
    not use it. (Both read the network's declared limit; this is what a change to either would break.)"""
    fields = {eng.PATH_SIMILARITY: "similarity_threshold", eng.PATH_MAX_ITER: "max_iterations",
              eng.PATH_EPSILON: "convergence_epsilon"}
    values = [0.0, 0.1, 0.2, 0.3, 0.9, 1.0, 1, 10, 49, 50, 51, 100, 1e-9, 1e-6, 1e-4, 1.1e-4, 0.5, 5000]
    for path, field in fields.items():
        for v in values:
            writer_refuses = any(path in p for p in ce.validate_policy_json(_put({}, path, v)))
            used = getattr(eng.engine_params(_Doc(**{path: v})), field) == (float(v) if field != "max_iterations" else int(v))
            safe_for_engine = eng._number(v, *{eng.PATH_SIMILARITY: (0.0, 1.0), eng.PATH_MAX_ITER: (1.0, 10000.0),
                                               eng.PATH_EPSILON: (0.0, 1.0)}[path],
                                          **({"lo_open": True} if path == eng.PATH_EPSILON else {})) is not None
            if safe_for_engine:
                assert writer_refuses == (not used), (path, v, writer_refuses, used)


# ---- a federated frame: the network's three locked values are the engine's, whatever the document says ----------

@pytest.fixture(params=["true", ""], ids=["federation true", "federation unset"])
def federated(monkeypatch, request):
    monkeypatch.setenv("FEDERATION_ENABLED", request.param)


LOCKED_THREE = [(eng.PATH_ALPHA, 0.5, "alpha", 0.15), (eng.PATH_DECAY, 0.5, "epoch_decay", 0.95),
                (eng.PATH_VOLUME_EXP, 0.0, "volume_weight_exp", 0.3)]


@pytest.mark.parametrize("path,stored,field,locked", LOCKED_THREE, ids=[x[2] for x in LOCKED_THREE])
def test_a_federated_frame_computes_with_the_locked_value_and_names_the_stored_one(federated, path, stored, field, locked, caplog):
    with caplog.at_level(logging.WARNING, logger=eng.logger.name):
        got = eng.engine_params(_Doc(**{path: stored}))
    assert getattr(got, field) == locked and got == eng.EngineParams()
    assert path in caplog.text and "locked by the network" in caplog.text


@pytest.mark.parametrize("path,stored,field,locked", LOCKED_THREE, ids=[x[2] for x in LOCKED_THREE])
def test_a_standalone_frame_keeps_its_own_value_for_the_three(monkeypatch, path, stored, field, locked):
    monkeypatch.setenv("FEDERATION_ENABLED", "false")
    assert getattr(eng.engine_params(_Doc(**{path: stored})), field) == stored


def test_a_federated_frame_with_the_locked_values_stored_computes_without_a_warning(federated, caplog):
    doc = _Doc(**{eng.PATH_ALPHA: 0.15, eng.PATH_DECAY: 0.95, eng.PATH_VOLUME_EXP: 0.3})
    with caplog.at_level(logging.WARNING, logger=eng.logger.name):
        assert eng.engine_params(doc) == eng.EngineParams()
    assert caplog.text == ""


async def test_a_federated_frame_whose_document_changes_the_locked_three_computes_todays_vector(federated):
    doc = _doc(teleportation_alpha=0.5, volume_weight_exponent=0.0, epoch_decay=0.5)
    out, first = await _epoch(doc)
    _same(first, GOLDEN_FIRST)
    out2, second = await _epoch(doc, prev=PREV)
    _same(second, GOLDEN_SECOND)
    assert out2["params"]["alpha"] == 0.15 and out2["params"]["epoch_decay"] == 0.95
    # the same document on a frame that runs on its own moves the vector (the document is read, the lock is what holds it)


async def test_a_standalone_frame_with_the_same_document_computes_a_different_vector(monkeypatch):
    monkeypatch.setenv("FEDERATION_ENABLED", "false")
    _, first = await _epoch(_doc(teleportation_alpha=0.5, volume_weight_exponent=0.0))
    _moved(first, GOLDEN_FIRST)


def test_the_limited_settings_are_not_locked_on_a_federated_frame_only_limited(federated):
    got = eng.engine_params(_Doc(**{eng.PATH_SIMILARITY: 0.9, eng.PATH_MAX_ITER: 500, eng.PATH_EPSILON: 1e-5}))
    assert (got.similarity_threshold, got.max_iterations, got.convergence_epsilon) == (0.9, 500, 1e-5)


def test_the_operators_decay_variable_still_wins_on_a_federated_frame(federated, monkeypatch):
    monkeypatch.setenv(eng.ENV_EPOCH_DECAY, "0.5")
    assert eng.engine_params(_Doc(**{eng.PATH_DECAY: 0.9})).epoch_decay == 0.5


def test_the_engine_decides_federation_from_the_environment_it_is_given():
    assert eng.engine_params(_Doc(**{eng.PATH_ALPHA: 0.5}), environ={}).alpha == 0.15
    assert eng.engine_params(_Doc(**{eng.PATH_ALPHA: 0.5}), environ={"FEDERATION_ENABLED": "false"}).alpha == 0.5


# ---- the writer on a federated frame ---------------------------------------------------------------------------

@pytest.mark.parametrize("path,stored,field,locked", LOCKED_THREE, ids=[x[2] for x in LOCKED_THREE])
def test_a_federated_frame_refuses_a_locked_reputation_value_at_write(federated, path, stored, field, locked):
    doc = _put(copy.deepcopy(DEFAULT_POLICY_JSON), path, stored)
    for problems in (ce.validate_policy_json(doc), fp.validate_document(doc)):
        msg = [p for p in problems if path in p]
        assert msg and "locked by the network" in msg[0] and "federated" in msg[0], problems


@pytest.mark.parametrize("path,stored,field,locked", LOCKED_THREE, ids=[x[2] for x in LOCKED_THREE])
def test_a_standalone_frame_may_write_its_own_value_for_the_three(monkeypatch, path, stored, field, locked):
    monkeypatch.setenv("FEDERATION_ENABLED", "false")
    assert fp.validate_document(_put(copy.deepcopy(DEFAULT_POLICY_JSON), path, stored)) == []


def test_the_factory_document_is_valid_on_every_frame(monkeypatch):
    for federation in ("false", "true", ""):
        monkeypatch.setenv("FEDERATION_ENABLED", federation)
        assert fp.validate_document(copy.deepcopy(DEFAULT_POLICY_JSON)) == []
        assert ce.validate_policy_json(copy.deepcopy(DEFAULT_POLICY_JSON)) == []


def test_a_null_in_a_locked_or_limited_setting_is_unset_not_refused(federated):
    doc = copy.deepcopy(DEFAULT_POLICY_JSON)
    for path in (eng.PATH_ALPHA, eng.PATH_DECAY, eng.PATH_VOLUME_EXP, eng.PATH_SIMILARITY, eng.PATH_MAX_ITER,
                 eng.PATH_EPSILON):
        _put(doc, path, None)
    assert ce.validate_policy_json(doc) == []


def test_a_federated_frame_cannot_move_the_locked_three_by_a_policy_change_proposal(federated):
    """The governance path validates the stored row merged with the proposal's diff: the diff is refused at propose time."""
    candidate = fp.resolve(_put({}, eng.PATH_ALPHA, 0.4))
    assert any(eng.PATH_ALPHA in p and "locked by the network" in p for p in fp.validate_document(candidate))
