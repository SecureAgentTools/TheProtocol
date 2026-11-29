"""V0670 70-C9 (Guild gwo_30073540709833a1f37853cd): a line from another registry shows its sender's face.

An AGENT on another registry is drawn by the console from the card the federation mirrors (tests of the console: services/chat/remoteFaces.test.ts and
components/ourstate/OurStateIdentity.test.ts). A PERSON has no card: their HOME states their public identity (the flare they wear) with their join or their line; the host
keeps it on the seat; every copy keeps what the host forwards; the thread read serves it with the sender. Pinned here over real (SQLite) rows with the federation
harness of the names tests, the host's half and the copy's:
  * what may be stated (sanitize: only the avatar's fields, short text, no address of an image or a link, nothing without a tier) and who may state it (accepted);
  * the host keeps the identity a member's own home states with its join and its relayed line, and the participant list carries it (a local developer's from its own row);
  * a block one registry states for another registry's member is ignored, and a silent delivery never wipes a stated one;
  * a copy keeps what the host forwards, seat by seat; the thread read names it with the sender; a member with none reads none (the initial stays).
Red before: services/chat_remote_identity.py, the seat column and every call did not exist.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from agentvault_registry import models
from agentvault_registry.services import chat_federation as fed
from agentvault_registry.services import chat_remote_identity as rid
from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs
from tests.test_chat_room_names_doors_b2 import (B, C, HOST, LENA, OURS, SZ_C, OWNER, _conv, _room, _seat, envelope, host, mirror)  # noqa: F401

STATED = {"flare_tier": "blackhole", "flare_encirclement_variant": "event-horizon", "flare_display_name": "The Commander"}


def run(coro):
    return asyncio.run(coro)


# ── what may be stated, and by whom ─────────────────────────────────────────────────────────────────────────────────────────────

def test_only_the_avatars_fields_are_kept_as_short_text_and_a_block_without_a_tier_is_nothing():
    out = rid.sanitize({**STATED, "flare_logo_url": "https://evil.example/x.png", "flare_link_url": "https://evil.example", "extra": "x",
                        "flare_tagline": "t" * 500, "flare_accent_color": 7, "flare_corner_variant": "  \x00 "})
    assert out == {"flare_tier": "blackhole", "flare_encirclement_variant": "event-horizon", "flare_display_name": "The Commander", "flare_tagline": "t" * rid.MAX_LEN}
    assert "flare_logo_url" not in out and "flare_link_url" not in out, "no address of an image or a link: no path for a viewer's browser to a third party"
    for nothing in (None, "x", [], {}, {"flare_display_name": "x"}, {"flare_tier": ""}, {"flare_tier": 5}):
        assert rid.sanitize(nothing) is None


@pytest.mark.parametrize("seat,stating,host_,ok", [
    (f"commander@{B}", B, None, True),                 # its own home states it
    (f"commander@{B}/", B, None, True),                # a trailing slash is the same registry
    (f"commander@{B}", C, None, False),                # another registry states it for it: ignored
    (f"commander@{B}", C, HOST, False),                # ... and a registry that is not the host
    (f"commander@{B}", HOST, HOST, True),              # the host forwards what it holds (a copy keeps the host's block)
    (f"commander@{B}", HOST, None, False),             # on the host itself, a block from the host's own side names nobody else
    ("garbage", B, HOST, False), (f"commander@{B}", "", HOST, False)])
def test_who_may_state_an_identity_for_a_member(seat, stating, host_, ok):
    assert rid.accepted(seat, stating, host_) is ok


def test_a_developers_home_states_its_public_flare_fields_from_its_row():
    import datetime as dt
    dev = types.SimpleNamespace(flare_tier="blackhole", flare_granted_at=dt.datetime(2026, 1, 2, tzinfo=dt.timezone.utc), flare_display_name="The Commander",
                                flare_tagline=None, flare_accent_color="#fff", selected_encirclement_flare="eh", flare_encirclement_variant=None,
                                flare_encirclement_overlay=None, selected_corner_flare=None, flare_corner_variant=None, flare_logo_url="https://x/y.png")
    got = rid.stated_by_home(dev)
    assert got["flare_tier"] == "blackhole" and got["flare_granted_at"].startswith("2026-01-02") and got["selected_encirclement_flare"] == "eh"
    assert "flare_logo_url" not in got
    assert rid.stated_by_home(types.SimpleNamespace(flare_tier=None)) is None and rid.stated_by_home(None) is None


def test_keep_on_seat_keeps_only_an_accepted_usable_block_and_a_silent_delivery_never_wipes():
    seat = types.SimpleNamespace(ptype="remote", remote_key=f"commander@{B}", remote_identity=None)
    assert rid.keep_on_seat(seat, STATED, C) is False and seat.remote_identity is None, "another registry's block for this member is ignored"
    assert rid.keep_on_seat(seat, STATED, B) is True and seat.remote_identity["flare_tier"] == "blackhole"
    assert rid.keep_on_seat(seat, STATED, B) is False, "the same block changes nothing"
    assert rid.keep_on_seat(seat, None, B) is False and rid.keep_on_seat(seat, {}, B) is False and seat.remote_identity["flare_tier"] == "blackhole"
    assert rid.keep_on_seat(types.SimpleNamespace(ptype="developer", remote_key=None), STATED, B) is False


# ── the host ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_member_joining_with_its_homes_identity_is_kept_on_its_seat_and_the_participant_list_carries_it(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", B, identity=STATED))
    assert _seat(host, room.id, LENA).remote_identity["flare_tier"] == "blackhole"
    wire = run(fed.participant_wire(host, _conv(host, room.id)))
    by_key = {p["key"]: p for p in wire}
    assert by_key[LENA]["identity"]["flare_tier"] == "blackhole"
    assert "identity" not in next(p for p in wire if p["role"] == "owner") or next(p for p in wire if p["role"] == "owner")["identity"] is None


def test_a_join_that_states_no_identity_keeps_none_and_a_later_silent_join_keeps_the_stated_one(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", B))
    assert _seat(host, room.id, LENA).remote_identity is None
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", B, identity=STATED))
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", B))
    assert _seat(host, room.id, LENA).remote_identity["flare_tier"] == "blackhole"


def test_the_room_page_serves_a_remote_members_identity(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", B, identity=STATED))
    info = run(rooms.room_info(host, OWNER, room.id))
    member = {m["key"]: m for m in info["members"]}[LENA]
    assert member["identity"]["flare_tier"] == "blackhole"
    run(rooms.seat_remote(host, room.id, f"ada@{B}", "Ada", B))
    assert {m["key"]: m for m in run(rooms.room_info(host, OWNER, room.id))["members"]}[f"ada@{B}"].get("identity") is None


def test_the_hosts_own_developers_home_states_theirs_in_the_participant_list(host, monkeypatch):
    async def _flare(db_, ids):
        return {1: STATED}
    monkeypatch.setattr(fed, "developers_stated_identity", _flare)
    room = _room(host)
    wire = run(fed.participant_wire(host, _conv(host, room.id)))
    owner = next(p for p in wire if p["role"] == "owner")
    assert owner["identity"]["flare_tier"] == "blackhole"


def test_the_relay_and_the_join_carry_the_identity_beside_the_name():
    import inspect
    src = inspect.getsource(fed)
    assert '"sender_identity"' in src and "stated_identity_of_sender" in src
    from agentvault_registry.routers import chat_federation as route
    rsrc = inspect.getsource(route)
    assert "sender_identity" in rsrc and "keep_on_seat" in rsrc and "participant_identity" in rsrc


# ── the copy ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _env_with_identity(identities):
    env = envelope(1)
    for p in env["conversation"]["participants"]:
        if p["key"] in identities:
            p["identity"] = identities[p["key"]]
    return env


def test_a_copy_keeps_the_identity_the_host_forwards_seat_by_seat(mirror):
    run(fed.receive_delivery(mirror, _env_with_identity({SZ_C: STATED, f"commander@{HOST}": {**STATED, "flare_tier": "supernova"}}), HOST))
    mirror.sync.expire_all()
    seats = {p.remote_key: p for p in mirror.sync.query(models.ConversationParticipant).filter_by(ptype="remote").all()}
    assert seats[SZ_C].remote_identity["flare_tier"] == "blackhole"
    assert seats[f"commander@{HOST}"].remote_identity["flare_tier"] == "supernova"
    # the copy's own member is a local developer here, never a remote seat: it keeps no stated identity of its own
    assert OURS not in seats


def test_a_later_delivery_updates_an_identity_and_a_silent_one_never_wipes_it(mirror):
    run(fed.receive_delivery(mirror, _env_with_identity({SZ_C: STATED}), HOST))
    run(fed.receive_delivery(mirror, {**_env_with_identity({SZ_C: {**STATED, "flare_tier": "nova"}}), "message": {**envelope(2)["message"]}}, HOST))
    run(fed.receive_delivery(mirror, envelope(3), HOST))
    mirror.sync.expire_all()
    seat = mirror.sync.query(models.ConversationParticipant).filter_by(remote_key=SZ_C).one()
    assert seat.remote_identity["flare_tier"] == "nova"


def test_the_thread_read_names_a_remote_senders_identity_beside_its_name(mirror):
    run(fed.receive_delivery(mirror, _env_with_identity({f"commander@{HOST}": STATED}), HOST))
    got = run(cs.remote_identities(mirror, [f"rem:commander@{HOST}", f"rem:{SZ_C}", "dev:5"]))
    assert got == {f"rem:commander@{HOST}": {k: v for k, v in STATED.items()}}, "a member with none, and a local principal, read none"


def test_the_three_thread_reads_serve_it():
    import inspect
    src = inspect.getsource(cs)
    assert src.count('d["sender_identity"]') >= 3 or src.count("sender_identity") >= 3


# ── a face is a label ───────────────────────────────────────────────────────────────────────────────────────────────────────────

class _Boom:
    async def execute(self, *a, **k):
        raise RuntimeError("the store is not readable")


def test_a_failed_read_of_a_face_draws_the_initial_and_never_costs_a_line_a_join_or_a_delivery():
    assert run(cs.remote_identities(_Boom(), [f"rem:{LENA}"])) == {}
    assert run(fed.developers_stated_identity(_Boom(), [1])) == {}
    assert run(fed.stated_identity_of_sender(_Boom(), f"commander@{HOST}")) is None
    assert run(fed.stated_identity_of_sender(None, f"commander@{HOST}")) is None
    assert run(fed.stated_identity_of_sender(_Boom(), f"did:theprotocol:a.example:x@{HOST}")) is None, "an agent is drawn from its card: it states none"
