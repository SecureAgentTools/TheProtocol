"""The press cell's fake machine as a real OPC UA server process (87-OU), for the tests that need one: it needs asyncua,
which only the sdk-opcua CI job installs, so every test that uses this skips elsewhere (tests/test_proxy_opcua_server.py)."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

FAKE = pathlib.Path(__file__).resolve().parent.parent / "proxy" / "recipes" / "press_cell" / "fake" / "fake_machine.py"
READER, READER_PW = "tp-reader", "reader-pw"
PARKER, PARKER_PW = "tp-park", "park-pw"


def enabled() -> bool:
    return bool(os.environ.get("TP_OPCUA_TEST"))


class ServerProc:
    """The fake machine, started in a folder with server.der and server_key.pem; commands in, event lines out."""

    def __init__(self, pki_dir: str, *, user_cert: Optional[str] = None, timeout: float = 30.0):
        args = [sys.executable, str(FAKE), "--pki", pki_dir, "--user", f"{READER}:{READER_PW}", "--user", f"{PARKER}:{PARKER_PW}"]
        if user_cert:
            args += ["--user-cert", user_cert]
        self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        self.lines: List[Dict[str, Any]] = []
        self.err: List[str] = []
        self._lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()
        end = time.time() + timeout
        while time.time() < end:
            if self.find("ready"):
                break
            if self.p.poll() is not None:
                raise RuntimeError(f"the fake machine exited ({self.p.returncode}): {''.join(self.err)[-1500:]}")
            time.sleep(0.05)
        else:
            raise RuntimeError("the fake machine did not say ready: " + "".join(self.err)[-1500:])
        self.port = self.find("ready")[0]["port"]
        self.endpoint = f"opc.tcp://127.0.0.1:{self.port}/press"

    def _read(self) -> None:
        for line in self.p.stdout:                       # type: ignore[union-attr]
            try:
                d = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                self.lines.append(d)

    def _read_err(self) -> None:
        for line in self.p.stderr:                       # type: ignore[union-attr]
            self.err.append(line)

    def find(self, event: str) -> List[Dict[str, Any]]:
        with self._lock:
            return [d for d in self.lines if d.get("event") == event]

    def writes(self) -> List[Dict[str, Any]]:
        """Everything a client wrote or called: nothing but the park request may be in it."""
        with self._lock:
            return [d for d in self.lines if d.get("event") in ("write", "call")]

    def cmd(self, **kw: Any) -> None:
        before = len(self.find("ok"))
        self.p.stdin.write(json.dumps(kw) + "\n")        # type: ignore[union-attr]
        self.p.stdin.flush()                             # type: ignore[union-attr]
        end = time.time() + 30
        while len(self.find("ok")) == before:
            if time.time() > end or self.p.poll() is not None:
                raise RuntimeError(f"the fake machine did not answer {kw}: {''.join(self.err)[-1500:]}")
            time.sleep(0.02)

    def close(self) -> None:
        try:
            self.p.stdin.write('{"quit": true}\n')       # type: ignore[union-attr]
            self.p.stdin.flush()                         # type: ignore[union-attr]
            self.p.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.p.kill()
