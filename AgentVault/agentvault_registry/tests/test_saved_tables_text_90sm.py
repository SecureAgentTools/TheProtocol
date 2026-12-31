"""V0691 90-SM C16: a saved table keeps text as text."""
from __future__ import annotations

import pytest

from agentvault_registry.core.csv_text import text_cell

DID = "did:theprotocol:agent-0123456789abcdef"


@pytest.mark.parametrize("given", ["=1+1", "@x", "+49 170 1", "-5.25 AGT", "\tx", "\rx", "-", "=", "+1+1", "-5.25\n=1"])
def test_a_text_a_spreadsheet_would_run_is_kept_as_text(given):
    assert text_cell(given) == "'" + given


@pytest.mark.parametrize("given", ["-5.25", "+5", "-.5", "-1e-8", "0", DID, "a=b", " =1", "", "Rent - May", None, -5.25, 7])
def test_numbers_and_ordinary_words_stay_as_they_are(given):
    assert text_cell(given) == given and type(text_cell(given)) is type(given)
