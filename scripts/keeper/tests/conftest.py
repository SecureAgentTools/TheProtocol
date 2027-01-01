# SPDX-License-Identifier: Apache-2.0
"""The tests may run inside a session a keeper opened: nothing of that session reaches them."""
import os

import pytest


@pytest.fixture(autouse=True)
def _no_session_of_its_own(monkeypatch):
    for name in [n for n in os.environ if n.startswith("KEEPER_") and n != "KEEPER_WORLD"] + ["CLAUDE_CODE_SESSION_ID"]:
        monkeypatch.delenv(name, raising=False)
