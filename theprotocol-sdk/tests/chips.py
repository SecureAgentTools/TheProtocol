"""A TPM 2.0 and a hardware token in software, for the tests of keys in a chip (theprotocol.keys): swtpm and SoftHSM.

Each is a real implementation of its interface, spoken to through the same provider a real chip is. `Tpm` is one TPM: its
state is a folder, so a second one is another chip. It stands behind a resource manager that lets a connection hold two keys,
as a real one stands behind the kernel's /dev/tpmrm0. `Token` is one SoftHSM token with its own PIN and configuration file."""
import atexit
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

NEEDS = ("swtpm", "tpm2-abrmd", "tpm2_dictionarylockout", "dbus-daemon", "softhsm2-util", "pkcs11-tool", "openssl")
MODULES = ("/usr/lib/softhsm/libsofthsm2.so", "/usr/lib/x86_64-linux-gnu/softhsm/libsofthsm2.so")
PIN = "4711-of-the-test"


def wanted():
    """The switch the CI job sets: without it the file is skipped whole, with it a missing program is a failure."""
    if os.environ.get("TP_CHIP_TEST") != "1":
        pytest.skip("needs a TPM and a token in software: set TP_CHIP_TEST=1 (the sdk-chips CI job)", allow_module_level=True)
    missing = [n for n in NEEDS if not shutil.which(n)]
    assert not missing and module(), f"TP_CHIP_TEST=1, and not installed: {missing or 'SoftHSM'}"


def module():
    return next((m for m in MODULES if os.path.exists(m)), None)


def _ports():
    """Two free ports in a row: the TPM's clients look for its control port right after its command port."""
    while True:
        with socket.socket() as a, socket.socket() as b:
            a.bind(("127.0.0.1", 0))
            port = a.getsockname()[1]
            try:
                b.bind(("127.0.0.1", port + 1))
            except (OSError, OverflowError):
                continue
            return port, port + 1


def _message_bus():
    """One message bus for the process: the resource managers of its TPMs, and whoever speaks to them, meet on it."""
    at = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    if not at:
        p = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--nopidfile", "--print-address=1"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
        atexit.register(p.terminate)
        at = os.environ["DBUS_SESSION_BUS_ADDRESS"] = p.stdout.readline().strip()
        assert at, "the message bus did not start"
    return at


class Tpm:
    def __init__(self, folder, manager=True, tries=1000):
        """`manager` False: the bare TPM, which takes one connection at a time. `tries`: the wrong passwords it takes before it
        refuses every key for a while; a real one takes 3 to 32, and the tests' wrong ones shall not meet there."""
        self.folder, self.processes = Path(folder), []
        self.folder.mkdir(parents=True, exist_ok=True)
        self.port, control = _ports()
        self._start("swtpm", "socket", "--tpm2", "--tpmstate", f"dir={self.folder}", "--ctrl", f"type=tcp,port={control}",
                    "--server", f"type=tcp,port={self.port}", "--flags", "not-need-init,startup-clear")
        self._wait(self._answers)
        self.tcti = f"swtpm:host=127.0.0.1,port={self.port}"
        subprocess.run(["tpm2_dictionarylockout", "--setup-parameters", f"--max-tries={tries}", "--recovery-time=1000", "--lockout-recovery-time=1000"],
                       env={**os.environ, "TPM2TOOLS_TCTI": self.tcti}, check=True, capture_output=True)
        if manager:
            self._manage()

    def _answers(self):
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
            return True
        except OSError:
            return False

    def _manage(self):
        """The resource manager of the TPM software stack. Its limit counts the keys a connection holds; the kernel gives three
        places and counts the parent a key is loaded under as well, so that two keys are the most there too."""
        bus = _message_bus()
        name = f"org.example.tpm{self.port}"
        self._start("tpm2-abrmd", "--session", "--allow-root", "--max-transients=2", f"--dbus-name={name}", f"--tcti={self.tcti}")
        self._wait(lambda: "boolean true" in subprocess.run(
            ["dbus-send", f"--bus={bus}", "--print-reply", "--dest=org.freedesktop.DBus", "/org/freedesktop/DBus",
             "org.freedesktop.DBus.NameHasOwner", f"string:{name}"], capture_output=True, text=True).stdout)
        self.tcti = f"tabrmd:bus_type=session,bus_name={name}"

    def _start(self, *argv):
        self.processes.append(subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    def _wait(self, ready):
        for _ in range(200):
            assert all(p.poll() is None for p in self.processes), "the software TPM did not start"
            if ready():
                return
            time.sleep(0.05)
        raise AssertionError("the software TPM did not answer")

    def close(self):
        for p in reversed(self.processes):
            p.terminate()
        for p in self.processes:
            p.wait(timeout=10)


class Token:
    def __init__(self, folder, label="box", pin=PIN):
        self.folder, self.label, self.pin, self.module = Path(folder), label, pin, module()
        (self.folder / "tokens").mkdir(parents=True, exist_ok=True)
        self.conf = self.folder / "softhsm2.conf"
        self.conf.write_text(f"directories.tokendir = {self.folder}/tokens\nobjectstore.backend = file\nlog.level = ERROR\n")
        self.env = {**os.environ, "SOFTHSM2_CONF": str(self.conf)}
        subprocess.run(["softhsm2-util", "--init-token", "--free", "--label", label, "--so-pin", "00000000", "--pin", pin],
                       env=self.env, check=True, capture_output=True)

    def keys(self):
        """What the token itself says about its private keys (pkcs11-tool --list-objects)."""
        return subprocess.run(["pkcs11-tool", "--module", self.module, "--token-label", self.label, "--login", "--pin", self.pin,
                               "--list-objects", "--type", "privkey"], env=self.env, check=True, capture_output=True, text=True).stdout


class StandIn:
    """A P-256 key in a token that is not there: a key in this process behind the same Key, for what does not need a chip.
    `takes` seconds a signature; `most` how many signatures ran at the same time. `goes(why)`: it signs and opens nothing until
    `is_back()`, and a key opened before it went stays dead, as with a token that was pulled out."""

    def __init__(self, monkeypatch, takes=0.0):
        from cryptography.hazmat.primitives.asymmetric import ec
        from theprotocol import keys
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.pem = keys.pkcs11_pem("box", "evidence")
        self.takes, self.away, self.passwords, self.signed, self.now, self.most = takes, None, [], 0, 0, 0
        self.mute = None                                # it opens its key and then says this instead of signing
        self.left = None                                # it goes after this many signatures
        self.times_gone = 0
        real = keys.open_key

        def open_key(pem, password=None):
            if keys.kind_of(pem) == keys.FILE:
                return real(pem, password)
            if self.away:
                raise keys.KeyUnavailable(self.away)
            self.passwords.append(password)
            opened = self.times_gone
            return keys.Key(keys.PKCS11, self.private.public_key(), lambda data, _how: self._sign(data, opened))
        monkeypatch.setattr(keys, "open_key", open_key)

    def goes(self, why):
        self.away, self.times_gone = why, self.times_gone + 1

    def is_back(self):
        self.away = None

    def _sign(self, data, opened):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from theprotocol import keys
        self.now += 1
        self.most = max(self.most, self.now)
        try:
            time.sleep(self.takes)
            if self.away or self.mute or opened != self.times_gone:
                raise keys.KeyUnavailable(self.away or self.mute or "the token's session is gone")
            self.signed += 1
            if self.left is not None:
                self.left -= 1
                if not self.left:
                    self.goes("it went after that signature")
            return self.private.sign(data, ec.ECDSA(hashes.SHA256()))
        finally:
            self.now -= 1
