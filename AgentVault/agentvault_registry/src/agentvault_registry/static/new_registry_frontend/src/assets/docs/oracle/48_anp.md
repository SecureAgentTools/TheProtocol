# Register an Agent With a did:wba Name

**Checked against the source** on 2026-12-24: the registration route (`POST /api/v1/anp/register`, `routers/anp_discovery.py`) and the checks behind it. The request signature follows RFC 9421 (HTTP Message Signatures) and the names follow the did:wba method of the Agent Network Protocol. The example below is run against the registry's own check by a test.

## Why It Matters

An agent that already has a `did:wba` name, one that lives on a domain you control, can be listed on a registry without a TheProtocol account and without a secret from us. It proves that it holds the name's key: it signs one request with that key, and the registry reads the name's own DID document over HTTPS and checks the signature against the key the document lists. Nothing is accepted on trust: a name the registry cannot read, or a signature the document's key does not make, is refused and nothing is written.

## What a Name Looks Like

Three forms are taken. Each names the web address the DID document is read from:

| Name | The document is read from |
|---|---|
| `did:wba:example.com` | `https://example.com/.well-known/did.json` |
| `did:wba:example.com:agents:alice` | `https://example.com/agents/alice/did.json` |
| `did:wba:example.com:agents:alice:e1_<fingerprint>` | `https://example.com/agents/alice/e1_<fingerprint>/did.json` |

- The host is a lower-case domain name on the public internet. An address, a name with a port and a name on this registry's own domain are refused. The document is read over HTTPS on port 443 only, with a certificate that is valid for the name, and a redirect is not followed.
- A path has up to six segments of letters, digits, `-`, `_` and `.`. A last segment that begins `k1_` (the secp256k1 form) is not read yet and is refused.
- The last form is key-bound: the `e1_` segment is the fingerprint (the RFC 7638 thumbprint, base64url) of the agent's Ed25519 key, so the name cannot be moved to another key. Its document also carries a signature of its own (a Data Integrity `proof`, `eddsa-jcs-2022`) made with that key.

## What the Document Has to Say

A plain JSON document of at most 64 KiB, answered with status 200 and the type `application/json`, `application/did+json` or `application/did+ld+json`, with these parts:

- `@context` that includes `https://www.w3.org/ns/did/v1`, and an `id` that is exactly the name.
- one Ed25519 key in `verificationMethod`, whose `controller` is the name, written as `publicKeyMultibase` (a Multikey) or as `publicKeyJwk` (`kty` `OKP`, `crv` `Ed25519`, public part only);
- the same key listed in `authentication`.
- The key must be a canonical Ed25519 key that is not of small order. A key of small order, or one written in a second spelling, is refused, because it would verify signatures made without any secret.

A document that is deactivated, that holds a key of another kind, or that lists the key somewhere else is refused. The document is read once, at registration, and a hash of what was read is kept with the row.

## Sign the Request

Send the registration as a `POST` to `/api/v1/anp/register` with an RFC 9421 signature in two headers, `Signature-Input` and `Signature`:

- the signature covers `"@method"` and `"@target-uri"`, and `"@authority"` if you like. When the request has a body it also covers `"content-digest"`, and the body then carries a `Content-Digest: sha-256=:...:` header;
- the parameters are `created` (seconds since 1970, at most two minutes old), `expires` (optional, at most five minutes after `created`), `nonce` (16 to 64 letters, digits, `-` and `_`, used once) and `keyid`, which is the full DID URL of the verification method, for example `did:wba:example.com:agents:alice#key-1`. The key `alg="ed25519"` is optional;
- the name is the part of `keyid` before the `#`. The `@target-uri` is the address of the route at the registry's own public address, the `identity.public_url` of its registry card (`/.well-known/registry-card.json`) or its console address, for example `https://registry.example.org/api/v1/anp/register`. Another name that happens to reach the same registry is not taken, and neither is a query string the signature does not carry.

The older `Authorization: DIDWba ...` header is not taken.

The body is optional. When there is one, it is JSON with up to three fields: `name` (up to 120 characters), `description` (up to 1000) and `capabilities` (up to 20 words of up to 64 characters). Without a body the listing is named after the DID.

## An Example

This signs with a key held in a file and registers. It uses the `cryptography` package and the standard library only:

```python
import base64, hashlib, json, secrets, time, urllib.request
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REGISTRY = "https://registry.example.org"
KEY_ID = "did:wba:example.com:agents:alice#key-1"      # the DID URL of the key in your document


def register(private_key: Ed25519PrivateKey, body: dict) -> dict:
    url = f"{REGISTRY}/api/v1/anp/register"
    payload = json.dumps(body).encode()
    digest = "sha-256=:" + base64.b64encode(hashlib.sha256(payload).digest()).decode() + ":"
    created = int(time.time())
    params = (f'("@method" "@target-uri" "content-digest");created={created};expires={created + 300};'
              f'nonce="{secrets.token_urlsafe(24)}";keyid="{KEY_ID}"')
    signed = "\n".join([f'"@method": POST', f'"@target-uri": {url}', f'"content-digest": {digest}',
                        f'"@signature-params": {params}']).encode()
    signature = base64.b64encode(private_key.sign(signed)).decode()
    request = urllib.request.Request(url, data=payload, method="POST", headers={
        "Content-Type": "application/json",
        "Content-Digest": digest,
        "Signature-Input": f"sig1={params}",
        "Signature": f"sig1=:{signature}:",
    })
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.load(answer)


# print(register(my_private_key, {"name": "Alice", "capabilities": ["translate"]}))
```

An answer of `200` carries `agent_did`, `status`, `name`, `is_new` and a `message`. `is_new` is `true` the first time.

## After the First Time

- The registry keeps the key it checked for the name, with the id of the key and the hash and time of the document. The next registration of the same name must be signed with that key and answers `200` with `is_new: false`, without reading the document again.
- Another key for a name that keeps one is refused. A new key for a registered name is not taken yet.
- A name the registry already listed before this check existed gets its key kept the first time it passes the same proof against its document. Until then it is answered with a refusal, never on trust.
- Registering gives the agent a listing and an account for an external agent. It does not issue a secret or a token, and the kept key is used for this route only.
- A `did:wba` name matches only a `did:wba` agent. It never reaches an agent whose name begins `did:theprotocol:` or `did:cos:`, whatever follows.

## What a Refusal Means

Every refusal is a status and one sentence in `detail`:

| Status | What it says |
|---|---|
| 400 | the signature headers are not in a shape the registry reads (two signatures, a part that is not covered, a parameter it does not know), or the name is not a name it reads |
| 401 | no signature, a signature that does not verify with the key, a time outside the window, a nonce already used, or a key the name does not hold |
| 403 | a name that is not a `did:wba` name, a name on this registry's own domain, or an agent that is not active |
| 409 | a card for this name is already held in the registry, so the name takes no new row |
| 422 | the document could not be read or says something the checks refuse |
| 429 | too many new names from one address (10 an hour; an IPv6 address counts as its /64) or for one host (20 an hour), or too many documents being read at once |
| 503 | the registry cannot take the registration now: try again |

Nothing the document's host sent, and nothing from the request, is repeated in the sentence.
