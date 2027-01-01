"""90-SL, the operator's evening: the operator's sign-in at its parent after the waking, read by the host while look runs.

The operator's identity agent signs in at its parent's identity server and hands each of its doors a certificate the parent signed (4 hours,
its start written 10 s before it was made: the identity server's backdate). A restarted agent keeps no door certificate, so the first one it
hands out after the waking was made after the stop: that is the sign-in, and its own time is the certificate's start plus the 10 s. The host
reads the certificate file the operator's certificate writer keeps (svid.0.pem on its volume: the certificate only, never the key) every
STEP_S while look runs, until a certificate made after the stop is there or the row's limit has passed; and the operator's door, for when it
first served that certificate (a fact in the row's detail, not judged: a door that reloads only every 300 s serves it late,
RELEASE_CARRY_V0691.md).

A look that began after the row's limit and finds a certificate made after the limit cannot tell a late sign-in from a later renewal (the
agent renews at half the certificate's life): NOT MEASURED, saying so.
"""
import datetime
import os
import subprocess
import threading
import time

import treaty_sleep as ts

BACKDATE_S = 10          # the identity server writes a certificate's start this long before it makes it (measured: 4 h 10 s between start and end)
STEP_S = 5.0
MARGIN_S = 30.0          # watched this long past the limit, so "not there after its limit" is a sighting
CERT = "svid.0.pem"


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def parse_openssl(text):
    """notBefore, notAfter and serial from `openssl x509 -noout -startdate -enddate -serial`."""
    got = {}
    for line in (text or "").splitlines():
        k, _, v = line.strip().partition("=")
        if k in ("notBefore", "notAfter"):
            got[k] = datetime.datetime.strptime(v.strip().replace("  ", " "), "%b %d %H:%M:%S %Y %Z").replace(tzinfo=datetime.timezone.utc)
        elif k == "serial":
            got["serial"] = v.strip().upper()
    if not {"notBefore", "serial"} <= set(got):
        raise ValueError(f"no certificate in what openssl answered: {(text or '')[:120]!r}")
    return got


def made_at(cert):
    return cert["notBefore"] + datetime.timedelta(seconds=BACKDATE_S)


class SignIn:
    """What the host saw of the sign-in, round by round; `row()` answers it in the form treaty_sleep.judge reads."""

    def __init__(self, sleep, within, clock=utcnow):
        self.stopped, self.doors = ts.parse_ts(sleep["stopped_at"]), ts.parse_ts(sleep["doors_at"])
        self.within, self.clock = float(within), clock
        self.first_read = self.through_at = self.absent_at = self.door_at = None
        self.cert = self.old = self.door_old = None
        self.error = self.door_error = None

    def limit_passed(self, now):
        return (now - self.doors).total_seconds() > self.within + MARGIN_S

    def round(self, read_cert, read_door):
        """One reading of the certificate and, once a new one is there, of the door."""
        now = self.clock()
        self.first_read = self.first_read or now
        if self.cert is None:
            try:
                c = read_cert()
                self.error = None
                if made_at(c) >= self.stopped:
                    self.cert, self.through_at = c, now
                else:
                    self.old, self.absent_at = c, now
            except Exception as e:  # noqa: BLE001 - said in the row when nothing was ever read
                self.error = f"{type(e).__name__}: {str(e)[:160]}"
        if self.cert is not None and self.door_at is None:
            try:
                d = read_door()
                self.door_error = None
                if d.get("serial") == self.cert.get("serial"):
                    self.door_at = now
                else:
                    self.door_old = d
            except Exception as e:  # noqa: BLE001
                self.door_error = f"{type(e).__name__}: {str(e)[:160]}"

    def door_words(self):
        if self.door_at is not None:
            return f"the operator's door served it first at {ts.iso(self.door_at)}, {int((self.door_at - self.doors).total_seconds())} s after the doors"
        if self.door_old is not None:
            old = ts.iso(made_at(self.door_old)) if self.door_old.get("notBefore") else f"with the serial {self.door_old.get('serial')}"
            return (f"the operator's door still served the certificate made at {old} at the last reading "
                    "(a door that reloads only every 300 s, RELEASE_CARRY_V0691.md)")
        if self.door_error:
            return f"the operator's door could not be read: {self.door_error}"
        return "the operator's door was not read"

    def row(self):
        if self.cert is None and self.old is None:
            return {"measured": False, "why": f"the operator's certificate could not be read: {self.error or 'it was never read'}"}
        first = ts.iso(self.first_read)
        if self.cert is not None:
            made = made_at(self.cert)
            limit = self.doors + datetime.timedelta(seconds=self.within)
            if self.first_read > limit and made > limit:
                return {"measured": False, "why": f"look began {int((self.first_read - self.doors).total_seconds())} s after the doors and the "
                        f"certificate it found was made at {ts.iso(made)}, after the row's limit: a later renewal cannot be told from a late sign-in"}
            return {"measured": True, "word_a": ts.SIGNED_IN, "word_b": ts.SIGNED_IN, "once": True, "own_at": ts.iso(made),
                    "through_at": ts.iso(self.through_at), "first_look_at": first,
                    "detail": f"one reading on the host: the certificate the identity agent handed out was made at {ts.iso(made)} (its start "
                              f"{ts.iso(self.cert['notBefore'])} and the identity server's {BACKDATE_S} s), serial {self.cert['serial']}; "
                              + self.door_words()}
        word = f"the certificate it hands out was made at {ts.iso(made_at(self.old))}, before the stop"
        return {"measured": True, "word_a": word, "word_b": word, "once": True, "absent_at": ts.iso(self.absent_at), "first_look_at": first,
                "detail": f"one reading on the host, serial {self.old['serial']}"
                          + (f"; the last reading failed: {self.error}" if self.error else "")}


def watch(sleep, within, call, read_cert, read_door, clock=utcnow, wait=time.sleep):
    """Runs look's `call` here and the host's readings beside it, every STEP_S, then on until the row is done or its limit passed.
    Answers (what look answered, {"sign_in": row}); an exception of `call` is raised again with the host's rows on it (`host_rows`)."""
    s = SignIn(sleep, within, clock)
    over = threading.Event()

    def readings():                     # while look runs, and after it until the limit: the door's first sight needs the whole look
        while True:
            s.round(read_cert, read_door)
            if (s.cert is not None and s.door_at is not None) or (over.is_set() and s.limit_passed(clock())):
                return
            wait(STEP_S)

    t = threading.Thread(target=readings, name="sign-in", daemon=True)
    t.start()
    try:
        got = call()
    except BaseException as e:
        over.set()
        t.join()
        e.host_rows = {"sign_in": s.row()}
        raise
    over.set()
    t.join()
    return got, {"sign_in": s.row()}


# -- the two readings, on this host -----------------------------------------------------------------------------------------------------
def sh(cmd, runner=subprocess.run, input=None):
    return runner(cmd, input=input, capture_output=True, text=True, timeout=60)


def cert_reader(network, runner=subprocess.run):
    """The certificate file of the operator `network`'s certificate writer (cloud-op-<network>-cert-writer): its volume read on the host,
    the certificate only. A sandbox operator only. The run names such a network by its containers' prefix (--b cloud-op-<network>)."""
    import treaty_run as tr
    writer = f"cloud-op-{network.removeprefix('cloud-op-')}-cert-writer"
    tr.sandbox(writer)

    def read():
        r = sh(["docker", "inspect", writer, "--format", '{{range .Mounts}}{{if eq .Destination "/certs"}}{{.Source}}{{end}}{{end}}'], runner)
        folder = (r.stdout or "").strip()
        if r.returncode or not folder:
            raise RuntimeError(f"{writer} names no certificate folder (exit {r.returncode})")
        o = sh(["openssl", "x509", "-in", os.path.join(folder, CERT), "-noout", "-startdate", "-enddate", "-serial"], runner)
        if o.returncode:
            raise RuntimeError(f"openssl could not read {CERT} (exit {o.returncode}): {(o.stderr or '')[:120]}")
        return parse_openssl(o.stdout)
    return read


def door_reader(host, port=8443, runner=subprocess.run):
    """The certificate the operator's door serves now (its federation door, on the address the parent knows it by)."""
    def read():
        c = sh(["openssl", "s_client", "-connect", f"{host}:{port}", "-servername", host], runner, input="")
        o = sh(["openssl", "x509", "-noout", "-startdate", "-enddate", "-serial"], runner, input=c.stdout or "")
        if o.returncode:
            raise RuntimeError(f"the door {host}:{port} served no certificate (exit {c.returncode})")
        return parse_openssl(o.stdout)
    return read
