"""V0691 90-SM: the form a refusal of this ledger has on the wire. The registry reads the sentence from it and its stand-ins
are copied from it: `detail` is the sentence, and there is no `message`.

Runner style (python tests/test_refusal_form_90sm.py), no database."""
import sys

sys.path.insert(0, "/app")

from fastapi import FastAPI                                      # noqa: E402
from fastapi.testclient import TestClient                        # noqa: E402

from src.teg_core_service.core.error_handling import ErrorCode, TEGException   # noqa: E402
from src.teg_core_service.errors import register_error_handlers                # noqa: E402

SENTENCE = "agent_suspended: the account is suspended and cannot move units; nothing was moved"


def _answer():
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/refused")
    async def refused():
        raise TEGException(status_code=403, error_code=ErrorCode.SYS_INTERNAL_ERROR, message=SENTENCE,
                           detail="Reason: not said on the wire")
    return TestClient(app).get("/refused")


def test_a_refusal_says_its_sentence_in_detail():
    said = _answer()
    body = said.json()
    assert said.status_code == 403 and body["detail"] == SENTENCE, body


def test_a_refusal_has_no_message_field():
    body = _answer().json()
    assert "message" not in body and {"type", "title", "status", "detail", "instance"} <= set(body), body


TESTS = [test_a_refusal_says_its_sentence_in_detail, test_a_refusal_has_no_message_field]

if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
