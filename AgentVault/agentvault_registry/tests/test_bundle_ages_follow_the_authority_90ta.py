"""90-TA: the ages of a partner's trust copy follow the life its authority names; at 168 h nothing changes; an unreadable life keeps the old numbers."""
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from agentvault_registry.background_tasks import license_drift_monitor as ldm
from agentvault_registry.services import frame_trust_manager as ftm

HOUR = 3600.0


def _pem(age_hours, life_hours, name="authority"):
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    nb = now - timedelta(hours=age_hours)
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(nb).not_valid_after(nb + timedelta(hours=life_hours)).sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


async def _fresh(monkeypatch, *pems):
    mgr = ftm.FrameTrustManager()

    async def run(argv, **kwargs):
        return 0, "".join(pems), ""

    monkeypatch.setattr(mgr, "_spire", run)
    return await mgr.get_bundle_freshness("partner.example")


def test_at_168_hours_the_limits_are_exactly_the_old_numbers():
    assert ftm.bundle_age_limits(168 * HOUR) == (120 * HOUR, 144 * HOUR, 24 * HOUR)
    assert ldm.expiry_warn_seconds(168 * HOUR) == 72 * HOUR


@pytest.mark.parametrize("life,overdue,critical,left,warn,by_hand", [
    (168, 120, 144, 24, 72, 140),
    (720, 514, 617, 103, 309, 600),
    (8760, 8349, 8554, 206, 617, 8592),
])
def test_the_limits_for_a_week_a_month_and_a_year(life, overdue, critical, left, warn, by_hand):
    o, c, e = ftm.bundle_age_limits(life * HOUR)
    assert [round(v / HOUR) for v in (o, c, e, ldm.expiry_warn_seconds(life * HOUR), ftm.only_by_hand_age(life * HOUR))] == [overdue, critical, left, warn, by_hand]


async def test_a_year_long_authority_is_healthy_at_day_300_and_overdue_at_day_349(monkeypatch):
    young = await _fresh(monkeypatch, _pem(300 * 24, 8760))
    assert (young.refresh_overdue, young.refresh_critical) == (False, False)
    old = await _fresh(monkeypatch, _pem(349 * 24, 8760))
    assert (old.refresh_overdue, old.refresh_critical) == (True, False)


def test_the_pages_and_chapters_name_no_fixed_age():
    from pathlib import Path
    src = Path(ftm.__file__).resolve().parents[1] / "static" / "new_registry_frontend" / "src"
    pages = ["views/Federation.vue", "components/federation/PeerDetailDrawer.vue", "assets/docs/oracle/05_federation.md", "assets/docs/oracle/17_operators.md"]
    router = (Path(ftm.__file__).resolve().parents[1] / "routers" / "federation_topology.py").read_text()
    texts = {p: (src / p).read_text() for p in pages}
    texts["federation_topology.py"] = router
    fixed = ("older than 5 days", "older than 6 days", "expires within 24h", "expiring within 24h", ">120h", "&gt;120h", ">144h", "within 72 hours", "432000")
    assert [(p, f) for p, t in texts.items() for f in fixed if f in t] == []


def test_an_unreadable_life_keeps_todays_numbers():
    assert ftm.authority_life_seconds(None, None) is None
    now = datetime.now(timezone.utc)
    assert ftm.authority_life_seconds(now, now) is None
    assert ftm.bundle_age_limits(None) == (120 * HOUR, 144 * HOUR, 24 * HOUR)
    assert ldm.expiry_warn_seconds(None) == 72 * HOUR


def test_a_setting_that_is_set_wins_over_the_life(monkeypatch):
    monkeypatch.setattr(ldm, "BUNDLE_EXPIRY_WARN_SET", True)
    monkeypatch.setattr(ldm, "BUNDLE_EXPIRY_WARN_SECONDS", 5 * 3600)
    assert ldm.expiry_warn_seconds(720 * HOUR) == 5 * HOUR


@pytest.mark.parametrize("age,overdue,critical", [(119, False, False), (121, True, False), (145, True, True)])
async def test_a_168_hour_copy_is_judged_as_before(monkeypatch, age, overdue, critical):
    f = await _fresh(monkeypatch, _pem(age, 168))
    assert (f.error, f.refresh_overdue, f.refresh_critical) == (None, overdue, critical)
    assert round(f.life_seconds / HOUR) == 168


async def test_a_week_old_copy_of_a_30_day_authority_is_healthy(monkeypatch):
    f = await _fresh(monkeypatch, _pem(200, 720))
    assert (f.error, f.refresh_overdue, f.refresh_critical) == (None, False, False)


async def test_during_a_change_the_newest_authority_and_its_own_life_decide(monkeypatch):
    f = await _fresh(monkeypatch, _pem(150, 168, "old"), _pem(10, 720, "new"))
    assert round(f.life_seconds / HOUR) == 720
    assert (f.refresh_overdue, f.refresh_critical) == (False, False)


async def test_a_partner_that_cannot_be_read_is_an_error_and_never_healthy(monkeypatch):
    mgr = ftm.FrameTrustManager()

    async def run(argv, **kwargs):
        return 1, "", "no such bundle"

    monkeypatch.setattr(mgr, "_spire", run)
    f = await mgr.get_bundle_freshness("partner.example")
    assert f.error and f.life_seconds is None and f.expires_in_seconds is None


def _flags(**kw):
    import types
    frame = types.SimpleNamespace(id=1, name="p", peer_type="frame", status="ACTIVE", trust_domain="partner.example")
    return ldm.detect_drift_for_frame(frame, spire_has_federation=True, spire_has_bundle=True, **kw)


def test_the_monitor_window_follows_the_life():
    assert ldm.DRIFT_TYPE_FRAME_BUNDLE_EXPIRING in _flags(bundle_expires_in_seconds=71 * HOUR, bundle_life_seconds=168 * HOUR)
    assert _flags(bundle_expires_in_seconds=73 * HOUR, bundle_life_seconds=168 * HOUR) == []
    assert ldm.DRIFT_TYPE_FRAME_BUNDLE_EXPIRING in _flags(bundle_expires_in_seconds=100 * HOUR, bundle_life_seconds=720 * HOUR)
    assert _flags(bundle_expires_in_seconds=100 * HOUR) == []


def test_the_notice_says_when_only_a_hand_helps():
    dead = ldm.expiring_recovery("partner.example", 141 * HOUR, 168 * HOUR)
    assert "by hand" not in ldm.expiring_recovery("partner.example", 8500 * HOUR, 8760 * HOUR)
    assert "by hand" in ldm.expiring_recovery("partner.example", 8600 * HOUR, 8760 * HOUR)
    assert "by hand" in dead and "partner.example" in dead
    young = ldm.expiring_recovery("partner.example", 100 * HOUR, 168 * HOUR)
    assert "by hand" not in young and "no action yet" in young
