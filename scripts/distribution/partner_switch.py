#!/usr/bin/env python3
"""90-SW (V0691), host side: the switch of ONE sandbox partner network, nt261219x91a. It sleeps while nobody holds it.

    partner_switch.py run --name NAME [--when-asleep 'COMMAND'] -- COMMAND...   hold it for the command's life (wakes it first)
    partner_switch.py hold --name NAME --hours H                                by hand, 12 hours at most
    partner_switch.py release --name NAME                                       end a hold taken by hand
    partner_switch.py sleep                                                     a network awake without a holder
    partner_switch.py state                                                     what it is now, and who holds it

A hold is a file its holder keeps locked (as scripts/suites/heavy_queue.py), so a holder that dies lets go by itself. The last one out
stops the network, under the lock under which holds are taken: it cannot fall asleep under a holder that is just arriving. Stop and
start are `docker stop` and `docker start` in waves, never `down`; the way back is written before the first container stops. A kept
--when-asleep command (one per network) is run once, by the last one out, after the network is asleep.

Exit of `run`: the command's; 3 = the network did not wake ("could not run", not "failed"); 2 = refused. The command finds the name
of its hold in PARTNER_SWITCH_HOLD, so a program that takes a hold by itself can tell that it is held already.
"""
import argparse
import contextlib
import datetime as dt
import fcntl
import io
import json
import os
import pathlib
import signal
import ssl
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import uuid

NETWORK = "nt261219x91a"
PEER = "sbx-alpha"                       # the awake side
NOT_YET = {"sbxbetaop": "an operator's sleep needs a card of its own (one hour, one night); until then this tool refuses that name"}
ROOT = pathlib.Path(os.environ.get("PARTNER_SWITCH_DIR", "/var/lib/theprotocol/partner_switch"))
PUBLIC = {NETWORK: f"https://{NETWORK}.theprotocol.cloud/.well-known/registry-card.json",
          PEER: "https://sandbox-a.theprotocol.cloud/.well-known/registry-card.json"}
ALERTMANAGER = "http://127.0.0.1:9093"
SPIRE = "/opt/spire/bin/spire-server"
# Stop goes down this list, start goes up it. A service of the network that stands in no line of it: the network is not put to sleep.
WAVES = (
    ("doors", ("nginx-edge", "nginx-federation", "nginx-auditor", "directory-nginx", "nginx-ntfy")),
    ("services", ("registry", "directory", "auditor", "ntfy", "grafana", "grafana-egress", "prometheus", "alertmanager")),
    ("money", ("nginx-teg", "nginx-event-store", "teg", "event-store", "opa")),
    ("queue", ("redpanda", "redpanda-tls", "redis")),
    ("databases", ("db", "es-db", "teg-db")),
    ("writers", ("cert-writer", "data-cert-writer", "teg-cert-writer", "es-cert-writer", "kit-cert-writer", "auditor-cert-writer",
                 "directory-cert-writer", "redpanda-cert-writer", "nginx-teg-cert-writer", "nginx-event-store-cert-writer",
                 "nginx-federation-cert-writer")),
    ("agent", ("spire-agent",)),
    ("server", ("spire-server",)),
)
ONE_SHOT = ("redpanda-init",)            # ran once when the network was made
# A sleep heals by itself until the partner's newest authority ends, less a sixth of its life and at most these days.
TRUST_SHARE, TRUST_SLACK = 6, dt.timedelta(days=7)
QUIET_LIMIT_S = 60
WAVE_LIMIT_S = 240
AGENT_LIMIT_S = 60
DOORS_LIMIT_S = 600                      # after a night: about 3 minutes, 10 when the lists were too old
HAND_HOURS = 12
WHEN_ASLEEP_LIMIT_S = 1800


class Refused(Exception):
    pass


class CouldNotRun(Exception):
    pass


class NotBroughtBack(CouldNotRun):
    """A stop broke and the way back did not come up either: the network is neither asleep nor whole."""


class Stop(BaseException):
    """A signal asked this holder to end."""


def trust_safe_until(authorities):
    """From {fingerprint: (notBefore, notAfter)}: until when the newest one still lets the two sides find each other."""
    start, end = max(authorities.values())
    return end - min((end - start) / TRUST_SHARE, TRUST_SLACK)


def stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ") if when else None


def say(text):
    print(f"[partner-switch] {text}", flush=True)


class World:
    """Everything outside this file: docker, the doors, the alertmanager. The tests stand a double in its place."""

    def now(self):
        return dt.datetime.now(dt.timezone.utc)

    def sleep(self, seconds):
        time.sleep(seconds)

    def _run(self, argv, timeout=180, data=None):
        p = subprocess.run(argv, input=data, capture_output=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")[-300:]

    def _docker(self, *args, timeout=180):
        rc, out, err = self._run(["docker", *args], timeout=timeout)
        if rc != 0:
            raise RuntimeError(f"docker {args[0]} {args[-1]} failed (rc={rc}): {err.strip()[:200]}")
        return out.decode("utf-8", "replace")

    def containers(self):
        """{service: {name, running, health, restart}} of the network's one compose project."""
        project = self._docker("inspect", f"{NETWORK}-registry", "--format", '{{index .Config.Labels "com.docker.compose.project"}}').strip()
        names = self._docker("ps", "-a", "--filter", f"label=com.docker.compose.project={project}", "--format", "{{.Names}}").split()
        fmt = ('{{.Name}}|{{.State.Running}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.HostConfig.RestartPolicy.Name}}')
        out = {}
        for line in self._docker("inspect", *names, "--format", fmt).splitlines():
            name, running, health, restart = line.lstrip("/").split("|")
            out[name.removeprefix(f"{NETWORK}-")] = {"name": name, "running": running == "true", "health": health, "restart": restart}
        return out

    def stop(self, names, grace=None):
        self._docker("stop", *(["-t", str(grace)] if grace is not None else []), *names, timeout=600)

    def start(self, names):
        self._docker("start", *names, timeout=600)

    def set_restart(self, name, policy):
        self._docker("update", f"--restart={policy}", name)

    def recreate(self, service):
        label = lambda key: self._docker("inspect", f"{NETWORK}-{service}", "--format",
                                         '{{index .Config.Labels "com.docker.compose.project%s"}}' % key).strip()
        files = [a for f in label(".config_files").split(",") if f for a in ("-f", f)]
        env = [a for f in label(".environment_file").split(",") if f for a in ("--env-file", f)]
        self._docker("compose", "-p", label(""), "--project-directory", label(".working_dir"), *files, *env,
                     "up", "-d", "--force-recreate", "--no-deps", f"{NETWORK}-{service}", timeout=600)

    def _pem_field(self, pem, what):
        rc, out, _ = self._run(["openssl", "x509", "-noout", what], data=pem)
        return out.decode().strip() if rc == 0 else ""

    def _pem_date(self, pem, what):
        line = self._pem_field(pem, what)                 # "notAfter=Dec 29 12:00:00 2026 GMT"
        if "=" not in line:
            return None
        return dt.datetime.strptime(line.split("=", 1)[1], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt.timezone.utc)

    def cert_end(self, container):
        """The end of the certificate a writer keeps (a public certificate; the key is not read)."""
        rc, out, _ = self._run(["docker", "cp", f"{container}:/certs/svid.0.pem", "-"])
        if rc != 0:
            return None
        with tarfile.open(fileobj=io.BytesIO(out)) as tar:
            return self._pem_date(tar.extractfile(tar.getmembers()[0]).read(), "-enddate")

    def _spire(self, network, *args):
        return self._docker("exec", f"{network}-spire-server", SPIRE, *args)

    @staticmethod
    def _pems(text):
        out, block = [], []
        for line in text.splitlines():
            if line.startswith("-----BEGIN"):
                block = [line]
            elif block:
                block.append(line)
                if line.startswith("-----END"):
                    out.append(("\n".join(block) + "\n").encode())
                    block = []
        return out

    def authorities(self, network, of=None):
        """{fingerprint: (notBefore, notAfter)} of a server's own authorities, or of those it holds for the trust domain `of`."""
        args = ("bundle", "list", "-id", f"spiffe://{of}", "-format", "pem") if of else ("bundle", "show", "-format", "pem")
        return {self._pem_field(p, "-fingerprint"): (self._pem_date(p, "-startdate"), self._pem_date(p, "-enddate"))
                for p in self._pems(self._spire(network, *args))}

    def trust_domain(self, network):
        first = self._pems(self._spire(network, "bundle", "show", "-format", "pem"))[0]
        rc, out, _ = self._run(["openssl", "x509", "-noout", "-ext", "subjectAltName"], data=first)
        for part in out.decode().replace(",", " ").split():
            if part.startswith("URI:spiffe://"):
                return part[len("URI:spiffe://"):].rstrip("/")
        raise RuntimeError(f"no trust domain on the authority of {network}")

    def give_bundle(self, of_network, to_network, trust_domain):
        """`to_network`'s identity server takes `of_network`'s bundle as it is now."""
        body = self._spire(of_network, "bundle", "show", "-format", "spiffe")
        staged = f"/tmp/partner_switch_{of_network}.spiffe"
        with tempfile.NamedTemporaryFile("w", suffix=".spiffe", delete=False) as f:
            f.write(body)
        try:
            self._docker("cp", f.name, f"{to_network}-spire-server:{staged}")
        finally:
            os.unlink(f.name)
        self._spire(to_network, "bundle", "set", "-id", f"spiffe://{trust_domain}", "-path", staged, "-format", "spiffe")

    def _psql(self, container, sql):
        out = self._docker("exec", "-i", container, "sh", "-c",
                           'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At -F "|" -c "$0"', sql)
        return out.strip()

    def under_way(self):
        """Sends and two-phase payments of the sleeper that have no end yet."""
        sends = int(self._psql(f"{NETWORK}-db", "select count(*) from open_transfers where sent_at > now() - interval '10 minutes'") or 0)
        both = int(self._psql(f"{NETWORK}-teg-db", "select count(*) from cross_teg_transfers where status::text ilike any "
                              "(array['initiated','funds_locked','prepared']) and created_at > now() - interval '10 minutes'") or 0)
        return sends + both

    def partner_word(self, network, other):
        """What `network`'s own list says of `other`: 'partner' once its licence is read."""
        name = {PEER: "Sandbox Alpha", NETWORK: NETWORK}[other]
        return self._psql(f"{network}-db", f"select licence_state from peer_registries where name = '{name}' and status = 'ACTIVE'")

    def door_answers(self, url):
        try:
            with urllib.request.urlopen(url, timeout=10) as r:      # a public address of a sandbox network
                return r.status == 200
        except Exception:
            return False

    def federation_cert_end(self, network):
        """The end of the certificate the network's federation door shows now."""
        rc, out, _ = self._run(["docker", "port", f"{network}-nginx-federation", "8443/tcp"])
        if rc != 0 or not out.strip():
            return None
        port = int(out.decode().split()[0].rsplit(":", 1)[1])
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE      # the certificate is only read for its end
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=10) as raw, ctx.wrap_socket(raw) as tls:
                return self._pem_date(ssl.DER_cert_to_PEM_cert(tls.getpeercert(binary_form=True)).encode(), "-enddate")
        except OSError:
            return None

    def image(self, container):
        return self._docker("inspect", container, "--format", "{{.Image}}").strip()

    def _alertmanager(self, method, path, body=None):
        req = urllib.request.Request(ALERTMANAGER + path, method=method, data=json.dumps(body).encode() if body else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode()

    def silence(self, until):
        matchers = [{"name": n, "value": v, "isRegex": False} for n, v in
                    (("alertname", "FederationPeerStale"), ("job", f"{PEER}-registry"), ("peer", NETWORK))]
        return json.loads(self._alertmanager("POST", "/api/v2/silences", {
            "matchers": matchers, "startsAt": stamp(self.now()), "endsAt": stamp(until), "createdBy": "partner_switch",
            "comment": f"{NETWORK} is asleep by plan"}))["silenceID"]

    def unsilence(self, silence_id):
        self._alertmanager("DELETE", f"/api/v2/silence/{silence_id}")

    def spawn(self, argv, log):
        with open(log, "ab") as out:
            return subprocess.Popen(argv, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True).pid


class Switch:
    def __init__(self, world=None, root=None):
        self.w, self.root = world or World(), pathlib.Path(root or ROOT)
        (self.root / "holds").mkdir(parents=True, exist_ok=True, mode=0o700)

    # ---------------------------------------------------------------- the lock, the state, the holds

    @contextlib.contextmanager
    def lock(self):
        with open(self.root / "switch.lock", "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    @property
    def state_file(self):
        return self.root / f"{NETWORK}.json"

    def read(self):
        try:
            return json.loads(self.state_file.read_text())
        except FileNotFoundError:
            return {"version": 1, "network": NETWORK, "state": "awake", "since": None, "by": None, "until": None, "image": None,
                    "peer_image": None, "trust_safe_until": None, "last_sleep": None, "when_asleep": None, "kept": {}}

    def write(self, state):
        tmp = self.state_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(state, f, indent=1)
        os.replace(tmp, self.state_file)

    def set(self, **changes):
        state = self.read()
        state.update(changes)
        self.write(state)
        return state

    def holders(self):
        """The live holds. A ticket is alive while its holder keeps the flock on its .lock file; a dead one's files go."""
        live = []
        for ticket in sorted((self.root / "holds").glob("*.json")):
            lock = ticket.with_suffix(".lock")
            with open(lock, "a+") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    live.append(dict(json.loads(ticket.read_text()), ticket=ticket.stem))
                    continue
                ticket.unlink(missing_ok=True)
                lock.unlink(missing_ok=True)
        return live

    def take(self, name, until=None, hand=False):
        ident = uuid.uuid4().hex[:12]
        path = self.root / "holds" / f"{ident}.json"
        holder = open(path.with_suffix(".lock"), "a+")
        fcntl.flock(holder, fcntl.LOCK_EX)                 # held for this hold's life
        path.write_text(json.dumps({"name": name, "pid": os.getpid(), "since": stamp(self.w.now()), "until": stamp(until),
                                    "hand": hand}))
        return path, holder

    def let_go(self, hold):
        path, holder = hold
        path.unlink(missing_ok=True)
        path.with_suffix(".lock").unlink(missing_ok=True)
        holder.close()

    # ---------------------------------------------------------------- stop and start

    def _names(self, cons, services, running=None):
        return [cons[s]["name"] for s in services if s in cons and (running is None or cons[s]["running"] == running)]

    def _wait(self, services, limit, ready=None):
        """Until every one runs and is healthy (where it has a health check), and `ready` says yes. -> the ones that did not."""
        end = self.w.now() + dt.timedelta(seconds=limit)
        while True:
            cons = self.w.containers()
            late = [s for s in services if s in cons and not (cons[s]["running"] and cons[s]["health"] in ("", "healthy")
                                                             and (ready is None or ready(cons[s]["name"])))]
            if not late or self.w.now() >= end:
                return late
            self.w.sleep(3)

    def is_awake(self):
        """Running, and the last waking got through: after one that did not, the next holder takes it up again."""
        state, cons = self.read(), self.w.containers()
        return (state["state"] == "awake" and not (state.get("last_sleep") or {}).get("could_not_run")
                and all(c["running"] for s, c in cons.items() if s not in ONE_SHOT))

    def put_to_sleep(self, by, until=None):
        """Under the lock. False: not put to sleep (said why); an error on the way brings everything back and is raised."""
        cons = self.w.containers()
        unknown = sorted(set(cons) - {s for _, services in WAVES for s in services} - set(ONE_SHOT))
        if unknown:
            say(f"NOT put to sleep: {', '.join(unknown)} stand(s) in no wave of this tool")
            return False
        state = self.read()
        restart = dict(state.get("kept", {}).get("restart") or {})
        restart.update({c["name"]: c["restart"] for s, c in cons.items() if s not in ONE_SHOT and c["restart"] != "no"})
        safe = trust_safe_until(self.w.authorities(PEER))
        now = self.w.now()
        state = self.set(state="stopping", since=stamp(now), by=by, until=stamp(until or safe), trust_safe_until=stamp(safe),
                         image=self.w.image(f"{NETWORK}-registry"), peer_image=self.w.image(f"{PEER}-registry"),
                         kept={"restart": restart})                 # the way back is written before anything stops
        try:
            for wave, services in WAVES:
                names = self._names(cons, services, running=True)
                if names:
                    say(f"stopping: {wave} ({len(names)})")
                    self.w.stop(names, grace=1 if wave == "writers" else None)
                if wave == "doors":
                    self._wait_quiet()
            for name in restart:
                self.w.set_restart(name, "no")                      # asleep by plan: a restart of the host leaves it down
        except BaseException as broke:
            self._back_from_a_broken_stop(restart, by, broke)
            raise
        if (until or safe) <= self.w.now():                      # the alertmanager refuses a silence that ends in the past
            say("no silence: its end would lie in the past, the peer alarm will ring")
        else:
            try:
                state["kept"]["silence"] = self.w.silence(until or safe)
            except Exception as e:  # noqa: BLE001  an alarm that rings is better than a sleep that fails on it
                say(f"no silence at the alertmanager ({type(e).__name__}): the peer alarm will ring")
        # why the last waking could not run stays until the next one: the sleep that follows it must not wipe it
        why = (state.get("last_sleep") or {}).get("could_not_run")
        state.update(state="asleep", since=stamp(self.w.now()),
                     last_sleep={"stopped_at": stamp(self.w.now()), "start_at": None, "doors_at": None, "could_not_run": why})
        self.write(state)
        say(f"asleep; trust heals by itself until {stamp(safe)}")
        return True

    def _back_from_a_broken_stop(self, restart, by, broke):
        """Everything up again. Where that fails too, it is said with the waves that are still down, and kept for the next holder."""
        say("the stop broke: bringing everything back")
        try:
            self.start_all(restart)
        except Exception as e:  # noqa: BLE001  whatever it was: the network is not whole, and that is the news
            cons = self.w.containers()
            down = [wave for wave, services in reversed(WAVES) if any(s in cons and not cons[s]["running"] for s in services)]
            why = f"waves still down: {', '.join(down) or 'none, but not ready'} ({e})"
            last = dict(self.read().get("last_sleep") or {"stopped_at": None, "start_at": None, "doors_at": None})
            last["could_not_run"] = f"the way back after a broken stop: {why}"[:400]
            self.set(state="awake", since=stamp(self.w.now()), by=by, until=None, last_sleep=last)
            say(f"NOT brought back: {why}")
            if isinstance(broke, Exception):                     # a signal stays a signal
                raise NotBroughtBack(why) from broke
            return
        self.set(state="awake", since=stamp(self.w.now()), by=by, until=None)

    def _wait_quiet(self):
        end = self.w.now() + dt.timedelta(seconds=QUIET_LIMIT_S)
        while True:
            try:
                left = self.w.under_way()
            except Exception as e:  # noqa: BLE001  not knowing is said, and the stop goes on
                say(f"what is under way could not be read ({type(e).__name__})")
                return
            if not left:
                return
            if self.w.now() >= end:
                say(f"{left} still under way after {QUIET_LIMIT_S} s: stopping with them")
                return
            self.w.sleep(3)

    def start_all(self, restart):
        """Every wave, the other way round, with its readiness. Raises CouldNotRun at the first wave that does not come."""
        for name, policy in restart.items():
            self.w.set_restart(name, policy)
        for wave, services in reversed(WAVES):
            try:
                self._start_wave(wave, services)
            except Exception as e:  # noqa: BLE001
                said = str(e) if isinstance(e, CouldNotRun) else f"{type(e).__name__}: {e}"
                raise CouldNotRun(f"wave {wave}: {said}") from e

    def _start_wave(self, wave, services):
        cons = self.w.containers()
        names = self._names(cons, services, running=False)
        if names:
            say(f"starting: {wave} ({len(names)})")
            self.w.start(names)
        if wave == "agent":
            if self._wait(services, AGENT_LIMIT_S):
                say("the network's own agent is not in: making its container anew")
                self.w.recreate("spire-agent")
                if self._wait(services, AGENT_LIMIT_S):
                    raise CouldNotRun("the network's own identity agent did not come")
            return
        ready = None
        if wave == "writers":                       # its mark .ready is never taken back: the certificate's end says it
            ready = lambda name: (self.w.cert_end(name) or self.w.now()) > self.w.now()
        late = self._wait(services, WAVE_LIMIT_S, ready)
        if late:
            raise CouldNotRun(f"not up after {WAVE_LIMIT_S} s: {', '.join(late)}")
        if wave == "server":
            self.mend_trust()

    def mend_trust(self):
        """Each identity server must hold the other's authorities as they are now; where one does not, it takes them."""
        for of, to in ((NETWORK, PEER), (PEER, NETWORK)):
            domain = self.w.trust_domain(of)
            own, held = set(self.w.authorities(of)), set(self.w.authorities(to, of=domain))
            if not own <= held:
                say(f"{to} takes {of}'s authorities ({len(own - held)} it did not hold)")
                self.w.give_bundle(of, to, domain)

    def doors_missing(self):
        """What is not there yet on both sides; empty when the pair is open."""
        now, missing = self.w.now(), []
        for side, other in ((NETWORK, PEER), (PEER, NETWORK)):
            if not self.w.door_answers(PUBLIC[side]):
                missing.append(f"{side}'s public door")
            if (self.w.federation_cert_end(side) or now) <= now:
                missing.append(f"a valid certificate on {side}'s federation door")
            word = self.w.partner_word(side, other)
            if word != "partner":
                missing.append(f"the word partner on {side} (it says {word or 'nothing'})")
        return missing

    def wake(self, by):
        """Under the lock. Raises CouldNotRun; the containers then stay as far as they came."""
        state = self.read()
        kept = dict(state.get("kept") or {})
        last = dict(state.get("last_sleep") or {"stopped_at": None, "start_at": None, "doors_at": None, "could_not_run": None})
        # A waking belongs to the sleep before it. One that did not get through is taken up again, with its start. A network that
        # was awake and only had something down is repaired: the times of its last sleep stay as they are (90-SL reads them).
        from_sleep = state["state"] != "awake"
        of_that_sleep = from_sleep or bool(last.get("could_not_run"))
        if from_sleep:
            last.update(start_at=stamp(self.w.now()), doors_at=None)
        last["could_not_run"] = None
        self.set(state="starting", since=stamp(self.w.now()), by=by, until=None, last_sleep=last)
        try:
            self.start_all(kept.get("restart") or {})
            if kept.get("silence"):
                with contextlib.suppress(Exception):
                    self.w.unsilence(kept["silence"])
            end = self.w.now() + dt.timedelta(seconds=DOORS_LIMIT_S)
            while True:
                missing = self.doors_missing()
                if not missing:
                    break
                if self.w.now() >= end:
                    raise CouldNotRun("the pair did not open: " + "; ".join(missing))
                self.w.sleep(5)
        except Exception as e:
            why = str(e) if isinstance(e, CouldNotRun) else f"{type(e).__name__}: {e}"
            last["could_not_run"] = why[:400]
            self.set(state="awake", since=stamp(self.w.now()), last_sleep=last, kept={"restart": kept.get("restart") or {}})
            raise CouldNotRun(why) from e
        if of_that_sleep:
            last["doors_at"] = stamp(self.w.now())
        self.set(state="awake", since=stamp(self.w.now()), last_sleep=last, kept={"restart": kept.get("restart") or {}})
        say("awake: both sides' doors answer and both read partner")

    # ---------------------------------------------------------------- the kept command

    def keep(self, name, command):
        before = self.read().get("when_asleep")
        if before and before.get("started_at") is None:
            say(f"the kept command of {before['name']} is replaced by the one of {name}")
        self.set(when_asleep={"name": name, "command": command, "kept_at": stamp(self.w.now()), "started_at": None,
                              "ended_at": None, "exit": None, "log": None})

    def after_sleep(self):
        kept = self.read().get("when_asleep")
        if kept and kept.get("started_at") is None:
            self.w.spawn([sys.executable, "-I", os.path.abspath(__file__), "supervise"], self.root / "supervise.log")

    def supervise(self):
        """Run the kept command once, outside the lock and without a hold, while the network is asleep and nobody holds it."""
        with self.lock():
            kept = self.read().get("when_asleep")
            if not kept or kept.get("started_at") or self.read()["state"] != "asleep" or self.holders():
                return
            log = self.root / f"when_asleep_{self.w.now():%Y%m%dT%H%M%SZ}.log"
            kept.update(started_at=stamp(self.w.now()), log=str(log))
            self.set(when_asleep=kept)
        with open(log, "ab") as out:
            child = subprocess.Popen(["bash", "-c", kept["command"]], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     start_new_session=True)
            try:
                code = child.wait(timeout=WHEN_ASLEEP_LIMIT_S)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
                code = 124
        with self.lock():
            now_kept = self.read().get("when_asleep")
            if now_kept and now_kept.get("log") == kept["log"]:
                now_kept.update(ended_at=stamp(self.w.now()), exit=code)
                self.set(when_asleep=now_kept)

    # ---------------------------------------------------------------- the commands

    def leave(self, hold, by):
        """Give a hold back; the last one out puts the network to sleep."""
        with self.lock():
            self.let_go(hold)
            others = self.holders()
            if others:
                say(f"stays awake for: {', '.join(h['name'] for h in others)}")
                return
            try:
                if self.put_to_sleep(by):
                    self.after_sleep()
            except NotBroughtBack as e:
                say(f"NOT asleep, and NOT all of it is back: {str(e)[:300]}. The next hold takes it up; or `run` anything now.")
            except Exception as e:  # noqa: BLE001  what the holder ran has its own result; the network stays awake, and says so
                say(f"NOT asleep: the stop broke and everything was brought back ({type(e).__name__}: {str(e)[:200]})")

    def run(self, name, command, when_asleep=None, until=None, hand=False):
        failed = None
        with self.lock():
            hold = self.take(name, until, hand)
            if when_asleep:
                self.keep(name, when_asleep)
            try:
                if not self.is_awake():
                    self.wake(name)
            except CouldNotRun as e:
                say(f"COULD NOT RUN: {e}")
                failed = 3
            except (Stop, KeyboardInterrupt):
                failed = 130                        # ended while it woke: what was started is stopped again below
        if failed:
            self.leave(hold, name)
            return failed
        child, code = None, 130
        try:
            child = subprocess.Popen(command, start_new_session=True, env=dict(os.environ, PARTNER_SWITCH_HOLD=name))
            code = child.wait()
        except (Stop, KeyboardInterrupt):
            if child:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGTERM)
                child.wait()
        finally:
            self.leave(hold, name)
        return code

    def hand_hold(self, name, hours):
        if not 0 < hours <= HAND_HOURS:
            raise Refused(f"a hold by hand lasts {HAND_HOURS} hours at most")
        if any(h["hand"] and h["name"] == name for h in self.holders()):
            raise Refused(f"{name} is held by hand already: release it first")
        pid = self.w.spawn([sys.executable, "-I", os.path.abspath(__file__), "run", "--name", name, "--hand-hours", str(hours), "--",
                            "sleep", str(int(hours * 3600))], self.root / f"hold_{name}.log")
        say(f"{name} holds {NETWORK} for {hours} h (process {pid}; its lines: {self.root}/hold_{name}.log)")

    def release(self, name):
        mine = [h for h in self.holders() if h["hand"] and h["name"] == name]
        if not mine:
            raise Refused(f"no hold by hand with the name {name}")
        for h in mine:
            os.kill(h["pid"], signal.SIGTERM)
        say(f"asked the hold of {name} to end")

    def sleep_now(self, by):
        with self.lock():
            others = self.holders()
            if others:
                raise Refused(f"held by: {', '.join(h['name'] for h in others)}")
            if self.put_to_sleep(by):
                self.after_sleep()

    def show(self):
        state = dict(self.read(), holders=self.holders())
        state.pop("kept", None)
        if state["state"] == "awake" and not state["holders"]:
            state["note"] = "awake without a holder"
        print(json.dumps(state, indent=1))


def main(argv=None, switch=None):
    ap = argparse.ArgumentParser(prog="partner_switch.py")
    ap.add_argument("--network", default=NETWORK)
    sub = ap.add_subparsers(dest="what", required=True)
    run = sub.add_parser("run")
    run.add_argument("--name", required=True)
    run.add_argument("--when-asleep")
    run.add_argument("--hand-hours", type=float, help=argparse.SUPPRESS)
    run.add_argument("command", nargs=argparse.REMAINDER)
    hold = sub.add_parser("hold")
    hold.add_argument("--name", required=True)
    hold.add_argument("--hours", type=float, required=True)
    sub.add_parser("release").add_argument("--name", required=True)
    sub.add_parser("sleep").add_argument("--name", default="by-hand")
    sub.add_parser("state")
    sub.add_parser("supervise", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    def _end(signum, frame):
        raise Stop()
    try:
        if args.network != NETWORK:
            raise Refused(NOT_YET.get(args.network) or f"this switch is for {NETWORK} only")
        switch = switch or Switch()
        if args.what == "run":
            command = args.command[1:] if args.command[:1] == ["--"] else args.command
            if not command:
                raise Refused("run needs a command after --")
            signal.signal(signal.SIGTERM, _end)
            signal.signal(signal.SIGHUP, _end)
            until = switch.w.now() + dt.timedelta(hours=args.hand_hours) if args.hand_hours else None
            return switch.run(args.name, command, args.when_asleep, until, hand=bool(args.hand_hours))
        if args.what == "hold":
            switch.hand_hold(args.name, args.hours)
        elif args.what == "release":
            switch.release(args.name)
        elif args.what == "sleep":
            switch.sleep_now(args.name)
        elif args.what == "state":
            switch.show()
        else:
            switch.supervise()
    except Refused as e:
        say(f"refused: {e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
