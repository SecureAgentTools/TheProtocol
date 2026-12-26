"""A certificate for a key the agent keeps: what this host lets its frame's SPIRE server sign, and what it lets out again.

An agent whose private key lives in a chip sends a certificate request (PKCS#10, RFC 2986) instead of receiving a key.
SPIRE's signing call (MintX509SVID) puts its name on whatever a request holds: any SPIFFE id of the trust domain, a
service's or an operator's among them, DNS names, another subject, other kinds of key. So the frame runner hands on no
request it has only looked at. It takes one thing from it, the public key, writes the request's body again from that key
and the agent's own name, and goes on only when the two are the same bytes. DER writes a thing in one way, so the same
bytes are the same request, and nothing a request could hide has to be thought of here. The signature under the request
shows that the sender holds the key; SPIRE checks it before it signs.

The certificate is read before it leaves: the agent's name and nothing beside it, the request's key, no CA, and no longer
life than was asked for.

Standard library only, like the runner. The call is gRPC (HTTP/2 with a five-byte prefix) on the server's own socket:
`curl` makes it, and the two small messages are written and read here.
"""
import base64
import calendar
import re
import ssl
import struct
import time

MAX_REQUEST_CHARS = 8 * 1024
_PEM_REQUEST_RE = re.compile(r"-----BEGIN CERTIFICATE REQUEST-----([A-Za-z0-9+/=\s]+)-----END CERTIFICATE REQUEST-----")

# object identifiers, as DER writes them
_EC_KEY = bytes.fromhex("06072a8648ce3d0201")                 # id-ecPublicKey
_P256 = bytes.fromhex("06082a8648ce3d030107")                 # prime256v1
_ECDSA_SHA256 = bytes.fromhex("300a06082a8648ce3d040302")     # the AlgorithmIdentifier of ecdsa-with-SHA256
_EXTENSION_REQUEST = bytes.fromhex("06092a864886f70d01090e")
_NAMES, _BASIC = bytes.fromhex("0603551d11"), bytes.fromhex("0603551d13")        # subjectAltName, basicConstraints
# what SPIRE writes beside the two above: the key's uses (two), the key's id and the issuer's key id
_USUAL = {_NAMES, _BASIC} | {bytes.fromhex(f"0603551d{n}") for n in ("0f", "25", "0e", "23")}
_COMMON_NAME = bytes.fromhex("0603550403")
_TRUE = b"\x01\x01\xff"
_MARK = b"\xff" * 65                                          # stands for the key while a body is written


class NotOurs(ValueError):
    """The request, SPIRE's answer or the certificate is not what it has to be; the sentence says what."""


def _der(tag, *parts):
    value = b"".join(parts)
    size = len(value)
    if size < 0x80:
        return bytes([tag, size]) + value
    long = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(long)]) + long + value


def _elements(buf, what):
    """[(tag, the whole element, its value)] for elements that fill `buf` exactly: one-byte tags and definite lengths in
    their shortest form, which is all DER has for the things read here."""
    out, at = [], 0
    while at < len(buf):
        start, head = at, buf[at:at + 2]
        if len(head) < 2 or head[0] & 0x1F == 0x1F:
            raise NotOurs(f"{what} cannot be read")
        at, size = at + 2, head[1]
        if size >= 0x80:
            long = buf[at:at + (size & 0x7F)]
            at, size = at + len(long), int.from_bytes(long, "big")
            if not 1 <= head[1] & 0x7F <= 3 or len(long) != head[1] & 0x7F or long[0] == 0 or size < 0x80:
                raise NotOurs(f"{what} cannot be read")
        if size > len(buf) - at:
            raise NotOurs(f"{what} cannot be read")
        out.append((head[0], bytes(buf[start:at + size]), bytes(buf[at:at + size])))
        at += size
    return out


def _only(buf, tag, what):
    """The value of the one element `buf` holds, which has this tag."""
    found = _elements(buf, what)
    if len(found) != 1 or found[0][0] != tag:
        raise NotOurs(f"{what} cannot be read")
    return found[0][2]


def _name(spiffe_id):
    return _der(0x30, _der(0x86, spiffe_id.encode("ascii")))


def _key_info(point):
    return _der(0x30, _der(0x30, _EC_KEY, _P256), _der(0x03, b"\x00", point))


def body(spiffe_id, point, critical=True):
    """The one request body (CertificationRequestInfo) an agent's certificate is made from: version 1, an empty subject, a
    P-256 key, and one extension, its one name. Whether the extension is marked critical changes nothing in the
    certificate, and tools differ in it, so both ways are known."""
    names = _der(0x30, _NAMES, _TRUE if critical else b"", _der(0x04, _name(spiffe_id)))
    asked = _der(0x30, _EXTENSION_REQUEST, _der(0x31, _der(0x30, names)))
    return _der(0x30, b"\x02\x01\x00", _der(0x30), _key_info(point), _der(0xA0, asked))


def request(pem, spiffe_id):
    """(the request's bytes, its 65-byte public key) of a request for this name alone."""
    text = pem if isinstance(pem, str) else ""
    m = _PEM_REQUEST_RE.fullmatch(text.strip()) if len(text) <= MAX_REQUEST_CHARS else None
    try:
        der = base64.b64decode("".join(m.group(1).split()), validate=True) if m else b""
    except ValueError:
        der = b""
    if not der:
        raise NotOurs("not one PEM certificate request")
    parts = _elements(_only(der, 0x30, "the request"), "the request")
    if [tag for tag, _, _ in parts] == [0x30, 0x30, 0x03] and parts[1][1] == _ECDSA_SHA256 and parts[2][2][:1] == b"\x00":
        for critical in (True, False):
            ours = body(spiffe_id, _MARK, critical)
            at = ours.index(_MARK)
            point = parts[0][1][at:at + len(_MARK)]
            if point[:1] == b"\x04" and body(spiffe_id, point, critical) == parts[0][1]:
                return der, point
    raise NotOurs("not a request for this agent's certificate alone (the agent's SPIFFE ID as its one name, an empty subject, a "
                  "P-256 key signed with ECDSA and SHA-256, and nothing else)")


# ── the two messages of spire.api.server.svid.v1.SVID/MintX509SVID ───────────────────────────────────────────────

def _varint(n):
    out = b""
    while n > 0x7F:
        out, n = out + bytes([n & 0x7F | 0x80]), n >> 7
    return out + bytes([n])


def question(der, ttl):
    """MintX509SVIDRequest {csr = 1, ttl = 2}, as gRPC frames it."""
    message = b"\x0a" + _varint(len(der)) + der + b"\x10" + _varint(ttl)
    return b"\x00" + struct.pack(">I", len(message)) + message


def _fields(buf):
    """[(number, value)] of a protobuf message that holds numbers and byte strings only."""
    out, at = [], 0

    def number():
        nonlocal at
        n = shift = 0
        while True:
            if at >= len(buf) or shift > 63:
                raise NotOurs("SPIRE's answer cannot be read")
            byte = buf[at]
            at, n, shift = at + 1, n | (byte & 0x7F) << shift, shift + 7
            if byte < 0x80:
                return n
    while at < len(buf):
        key = number()
        value = number()
        if key & 7 == 2:
            if value > len(buf) - at:
                raise NotOurs("SPIRE's answer cannot be read")
            at, value = at + value, bytes(buf[at:at + value])
        elif key & 7 != 0:
            raise NotOurs("SPIRE's answer cannot be read")
        out.append((key >> 3, value))
    return out


def chain(answer):
    """The certificates (DER, the agent's own first) of MintX509SVIDResponse {svid = 1 {cert_chain = 1, ...}}."""
    if len(answer) < 5 or answer[0] != 0 or struct.unpack(">I", answer[1:5])[0] != len(answer) - 5:
        raise NotOurs("SPIRE's answer cannot be read")
    svids = [v for n, v in _fields(answer[5:]) if n == 1 and isinstance(v, bytes)]
    certs = [v for n, v in _fields(svids[0]) if n == 1 and isinstance(v, bytes)] if len(svids) == 1 else []
    if not certs:
        raise NotOurs("SPIRE's answer holds no certificate")
    return certs


# ── the certificate, before it goes out ──────────────────────────────────────────────────────────────────────────

def _seconds(tag, value):
    """A certificate's time as seconds since 1970. Until 2049 it is a UTCTime (RFC 5280, 4.1.2.5), the year in two digits."""
    try:
        if tag == 0x17:
            return calendar.timegm(time.strptime("20" + value.decode("ascii"), "%Y%m%d%H%M%SZ"))
    except ValueError:
        pass
    raise NotOurs("the certificate's end cannot be read")


def check(cert, spiffe_id, point, latest):
    """Nothing, when `cert` (DER) is the certificate that was asked for: this name and no other, this key, no CA, and an end
    no later than `latest` (seconds since 1970)."""
    what = "the certificate"
    signed = _elements(_only(cert, 0x30, what), what)
    parts = _elements(signed[0][2], what) if [tag for tag, _, _ in signed] == [0x30, 0x30, 0x03] else []
    if [tag for tag, _, _ in parts] != [0xA0, 0x02, 0x30, 0x30, 0x30, 0x30, 0x30, 0xA3]:
        raise NotOurs("the certificate has not the parts it should have")
    # version, serial number, algorithm, issuer, validity, subject, key, extensions (RFC 5280, 4.1)
    times, subject, key = _elements(parts[4][2], what), parts[5][1], parts[6][1]
    extensions = {}
    for _, _, value in _elements(_only(parts[7][2], 0x30, what), what):
        fields = _elements(value, what)
        if len(fields) < 2 or fields[0][1] in extensions:
            raise NotOurs("the certificate's extensions cannot be read")
        extensions[fields[0][1]] = fields[-1][2]
    if key != _key_info(point):
        raise NotOurs("the certificate is for another key")
    if extensions.get(_NAMES) != _name(spiffe_id) or _COMMON_NAME in subject:
        raise NotOurs("the certificate has another name, or more than the agent's")
    if extensions.get(_BASIC, _der(0x30)) != _der(0x30):
        raise NotOurs("the certificate is a CA's")
    if set(extensions) - _USUAL:
        raise NotOurs("the certificate holds an extension nobody asked for")
    if len(times) != 2 or _seconds(times[1][0], times[1][2]) > latest:
        raise NotOurs("the certificate lives longer than was asked for")


def pem(certs):
    return "".join(ssl.DER_cert_to_PEM_cert(c) for c in certs)
