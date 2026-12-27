"""V0689 89-HC: auditor_family_transit, the transit sum of each network's family of accounts.

The gauge is circulating - (issued - destroyed), from the numbers the cycle already recorded (no database work in /metrics,
test_metrics_does_no_database_work holds that). The supply check's delta is a different sum and can be 0.0 beside it.
AUDITOR_TREE points the suite at another checkout of Agents/TheAuditor (the base run).
"""
import asyncio

from test_public_frames_in_metrics_and_api import main  # noqa: F401  (its two slots: a public-only one and a keyed one)


def _page(module):
    return asyncio.run(module.metrics()).body.decode()


def _row(issued, destroyed, circulating, status="OK", atomic="OK"):
    return {"tokens_issued": issued, "tokens_destroyed": destroyed, "total_circulating": circulating, "status": status,
            "atomic_status": atomic, "delta": 0.0, "atomic_delta": 0.0 if atomic else None}


def test_the_gauge_shows_the_familys_transit_beside_the_delta(main):  # noqa: F811
    main.latest_results["own"] = _row(1000.0, 10.0, 990.0)
    assert 'auditor_family_transit{frame="own"} 0.0' in _page(main)
    main.latest_results["own"] = _row(1000.0, 10.0, 1004.5)          # 14.5 more in circulation, the delta still 0
    assert 'auditor_family_transit{frame="own"} 14.5' in _page(main)
    assert 'auditor_delta{frame="own"} 0.0' in _page(main)


def test_a_network_read_from_its_public_audit_has_the_series_too(main):  # noqa: F811
    main.latest_results["po"] = _row(500.0, 0.0, 499.0, atomic=None)
    assert 'auditor_family_transit{frame="po"} -1.0' in _page(main)


def test_what_a_cycle_could_not_read_has_no_series(main):  # noqa: F811
    main.latest_results["po"] = _row(0.0, 0.0, 0.0, status="ERROR", atomic=None)
    main.latest_results["own"] = dict(_row(100.0, 0.0, 100.0), tokens_destroyed=None)
    page = _page(main)
    assert "auditor_family_transit{" not in page, page[page.find("auditor_family_transit"):][:300]
