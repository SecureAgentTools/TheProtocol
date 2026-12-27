"""The tester's second person: a developer the run makes for itself where a row needs somebody who is not the run's own
account, and retires afterwards. Made only on a target that states it is a sandbox; nothing about them is written here."""
from __future__ import annotations

import asyncio
import uuid
from typing import Any, Dict, NamedTuple, Optional, Tuple

import httpx

from agentvault_registry.api_tests.contracts.earned_agent_public import sandbox_stated

API = "/api/v1"
CONFIRM_DELETION = "DELETE MY ACCOUNT"


class SecondPerson(NamedTuple):
    email: str
    password: str
    token: str


def _client(base_url: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=base_url, timeout=20.0)


def _body(answer: httpx.Response) -> Dict[str, Any]:
    try:
        data = answer.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def _sign_in(http: httpx.AsyncClient, email: str, password: str) -> str:
    """A token that the registry takes, or ""."""
    answer = await http.post(f"{API}/auth/login", data={"username": email, "password": password})
    token = _body(answer).get("access_token") if answer.status_code == 200 else None
    if not token:
        return ""
    me = await http.get(f"{API}/developers/me", headers={"Authorization": f"Bearer {token}"})
    return token if me.status_code == 200 else ""


async def _verify_mail(http: httpx.AsyncClient, admin_token: str, name: str, email: str) -> None:
    """A registry that verifies mail: the run's admin verifies the run's own person."""
    headers = {"Authorization": f"Bearer {admin_token}"}
    found = await http.get(f"{API}/admin/developers", params={"search": name}, headers=headers)
    for row in _body(found).get("developers") or []:
        if isinstance(row, dict) and row.get("email") == email:
            await http.post(f"{API}/admin/developers/{row['id']}/force-email-verify", headers=headers,
                            json={"reason": "API tester: the run's own second person"})
            return


async def make(base_url: str, admin_token: Optional[str] = None) -> Tuple[Optional[SecondPerson], str]:
    """(the person, "") or (None, why there is none): a row without one is not measured, and says why."""
    try:
        async with _client(base_url) as http:
            config = await http.get(f"{API}/public/registry-config")
            stated, why = sandbox_stated(config.status_code == 200, config.status_code, _body(config))
            if not stated:
                return None, why
            name = f"apitest-second-{uuid.uuid4().hex[:10]}"
            email = f"{name}@throwaway-pl.example.com"
            password = f"Second!{uuid.uuid4().hex}"
            for _ in range(3):
                made = await http.post(f"{API}/auth/register",
                                       json={"name": name, "email": email, "password": password})
                if made.status_code != 429:
                    break
                await asyncio.sleep(20.0)      # registration is limited per minute
            if made.status_code not in (200, 201):
                return None, f"the run's second person could not be registered (HTTP {made.status_code})"
            token = await _sign_in(http, email, password)
            if not token and admin_token:
                await _verify_mail(http, admin_token, name, email)
                token = await _sign_in(http, email, password)
            if not token:
                return None, "the run's second person was registered and could not sign in"
            return SecondPerson(email, password, token), ""
    except Exception as exc:  # noqa: BLE001 (the row says it was not measured)
        return None, f"the run's second person could not be made ({type(exc).__name__})"


async def retire(base_url: str, person: SecondPerson) -> str:
    """Their own deletion request; "" when it was taken, else why not."""
    try:
        async with _client(base_url) as http:
            answer = await http.post(f"{API}/account/request-deletion",
                                     headers={"Authorization": f"Bearer {person.token}"},
                                     json={"password": person.password, "confirmation": CONFIRM_DELETION})
        return "" if answer.status_code in (200, 202) else f"HTTP {answer.status_code}"
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__
