"""Copies to another place, made beside the event loop: the evidence's mirror (SFTP or S3) and the file writer's upload (SFTP).

The calls block, so each sink's copies run in a thread, one at a time (Copies): a place that does not answer holds up the
delivery that waits for its copy, and neither the event loop nor what goes on beside it. Every step has STEP_S: the connection,
the server's greeting, the login, each answer after them. paramiko waits for some of these without a limit, so a session on
which nothing moves for that long is cut off from outside.

Over SFTP a file goes up as `<name>.part` and gets its name once it is whole: a copy that was cut off leaves no half file under a
name, and what stood there before stays. An account that may write and not rename gets a file under its name at once.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import io
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Mapping, Optional, Union

from .plugins import PluginError

STEP_S = 20.0
ENDS_S = 2.0                                           # what a copy that is to end has for it, before its caller goes on without it
PART = ".part"
Files = Mapping[str, Union[bytes, Path]]               # the name at the other place, and what goes there


class Copies:
    """One sink's copies, in the order they were asked for, in a thread of their own: the few the event loop has stay free."""

    def __init__(self) -> None:
        self._turn, self._thread = asyncio.Lock(), ThreadPoolExecutor(1, "tp-proxy-copy")

    async def make(self, copy: Callable[[threading.Event], None]) -> None:
        """Run `copy`. The event it is given is set when its task is cancelled: the copy ends then, and the caller hears of the
        cancellation once it has, so what the copy did is settled. The next one begins after it in any case."""
        off = threading.Event()

        def run() -> None:
            if not off.is_set():
                copy(off)
        async with self._turn:
            made = asyncio.get_running_loop().run_in_executor(self._thread, run)
            made.add_done_callback(lambda done: done.cancelled() or done.exception())      # an error nobody waits for is no news
            try:
                await asyncio.wait([made])
            except asyncio.CancelledError:
                off.set()
                await asyncio.wait([made], timeout=ENDS_S)
                raise
            made.result()


@contextlib.contextmanager
def cut_off(client: Any, seconds: float, off: Optional[threading.Event] = None) -> Iterator[Callable[[], None]]:
    """Close the client, and so end whatever waits in this block, once `off` is set or nothing has moved for `seconds`. The block
    calls what it is given whenever something has moved; the time counts from the first call."""
    moved: Dict[str, float] = {}
    over, cut = threading.Event(), threading.Event()

    def step() -> None:
        moved["at"] = time.monotonic()

    def watch() -> None:
        while not over.wait(min(0.25, seconds / 4)):
            if cut.is_set() or (off is not None and off.is_set()) or time.monotonic() - moved.get("at", time.monotonic()) > seconds:
                cut.set()
                client.close()                         # again at every turn: one that is still connecting has nothing to close yet
    threading.Thread(target=watch, name="tp-proxy-cut-off", daemon=True).start()
    try:
        yield step
    except Exception as e:
        if cut.is_set():
            raise TimeoutError(f"nothing moved for {seconds:g} seconds") from e
        raise
    finally:
        over.set()


class _Noted:
    """A session's channel that says when something moved on it. The server's signs of life outside the channel do not count."""

    def __init__(self, channel: Any, step: Callable[[], None]) -> None:
        self._channel, self._step = channel, step

    def __getattr__(self, name: str) -> Any:
        return getattr(self._channel, name)

    def send(self, data: Any) -> int:
        n = self._channel.send(data)
        self._step()
        return n

    def recv(self, n: int) -> bytes:
        data = self._channel.recv(n)
        self._step()
        return data


# ── SFTP ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def paramiko_for(who: str) -> Any:
    try:
        import paramiko
    except ImportError:
        raise PluginError(f"{who} needs paramiko (pip install 'theprotocol-sdk[proxy-sftp]')") from None
    return paramiko


@contextlib.contextmanager
def sftp(who: str, folder: str, off: threading.Event, *, host: str, port: Any = None, username: Any = None, key: Optional[str] = None,
         password: Optional[str] = None, known_hosts: Any = None) -> Iterator[Callable[[Files], None]]:
    """A session with an SFTP server. It gives a function that puts files into `folder` there; the files of one call get their
    names together, once all of them are whole. `who` names the caller in a PluginError."""
    paramiko = paramiko_for(who)
    client = paramiko.SSHClient()
    # a server whose host key is not known is refused, never added blind: known_hosts names the file that knows it
    if known_hosts:
        client.load_host_keys(str(known_hosts))
    else:
        client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    login: Dict[str, Any] = {"hostname": host, "port": int(port or 22), "username": username}
    if key:
        login["pkey"] = _login_key(paramiko, key, who)
    if password:
        login["password"] = password

    def transport(*args: Any, **kw: Any) -> Any:
        t = paramiko.Transport(*args, **kw)
        t.auth_interactive_dumb = nobody_answers       # paramiko's own prints the server's question and reads from the terminal
        return t

    def nobody_answers(*_: Any, **_kw: Any) -> None:
        raise paramiko.SSHException("the server asks for a second step of the login, and nobody is here to answer it")
    try:
        with cut_off(client, STEP_S, off) as step:
            # `timeout` is for the connection and then for the negotiation, the server's greeting (15 s, paramiko's own) included
            client.connect(timeout=STEP_S, auth_timeout=STEP_S, transport_factory=transport, **login)
            step()
            session = client.open_sftp()
            session.sock = _Noted(session.get_channel(), step)
            yield lambda files: _put(session, folder.rstrip("/"), files)
    finally:
        client.close()


def _put(session: Any, folder: str, files: Files) -> None:
    def up(name: str, to: str) -> None:
        with _opened(files[name]) as f:
            session.putfo(f, f"{folder}/{to}")
    may_rename = _may_rename(session, folder)
    for name in files:
        if may_rename:
            with contextlib.suppress(OSError):         # a new file: a session that was cut off may still write into the one it left
                session.remove(f"{folder}/{name}{PART}")
        up(name, name + PART if may_rename else name)
    for name in files if may_rename else ():
        if not _named(session, f"{folder}/{name}"):
            up(name, name)
            with contextlib.suppress(OSError):
                session.remove(f"{folder}/{name}{PART}")


def _may_rename(session: Any, folder: str) -> bool:
    """False for an account that may write and not rename, as a drop box has it. Asked with a file that is not there, so that no
    `.part` is left where nobody could take it away."""
    try:
        session.rename(f"{folder}/.tp-proxy{PART}", f"{folder}/.tp-proxy")
    except OSError as e:
        return e.errno != errno.EACCES
    return True


def _opened(what: Union[bytes, Path]) -> Any:
    return io.BytesIO(what) if isinstance(what, bytes) else open(what, "rb")


def _named(session: Any, name: str) -> bool:
    """Give the file that went up as `<name>.part` its name, in the place of what stands there; False when the server does not
    let it. OpenSSH's own rename replaces in one step; a server without it may want the old file gone first."""
    for rename in (session.posix_rename, session.rename):
        with contextlib.suppress(OSError):
            rename(name + PART, name)
            return True
    with contextlib.suppress(OSError):
        session.remove(name)
        session.rename(name + PART, name)
        return True
    return False


def _login_key(paramiko: Any, text: str, who: str) -> Any:
    for kind in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return kind.from_private_key(io.StringIO(text))
        except Exception:  # noqa: BLE001 - the next key type
            continue
    raise PluginError(f"{who} cannot use its private key: paramiko reads Ed25519, ECDSA and RSA")


# ── S3 ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

_one_client = threading.Lock()                          # boto3's own session makes one client at a time


def s3(who: str, bucket: str, prefix: str, files: Files, off: threading.Event, *, endpoint: Optional[str] = None,
       region: Optional[str] = None, access_key: Optional[str] = None, secret_key: Optional[str] = None) -> None:
    """Put files into a bucket, in their order. An object appears whole or not at all."""
    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        raise PluginError(f"{who} needs boto3 (pip install 'theprotocol-sdk[proxy-s3]')") from None
    limits = Config(connect_timeout=STEP_S, read_timeout=STEP_S, retries={"mode": "standard", "total_max_attempts": 2})
    with _one_client:
        client = boto3.client("s3", endpoint_url=endpoint or None, region_name=region or None, config=limits,
                              aws_access_key_id=access_key or None, aws_secret_access_key=secret_key or None)
    for name, what in files.items():
        if off.is_set():
            return
        with _opened(what) as f:
            client.upload_fileobj(f, bucket, f"{prefix}/{name}" if prefix else name)
