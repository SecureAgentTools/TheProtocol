"""90-SM: a setting that only the organization's owner may change is not changed by a vote of its administrators. The one check a
content change passes when it is proposed and again when it is applied (services/content_changes.check_content)."""
from __future__ import annotations

import pytest

from agentvault_registry.services import content_changes as cc
from agentvault_registry.services import org_policy


def test_a_vote_does_not_change_who_is_asked_for_presence():
    for value in ("", "off", "all"):
        with pytest.raises(cc.ContentRefused) as said:
            cc.check_content("policy_value", "chat_approvals.presence", {"value": value}, org_id="o")
        assert said.value.status == 422 and "set by the organization's owner, a person" in said.value.sentence, said.value.sentence


def test_another_setting_goes_through_as_before():
    assert cc.check_content("policy_value", "contract_offer_ttl_days", {"value": 30}, org_id="o")["ok"] is True


def test_the_marked_settings_are_the_ones_only_the_owner_may_write():
    # routers/organizations._refuse_presence_write is the one owner rule of the settings door; a new one marks its key too
    assert [e["key"] for e in org_policy.ORG_SETTING_CATALOG if e.get("owner_only")] == ["chat_approvals.presence"]
