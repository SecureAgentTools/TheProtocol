"""Every address a frame invitation names carries no query and no fragment (V0688 87-CR; schemas.FrameInvitationCreate, -OutboundCreate, -Finalize).

The registry dials them: the bundle address (the probe at intake, the fetch at approve), the federation address (the finalize legs append a
path to it), the EventStore address, the approver's two addresses in the finalize callback. A `?` or `#` in one would turn what follows the host
into something other than the dialled path (`https://host:8443/x?` plus the appended `/api/v1/federation/frame-invitations/<id>/finalize` is a
query). An address with a path stays valid.
"""
from __future__ import annotations

import re

import pytest
from pydantic import BaseModel, Field, ValidationError

from agentvault_registry import schemas

CREATE = {
    "trust_domain": "frame.example.org",
    "bundle_endpoint_url": "https://frame.example.org:8443/.well-known/spiffe/bundle",
    "federation_endpoint_url": "https://frame.example.org:8443",
    "name": "Example frame",
    "contact_email": "ops@example.org",
    "initiator_nonce": "0123456789abcdef0123456789abcdef",
}
FINALIZE = {
    "approver_trust_domain": "approver.example.org",
    "approver_bundle_endpoint_url": "https://approver.example.org:8443/.well-known/spiffe/bundle",
    "approver_name": "Approver",
    "approver_bundle_pem": "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----",
    "nonce_echo": "0123456789abcdef0123456789abcdef",
}
OUTBOUND = {"target_registry_url": "https://registry.example.org", "contact_email": "ops@example.org"}

# (model, a valid body, the fields that name an address)
MODELS = [
    (schemas.FrameInvitationCreate, CREATE, ("bundle_endpoint_url", "federation_endpoint_url", "event_store_url")),
    (schemas.FrameInvitationFinalize, FINALIZE, ("approver_bundle_endpoint_url", "approver_federation_endpoint_url")),
    (schemas.FrameInvitationOutboundCreate, OUTBOUND, ("target_registry_url",)),
]
CASES = [(m, body, f) for m, body, fields in MODELS for f in fields]
IDS = [f"{m.__name__}.{f}" for m, _b, f in CASES]


def made(model, body, **over):
    return model(**{**body, **over})


@pytest.mark.parametrize("model,body,field", CASES, ids=IDS)
@pytest.mark.parametrize("url", [
    "https://frame.example.org:8443/api/v1/federation/chat/deliver?x=",
    "https://frame.example.org:8443?x=1",
    "https://frame.example.org/path?",
    "https://frame.example.org/path#frag",
    "https://frame.example.org#",
    "https://frame.example.org:8443/a/b?c=d#e",
])
def test_a_query_or_a_fragment_is_refused_in_every_address(model, body, field, url):
    with pytest.raises(ValidationError) as e:
        made(model, body, **{field: url})
    assert field in str(e.value) and "pattern" in str(e.value)


@pytest.mark.parametrize("model,body,field", CASES, ids=IDS)
@pytest.mark.parametrize("url", [
    "https://frame.example.org",
    "https://frame.example.org:8443",
    "https://frame.example.org:8443/",
    "https://frame.example.org:8443/.well-known/spiffe/bundle",
    "https://frame.example.org/some/path/with-dashes_and.dots",
    "https://a1.b2.example.org:8915/x",
])
def test_an_address_with_or_without_a_path_is_accepted(model, body, field, url):
    assert getattr(made(model, body, **{field: url}), field) == url


@pytest.mark.parametrize("model,body,field", CASES, ids=IDS)
@pytest.mark.parametrize("url", ["http://frame.example.org", "ftp://frame.example.org", "https://", "https:///x", "frame.example.org",
                                 "https://frame.example.org/a b", "https://-frame.example.org"])
def test_what_the_old_rule_refused_is_still_refused(model, body, field, url):
    with pytest.raises(ValidationError):
        made(model, body, **{field: url})


def test_every_address_field_of_the_invitation_bodies_carries_the_one_pattern():
    """No invitation field is left on another rule: each field of the three bodies that holds an https address has the one pattern."""
    for model, _body, fields in MODELS:
        for f in fields:
            patterns = [getattr(m, "pattern", None) for m in model.model_fields[f].metadata]
            assert schemas._HTTPS_URL_RE in patterns, f"{model.__name__}.{f}"
    for model in (m for m, _b, _f in MODELS):
        for name, info in model.model_fields.items():
            if name.endswith("_url"):
                assert any(getattr(m, "pattern", None) == schemas._HTTPS_URL_RE for m in info.metadata), f"{model.__name__}.{name}"


def test_control_the_old_pattern_on_the_same_kind_of_field_accepts_what_the_new_one_refuses():
    """What the first test measures is the pattern: a field with the old rule takes the query, the same field with the new one does not."""
    old_rule = r"^https://[a-zA-Z0-9][a-zA-Z0-9.\-]*(:\d+)?(/[^\s]*)?$"

    class Old(BaseModel):
        u: str = Field(..., min_length=8, max_length=500, pattern=old_rule)

    class New(BaseModel):
        u: str = Field(..., min_length=8, max_length=500, pattern=schemas._HTTPS_URL_RE)
    q = "https://frame.example.org:8443/api/v1/federation/chat/deliver?x="
    assert re.match(old_rule, q) and Old(u=q).u == q
    with pytest.raises(ValidationError):
        New(u=q)
