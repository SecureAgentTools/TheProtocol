"""91-DL: what a person is told about their OurChat lines when they delete their account: the two mails, and the number of days a
backup keeps a line, said only where it is set."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentvault_registry import email_utils
from agentvault_registry.routers import account_deletion

TEMPLATES = [f"{name}.{kind}.j2" for name in ("account_deletion_requested", "account_anonymized") for kind in ("txt", "html")]


@pytest.mark.parametrize("name", TEMPLATES)
def test_the_mail_says_what_happens_to_the_lines_and_a_number_of_days_only_where_one_is_set(name):
    template = email_utils._jinja_env.get_template(name)

    def render(days):           # with the context the sender builds (email_utils.send_themed_email)
        return " ".join(template.render(**email_utils.build_email_context({"chat_backup_days": days}, theme="sovereign",
                                                                         subject="x")).split())
    said = render(0)
    assert "you and your agents wrote in OurChat" in said and "Cards about units and work" in said, said
    assert "open dispute stays until the dispute has ended" in said and "Backups keep such a line" not in said, said
    with_days = render(35)
    assert "Backups keep such a line until they run out, here after 35 days." in with_days, with_days


@pytest.mark.parametrize("set_to, said", [(None, 0), ("35", 35)])
async def test_the_deletion_status_carries_the_days_a_backup_keeps_a_line(monkeypatch, set_to, said):
    if set_to is None:
        monkeypatch.delenv("CHAT_BACKUP_KEEP_DAYS", raising=False)
    else:
        monkeypatch.setenv("CHAT_BACKUP_KEEP_DAYS", set_to)
    nobody = SimpleNamespace(deletion_status=None, deletion_requested_at=None)
    answer = await account_deletion.get_deletion_status(current_developer=nobody, db=None)
    assert answer.chat_backup_keep_days == said
