"""V0686 86-PJ: the pause a refused card pull keeps in Redis is cleared by the nightly pair's stand-up, by name.

scripts/nightly/nightly_pair.py (the stack repo) removes the keys `registry:federation:cardpull_backoff:*` and
`registry:federation:cardpull_streak:*` from the Redis of each of the pair's four registries after the last recreate: a pause
kept from a refusal during the stand-up outlives the recreate and the manual trigger honours it, so a registry never asked its
peer for a card (the pair proofs of 2026-12-14 and 12-17, the nightly of 12-16). If the registry renames either prefix, that
step clears nothing and the pair stands up paused again; this test is the other end of its name.
"""
from agentvault_registry.background_tasks import federation_sync as fs


def test_the_two_pause_prefixes_are_the_ones_the_pairs_standup_clears():
    assert fs._CARD_PULL_BACKOFF_PREFIX == "registry:federation:cardpull_backoff:"
    assert fs._CARD_PULL_STREAK_PREFIX == "registry:federation:cardpull_streak:"


def test_the_pause_is_kept_in_redis_not_in_the_process():
    """The reason a recreate does not clear it (and a restart of the pair's registries would not)."""
    import inspect
    assert "r.set(key" in inspect.getsource(fs._note_card_pull_refusal) and "get_redis" in inspect.getsource(fs._card_pull_backoff_reason)
