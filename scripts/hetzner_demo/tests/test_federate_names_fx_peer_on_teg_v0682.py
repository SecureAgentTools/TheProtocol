"""V0682 82-S4: the federate step names each frame of an FX pair on the other's TEG (TEG_FX_PEERS), both directions.

From V0682 a TEG answers its FX routes (GET fx/reserve, POST fx/move) only for the peer frames TEG_FX_PEERS names
(`<trust domain>=<cap>,...`, units per 24 hours), and the frame template leaves that list empty (contract R50). The
step wrote the registry's six FX keys on both frames and never the TEG's list, so a pair federated by it (the nightly
pair, the release proof's pair) would have every swap and every peer read of the reserve refused at the receiving
TEG. Now step 3 (write_post_approve_envs) also writes, on each frame with an @fx_router DID, the other frame on its
TEG's list: a cap of 1000 a day unless the run names one (--fx-peer-cap), an entry already there keeping its cap
unless one is named, an entry the TEG cannot read replaced, other peers kept in order. The direction: a frame is paid
into through its own reserve by the peer's registry, along the route post_approve_env writes on the PEER's env when
THIS frame has a router DID; so a frame names its peer exactly when it has a router DID itself.
RED on stack 511d7abe: the step writes no FT_TEG_TEG_FX_PEERS and the helpers do not exist (every test but the two
controls). The controls go through post_approve_env alone and pass on both trees: it keeps the six registry keys, and
the TEG list is not its business.
"""
import ast
import importlib.util
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
DRIVER_DIR = os.path.dirname(HERE)
KEY = "FT_TEG_TEG_FX_PEERS"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(DRIVER_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fed = _load("standup_federate")


def _env_text(name, td, *, router=True, fx_line=f"{KEY}=\n"):
    lines = [f"FRAME_CURRENCY={name.upper()}", "FT_ES_CROSS_FRAME_REPLICATION_ENABLED=false", "FT_ES_CROSS_FRAME_PEERS=",
             f"FT_ES_KNOWN_INTERNAL_SERVICES={name}-registry", f"FT_TRUSTED_SPIFFE_DOMAINS={td}",
             f"FT_REG_FX_ROUTER_DID={'did:theprotocol:' + td + ':fx-router' if router else ''}"]
    return "\n".join(lines) + "\n" + fx_line


def _frame(root, name, *, router=True, fx_line=f"{KEY}=\n"):
    td = f"{name}.example.test"
    sd = root / f"{name}-1790000000"
    sd.mkdir(parents=True, exist_ok=True)
    (sd / ".env.frame-test").write_text(_env_text(name, td, router=router, fx_line=fx_line), encoding="utf-8")
    return {"name": name, "td": td, "stack_dir": str(sd), "router_did": f"did:theprotocol:{td}:fx-router" if router else "",
            "ticker": name.upper(), "es_public_url": f"https://{name}-es.example.test", "public_url": f"https://{name}.example.test",
            "frame_label": name, "env_label": "sandbox", "currency_name": f"{name} unit"}


def _env(f):
    return open(os.path.join(f["stack_dir"], ".env.frame-test"), encoding="utf-8").read()


def _list(f):
    return fed.env_get(_env(f), KEY)


def _write(a, b, cap="1000", replace=False):
    lines = []
    out = fed.write_post_approve_envs(a, b, cap, replace=replace, log_fn=lines.append)
    return out, lines


def test_an_fx_pair_names_each_frame_on_the_others_teg(tmp_path):
    a, b = _frame(tmp_path, "aa"), _frame(tmp_path, "bb")
    changed, lines = _write(a, b)
    assert _list(a) == "bb.example.test=1000" and _list(b) == "aa.example.test=1000"
    assert KEY in changed["aa"] and KEY in changed["bb"]
    assert any("[aa] its TEG names bb as an FX peer: bb.example.test=1000" in x for x in lines), lines


def test_the_entry_names_the_trust_domain_the_frame_trusts(tmp_path):
    a, b = _frame(tmp_path, "aa"), _frame(tmp_path, "bb")
    _write(a, b)
    trusted = fed.env_get(_env(a), "FT_TRUSTED_SPIFFE_DOMAINS").split(",")
    assert b["td"] in trusted and _list(a).partition("=")[0] == b["td"]


def test_no_cap_given_keeps_a_cap_raised_by_hand(tmp_path):
    a, b = _frame(tmp_path, "aa", fx_line=f"{KEY}=bb.example.test=21000\n"), _frame(tmp_path, "bb")
    changed, lines = _write(a, b)
    assert _list(a) == "bb.example.test=21000" and KEY not in changed["aa"]
    assert any("bb.example.test=21000 (units per 24 h, kept as it was)" in x for x in lines), lines
    assert _list(b) == "aa.example.test=1000"


def test_a_cap_given_replaces_the_peers_entries(tmp_path):
    a = _frame(tmp_path, "aa", fx_line=f"{KEY}=bb.example.test=21000,cc.example.test=0,BB.example.test=7\n")
    b = _frame(tmp_path, "bb")
    _write(a, b, cap="5000", replace=True)
    assert _list(a) == "bb.example.test=5000,cc.example.test=0"
    assert _list(b) == "aa.example.test=5000"


def test_a_third_peer_is_appended_and_the_others_kept(tmp_path):
    a, b = _frame(tmp_path, "aa", fx_line=f"{KEY}=cc.example.test=300\n"), _frame(tmp_path, "bb")
    _write(a, b)
    assert _list(a) == "cc.example.test=300,bb.example.test=1000"


def test_a_second_run_changes_nothing(tmp_path):
    a, b = _frame(tmp_path, "aa"), _frame(tmp_path, "bb")
    _write(a, b)
    before = (_env(a), _env(b))
    changed, _ = _write(a, b)
    assert changed == {"aa": [], "bb": []} and (_env(a), _env(b)) == before
    changed, _ = _write(a, b, cap="1000", replace=True)          # the same cap named: still nothing to change
    assert changed == {"aa": [], "bb": []}


@pytest.mark.parametrize("entry", ["bb.example.test", "bb.example.test=", "bb.example.test=lots", "bb.example.test=-5",
                                   "bb.example.test=NaN"])
def test_an_entry_the_teg_cannot_read_is_replaced(tmp_path, entry):
    a, b = _frame(tmp_path, "aa", fx_line=f"{KEY}=cc.example.test=300,{entry}\n"), _frame(tmp_path, "bb")
    _write(a, b)
    assert _list(a) == "cc.example.test=300,bb.example.test=1000"


def test_only_a_frame_with_a_router_did_names_its_peer(tmp_path):
    # aa can be paid into (it has a router DID): bb's registry gets the route to aa, so aa's TEG names bb. bb has none:
    # no route reaches it, and its TEG names nobody.
    a, b = _frame(tmp_path, "aa"), _frame(tmp_path, "bb", router=False)
    changed, lines = _write(a, b)
    assert _list(a) == "bb.example.test=1000"
    assert _list(b) == "" and KEY not in changed["bb"]
    assert fed.env_get(_env(b), "FT_REG_FX_ROUTE_PEERS") and not fed.env_get(_env(a), "FT_REG_FX_ROUTE_PEERS")
    assert any("[bb] has no @fx_router DID — its TEG names no FX peer for aa" in x for x in lines), lines


def test_an_older_stack_without_the_line_gains_it(tmp_path):
    a, b = _frame(tmp_path, "aa", fx_line=""), _frame(tmp_path, "bb")
    _write(a, b)
    assert _list(a) == "bb.example.test=1000"


def test_the_cap_is_read_as_the_teg_reads_it():
    assert fed.fx_peer_cap("") == ("1000", False) and fed.fx_peer_cap(None) == ("1000", False)
    assert fed.fx_peer_cap(" 0 ") == ("0", True) and fed.fx_peer_cap("2500.5") == ("2500.5", True)
    for bad in ("abc", "-1", "nan", "inf", "1,000"):
        with pytest.raises(ValueError):
            fed.fx_peer_cap(bad)


def _calls(tree, name):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == name]


def test_the_step_and_the_driver_carry_the_cap():
    tree = ast.parse(open(os.path.join(DRIVER_DIR, "standup_federate.py"), encoding="utf-8").read())
    [run] = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run"]
    [call] = _calls(run, "write_post_approve_envs")
    assert {k.arg: ast.unparse(k.value) for k in call.keywords}.get("replace") == "fx_cap_given"
    assert _calls(run, "fx_peer_cap")
    driver = ast.parse(open(os.path.join(DRIVER_DIR, "standup_driver.py"), encoding="utf-8").read())
    opts = [c for c in _calls(driver, "add_argument") if c.args and getattr(c.args[0], "value", "") == "--fx-peer-cap"]
    assert len(opts) == 1 and "FRAME_FX_PEER_CAP" in ast.unparse(opts[0])
    assert any(ast.unparse(c.func) == "federate.fx_peer_cap" for c in _calls(driver, "fx_peer_cap"))


# ---- controls: through post_approve_env alone, so they pass on both trees ------------------------------------------

def test_control_post_approve_env_keeps_the_six_registry_keys_and_leaves_the_teg_list():
    text = _env_text("aa", "aa.example.test")
    peer = {"name": "bb", "td": "bb.example.test", "router_did": "did:theprotocol:bb.example.test:fx-router", "ticker": "BB",
            "es_public_url": "https://bb-es.example.test", "public_url": "https://bb.example.test", "frame_label": "bb"}
    out, keys = fed.post_approve_env(text, peer)
    assert {"FT_REG_FX_ENABLED", "FT_REG_FX_RATE_MODE", "FT_REG_FX_ROUTE_PEERS", "FT_REG_TEG_SIDECAR_MAP",
            "FT_REG_FX_RESERVE_KEEPER_ENABLED", "FT_REG_EVENT_STORE_B_URL"} <= set(keys)
    assert KEY not in keys and fed.env_get(out, KEY) == ""


def test_control_a_peer_without_a_router_did_gets_no_registry_fx_keys():
    text = _env_text("aa", "aa.example.test")
    peer = {"name": "bb", "td": "bb.example.test", "router_did": "", "ticker": "BB",
            "es_public_url": "https://bb-es.example.test", "public_url": "https://bb.example.test", "frame_label": "bb"}
    _, keys = fed.post_approve_env(text, peer)
    assert not [k for k in keys if k.startswith("FT_REG_FX") or k == "FT_REG_TEG_SIDECAR_MAP"]
