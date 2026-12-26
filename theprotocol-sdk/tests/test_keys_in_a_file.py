"""87-HK: theprotocol.keys without a chip: a key in a file is used as it always was, and what is made of a key (a request for a
certificate, OPC UA's own certificate) is the same wherever the key is."""
from __future__ import annotations

import os
import select
import subprocess
import sys
import textwrap
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from registry_tls import Authority, private_pem
from theprotocol import keys

P256, RSA = (lambda: ec.generate_private_key(ec.SECP256R1())), (lambda: rsa.generate_private_key(65537, 2048))


@pytest.mark.parametrize("make", [P256, RSA], ids=["P-256", "RSA"])
def test_a_request_names_whom_it_is_for_and_is_signed_by_the_key(make):
    key = make()
    csr = x509.load_pem_x509_csr(keys.certificate_request(keys.open_key(private_pem(key)), common_name="meters", uris=["urn:plant:meters"],
                                                          dns=["meters.plant.local"]).encode())
    assert csr.is_signature_valid and csr.public_key() == key.public_key()
    assert csr.subject.rfc4514_string() == "CN=meters"
    assert list(csr.extensions[0].value) == [x509.UniformResourceIdentifier("urn:plant:meters"), x509.DNSName("meters.plant.local")]


def test_the_evidences_key_makes_no_request():
    """An Ed25519 key signs the evidence; no registry, broker or OPC UA server here takes a certificate for one."""
    with pytest.raises(keys.KeyUnavailable, match="made for a P-256 or an RSA key"):
        keys.certificate_request(keys.open_key(private_pem(ed25519.Ed25519PrivateKey.generate())), common_name="n")


def test_nobody_is_asked_for_a_password_on_the_terminal(tmp_path):
    """OpenSSL asks whoever started the proxy, and a daemon started from a terminal would wait there for good."""
    pty = pytest.importorskip("pty")
    key = P256()
    (tmp_path / "svid.pem").write_text(Authority().issue(key.public_key(), uris=["urn:x"]))
    (tmp_path / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                         serialization.BestAvailableEncryption(b"the key's own")))
    code = textwrap.dedent(f"""
        import os, ssl
        os.close(os.open(os.ttyname(0), os.O_RDWR))         # the terminal of this session, as a login's is
        from theprotocol import keys
        ctx = ssl.create_default_context()
        keys.load_cert_chain(ctx, {str(tmp_path / 'svid.pem')!r}, {str(tmp_path / 'key.pem')!r}, "the key's own")
        try: keys.load_cert_chain(ctx, {str(tmp_path / 'svid.pem')!r}, {str(tmp_path / 'key.pem')!r})
        except ssl.SSLError: print("refused")
    """)
    ours, theirs = pty.openpty()
    child = subprocess.Popen([sys.executable, "-c", code], stdin=theirs, stdout=theirs, stderr=theirs, start_new_session=True)
    os.close(theirs)
    said, end = b"", time.monotonic() + 30
    try:
        while time.monotonic() < end and b"refused" not in said and b"pass phrase" not in said:
            if select.select([ours], [], [], 0.2)[0]:
                try:
                    said += os.read(ours, 4096)
                except OSError:                             # the child is gone, and the terminal with it
                    break
    finally:
        child.kill()
        child.wait()
        os.close(ours)
    assert b"refused" in said and b"pass phrase" not in said, said[-400:]
