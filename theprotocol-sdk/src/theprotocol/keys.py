"""Where a private key lives: in a file, in a TPM 2.0, or in a hardware token (PKCS#11).

A key in a chip is made there, is used there, and never comes out. The disk still holds a PEM file for it, and that file
only NAMES the key: "TSS2 PRIVATE KEY" (sealed, and opened by the one TPM that made it) or "PKCS#11 PROVIDER URI" (the key's
address in the token, without the PIN). The PEM itself says which kind it is, so a key in a chip goes wherever a key file
goes: the agent's certificate (theprotocol.mtls), the evidence export, the client certificate of an MQTT or OPC UA
connection. A copy of the box's disk beside another chip signs nothing.

    from theprotocol import keys

    keys.configure(pkcs11_module="/usr/lib/vendor/pkcs11.so", pkcs11_pin=pin)   # a token; a TPM needs no setting
    pem = keys.make(keys.TPM2)            # a P-256 key made in the TPM; `pem` names it
    key = keys.open_key(pem)
    key.sign(b"...")                      # signed in the TPM

What signs is the OpenSSL of the system's Python, with the chip's provider loaded into it (theprotocol._chips says which
packages that takes). A key in a file needs none of this and is used as it always was.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import os
import re
import ssl
import textwrap
from pathlib import Path
from typing import Any, Callable, Iterable, List, Optional, Tuple, Union

from . import _chips
from ._chips import FILE, PKCS11, TPM2, KeyUnavailable

__all__ = ["FILE", "TPM2", "PKCS11", "ED25519", "ES256", "KeyUnavailable", "Key", "configure", "kind_of", "ready", "open_key", "make",
           "pkcs11_pem", "write_new", "certificate_request", "self_signed", "load_cert_chain", "verify"]

ED25519, ES256 = "Ed25519", "ES256"
RSA_BITS = (2048, 3072, 4096)

#: the first line of the PEM that names a key in a chip
_LABELS = {"TSS2 PRIVATE KEY": TPM2, "PKCS#11 PROVIDER URI": PKCS11}
_PEM_LABEL = re.compile(r"-----BEGIN ([^\r\n-]+)-----")
_P11_DESC = b"PKCS#11 Provider URI v1.0"


def configure(*, tpm2_tcti: Optional[str] = None, pkcs11_module: Optional[str] = None, pkcs11_pin: Optional[str] = None) -> None:
    """Where this process finds its chips; call it before the first key in one is used, because a provider is loaded once.

    `tpm2_tcti`: how the TPM is reached ("device:/dev/tpmrm0"); without it the system's own way. `pkcs11_module`: the
    token's PKCS#11 library (a path), which a token always needs. `pkcs11_pin`: its PIN, handed to the provider once."""
    _chips.configure(tpm2_tcti, pkcs11_module, pkcs11_pin)


def kind_of(pem: Union[str, bytes]) -> str:
    """Where the key of a PEM text lives: "tpm2", "pkcs11", or "file" for everything else."""
    text = pem.decode("latin-1") if isinstance(pem, bytes) else pem
    m = _PEM_LABEL.search(text or "")
    return _LABELS.get(m.group(1).strip(), FILE) if m else FILE


def ready(kind: str) -> None:
    """Load what Python's ssl needs for a key of this kind, once per process; nothing for a key in a file."""
    _chips.for_tls(kind)


# ── a key ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _crypto() -> Any:
    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        raise KeyUnavailable("this needs the cryptography package (pip install 'theprotocol-sdk[proxy]')") from None
    return serialization


def _algorithm(public: Any) -> str:
    """What a key signs with: Ed25519, ES256 (P-256), or RSA. Another key is not used here."""
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
    if isinstance(public, ed25519.Ed25519PublicKey):
        return ED25519
    if isinstance(public, ec.EllipticCurvePublicKey) and isinstance(public.curve, ec.SECP256R1):
        return ES256
    if isinstance(public, rsa.RSAPublicKey) and RSA_BITS[0] <= public.key_size <= RSA_BITS[-1]:
        return "RSA"
    raise KeyUnavailable("this type of key is not used here: Ed25519, P-256, or RSA of 2048 to 4096 bits")


class Key:
    """A private key that signs. It holds what signs and never gives the key away: it has no method that exports it, and it
    prints as its kind and algorithm only."""

    __slots__ = ("kind", "alg", "public", "_sign", "_decrypt", "__weakref__")

    def __init__(self, kind: str, public: Any, sign: Any, decrypt: Any = None):
        self.kind, self.public, self.alg = kind, public, _algorithm(public)
        self._sign, self._decrypt = sign, decrypt

    @property
    def public_raw(self) -> bytes:
        """The public key as the evidence names it: Ed25519's 32 bytes, or the compressed point (33 bytes) of a P-256 key."""
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        how = {ED25519: (Encoding.Raw, PublicFormat.Raw), ES256: (Encoding.X962, PublicFormat.CompressedPoint)}
        return self.public.public_bytes(*how.get(self.alg, (Encoding.DER, PublicFormat.SubjectPublicKeyInfo)))

    @property
    def key_size(self) -> int:
        return int(getattr(self.public, "key_size", 256))

    def sign(self, data: bytes) -> bytes:
        """64 bytes: an Ed25519 signature, or ES256's r and s (as JWS writes them)."""
        if self.alg == ED25519:
            return self._sign(data, None)
        if self.alg == ES256:
            from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
            r, s = decode_dss_signature(self._sign(data, None))
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")
        raise KeyUnavailable("an RSA key signs with a padding: rsa_handle()")

    def rsa_handle(self) -> "_RsaHandle":
        if self.alg != "RSA":
            raise KeyUnavailable("the key is not an RSA key")
        return _RsaHandle(self)

    def __repr__(self) -> str:
        return f"<{self.alg} key in {'a file' if self.kind == FILE else 'a ' + _chips.NAMES[self.kind]}>"

    def __reduce__(self) -> Any:
        raise TypeError("a key is not pickled or copied")


class _RsaHandle:
    """An RSA key as the OPC UA library asks for one: sign and decrypt with a padding of the cryptography package."""

    __slots__ = ("_key",)

    def __init__(self, key: Key):
        self._key = key

    @property
    def key_size(self) -> int:
        return self._key.key_size

    def sign(self, data: bytes, padding: Any, algorithm: Any) -> bytes:
        return self._key._sign(data, (padding, algorithm))

    def decrypt(self, ciphertext: bytes, padding: Any) -> bytes:
        return self._key._decrypt(ciphertext, padding)

    def __repr__(self) -> str:
        return f"{self._key!r}: signs and decrypts"

    def __reduce__(self) -> Any:
        raise TypeError("a key is not pickled or copied")


def _padding(kind: str, padding: Any, digest: Any, *, signing: bool) -> List[Tuple[str, str]]:
    """A padding object of the cryptography package, as the options of an OpenSSL operation. A TPM takes the padding's hash for
    its mask as well, and a PSS salt as long as the digest: it has no setting for either, so another wish is refused here."""
    from cryptography.hazmat.primitives.asymmetric import padding as pad

    def name(algorithm: Any) -> str:
        return str(algorithm.name).upper().replace("-", "")
    if isinstance(padding, pad.PKCS1v15) and signing:
        return [("rsa_padding_mode", "pkcs1")]
    mgf = name(padding.mgf._algorithm) if isinstance(padding, (pad.PSS, pad.OAEP)) else ""
    if isinstance(padding, pad.PSS) and signing:
        salt = padding._salt_length
        salt = digest.digest_size if salt == pad.PSS.DIGEST_LENGTH else salt
        if kind != TPM2:
            return [("rsa_padding_mode", "pss"), ("rsa_mgf1_md", mgf), ("rsa_pss_saltlen", str(salt) if isinstance(salt, int) else "max")]
        if mgf == name(digest) and salt == digest.digest_size:
            return [("rsa_padding_mode", "pss")]
    if isinstance(padding, pad.OAEP) and not signing and not padding._label:
        md = name(padding.algorithm)
        if kind != TPM2 or mgf == md:
            return [("rsa_padding_mode", "oaep"), ("rsa_oaep_md", md)] + ([] if kind == TPM2 else [("rsa_mgf1_md", mgf)])
    raise KeyUnavailable(f"a key in a {_chips.NAMES[kind]} does not {'sign' if signing else 'decrypt'} with this padding: {type(padding).__name__}")


def _in_a_chip(chip: _chips.ChipKey) -> Key:
    from cryptography.hazmat.primitives import hashes

    def sign(data: bytes, how: Optional[Tuple[Any, Any]]) -> bytes:
        padding, algorithm = how or (None, hashes.SHA256())
        options = [] if padding is None else _padding(chip.kind, padding, algorithm, signing=True)
        md = str(algorithm.name)
        return chip.sign(hashlib.new(md, data).digest(), [("digest", md.upper().replace("-", "")), *options])

    def decrypt(ciphertext: bytes, padding: Any) -> bytes:
        return chip.decrypt(ciphertext, _padding(chip.kind, padding, None, signing=False))
    key = Key(chip.kind, _crypto().load_der_public_key(chip.public_der()), sign, decrypt)
    if key.alg == ED25519:
        raise KeyUnavailable("a key in a chip is P-256, or RSA of 2048 to 4096 bits")
    return key


def _in_a_file(text: str, password: Optional[str]) -> Key:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    try:
        private = _crypto().load_pem_private_key(text.encode("utf-8"), password=password.encode() if password else None)
    except (ValueError, TypeError) as e:
        raise KeyUnavailable(f"not a PEM private key, or not under the password given: {e}") from None

    def sign(data: bytes, how: Optional[Tuple[Any, Any]]) -> bytes:
        if how is not None:
            return private.sign(data, how[0], how[1])
        return private.sign(data, ec.ECDSA(hashes.SHA256())) if isinstance(private, ec.EllipticCurvePrivateKey) else private.sign(data)
    return Key(FILE, private.public_key(), sign, private.decrypt if isinstance(private, rsa.RSAPrivateKey) else None)


def open_key(pem: Union[str, bytes], password: Optional[str] = None) -> Key:
    """The private key a PEM text holds (a file) or names (a chip). `password` is the key's own, when it has one. Keep the Key
    for as long as it is used: opening one in a chip takes the chip a moment."""
    text = pem.decode("utf-8", "replace") if isinstance(pem, bytes) else pem
    kind = kind_of(text)
    if kind == FILE:
        return _in_a_file(text, password)
    raw, address = _raw(text), _address(text) if kind == PKCS11 else ""
    chip = _chips.open_pem(kind, raw, password, token=_token_of(address), address=address)
    key, guarded = _in_a_chip(chip), kind == TPM2 and _chips.has_password(raw)
    if key.alg == ES256:
        key.sign(b"theprotocol key check")              # the chip is asked once: a wrong password shows here and not in a handshake
    elif guarded:
        try:
            chip.sign(hashlib.sha256(b"theprotocol key check").digest(), [("digest", "SHA256"), ("rsa_padding_mode", "pkcs1")])
        except _chips.PasswordRefused:
            raise
        except KeyUnavailable:                          # it signs with another padding, and what it is for says which
            pass
    if guarded:
        _chips.was_right(raw, password)
    return key


def _raw(text: str) -> bytes:
    return text.strip().encode("utf-8") + b"\n"


# ── making a key ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _tlv(tag: int, body: bytes) -> bytes:
    n = len(body)
    size = bytes([n]) if n < 128 else bytes([0x81, n]) if n < 256 else bytes([0x82]) + n.to_bytes(2, "big")
    return bytes([tag]) + size + body


def _attribute(value: str) -> str:
    """One attribute of a PKCS#11 address (RFC 7512): everything outside the plain characters as %XX."""
    return "".join(chr(b) if chr(b).isalnum() and b < 128 or b in b"-._~" else f"%{b:02X}" for b in value.encode("utf-8"))


def pkcs11_pem(token: str, label: str, key_id: Optional[str] = None) -> str:
    """The PEM that names a key in a token: its label, and its id (hex) when two keys share the label. No PIN stands in it."""
    if not token or not label:
        raise KeyUnavailable("a key in a token has the token's label and its own")
    uri = f"pkcs11:token={_attribute(token)};object={_attribute(label)}"
    if key_id:
        if not re.fullmatch(r"(?:[0-9a-fA-F]{2}){1,64}", key_id):
            raise KeyUnavailable(f"a key's id in a token is written in hex (01, a1b2), not {key_id!r}")
        uri += ";id=" + "".join(f"%{key_id[i:i + 2]}" for i in range(0, len(key_id), 2))
    der = _tlv(0x30, _tlv(0x1A, _P11_DESC) + _tlv(0x0C, f"{uri};type=private".encode("utf-8")))
    body = "\n".join(textwrap.wrap(base64.b64encode(der).decode("ascii"), 64))
    return f"-----BEGIN PKCS#11 PROVIDER URI-----\n{body}\n-----END PKCS#11 PROVIDER URI-----\n"


def _address(pem: str) -> str:
    """The address a token's PEM names (it holds no PIN: pkcs11_pem takes none)."""
    try:
        raw = base64.b64decode("".join(ln for ln in pem.splitlines() if ln and not ln.startswith("-----")))
    except ValueError:
        return "?"
    at = raw.find(b"pkcs11:")
    return raw[at:].decode("utf-8", "replace") if at >= 0 else "?"


def _token_of(address: str) -> Optional[str]:
    from urllib.parse import unquote
    m = re.search(r"[:;]token=([^;?]+)", address)
    return unquote(m.group(1)) if m else None


def make(kind: str, *, rsa_bits: Optional[int] = None, password: Optional[str] = None, parent: Optional[str] = None,
         token: Optional[str] = None, label: Optional[str] = None, key_id: Optional[str] = None) -> str:
    """Make a key inside the chip, and answer the PEM that names it: P-256, or RSA with `rsa_bits` (what OPC UA's policies
    sign with).

    In a TPM it may have a `password` of its own, and a `parent`: the handle of a key that is kept in the TPM (0x81000001), for
    a TPM whose owner has set a password. In a token it has the `token`'s label and its own `label`."""
    if kind not in (TPM2, PKCS11):
        raise KeyUnavailable(f"a key is made in a TPM (tpm2) or in a token (pkcs11), not in {kind!r}")
    if rsa_bits is not None and rsa_bits not in RSA_BITS:
        raise KeyUnavailable("an RSA key has 2048, 3072 or 4096 bits")
    algorithm, options = ("RSA", [("rsa_keygen_bits", str(rsa_bits))]) if rsa_bits else ("EC", [("group" if kind == TPM2 else "ec_paramgen_curve", "P-256")])
    if kind == TPM2:
        if parent and not re.fullmatch(r"0x81[0-9a-fA-F]{6}", parent):
            raise KeyUnavailable("a key that is kept in the TPM has a handle like 0x81000001")
        options += [("parent", parent)] if parent else []
        options += [("user-auth", password)] if password else []
        pem = _chips.make(kind, algorithm, options)
        assert pem is not None
        return pem
    if password or parent:
        raise KeyUnavailable("a key in a token is guarded by the token's PIN, not by a password or a parent of its own")
    pem = pkcs11_pem(token or "", label or "", key_id)
    address = _address(pem)
    try:
        open_key(pem)                                   # no token, no PIN, no library: this says so, and nothing is made
        raise KeyUnavailable(f"the token has a key at {address} already: a key is never made over another one")
    except _chips.NoSuchKey:
        pass
    _chips.make(kind, algorithm, [*options, ("pkcs11_uri", address.replace(";type=private", ""))])
    return pem


def write_new(path: Union[str, Path], pem: Union[str, Callable[[], str]]) -> str:
    """Write a key's PEM to a new file only its owner reads (0600); a file that exists is never written over. `pem` may be what
    makes the key: it is called once the file is there, so that no key is made that no file names. Answers the PEM."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise KeyUnavailable(f"{p} exists: a key is never written over") from None
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            text = pem if isinstance(pem, str) else pem()
            f.write(text)
    except BaseException:
        p.unlink()
        raise
    return text


# ── what a key is used for ───────────────────────────────────────────────────────────────────────────────────────────

def _stand_in(key: Key) -> Any:
    """What the builders of a request and of a certificate are given in place of a key: its public half, and signatures from
    where the key is."""
    from cryptography.hazmat.primitives.asymmetric import ec, rsa

    def no(*a: Any, **k: Any) -> Any:
        raise TypeError("the key does not leave its place")
    rsa_key = key.alg == "RSA"
    base: Any = rsa.RSAPrivateKey if rsa_key else ec.EllipticCurvePrivateKey
    ours = {"public_key": lambda self: key.public, "key_size": key.key_size, "curve": getattr(key.public, "curve", None),
            "sign": (lambda self, data, padding, algorithm: key._sign(data, (padding, algorithm))) if rsa_key
            else (lambda self, data, algorithm: key._sign(data, None))}
    return type("_StandIn", (base,), {**dict.fromkeys(base.__abstractmethods__, no), **ours})()


def _names(common_name: Optional[str], uris: Iterable[str], dns: Iterable[str]) -> Tuple[Any, Any]:
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)] if common_name else [])
    return subject, [x509.UniformResourceIdentifier(u) for u in uris] + [x509.DNSName(d) for d in dns]


def certificate_request(key: Key, *, common_name: Optional[str] = None, uris: Iterable[str] = (), dns: Iterable[str] = ()) -> str:
    """A certificate request (PEM) for a P-256 or an RSA key, signed where the key is. For an agent's certificate it holds the
    agent's name as its one URI and nothing else; whoever signs a machine's certificates may want a common name too."""
    _crypto()
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.serialization import Encoding
    if key.alg == ED25519:
        raise KeyUnavailable("a certificate request is made for a P-256 or an RSA key")
    subject, names = _names(common_name, uris, dns)
    builder = x509.CertificateSigningRequestBuilder().subject_name(subject)
    if names:
        builder = builder.add_extension(x509.SubjectAlternativeName(names), critical=not common_name)
    return builder.sign(_stand_in(key), hashes.SHA256()).public_bytes(Encoding.PEM).decode("ascii")


def self_signed(key: Key, *, common_name: str, uri: str, days: int, dns: Iterable[str] = ()) -> str:
    """The proxy's own OPC UA certificate (PEM) for an RSA key, signed by the key itself, for a server that is told to trust this
    one certificate: its name, its application URI, and the uses OPC UA asks for (part 6, 6.2.2)."""
    _crypto()
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.serialization import Encoding
    from cryptography.x509.oid import ExtendedKeyUsageOID
    if key.alg != "RSA":
        raise KeyUnavailable("a certificate that signs itself is for OPC UA, whose policies take an RSA key")
    if not common_name or not uri or not 1 <= days <= 3650:
        raise KeyUnavailable("a certificate for OPC UA has a name, an application URI, and 1 to 3650 days")
    subject, names = _names(common_name, [uri], dns)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    uses = dict.fromkeys(("digital_signature", "content_commitment", "key_encipherment", "data_encipherment", "key_cert_sign"), True)
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(**uses, key_agreement=False, crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public), critical=False)
            .sign(_stand_in(key), hashes.SHA256()).public_bytes(Encoding.PEM).decode("ascii"))


def load_cert_chain(ctx: ssl.SSLContext, certfile: str, keyfile: str, password: Optional[str] = None) -> None:
    """`ctx.load_cert_chain`, for a key in a file or in a chip. The chip's provider is loaded first when the file names one, and
    when the pair is refused the reason is said: Python's ssl knows only that it did not work. Without a password OpenSSL is told
    so, and does not ask for one on the terminal. A TPM key's password is tried here, once: a connection that is made again and
    again with a wrong one would bring the TPM to refuse every key."""
    pem = Path(keyfile).read_text(encoding="latin-1")
    kind = kind_of(pem)
    ready(kind)
    if kind == TPM2 and _chips.has_password(_raw(pem)) and not _chips.is_right(_raw(pem), password):
        open_key(pem, password)
    try:
        ctx.load_cert_chain(certfile, keyfile, password if password is not None else (lambda: b""))
    except ssl.SSLError:
        if kind == FILE:
            raise
        key = open_key(pem, password)                   # says why, when the key itself is the trouble
        from cryptography import x509
        cert = x509.load_pem_x509_certificates(Path(certfile).read_bytes())[0]
        if cert.public_key() != key.public:
            raise KeyUnavailable(f"the certificate {certfile} belongs to another key") from None
        raise KeyUnavailable(f"the {_chips.NAMES[kind]} does not open the key for a TLS connection: "
                             + (_chips._TPM_SAYS[0x902] if kind == TPM2 else "OpenSSL does not say why")) from None


def verify(alg: str, public_raw: bytes, signature: bytes, data: bytes) -> bool:
    """Whether `signature` is the key's over `data`. The algorithm and the key must fit each other: 32 bytes are an Ed25519
    key, 33 a P-256 point, and a name that says anything else is a signature that does not hold."""
    _crypto()
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    try:
        if len(signature) != 64:
            return False
        if alg == ED25519 and len(public_raw) == 32:
            ed25519.Ed25519PublicKey.from_public_bytes(public_raw).verify(signature, data)
            return True
        if alg == ES256 and len(public_raw) == 33:
            der = encode_dss_signature(int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big"))
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public_raw).verify(der, data, ec.ECDSA(hashes.SHA256()))
            return True
        return False
    except (InvalidSignature, ValueError):
        return False
