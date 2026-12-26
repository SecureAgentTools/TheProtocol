"""PRESS CELL's two certificates for trying the recipe: the proxy's (client.der, client_key.pem) and the press's
(server.der, server_key.pem), self-signed, RSA 2048, each with its application URI. A production plant has its own
certificate authority and its own policy for who signs what: use these only against fake_machine.py.

    python3 make_pki.py /tmp/press-pki
    python3 fake_machine.py --pki /tmp/press-pki --user tp-reader:reader-pw --user tp-park:park-pw

Then, in proxy.yaml: certificate_file /tmp/press-pki/client.der, private_key file:/tmp/press-pki/client_key.pem,
server_certificates [/tmp/press-pki/server.der]. PEM files are named *_key.pem and certificates *.der: the library
reads the encoding by the extension.
"""
from __future__ import annotations

import datetime
import ipaddress
import pathlib
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

URIS = {"client": "urn:tp-proxy:press-cell", "server": "urn:plant:press"}


def make(folder: pathlib.Path, bits: int = 2048, days: int = 365) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for who, uri in URIS.items():
        key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"press-cell {who}")])
        start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(start)
                .not_valid_after(start + datetime.timedelta(days=days))
                .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri), x509.DNSName("localhost"),
                                                            x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
                .sign(key, hashes.SHA256()))
        (folder / f"{who}.der").write_bytes(cert.public_bytes(serialization.Encoding.DER))
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        path = folder / f"{who}_key.pem"
        path.touch(mode=0o600)
        path.write_bytes(pem)
        print(f"{who}: {folder / (who + '.der')} and {path}")


if __name__ == "__main__":
    make(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "press-pki"))
