"""V0685 85-B1: two networks with separate genesis roots recognise each other by partner certificates, and a frame of the
other root reads `partner` only under all of: this network's partner certificate for that root (signed by this network's
genesis, path length 0, in date, active on this network's fresh list), this frame's opt-in naming that root's genesis
certificate, the presented certificate signed by that root's genesis key, and that root's own list (fresh by its signed
time) saying active. Pure functions only.

RED on the base: the terms, the partner certificate and the partner verdict do not exist there."""
import datetime as dt
import types

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentvault_registry.services import federation_licence as fl

GTD = "genesis.example.org"     # this network's genesis
BTD = "partner.example.net"     # the partner root's genesis
BFTD = "pframe.example.net"     # a frame of the partner root
CTD = "third.example.com"       # a root the PARTNER recognises (not this network)
CFTD = "cframe.example.com"     # a frame of that third root
NOW = 1_800_000_000


def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return priv, jwk, fl.jwk_thumbprint(jwk)


def _genesis(priv, jwk, kid, td, name="Root"):
    p = fl.build_payload(type_="genesis", sub={"trust_domain": td, "name": name, "url": f"https://{td}"},
                         iss={"trust_domain": td, "name": name, "kid": kid, "licence": None}, plan="genesis",
                         network=td, key=jwk, now=dt.datetime.fromtimestamp(NOW - 1000, dt.timezone.utc))
    return fl.sign_jws(p, priv, kid=kid)


def _frame(ipriv, ikid, itd, root_hash, fjwk, td, *, days=None):
    p = fl.build_payload(type_="frame", sub={"trust_domain": td, "name": td.split(".")[0], "url": f"https://{td}"},
                         iss={"trust_domain": itd, "name": itd, "kid": ikid, "licence": root_hash}, plan="research",
                         network=itd, key=fjwk, days=days, now=dt.datetime.fromtimestamp(NOW - 500, dt.timezone.utc))
    return fl.sign_jws(p, ipriv, kid=ikid)


def _terms(a_root, b_root, *, a_unit="ECU", b_unit="BCU", vf=NOW - 3600, vu=NOW + 365 * 86400):
    a, b = fl.load_cert(a_root), fl.load_cert(b_root)
    return {"roots": [{"trust_domain": a.sub_td, "genesis_hash": a.hash, "unit": a_unit, "fx_cap_per_24h": 1000},
                      {"trust_domain": b.sub_td, "genesis_hash": b.hash, "unit": b_unit, "fx_cap_per_24h": 500}],
            "valid_from": vf, "valid_until": vu}


def _partner(ipriv, ikid, iroot_jws, sub_root_jws, terms, *, path_len=0, iss_licence=None):
    iroot, sub = fl.load_cert(iroot_jws), fl.load_cert(sub_root_jws)
    p = fl.build_partner_payload(partner_genesis=sub, terms=terms,
                                 iss={"trust_domain": iroot.sub_td, "name": iroot.sub_name, "kid": ikid,
                                      "licence": iss_licence or iroot.hash},
                                 network=iroot.sub_td, now=dt.datetime.fromtimestamp(NOW - 100, dt.timezone.utc))
    if path_len != 0 or type(path_len) is not int:
        p["partner"]["path_len"] = path_len
    return fl.sign_jws(p, ipriv, kid=ikid)


@pytest.fixture
def w():
    apriv, ajwk, akid = _key()
    aroot = _genesis(apriv, ajwk, akid, GTD, "Root A")
    bpriv, bjwk, bkid = _key()
    broot = _genesis(bpriv, bjwk, bkid, BTD, "Root B")
    _fp, fjwk, _fk = _key()
    bframe = _frame(bpriv, bkid, BTD, fl.licence_hash(broot), fjwk, BFTD)
    terms = _terms(aroot, broot)
    partner = _partner(apriv, akid, aroot, broot, terms)
    cpriv, cjwk, ckid = _key()
    croot = _genesis(cpriv, cjwk, ckid, CTD, "Root C")
    _xp, xjwk, _xk = _key()
    cframe = _frame(cpriv, ckid, CTD, fl.licence_hash(croot), xjwk, CFTD)
    b_for_c = _partner(bpriv, bkid, broot, croot, _terms(broot, croot, a_unit="BCU", b_unit="CCU"))
    return types.SimpleNamespace(apriv=apriv, akid=akid, aroot=aroot, bpriv=bpriv, bkid=bkid, bjwk=bjwk, broot=broot,
                                 bframe=bframe, terms=terms, partner=partner, cpriv=cpriv, ckid=ckid, croot=croot,
                                 cframe=cframe, b_for_c=b_for_c)


def _ctx(w, **kw):
    base = dict(trust_domain=BTD, certificate=w.partner, state="active", listed_at=NOW - 10,
                opted_in_hash=fl.licence_hash(w.broot),
                list_states={fl.licence_hash(w.bframe): "active", fl.licence_hash(w.broot): "active"},
                list_generated_at=NOW - 20)
    base.update(kw)
    return fl.PartnerRoot(**base)


def _peval(w, cert=None, *, td=BFTD, ctx=None, partners=None, now=NOW):
    return fl.evaluate(cert if cert is not None else w.bframe, [w.broot], expect_trust_domain=td, root_jws=w.aroot,
                       genesis_td=GTD, lists={GTD: {"fetched_at": NOW - 10, "states": {}}}, now_ts=now,
                       partners=partners if partners is not None else {BTD: ctx if ctx is not None else _ctx(w)})


# --- the terms ------------------------------------------------------------------------------------------------------

def test_both_roots_derive_one_terms_document_whichever_order_their_admins_type(w):
    t = w.terms
    swapped = {**t, "roots": list(reversed(t["roots"]))}
    lower = {**t, "roots": [{**r, "unit": r["unit"].lower()} for r in t["roots"]]}
    assert fl.terms_hash(t) == fl.terms_hash(swapped) == fl.terms_hash(lower)
    norm = fl.treaty_terms(t)
    assert [r["trust_domain"] for r in norm["roots"]] == sorted([GTD, BTD])
    assert norm["drain_sunset_seconds"] == 72 * 3600 and norm["arbitrator_root"] is None
    assert norm["jurisdiction_rule"] == norm["dispute_forum"] == "host_frame"
    assert fl.treaty_terms({**t, "valid_from": "2027-01-01T00:00:00Z"})["valid_from"] == 1798761600


@pytest.mark.parametrize("change, words", [
    (lambda t: {**t, "roots": [t["roots"][0], {**t["roots"][1], "unit": t["roots"][0]["unit"].lower()}]}, "units of two roots must differ"),
    (lambda t: {**t, "roots": [t["roots"][0], {**t["roots"][1], "trust_domain": t["roots"][0]["trust_domain"]}]}, "one trust domain"),
    (lambda t: {**t, "roots": [t["roots"][0], {**t["roots"][1], "genesis_hash": t["roots"][0]["genesis_hash"]}]}, "one genesis certificate"),
    (lambda t: {**t, "roots": t["roots"][:1]}, "exactly two roots"),
    (lambda t: {**t, "arbitrator_root": GTD}, "reserved"),
    (lambda t: {**t, "dispute_forum": "genesis"}, "host_frame"),
    (lambda t: {**t, "valid_until": t["valid_from"]}, "not after valid_from"),
    (lambda t: {**t, "valid_from": "2027-01-01T00:00:00"}, "no time zone"),
    (lambda t: {**t, "extra": 1}, "unknown terms field"),
    (lambda t: {**t, "roots": [t["roots"][0], {**t["roots"][1], "fx_cap_per_24h": True}]}, "FX cap"),
    (lambda t: {**t, "roots": [t["roots"][0], {**t["roots"][1], "fx_cap_per_24h": 0}]}, "FX cap"),
    (lambda t: {**t, "drain_sunset_seconds": -1}, "drain_sunset_seconds"),
])
def test_the_terms_refuse_what_the_basic_form_does_not_allow(w, change, words):
    with pytest.raises(ValueError, match=words):
        fl.treaty_terms(change(w.terms))


def test_the_partner_certificate_names_the_other_genesis_its_key_the_terms_and_path_length_zero(w):
    pc = fl.load_cert(w.partner)
    assert pc.type == "partner" and pc.sub_td == BTD and pc.iss_td == GTD and pc.iss_licence == fl.licence_hash(w.aroot)
    assert pc.partner == {"genesis_hash": fl.licence_hash(w.broot), "terms_hash": fl.terms_hash(w.terms), "path_len": 0}
    assert fl.jwk_thumbprint(pc.key) == w.bkid
    assert pc.nbf == w.terms["valid_from"] and pc.exp == w.terms["valid_until"]
    assert len(w.partner) < fl.MAX_JWS_LEN


# --- the verdict ----------------------------------------------------------------------------------------------------

def test_a_frame_of_the_partner_root_reads_partner_under_every_condition(w):
    v = _peval(w)
    assert v.state == "partner", v.reason
    assert v.details["partner_root"] == BTD and v.details["treaty"] == fl.licence_hash(w.partner)
    assert v.issuer == BTD and not v.passes


def test_the_partner_roots_own_genesis_reads_partner_when_it_federates_directly(w):
    v = _peval(w, w.broot, td=BTD)
    assert v.state == "partner", v.reason


def test_partner_is_neither_a_passing_nor_a_refused_state():
    assert fl.PARTNER in fl.VERDICT_STATES
    assert fl.PARTNER not in fl.PASSING_STATES and fl.PARTNER not in fl.REFUSED_STATES
    assert not fl.Verdict(fl.PARTNER).passes


def test_without_an_opt_in_or_with_an_opt_in_for_another_genesis_it_reads_invalid(w):
    assert _peval(w, ctx=_ctx(w, opted_in_hash=None)).state == "invalid"
    assert _peval(w, ctx=_ctx(w, opted_in_hash="0" * 64)).state == "invalid"


def test_a_frame_of_a_root_the_partner_recognises_reads_invalid(w):
    # the third root's frame, whatever the partner signed for that root: only this network's partner certificates count
    v = _peval(w, w.cframe, td=CFTD)
    assert v.state == "invalid"
    v = _peval(w, w.cframe, td=CFTD, partners={BTD: _ctx(w), CTD: _ctx(w, trust_domain=CTD, certificate=w.b_for_c,
                                                                       opted_in_hash=fl.licence_hash(w.croot))})
    assert v.state == "invalid" and "does not verify: issued by" in v.reason
    # this network's partner certificate for the partner root does not stand for the third root
    v = _peval(w, w.cframe, td=CFTD, partners={CTD: _ctx(w, trust_domain=CTD, opted_in_hash=fl.licence_hash(w.croot))})
    assert v.state == "invalid" and "does not verify: it names" in v.reason


def test_a_partner_certificate_this_genesis_did_not_sign_is_refused(w):
    forged = _partner(w.bpriv, w.bkid, w.broot, w.broot, w.terms)  # signed by the partner root itself
    assert _peval(w, ctx=_ctx(w, certificate=forged)).state == "invalid"
    other = Ed25519PrivateKey.generate()
    p = fl.parse_jws(w.partner)[1]
    assert _peval(w, ctx=_ctx(w, certificate=fl.sign_jws(p, other, kid=w.akid))).state == "invalid"
    # signed by this genesis's key but issued under another genesis certificate than the pinned one
    stale = _partner(w.apriv, w.akid, w.aroot, w.broot, w.terms, iss_licence="f" * 64)
    v = _peval(w, ctx=_ctx(w, certificate=stale))
    assert v.state == "invalid" and "not by this network's genesis" in v.reason


@pytest.mark.parametrize("path_len", [1, False, "0", None])
def test_a_partner_certificate_with_a_longer_path_is_refused(w, path_len):
    longer = _partner(w.apriv, w.akid, w.aroot, w.broot, w.terms, path_len=path_len)
    v = _peval(w, ctx=_ctx(w, certificate=longer))
    assert v.state == "invalid" and "path length" in v.reason


def test_a_revoked_partner_certificate_reads_revoked_or_drains_an_active_treaty_however_old_the_list(w):
    # without an opt-in, or once the treaty is severed, a revocation reads revoked at once, however old the list
    for ctx in (_ctx(w, state="revoked", opted_in_hash=None),
                _ctx(w, state="revoked", opted_in_hash=None, listed_at=NOW - 10 * 86400),
                _ctx(w, state="superseded", opted_in_hash=None),
                _ctx(w, state="revoked", opted_in_hash=None, treaty=fl.TREATY_SEVERED)):
        assert _peval(w, ctx=ctx).state == "revoked"
    # V0685 85-B3: an active treaty the revocation asks to drain reads draining (moves already started settle; the
    # licence cycle records the drain and severs it later), however old the list
    for state, ctx in (("revoked", _ctx(w, state="revoked")),
                       ("revoked", _ctx(w, state="revoked", listed_at=NOW - 10 * 86400)),
                       ("superseded", _ctx(w, state="superseded"))):
        v = _peval(w, ctx=ctx)
        assert (v.state, f"says {state}" in v.reason) == (fl.DRAINING, True), v.reason
    assert _peval(w, ctx=_ctx(w, state="suspended")).state == "suspended"


def test_a_stale_list_on_this_network_reads_unverified_never_partner(w):
    v = _peval(w, ctx=_ctx(w, listed_at=NOW - fl.list_max_age_seconds() - 1))
    assert v.state == "unverified"
    assert _peval(w, ctx=_ctx(w, listed_at=None)).state == "unverified"
    assert _peval(w, ctx=_ctx(w, state=None)).state == "unverified"


def test_the_partner_roots_list_is_fresh_only_by_its_signed_time(w):
    old = NOW - fl.list_max_age_seconds() - 1
    assert _peval(w, ctx=_ctx(w, list_generated_at=old)).state == "unverified"      # a replayed copy
    assert _peval(w, ctx=_ctx(w, list_generated_at=NOW + 3600)).state == "unverified"  # dated in the future
    assert _peval(w, ctx=_ctx(w, list_states=None, list_generated_at=None)).state == "unverified"
    v = _peval(w, ctx=_ctx(w, list_states={}))                                      # the list does not name it
    assert v.state == "unverified" and "does not name" in v.reason


def test_the_partner_roots_list_decides_its_own_frames(w):
    h = fl.licence_hash(w.bframe)
    assert _peval(w, ctx=_ctx(w, list_states={h: "revoked"})).state == "revoked"
    assert _peval(w, ctx=_ctx(w, list_states={h: "suspended"})).state == "suspended"
    assert _peval(w, ctx=_ctx(w, list_states={h: "superseded"})).state == "revoked"


def test_a_treaty_out_of_its_dates_reads_invalid(w):
    expired = _partner(w.apriv, w.akid, w.aroot, w.broot, _terms(w.aroot, w.broot, vf=NOW - 7200, vu=NOW - 60))
    assert _peval(w, ctx=_ctx(w, certificate=expired)).state == "invalid"
    early = _partner(w.apriv, w.akid, w.aroot, w.broot, _terms(w.aroot, w.broot, vf=NOW + 7200, vu=NOW + 86400))
    v = _peval(w, ctx=_ctx(w, certificate=early))
    assert v.state == "invalid" and "not valid yet" in v.reason


def test_a_frame_certificate_signed_by_another_key_than_the_treaty_names_reads_invalid(w):
    stranger, sjwk, skid = _key()
    fake = _frame(stranger, skid, BTD, fl.licence_hash(w.broot), sjwk, BFTD)
    assert _peval(w, fake, ctx=_ctx(w, list_states={fl.licence_hash(fake): "active"})).state == "invalid"


def test_a_genesis_certificate_of_the_partner_with_another_key_reads_invalid(w):
    stranger, sjwk, skid = _key()
    other_genesis = _genesis(stranger, sjwk, skid, BTD, "Root B")
    v = _peval(w, other_genesis, td=BTD, ctx=_ctx(w, list_states={fl.licence_hash(other_genesis): "active"}))
    assert v.state == "invalid"


def test_another_genesis_certificate_of_the_partner_under_the_same_key_reads_invalid(w):
    # the partner root re-issued its genesis certificate (same key, other content): only the one the treaty names counts
    again = _genesis(w.bpriv, w.bjwk, w.bkid, BTD, "Root B, again")
    v = _peval(w, again, td=BTD, ctx=_ctx(w, list_states={fl.licence_hash(again): "active"}))
    assert v.state == "invalid" and "names" in v.reason


def test_a_partner_frame_certificate_issued_under_another_genesis_certificate_reads_invalid(w):
    _fp, fjwk, _fk = _key()
    other = _frame(w.bpriv, w.bkid, BTD, "e" * 64, fjwk, BFTD)
    v = _peval(w, other, ctx=_ctx(w, list_states={fl.licence_hash(other): "active"}))
    assert v.state == "invalid" and "another genesis certificate" in v.reason


def test_a_partner_frame_certificate_naming_this_networks_genesis_domain_reads_invalid(w):
    _fp, fjwk, _fk = _key()
    squat = _frame(w.bpriv, w.bkid, BTD, fl.licence_hash(w.broot), fjwk, GTD)
    v = _peval(w, squat, td=GTD, ctx=_ctx(w, list_states={fl.licence_hash(squat): "active"}))
    assert v.state == "invalid"


def test_without_partners_a_certificate_of_another_root_reads_invalid_as_before(w):
    v = fl.evaluate(w.bframe, [w.broot], expect_trust_domain=BFTD, root_jws=w.aroot, genesis_td=GTD, now_ts=NOW)
    assert v.state == "invalid" and "not by the network's genesis" in v.reason
    v = fl.evaluate(w.broot, [], expect_trust_domain=BTD, root_jws=w.aroot, genesis_td=GTD, now_ts=NOW)
    assert v.state == "invalid" and "second genesis" in v.reason


# --- this frame's own setting first; the trust domains this network holds; the presented certificate's dates -----------

def test_without_an_opt_in_it_reads_invalid_however_old_or_unnamed_the_lists_are(w):
    # a frame that never opted in, or withdrew, refuses the root's frames whatever its copies of the lists say: never
    # `unverified`, which the crossing gate lets through
    stale = NOW - fl.list_max_age_seconds() - 1
    for kw in (dict(listed_at=stale), dict(listed_at=None), dict(state=None), dict(state="suspended"),
               dict(list_generated_at=stale), dict(list_states=None, list_generated_at=None), dict(list_states={})):
        v = _peval(w, ctx=_ctx(w, opted_in_hash=None, **kw))
        assert (v.state, "has not opted in" in v.reason) == ("invalid", True), (kw, v.state, v.reason)
        v = _peval(w, ctx=_ctx(w, opted_in_hash="0" * 64, **kw))
        assert (v.state, "another genesis certificate" in v.reason) == ("invalid", True), (kw, v.state, v.reason)
    # a revocation still reads as one, with or without the opt-in
    assert _peval(w, ctx=_ctx(w, opted_in_hash=None, state="revoked", listed_at=stale)).state == "revoked"


def test_a_certificate_of_the_partner_root_for_a_trust_domain_this_network_holds_reads_invalid(w):
    v = _peval(w, ctx=_ctx(w, held_trust_domains=frozenset({BFTD, "frame-o.example.org"})))
    assert v.state == "invalid" and "a trust domain this network holds" in v.reason
    assert (v.details.get("held_trust_domain"), fl.took_partner_path(v)) == (BFTD, BTD)
    # the partner root's own genesis, federating directly, under the same rule
    v = _peval(w, w.broot, td=BTD, ctx=_ctx(w, held_trust_domains=frozenset({BTD})))
    assert v.state == "invalid" and v.details.get("held_trust_domain") == BTD
    # domains this network holds that the certificate does not name leave it alone
    v = _peval(w, ctx=_ctx(w, held_trust_domains=frozenset({"frame-o.example.org"})))
    assert v.state == fl.PARTNER and "held_trust_domain" not in v.details


def test_a_frame_certificate_of_the_partner_root_out_of_its_dates_never_reads_partner(w):
    _fp, fjwk, _fk = _key()
    p = fl.build_payload(type_="frame", sub={"trust_domain": BFTD, "name": "pframe", "url": f"https://{BFTD}"},
                         iss={"trust_domain": BTD, "name": BTD, "kid": w.bkid, "licence": fl.licence_hash(w.broot)},
                         plan="research", network=BTD, key=fjwk, days=1,
                         now=dt.datetime.fromtimestamp(NOW - 3 * 86400, dt.timezone.utc))
    old = fl.sign_jws(p, w.bpriv, kid=w.bkid)
    v = _peval(w, old, ctx=_ctx(w, list_states={fl.licence_hash(old): "active"}))
    assert (v.state, v.reason) == ("expired", "expired")
    p = fl.build_payload(type_="frame", sub={"trust_domain": BFTD, "name": "pframe", "url": f"https://{BFTD}"},
                         iss={"trust_domain": BTD, "name": BTD, "kid": w.bkid, "licence": fl.licence_hash(w.broot)},
                         plan="research", network=BTD, key=fjwk, now=dt.datetime.fromtimestamp(NOW + 3600, dt.timezone.utc))
    ahead = fl.sign_jws(p, w.bpriv, kid=w.bkid)
    v = _peval(w, ahead, ctx=_ctx(w, list_states={fl.licence_hash(ahead): "active"}))
    assert (v.state, v.reason) == ("invalid", "issued in the future")


# --- V0685 85-B3: the treaty's state on this frame decides first ----------------------------------------------------

def _draining(w, **kw):
    base = dict(treaty=fl.TREATY_DRAINING, drain_reason="withdrawn", drain_started_at=NOW - 60,
                drain_sunset_seconds=3600)
    base.update(kw)
    return _ctx(w, **base)


def test_a_severed_treaty_reads_revoked_whatever_the_lists_say(w):
    for ctx in (_ctx(w, treaty=fl.TREATY_SEVERED, sever_reason="the drain's sunset of 0 s has passed"),
                _ctx(w, treaty=fl.TREATY_SEVERED, listed_at=NOW - 10 * 86400, list_generated_at=NOW - 10 * 86400)):
        v = _peval(w, ctx=ctx)
        assert (v.state, "is severed" in v.reason) == ("revoked", True), v.reason
    assert "sunset" in _peval(w, ctx=_ctx(w, treaty=fl.TREATY_SEVERED, sever_reason="the sunset")).reason
    assert _peval(w, w.broot, td=BTD, ctx=_ctx(w, treaty=fl.TREATY_SEVERED)).state == "revoked"


def test_a_draining_treaty_reads_draining_whatever_the_lists_freshness(w):
    for ctx in (_draining(w), _draining(w, listed_at=NOW - 10 * 86400, list_generated_at=NOW - 10 * 86400),
                _draining(w, state="revoked"), _draining(w, listed_at=None, state=None, list_states=None)):
        v = _peval(w, ctx=ctx)
        assert (v.state, "is draining" in v.reason, v.details.get("treaty_state")) == \
            (fl.DRAINING, True, fl.TREATY_DRAINING), v.reason
    assert "withdrew its opt-in" in _peval(w, ctx=_draining(w)).reason
    assert "in an emergency" in _peval(w, ctx=_draining(w, drain_reason="emergency")).reason
    assert _peval(w, w.broot, td=BTD, ctx=_draining(w)).state == fl.DRAINING, "the partner root's own genesis"
    assert fl.is_partner_verdict(fl.DRAINING) and fl.DRAINING not in fl.PASSING_STATES + fl.REFUSED_STATES


def test_a_draining_treaty_still_asks_the_certificate_and_the_partner_roots_own_word(w):
    h = fl.licence_hash(w.bframe)
    assert _peval(w, ctx=_draining(w, list_states={h: "revoked"})).state == "revoked"
    assert _peval(w, ctx=_draining(w, list_states={h: "suspended"})).state == "suspended"
    assert _peval(w, ctx=_draining(w, opted_in_hash="ab" * 32)).state == "invalid"
    stranger, sjwk, skid = _key()
    fake = _frame(stranger, skid, BTD, fl.licence_hash(w.broot), sjwk, BFTD)
    assert _peval(w, fake, ctx=_draining(w)).state == "invalid", "a forged frame certificate read draining"
    expired = _partner(w.apriv, w.akid, w.aroot, w.broot, _terms(w.aroot, w.broot, vf=NOW - 7200, vu=NOW - 60))
    assert _peval(w, ctx=_draining(w, certificate=expired)).state == "invalid"
    assert _peval(w, ctx=_draining(w, certificate=None)).state == "invalid"


def test_an_active_treaty_a_signed_act_asks_to_drain_reads_draining(w):
    v = _peval(w, ctx=_ctx(w, reciprocal="revoked"))
    assert (v.state, "for this network" in v.reason) == (fl.DRAINING, True), v.reason
    v = _peval(w, ctx=_ctx(w, state="superseded", listed_at=NOW - 10 * 86400))
    assert (v.state, "says superseded" in v.reason) == (fl.DRAINING, True), v.reason
    # no act: an unreadable or old partner list, a reciprocal still active, or none at all, drains nothing
    for ctx in (_ctx(w, reciprocal="active"), _ctx(w, reciprocal=None),
                _ctx(w, list_generated_at=NOW - 10 * 86400), _ctx(w, list_states=None)):
        assert _peval(w, ctx=ctx).state != fl.DRAINING


def test_the_drain_helpers(w):
    assert fl.drain_due(_ctx(w), root_td=GTD) is None
    assert fl.drain_due(_ctx(w, state="revoked"), root_td=GTD)[0] == "root_revoked"
    assert fl.drain_due(_ctx(w, reciprocal="superseded"), root_td=GTD)[0] == "partner_revoked"
    assert fl.drain_due(_ctx(w, state="unverified", reciprocal="unverified"), root_td=GTD) is None
    s = fl.drain_sentence(_draining(w), root_td=GTD)
    assert s.startswith(f"this frame's treaty with {BTD} is draining since ") and "moves already started settle" in s
    # the sunset the terms set counts only when the partner certificate's terms hash binds those terms
    bound = (fl.load_cert(w.partner).partner or {}).get("terms_hash")
    sunset_terms = {**w.terms, "drain_sunset_seconds": 7200}
    assert fl.treaty_sunset_seconds(w.terms, bound) == fl.treaty_terms(w.terms)["drain_sunset_seconds"]
    assert fl.treaty_sunset_seconds(sunset_terms, bound) == fl.DRAIN_SUNSET_DEFAULT_SECONDS, "unbound terms counted"
    assert fl.treaty_sunset_seconds(sunset_terms, fl.terms_hash(fl.treaty_terms(sunset_terms))) == 7200
    assert fl.treaty_sunset_seconds({"roots": "nonsense"}, bound) == fl.DRAIN_SUNSET_DEFAULT_SECONDS
    assert fl.ctx_sunset_seconds(None) == fl.DRAIN_SUNSET_DEFAULT_SECONDS
    assert fl.ctx_sunset_seconds(_ctx(w, certificate=None)) == fl.DRAIN_SUNSET_DEFAULT_SECONDS
    assert fl.ctx_sunset_seconds(_ctx(w, terms=w.terms)) == fl.treaty_sunset_seconds(w.terms, bound)
