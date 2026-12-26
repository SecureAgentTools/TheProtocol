"""A private key in a chip, through the OpenSSL that Python's own ssl module uses (the inside of theprotocol.keys).

A chip is spoken to by a provider of OpenSSL: tpm2-openssl for a TPM 2.0 (1.2 or later: Debian 13, Ubuntu 24.04),
pkcs11-provider for a hardware token (1.0 or later: Debian 13). Both are packages of the system, not of pip. They are loaded
by a call, never by a change to the system's OpenSSL configuration.

Where a provider is loaded matters for a TPM. Its resource manager gives every connection room for three objects, and a key
needs one for as long as it is open, and one more for the moment in which it is loaded. Python's TLS connections share one
connection to the TPM: two keys at a time. So every other key here (evidence, OPC UA, a certificate request) gets a
connection of its own, and never takes the room of a TLS connection. A token has no such limit.

Nothing here prints, logs or returns a private key, a PIN or a password.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import re
import ssl
import sys
import threading
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

FILE, TPM2, PKCS11 = "file", "tpm2", "pkcs11"
NAMES = {TPM2: "TPM", PKCS11: "token"}
#: tpm2-openssl before 1.2 (Debian 12) signs, but fails inside a TLS handshake
_TPM2_OLDEST = (1, 2)

_P, _I, _S, _Z = ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t
_OUT, _SIZE = ctypes.POINTER(_P), ctypes.POINTER(_Z)
_UNMODIFIED = _Z(-1).value
_UTF8_STRING, _UTF8_PTR = 4, 6          # OSSL_PARAM's data types
_INIT_FAIL = 261                        # ERR_R_INIT_FAIL: the provider is installed, and it did not start

#: what a TPM's answer means for whoever set the machine up (TPM 2.0 part 2, the response codes without their position bits)
_TPM_SAYS = {
    0x09F: "another TPM made it",
    0x08E: "its password is wrong",
    0x0A2: "its password is wrong",
    0x921: "after too many wrong passwords it refuses every key for a while, those without a password too (its lockout)",
    0x902: "it has no room: the TLS connections of one process hold two keys of a TPM at a time (three, when the keys were made "
           "under a key that is kept in the TPM)",
}
_PASSWORD = (0x08E, 0x0A2, 0x921)
#: a token's own word on its PIN (PKCS#11, CK_TOKEN_INFO.flags)
PIN_LAST_TRY, PIN_LOCKED = 0x20000, 0x40000


class KeyUnavailable(RuntimeError):
    """A key that cannot be used here. The message says why in one sentence, and never holds key text, a PIN or a password."""


class NoSuchKey(KeyUnavailable):
    """The token is there, it took the PIN, and it has no key of that name."""


class PasswordRefused(KeyUnavailable):
    """The TPM does not take the key's password, or takes none for a while."""


class _Param(ctypes.Structure):
    """OSSL_PARAM"""
    _fields_ = [("key", _S), ("data_type", ctypes.c_uint), ("data", _P), ("data_size", _Z), ("return_size", _Z)]


class _OpenSSL:
    """The few functions of libcrypto used here, taken from the very library Python's ssl module links: a provider loaded into
    another copy of OpenSSL (the one inside the cryptography package, say) would be of no use to a TLS connection."""

    _FUNCTIONS: Tuple[Tuple[str, Any, List[Any]], ...] = (
        ("OSSL_LIB_CTX_new", _P, []), ("OSSL_LIB_CTX_free", None, [_P]),
        ("OSSL_PROVIDER_load", _P, [_P, _S]), ("OSSL_PROVIDER_unload", _I, [_P]), ("OSSL_PROVIDER_get_params", _I, [_P, _P]),
        ("BIO_new_mem_buf", _P, [_S, _I]), ("BIO_new", _P, [_P]), ("BIO_s_mem", _P, []),
        ("BIO_ctrl", ctypes.c_long, [_P, _I, ctypes.c_long, _P]), ("BIO_free", _I, [_P]),
        ("PEM_read_bio_PrivateKey_ex", _P, [_P, _P, _P, _S, _P, _S]),
        ("PEM_write_bio_PrivateKey", _I, [_P, _P, _P, _P, _I, _P, _P]),
        ("EVP_PKEY_free", None, [_P]), ("i2d_PUBKEY", _I, [_P, _OUT]), ("CRYPTO_free", None, [_P, _S, _I]),
        ("EVP_PKEY_CTX_new_from_name", _P, [_P, _S, _S]), ("EVP_PKEY_CTX_new_from_pkey", _P, [_P, _P, _S]),
        ("EVP_PKEY_CTX_free", None, [_P]), ("EVP_PKEY_CTX_ctrl_str", _I, [_P, _S, _S]),
        ("EVP_PKEY_keygen_init", _I, [_P]), ("EVP_PKEY_generate", _I, [_P, _OUT]),
        ("EVP_PKEY_sign_init", _I, [_P]), ("EVP_PKEY_sign", _I, [_P, _P, _SIZE, _S, _Z]),
        ("EVP_PKEY_decrypt_init", _I, [_P]), ("EVP_PKEY_decrypt", _I, [_P, _P, _SIZE, _S, _Z]),
        ("ERR_clear_error", None, []), ("ERR_error_string_n", None, [ctypes.c_ulong, _P, _Z]),
        ("ERR_get_error_all", ctypes.c_ulong, [_P, _P, _P, ctypes.POINTER(_S), ctypes.POINTER(_I)]))

    def __init__(self) -> None:
        if ssl.OPENSSL_VERSION_INFO[0] < 3:
            raise KeyUnavailable(f"a key in a chip needs OpenSSL 3; this Python uses {ssl.OPENSSL_VERSION}")
        import _ssl
        path = getattr(_ssl, "__file__", None)
        try:
            if not path:
                raise OSError
            lib = ctypes.CDLL(path)                     # looks a name up in the module and in the libraries it links
            for name, res, args in self._FUNCTIONS:
                f = getattr(lib, name)
                f.restype, f.argtypes = res, args
                setattr(self, name, f)
        except (OSError, AttributeError):
            raise KeyUnavailable("this Python carries an OpenSSL of its own, which no chip's provider can be loaded into: run it "
                                 "with the system's Python") from None
        try:                                            # OpenSSL 3.2: a provider's settings without a configuration file
            f = lib.OSSL_PROVIDER_load_ex
            f.restype, f.argtypes = _P, [_P, _S, _P]
            self.OSSL_PROVIDER_load_ex: Any = f
        except AttributeError:
            self.OSSL_PROVIDER_load_ex = None

    def errors(self) -> List[Tuple[int, str, str]]:
        """What this thread's failed call left behind, as (reason number, text, the provider's own words); empty afterwards."""
        out: List[Tuple[int, str, str]] = []
        while True:
            data, flags = _S(), _I()
            e = self.ERR_get_error_all(None, None, None, ctypes.byref(data), ctypes.byref(flags))
            if not e:
                return out
            buf = ctypes.create_string_buffer(256)
            self.ERR_error_string_n(e, buf, 256)
            out.append((int(e) & 0xFFFF, buf.value.decode("utf-8", "replace").rsplit(":", 1)[-1].strip(),
                        (data.value or b"").decode("utf-8", "replace")))

    def refused(self, kind: str, what: str) -> KeyUnavailable:
        """`what` did not work: with the TPM's own reason where it gave one."""
        errors = self.errors()
        if kind == TPM2:
            for _, _, said in errors:
                m = re.match(r"(\d+)\b", said)
                code = int(m.group(1)) & 0xFFF if m else 0
                code = code & 0x0BF if code & 0x80 else code
                if code in _TPM_SAYS:
                    return (PasswordRefused if code in _PASSWORD else KeyUnavailable)(f"{what}: {_TPM_SAYS[code]}")
        seen = list(dict.fromkeys(t for _, t, _ in errors if t and not t.startswith(("reason(", "unsupported"))))
        return KeyUnavailable(what + (f" ({'; '.join(seen)})" if seen else ""))


_lock = threading.RLock()
_openssl: Optional[_OpenSSL] = None
_settings: Dict[str, Optional[str]] = {"tcti": None, "module": None, "pin": None}
_had_pin = False                        # the PIN itself is forgotten as soon as the provider has it
_tls: Dict[str, "Place"] = {}


def openssl() -> _OpenSSL:
    global _openssl
    with _lock:
        if _openssl is None:
            _openssl = _OpenSSL()
        return _openssl


def configure(tcti: Optional[str], module: Optional[str], pin: Optional[str]) -> None:
    with _lock:
        for kind, names in ((TPM2, {"tcti": tcti}), (PKCS11, {"module": module, "pin": pin})):
            new = {k: v for k, v in names.items() if v is not None}
            if kind not in _tls:
                _settings.update(new)
            elif any(_settings[k] != v for k, v in new.items() if k != "pin"):
                raise KeyUnavailable(f"the provider for {kind} is loaded already: its settings are given before the first key is used")


# ── where a key is used ──────────────────────────────────────────────────────────────────────────────────────────────

class Place:
    """A library context of OpenSSL with one chip's provider in it, beside OpenSSL's own provider, which goes on computing
    everything that has nothing to do with the chip. `ctx` None is the context of Python's ssl, and stays for the process; a
    context of its own is given back with the last key in it."""

    __slots__ = ("lib", "ctx", "_providers", "__weakref__")

    def __init__(self, kind: str, own: bool) -> None:
        self.lib, self.ctx, self._providers = openssl(), None, []           # type: ignore[var-annotated]
        self.lib.ERR_clear_error()
        self.ctx = self.lib.OSSL_LIB_CTX_new() if own else None
        default = self.lib.OSSL_PROVIDER_load(self.ctx, b"default")
        if not default:
            raise KeyUnavailable("OpenSSL's own provider does not load")
        self._providers.append(default)
        self._providers.append((_load_tpm2 if kind == TPM2 else _load_pkcs11)(self.lib, self.ctx))

    def __del__(self) -> None:
        if self.ctx and not sys.is_finalizing():
            for p in reversed(self._providers):
                self.lib.OSSL_PROVIDER_unload(p)
            self.lib.OSSL_LIB_CTX_free(self.ctx)


def for_tls(kind: str) -> Optional[Place]:
    """The context of Python's ssl, with this kind's provider in it; loaded once per process. Nothing for a key in a file."""
    if kind == FILE:
        return None
    if kind not in NAMES:
        raise KeyUnavailable(f"a key is in a file, in a TPM (tpm2) or in a token (pkcs11), not in {kind!r}")
    with _lock:
        if kind not in _tls:
            _tls[kind] = Place(kind, own=False)
        return _tls[kind]


def for_itself(kind: str) -> Place:
    """Where a key that is not for TLS is used: in a TPM, a connection of its own. A token is loaded once; so is a TPM that
    is spoken to without a resource manager (the bare device, a simulator), because it takes one connection only."""
    if kind == TPM2 and _managed():
        return Place(kind, own=True)
    place = for_tls(kind)
    assert place is not None
    return place


def _tcti() -> str:
    return _settings["tcti"] or os.environ.get("TPM2OPENSSL_TCTI") or ""


def _managed() -> bool:
    """Whether a resource manager stands before the TPM, so that it takes more than one connection."""
    tcti = _tcti()
    return not tcti or "tpmrm" in tcti or "tabrmd" in tcti


def _version(lib: _OpenSSL, provider: Any) -> Tuple[int, ...]:
    text, arr = _S(), (_Param * 2)()
    arr[0] = _Param(b"version", _UTF8_PTR, ctypes.cast(ctypes.pointer(text), _P), 0, _UNMODIFIED)
    if lib.OSSL_PROVIDER_get_params(provider, arr) != 1 or not text.value:
        return ()
    return tuple(int(n) for n in re.findall(r"\d+", text.value.decode("latin-1"))[:3])


def _started(lib: _OpenSSL, provider: Any, missing: str, silent: str) -> Any:
    if provider:
        return provider
    raise KeyUnavailable(silent if any(reason == _INIT_FAIL for reason, _, _ in lib.errors()) else missing)


def _load_tpm2(lib: _OpenSSL, ctx: Any) -> Any:
    tcti = _settings["tcti"]
    if tcti:
        os.environ["TPM2OPENSSL_TCTI"] = tcti           # the provider's one setting, and it reads it from here
    # the TPM's libraries write to stderr themselves, a dozen lines for one refusal, and a service's log is one JSON object a line:
    # what is wrong is said by whoever asked for the key. TSS2_LOG=all+ERROR brings their lines back
    os.environ.setdefault("TSS2_LOG", "all+NONE")
    p = _started(lib, lib.OSSL_PROVIDER_load(ctx, b"tpm2"),
                 "the key is in a TPM, and OpenSSL's provider for one is not installed here (Debian 13, Ubuntu 24.04: the package "
                 "tpm2-openssl)",
                 f"no TPM answers here ({_tcti() or 'the system says where, usually /dev/tpmrm0'}): is there one, and may this user "
                 "use it (usually the group tss)?")
    version = _version(lib, p)
    if version and version < _TPM2_OLDEST:
        raise KeyUnavailable(f"tpm2-openssl {'.'.join(map(str, version))} fails inside a TLS connection: 1.2 or later is needed "
                             "(Debian 13, Ubuntu 24.04)")
    return p


def _load_pkcs11(lib: _OpenSSL, ctx: Any) -> Any:
    global _had_pin
    module, pin = _settings["module"], _settings["pin"]
    if not module:
        raise KeyUnavailable("the key is in a token, and nothing names the token's PKCS#11 library (keys.pkcs11.module in a recipe)")
    if lib.OSSL_PROVIDER_load_ex is None:
        raise KeyUnavailable(f"a key in a token needs OpenSSL 3.2 or later (Debian 13); this Python uses {ssl.OPENSSL_VERSION}")
    if not os.path.exists(module):
        raise KeyUnavailable(f"the token's PKCS#11 library {module} is not there")
    # no-deinit: several libraries crash when the process ends and the provider closes them; early: the algorithms are known
    # before the first TLS connection asks for them; cache-keys: the copy the provider would keep of a key in its session goes by
    # the key's own name, so a key that is opened a second time may be that copy, and is gone as soon as the first one is closed
    values = {"pkcs11-module-path": module, "pkcs11-module-quirks": "no-deinit", "pkcs11-module-load-behavior": "early",
              "pkcs11-module-cache-keys": "false"}
    if pin:
        values["pkcs11-module-token-pin"] = pin
    arr, keep = (_Param * (len(values) + 1))(), []
    for i, (k, v) in enumerate(values.items()):
        raw = v.encode("utf-8")
        keep.append(ctypes.create_string_buffer(raw))
        arr[i] = _Param(k.encode(), _UTF8_STRING, ctypes.cast(keep[-1], _P), len(raw), _UNMODIFIED)
    try:
        provider = lib.OSSL_PROVIDER_load_ex(ctx, b"pkcs11", arr)
    finally:
        for buf in keep:                                # the provider has read it: no copy of the PIN stays with us
            ctypes.memset(buf, 0, len(buf))
        _settings["pin"], _had_pin = None, bool(pin)
    return _started(lib, provider,
                    "the key is in a token, and OpenSSL's provider for one is not installed here (Debian 13: the package "
                    "pkcs11-provider)", f"the token's PKCS#11 library {module} does not start")


# ── what a token says of itself ──────────────────────────────────────────────────────────────────────────────────────

class _TokenInfo(ctypes.Structure):
    """CK_TOKEN_INFO"""
    _fields_ = [("label", ctypes.c_char * 32), ("maker", ctypes.c_char * 32), ("model", ctypes.c_char * 16),
                ("serial", ctypes.c_char * 16), ("flags", ctypes.c_ulong), ("counts", ctypes.c_ulong * 10),
                ("versions", ctypes.c_ubyte * 4), ("time", ctypes.c_char * 16)]


class _SessionInfo(ctypes.Structure):
    """CK_SESSION_INFO"""
    _fields_ = [("slot", ctypes.c_ulong), ("state", ctypes.c_ulong), ("flags", ctypes.c_ulong), ("error", ctypes.c_ulong)]


class Token:
    """One token the library shows: its label, its flags, and whether this process has signed in to it. Read through the
    token's own library, which the provider has started, and without the PIN."""

    _SIGNED_IN = (1, 3)                                 # CKS_RO_USER_FUNCTIONS, CKS_RW_USER_FUNCTIONS
    _SERIAL_SESSION = 4

    def __init__(self, functions: Any, slot: int, info: _TokenInfo) -> None:
        self._functions, self._slot = functions, slot
        self.label, self.flags = bytes(info.label).decode("utf-8", "replace").rstrip(" \0"), int(info.flags)

    @classmethod
    def all(cls) -> List["Token"]:
        module = _settings["module"]
        if PKCS11 not in _tls or not module:
            return []
        lib, at = ctypes.CDLL(module), _P()
        lib.C_GetFunctionList.restype, lib.C_GetFunctionList.argtypes = ctypes.c_ulong, [_OUT]
        if lib.C_GetFunctionList(ctypes.byref(at)) != 0 or not at:
            return []
        functions, n = ctypes.cast(at, _OUT), ctypes.c_ulong(0)
        slot_list = cls._call(functions, 5, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong))
        if slot_list(1, None, ctypes.byref(n)) != 0 or not n.value:
            return []
        slots = (ctypes.c_ulong * n.value)()
        if slot_list(1, slots, ctypes.byref(n)) != 0:
            return []
        out, token_info = [], cls._call(functions, 7, ctypes.c_ulong, ctypes.POINTER(_TokenInfo))
        for slot in slots[: n.value]:
            info = _TokenInfo()
            if token_info(slot, ctypes.byref(info)) == 0:
                out.append(cls(functions, slot, info))
        return out

    @staticmethod
    def _call(functions: Any, at: int, *args: Any) -> Any:
        """A function of CK_FUNCTION_LIST: a version stands first, then the functions in the standard's order."""
        return ctypes.CFUNCTYPE(ctypes.c_ulong, *args)(functions[at])

    def signed_in(self) -> bool:
        """Signing in counts for a whole process, so any session of it knows."""
        session, info = ctypes.c_ulong(0), _SessionInfo()
        if self._call(self._functions, 13, ctypes.c_ulong, ctypes.c_ulong, _P, _P, ctypes.POINTER(ctypes.c_ulong))(
                self._slot, self._SERIAL_SESSION, None, None, ctypes.byref(session)) != 0:
            return False
        try:
            return (self._call(self._functions, 16, ctypes.c_ulong, ctypes.POINTER(_SessionInfo))(session.value, ctypes.byref(info)) == 0
                    and int(info.state) in self._SIGNED_IN)
        finally:
            self._call(self._functions, 14, ctypes.c_ulong)(session.value)


def _token(label: Optional[str]) -> Optional[Token]:
    """The token a key's address names, before it is given the PIN: it has to be there, and to have more than one try left. A
    service that starts again and again with a wrong PIN would otherwise lock it."""
    if not label:
        return None
    seen = Token.all()
    it = next((t for t in seen if t.label == label), None)
    if it is None:
        names = ", ".join(repr(t.label) for t in seen if t.label) or "none"
        raise KeyUnavailable(f"no token named {label!r} is there (the library shows: {names})")
    if it.flags & (PIN_LAST_TRY | PIN_LOCKED) and not it.signed_in():
        if it.flags & PIN_LOCKED:
            raise KeyUnavailable(f"the token {label!r} is locked, after too many wrong PINs: its maker's tool unlocks it")
        raise KeyUnavailable(f"the token {label!r} says that one more wrong PIN locks it, so the PIN is not tried: enter the right one "
                             "once with the token's own tool, then start again")
    return it


# ── a TPM counts wrong passwords ─────────────────────────────────────────────────────────────────────────────────────

#: how many wrong ones it has counted, how many it takes, and after how many seconds it forgets one (TPM2_PT_LOCKOUT_COUNTER,
#: TPM2_PT_MAX_AUTH_FAIL, TPM2_PT_LOCKOUT_INTERVAL)
_COUNTED, _TAKES, _FORGETS = 0x20E, 0x20F, 0x210
_right: Set[bytes] = set()              # the passwords that opened their key in this process, hashed with it: no guesses any more


def has_password(pem: bytes) -> bool:
    """Whether a TPM key has a password of its own. Its PEM says so (TSSPRIVKEY, emptyAuth); one that does not say may have one."""
    try:
        raw = base64.b64decode(b"".join(ln for ln in pem.splitlines() if ln and not ln.startswith(b"-----")))
    except ValueError:
        return True
    said = raw.partition(b"\x06\x06\x67\x81\x05\x0a\x01\x03")[2][:5]        # what stands after the type, "a loadable key"
    return not (said[:4] == b"\xa0\x03\x01\x01" and said[4:] != b"\0")


def _with(pem: bytes, password: Optional[str]) -> bytes:
    return hashlib.sha256(hashlib.sha256(pem).digest() + (password or "").encode()).digest()


def is_right(pem: bytes, password: Optional[str]) -> bool:
    return _with(pem, password) in _right


def was_right(pem: bytes, password: Optional[str]) -> None:
    _right.add(_with(pem, password))


def _leave_the_last_try(pem: bytes, password: Optional[str]) -> None:
    """After a few wrong passwords a TPM refuses every key for a while, also those without one and those of every other program on
    the machine. A service that starts again and again with a wrong one would bring it there, so the last try is never used."""
    if is_right(pem, password):
        return
    says = _tpm_properties()
    counted, takes, forgets = (says.get(p, 0) for p in (_COUNTED, _TAKES, _FORGETS))
    if takes and forgets and counted + 1 >= takes:
        raise PasswordRefused(f"the TPM has counted {counted} wrong passwords, and at {takes} it refuses every key on this machine for a "
                              f"while, so this key's is not tried. It forgets one every {forgets} seconds; `tpm2_dictionarylockout "
                              "--clear-lockout` clears them all")


def _tpm_properties() -> Dict[int, int]:
    """What the TPM says about wrong passwords, over a connection of its own and through the libraries its provider links. Nothing
    when no manager stands before it (a second connection may wait for the first for ever, or disturb it), or when it does not
    answer: then the password is tried as it is."""
    if not _managed():
        return {}
    try:
        ways, tss = ctypes.CDLL("libtss2-tctildr.so.0"), ctypes.CDLL("libtss2-esys.so.0")
        ways.Tss2_TctiLdr_Initialize.argtypes, ways.Tss2_TctiLdr_Finalize.argtypes = [_S, _OUT], [_OUT]
        tss.Esys_Initialize.argtypes, tss.Esys_Finalize.argtypes, tss.Esys_Free.argtypes = [_OUT, _P, _P], [_OUT], [_P]
        tss.Esys_Free.restype = tss.Esys_Finalize.restype = ways.Tss2_TctiLdr_Finalize.restype = None
        tss.Esys_GetCapability.argtypes = [_P] + [ctypes.c_uint32] * 6 + [_P, _OUT]
    except (OSError, AttributeError):
        return {}
    way, tpm, data, more, none = _P(), _P(), _P(), ctypes.c_ubyte(), 0xFFF
    try:
        if (ways.Tss2_TctiLdr_Initialize(_tcti().encode() or None, ctypes.byref(way)) != 0
                or tss.Esys_Initialize(ctypes.byref(tpm), way, None) != 0
                or tss.Esys_GetCapability(tpm, none, none, none, 6, _COUNTED, 3, ctypes.byref(more), ctypes.byref(data)) != 0):
            return {}
        n = ctypes.cast(data, ctypes.POINTER(ctypes.c_uint32))          # the kind of list, its length, then pairs
        return {int(n[2 + 2 * i]): int(n[3 + 2 * i]) for i in range(min(int(n[1]), 3))}
    finally:
        if data:
            tss.Esys_Free(data)
        if tpm:
            tss.Esys_Finalize(ctypes.byref(tpm))
        if way:
            ways.Tss2_TctiLdr_Finalize(ctypes.byref(way))


# ── a key in a chip ──────────────────────────────────────────────────────────────────────────────────────────────────

class ChipKey:
    """An EVP_PKEY whose private half is in a chip: every use of it is a call into the chip."""

    __slots__ = ("place", "kind", "_pkey", "__weakref__")

    def __init__(self, place: Place, kind: str, pkey: Any) -> None:
        self.place, self.kind, self._pkey = place, kind, pkey

    def __del__(self) -> None:
        if self._pkey and not sys.is_finalizing():
            self.place.lib.EVP_PKEY_free(self._pkey)    # before its place goes
        self._pkey = None

    def public_der(self) -> bytes:
        lib, out = self.place.lib, _P()
        n = lib.i2d_PUBKEY(self._pkey, ctypes.byref(out))
        if n <= 0:
            raise lib.refused(self.kind, f"the {NAMES[self.kind]} does not give the key's public half")
        try:
            return ctypes.string_at(out, n)
        finally:
            lib.CRYPTO_free(out, b"", 0)

    def sign(self, digest: bytes, options: Iterable[Tuple[str, str]]) -> bytes:
        """A signature over a digest: one command to the chip, however long the text was."""
        lib = self.place.lib
        return self._use(lib.EVP_PKEY_sign_init, lib.EVP_PKEY_sign, digest, options, "did not sign")

    def decrypt(self, ciphertext: bytes, options: Iterable[Tuple[str, str]]) -> bytes:
        lib = self.place.lib
        return self._use(lib.EVP_PKEY_decrypt_init, lib.EVP_PKEY_decrypt, ciphertext, options, "did not decrypt")

    def _use(self, init: Any, call: Any, data: bytes, options: Iterable[Tuple[str, str]], failed: str) -> bytes:
        lib, name = self.place.lib, NAMES[self.kind]
        lib.ERR_clear_error()
        ctx = lib.EVP_PKEY_CTX_new_from_pkey(self.place.ctx, self._pkey, None)
        try:
            if not ctx or init(ctx) != 1:
                raise lib.refused(self.kind, f"the {name} {failed}")
            for k, v in options:
                if lib.EVP_PKEY_CTX_ctrl_str(ctx, k.encode(), v.encode()) <= 0:
                    raise lib.refused(self.kind, f"the {name} does not take {k} {v}")
            n = _Z(1024)
            buf = ctypes.create_string_buffer(1024)
            if call(ctx, buf, ctypes.byref(n), data, len(data)) != 1:
                raise lib.refused(self.kind, f"the {name} {failed}")
            out = buf.raw[: n.value]
            ctypes.memset(buf, 0, 1024)
            return out
        finally:
            if ctx:
                lib.EVP_PKEY_CTX_free(ctx)


def open_pem(kind: str, pem: bytes, password: Optional[str], *, token: Optional[str] = None, address: str = "") -> ChipKey:
    """The key a PEM names, opened in its chip."""
    with _lock:                                         # one key after another: each needs the TPM's room for a moment
        place = for_itself(kind)
        lib, there = place.lib, _token(token) if kind == PKCS11 else None
        if kind == TPM2 and has_password(pem):
            _leave_the_last_try(pem, password)
        lib.ERR_clear_error()
        bio = lib.BIO_new_mem_buf(pem, len(pem))
        try:
            # always a password, if an empty one: without any OpenSSL would ask for it on the terminal, and a service would hang
            pkey = lib.PEM_read_bio_PrivateKey_ex(bio, None, None, (password or "").encode(), place.ctx, None)
        finally:
            lib.BIO_free(bio)
        if pkey:
            return ChipKey(place, kind, pkey)
        if kind == TPM2:
            raise lib.refused(kind, "the TPM does not open the key")
        lib.errors()
        if there is None:
            raise KeyUnavailable(f"no token gives the key {address}")
        if not there.signed_in():
            raise KeyUnavailable(f"the token {token!r} does not take the PIN (it locks itself after a few wrong ones)" if _had_pin
                                 else f"the token {token!r} gives a key only to whoever signs in, and no PIN is set (keys.pkcs11.pin in a recipe)")
        raise NoSuchKey(f"the token {token!r} has no key {address} (a pkcs11-provider older than 1.0 finds none either)")


def make(kind: str, algorithm: str, options: Iterable[Tuple[str, str]]) -> Optional[str]:
    """Make a key in the chip. A TPM's comes back as the PEM that names it; a token keeps its key under the name it was given."""
    with _lock:
        place = for_itself(kind)
        lib = place.lib
        lib.ERR_clear_error()
        ctx, pkey = lib.EVP_PKEY_CTX_new_from_name(place.ctx, algorithm.encode(), f"provider={kind}".encode()), _P()
        try:
            if not ctx or lib.EVP_PKEY_keygen_init(ctx) != 1:
                raise lib.refused(kind, f"the {NAMES[kind]} does not make keys of this type")
            for k, v in options:
                if lib.EVP_PKEY_CTX_ctrl_str(ctx, k.encode(), v.encode()) <= 0:
                    raise lib.refused(kind, f"the {NAMES[kind]} does not take {k}")     # never the value: it may be a password
            if lib.EVP_PKEY_generate(ctx, ctypes.byref(pkey)) != 1 or not pkey:
                raise lib.refused(kind, f"the {NAMES[kind]} made no key")
            if kind == PKCS11:
                return None
            bio, at = lib.BIO_new(lib.BIO_s_mem()), _P()
            try:
                if lib.PEM_write_bio_PrivateKey(bio, pkey, None, None, 0, None, None) != 1:
                    raise lib.refused(kind, "the TPM's key cannot be written as a PEM")
                n = lib.BIO_ctrl(bio, 3, 0, ctypes.cast(ctypes.pointer(at), _P))        # 3: BIO_CTRL_INFO, the memory itself
                return ctypes.string_at(at, n).decode("ascii")
            finally:
                lib.BIO_free(bio)
        finally:
            if pkey:
                lib.EVP_PKEY_free(pkey)
            if ctx:
                lib.EVP_PKEY_CTX_free(ctx)
