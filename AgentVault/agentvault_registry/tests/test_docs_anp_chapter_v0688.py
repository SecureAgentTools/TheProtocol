"""V0688 ANP-KEY: chapter 48 of the console's documentation, "Register an Agent With a did:wba Name".

  * the chapter exists, is registered once in the reader (services/oracleChapters.ts) and in the declared order (Build, after 47), and shows no em dash;
  * the example in it is RUN: its signing function is executed, the request it builds is handed to the registry's own parser and signature check, and it
    verifies against the key it signed with and not against another;
  * the route it names is a route of the registry, with the method it names; the statuses of its table are the ones the route declares;
  * the limits it states (name length, words, per hour) are the limits the code holds.
RED: the chapter does not exist.
"""
from __future__ import annotations

import json
import re
import types
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentvault_registry.services import anp_registration, anp_request_proof as rp
from agentvault_registry.services.did_document_fetch import MAX_BODY_BYTES
from tests import _anp_support as support

_HERE = Path(__file__).resolve().parent
SRC = _HERE.parent / "src" / "agentvault_registry"
FE = SRC / "static" / "new_registry_frontend" / "src"
CHAPTER = FE / "assets" / "docs" / "oracle" / "48_anp.md"
READER = FE / "services" / "oracleChapters.ts"
ORDER = FE / "assets" / "docs" / "oracle" / "_order.json"
ROUTER = SRC / "routers" / "anp_discovery.py"


def _text() -> str:
    return CHAPTER.read_text(encoding="utf-8")


def _example():
    blocks = re.findall(r"```python\n(.*?)```", _text(), re.S)
    assert len(blocks) == 1
    return blocks[0]


def test_the_chapter_is_registered_once_in_the_reader_and_in_the_declared_order_and_says_no_unfinished_thing():
    text = _text()
    assert text.startswith("# Register an Agent With a did:wba Name")
    assert len(re.findall(r"48_anp\.md\?raw", READER.read_text())) == 1 and "id: '48'" in READER.read_text()
    order = json.loads(ORDER.read_text())
    build = next(s for s in order["sections"] if s["name"] == "Build")
    assert build["ids"][-2:] == ["47", "48"] and sum(s["ids"].count("48") for s in order["sections"]) == 1
    assert "\u2014" not in text and "\u2013" not in text and not re.search(r"\b(TODO|TBD|FIXME)\b", text)


def test_the_example_signs_a_request_the_registrys_own_check_accepts_for_its_key_and_for_no_other():
    seen = {}

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return b'{"agent_did": "x"}'

    def urlopen(request, timeout=None):
        seen.update(url=request.full_url, method=request.get_method(), body=request.data, headers={k.lower(): v for k, v in request.header_items()})
        return Answer()

    module = types.ModuleType("docs_example")
    exec(compile(_example(), "48_anp.md", "exec"), module.__dict__)
    module.urllib.request.urlopen = urlopen
    key = Ed25519PrivateKey.generate()
    assert module.register(key, {"name": "Alice", "capabilities": ["translate"]}) == {"agent_did": "x"}
    assert seen["method"] == "POST" and seen["url"] == "https://registry.example.org/api/v1/anp/register"
    body = seen["body"]
    assert json.loads(body) == {"name": "Alice", "capabilities": ["translate"]}
    got = seen["headers"]
    proof = rp.parse_request_proof(signature_input=[got["signature-input"]], signature=[got["signature"]], digest=[got["content-digest"]], body=body)
    assert proof.key_id == module.KEY_ID and proof.did == "did:wba:example.com:agents:alice"
    targets = [(seen["url"], "registry.example.org")]
    assert rp.signature_holds(proof, support.public_bytes(key), method="POST", targets=targets)
    assert not rp.signature_holds(proof, support.public_bytes(Ed25519PrivateKey.generate()), method="POST", targets=targets)
    assert not rp.signature_holds(proof, support.public_bytes(key), method="POST", targets=[("https://other.example.org/api/v1/anp/register", "other.example.org")])


def test_the_route_it_names_is_the_registrys_with_the_method_and_the_statuses_it_declares():
    source = ROUTER.read_text()
    assert re.search(r'@router\.post\(\s*"/anp/register"', source)
    for status in re.findall(r"^\| (\d{3}) \|", _text(), re.M):
        assert int(status) in anp_registration_statuses(source), status
    assert "POST /api/v1/anp/register" in _text() or "`POST` to `/api/v1/anp/register`" in _text()


def anp_registration_statuses(source: str):
    declared = set(int(s) for s in re.findall(r"^\s+(\d{3}): ", source, re.M))
    return declared | {200}


def test_the_limits_it_states_are_the_limits_the_code_holds():
    text = _text()
    route = ROUTER.read_text()
    for word, limit in (("name", 120), ("description", 1000)):
        assert f"max_length={limit}" in route, word
        assert str(limit) in text
    assert "max_length=64" in route and "max_length=20" in route and "up to 20 words of up to 64 characters" in text
    assert f"{MAX_BODY_BYTES // 1024} KiB" in text
    assert anp_registration.FETCHES_PER_HOUR_PER_SOURCE == 10 and "10 an hour" in text and "/64" in text
    assert anp_registration.FETCHES_PER_HOUR_PER_HOST == 20 and "20 an hour" in text
    assert rp.CREATED_MAX_AGE == 120 and "two minutes" in text and rp.LIFETIME_MAX == 300 and "five minutes" in text
