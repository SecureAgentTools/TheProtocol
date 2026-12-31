"""91-MT group 4: requestSelfRevocation (POST /api/v1/operators/request-revocation) is the caller's own act. No argument names
another operator, and the request stores nothing: its one effect is a mail to the administrators. So who may not is a
developer who is no operator: refused 403 with the route's words before any mail; an operator's request sends exactly one
(the control). The route's own function, offline, with the mail caught (who_may_rows.NOT_JUDGED names this file).
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry import schemas
from agentvault_registry.routers import operator_applications as ops

NOT_AN_OPERATOR = "You are not an active operator."


def _developer(operator: bool):
    return SimpleNamespace(id=41, name="MCP tester operator probe", email="probe@throwaway-pl.example.com",
                           is_federation_operator=operator)


def _ask(developer, monkeypatch):
    mails = []
    monkeypatch.setattr(ops, "_send_themed_notification", lambda **kw: mails.append(kw))
    body = schemas.OperatorRevocationRequest(reason="The MCP tester asks, to be refused when it is no operator.")
    return mails, asyncio.run(ops.request_self_revocation(request_body=body, developer=developer, db=None))


def test_a_developer_who_is_no_operator_is_refused_before_any_mail(monkeypatch):
    mails = []
    monkeypatch.setattr(ops, "_send_themed_notification", lambda **kw: mails.append(kw))
    body = schemas.OperatorRevocationRequest(reason="The MCP tester asks, to be refused when it is no operator.")
    with pytest.raises(HTTPException) as refused:
        asyncio.run(ops.request_self_revocation(request_body=body, developer=_developer(False), db=None))
    assert (refused.value.status_code, refused.value.detail) == (403, NOT_AN_OPERATOR)
    assert mails == [], "a refused request sends no mail to the administrators"


def test_control_an_operators_own_request_sends_one_mail(monkeypatch):
    mails, answer = _ask(_developer(True), monkeypatch)
    assert answer["status"] == "submitted" and len(mails) == 1, (answer, mails)
    assert "SELF-REVOCATION REQUEST" in mails[0]["subject"]


def test_the_request_names_nobody_else():
    fields = set(schemas.OperatorRevocationRequest.model_fields)
    assert fields == {"reason"}, f"the request now names more than its reason: {sorted(fields)}"
