"""Our key, taken as something that signs and decrypts: never as text.

An OPC UA connection under a signed-and-encrypted policy needs two things from our private key: a signature (the
OpenSecureChannel and the session's proof of possession) and a decryption (the server's answers, sealed to our certificate).
The connection library asks for exactly those two, so that is all a key handle offers: `sign` and `decrypt`, with the key's
size. Nothing a handle holds can be turned back into key text: it has no method that exports the key, it does not print,
copy or pickle its key, and the text a file held is not kept after the key is loaded.

So the key can stay in a chip, a TPM 2.0 or a hardware token: the file the recipe names then only names the key
(theprotocol.keys; `tp-proxy keygen` writes one), and every signature and decryption is a call into the chip, which the
connection waits for. A provider of its own registers a loader for another reference kind (register_key_provider) and returns
an object with the same two methods. RSA 2048 to 4096 only: the three policies the proxy opens are RSA policies.

At the start the key signs and decrypts once as the recipe's policy will ask it to, so a key that is not the certificate's, or
one that its chip does not let be used that way, is named before there is a connection.

A key read from the environment is refused: an environment variable is text in every process that can read it.
"""
from __future__ import annotations

import datetime
import hashlib
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from ... import keys as chips
from .guard import RSA_BITS


class KeyRefused(Exception):
    """A key or certificate the proxy will not use; the message says which and why, and never holds key text."""


# ── certificates (public): read, checked, identified ───────────────────────────────

def read_certificate(path: str) -> x509.Certificate:
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        raise KeyRefused(f"certificate {path}: cannot be read ({type(e).__name__})") from None
    try:
        if raw.lstrip().startswith(b"-----BEGIN"):
            return x509.load_pem_x509_certificate(raw)
        return x509.load_der_x509_certificate(raw)
    except ValueError:
        raise KeyRefused(f"certificate {path}: not an X.509 certificate (PEM or DER)") from None


def check_certificate(cert: x509.Certificate, where: str, *, now: Optional[datetime.datetime] = None) -> None:
    """RSA 2048 to 4096, and inside its dates."""
    pub = cert.public_key()
    if not isinstance(pub, rsa.RSAPublicKey):
        raise KeyRefused(f"{where}: the certificate's key is not RSA: the policies the proxy opens are RSA policies")
    if not RSA_BITS[0] <= pub.key_size <= RSA_BITS[1]:
        raise KeyRefused(f"{where}: the certificate's RSA key is {pub.key_size} bits; the policies take {RSA_BITS[0]} to {RSA_BITS[1]}")
    t = now or datetime.datetime.now(datetime.timezone.utc)
    if t < cert.not_valid_before_utc:
        raise KeyRefused(f"{where}: the certificate is not valid before {cert.not_valid_before_utc:%Y-%m-%d %H:%M}Z")
    if t > cert.not_valid_after_utc:
        raise KeyRefused(f"{where}: the certificate ran out on {cert.not_valid_after_utc:%Y-%m-%d %H:%M}Z")


def thumbprint(cert: x509.Certificate) -> str:
    """OPC UA's thumbprint (SHA-1 of the DER, the name servers' trust lists use), as hex."""
    return hashlib.sha1(cert.public_bytes(serialization.Encoding.DER)).hexdigest()  # noqa: S324 - an identifier, not a signature


def application_uris(cert: x509.Certificate) -> Tuple[str, ...]:
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return ()
    return tuple(san.get_values_for_type(x509.UniformResourceIdentifier))


# ── the key handle ─────────────────────────────────────────────────────────────

class _Handle:
    """What the connection library is given in place of a key: sign and decrypt, and the size, and nothing else.

    The key lives in a closure, not in an attribute, so a handle has nothing to read it from; it has no `private_bytes`,
    it prints as a name only, and it refuses to be copied or pickled."""

    __slots__ = ("key_size", "_sign", "_decrypt", "label", "__weakref__")

    def __init__(self, key: Any, label: str):
        object.__setattr__(self, "key_size", int(key.key_size))
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "_sign", lambda data, pad, algorithm: key.sign(data, pad, algorithm))
        object.__setattr__(self, "_decrypt", lambda data, pad: key.decrypt(data, pad))

    def sign(self, data: bytes, pad: Any, algorithm: Any) -> bytes:
        return self._sign(data, pad, algorithm)

    def decrypt(self, ciphertext: bytes, pad: Any) -> bytes:
        return self._decrypt(ciphertext, pad)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("a key handle is not changed")

    def __repr__(self) -> str:
        return f"<key handle {self.label}, RSA {self.key_size}: signs and decrypts>"

    __str__ = __repr__

    def __reduce__(self) -> Any:
        raise TypeError("a key handle is not pickled or copied")

    def __copy__(self) -> Any:
        raise TypeError("a key handle is not pickled or copied")

    def __deepcopy__(self, memo: Any) -> Any:
        raise TypeError("a key handle is not pickled or copied")


class _InAChip:
    """An RSA key in a TPM or a token. After a call that failed the key is opened anew for the next one: a token that was taken
    out and is back goes on working."""

    def __init__(self, pem: bytes, password: Optional[str]):
        self._open = lambda: chips.open_key(pem, password).rsa_handle()
        self._key = self._open()
        self.key_size = self._key.key_size

    def _use(self, what: str, *args: Any) -> bytes:
        key, self._key = self._key or self._open(), None
        out = getattr(key, what)(*args)
        self._key = key
        return out

    def sign(self, data: bytes, pad: Any, algorithm: Any) -> bytes:
        return self._use("sign", data, pad, algorithm)

    def decrypt(self, ciphertext: bytes, pad: Any) -> bytes:
        return self._use("decrypt", ciphertext, pad)


def handle_for(key: Any, label: str) -> _Handle:
    """A handle over an RSA private key object (a provider that has the object in memory; another provider builds its own
    object with the same sign and decrypt)."""
    if not isinstance(key, rsa.RSAPrivateKey):
        raise KeyRefused(f"{label}: the key is not RSA: the policies the proxy opens are RSA policies")
    if not RSA_BITS[0] <= key.key_size <= RSA_BITS[1]:
        raise KeyRefused(f"{label}: the RSA key is {key.key_size} bits; the policies take {RSA_BITS[0]} to {RSA_BITS[1]}")
    return _Handle(key, label)


def _from_file(ref: str, password: Optional[str]) -> _Handle:
    path = ref[len("file:"):]
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        raise KeyRefused(f"private key {path}: cannot be read ({type(e).__name__})") from None
    if chips.kind_of(raw) != chips.FILE:
        try:
            return _Handle(_InAChip(raw, password), f"file:{path}")
        except chips.KeyUnavailable as e:
            raise KeyRefused(f"private key {path}: {e}") from None
    pw = password.encode() if password else None
    try:
        if raw.lstrip().startswith(b"-----BEGIN"):
            key = serialization.load_pem_private_key(raw, password=pw)
        else:
            key = serialization.load_der_private_key(raw, password=pw)
    except TypeError:
        raise KeyRefused(f"private key {path}: it is encrypted and the recipe names no key_password (or names one it is not under)") from None
    except ValueError:
        raise KeyRefused(f"private key {path}: not a private key (PEM or DER), or not under the key_password given") from None
    finally:
        raw = b""           # the file's text is not kept
    return handle_for(key, f"file:{path}")


KEY_PROVIDERS: Dict[str, Callable[[str, Optional[str]], Any]] = {"file": _from_file}


def register_key_provider(kind: str, loader: Callable[[str, Optional[str]], Any]) -> None:
    """A provider of keys of its own registers its reference kind here: the loader takes the reference and the key's password
    (or None) and answers an object with key_size, sign(data, padding, algorithm) and decrypt(ciphertext, padding)."""
    KEY_PROVIDERS[kind] = loader


def _asked_by(policy: str) -> Tuple[Any, Any]:
    """The padding a policy signs with and the one it decrypts with (OPC UA part 7), both as the connection library asks."""
    if policy == "Aes256_Sha256_RsaPss":
        return (padding.PSS(padding.MGF1(hashes.SHA256()), salt_length=32),
                padding.OAEP(padding.MGF1(hashes.SHA256()), hashes.SHA256(), None))
    return padding.PKCS1v15(), padding.OAEP(padding.MGF1(hashes.SHA1()), hashes.SHA1(), None)


def load_key(ref: str, password: Optional[str], certificate: Optional[x509.Certificate] = None,
             policy: str = "Basic256Sha256") -> Any:
    """The key a reference names, as a handle; when the certificate is given, the key must be the certificate's own, and sign
    and decrypt as `policy` asks."""
    if not isinstance(ref, str) or ":" not in ref:
        raise KeyRefused("private key: a reference such as file:/etc/tp-proxy/opcua/client.key")
    kind = ref.split(":", 1)[0]
    if kind == "env":
        raise KeyRefused("private key: a key is not read from the environment: it is a handle that signs and decrypts, never "
                        "text; name a file reference (file:/path) or a key provider's reference")
    loader = KEY_PROVIDERS.get(kind)
    if loader is None:
        raise KeyRefused(f"private key: no key provider for {kind!r} references here (known: {', '.join(sorted(KEY_PROVIDERS))})")
    handle = loader(ref, password)
    if certificate is not None:
        proof, public = b"tp-proxy opcua key check", certificate.public_key()
        signs, opens = _asked_by(policy)
        try:
            public.verify(handle.sign(proof, signs, hashes.SHA256()), proof, signs, hashes.SHA256())  # type: ignore[union-attr]
            handle.decrypt(public.encrypt(proof, opens), opens)                                       # type: ignore[union-attr]
        except InvalidSignature:
            raise KeyRefused("private key: it is not the key of the client certificate (a signature made with it does not "
                            "verify under the certificate)") from None
        except chips.KeyUnavailable as e:
            raise KeyRefused(f"private key: it cannot do what the policy {policy} asks of it: {e}") from None
    return handle
