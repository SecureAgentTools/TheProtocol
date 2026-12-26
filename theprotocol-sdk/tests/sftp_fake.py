"""An SFTP server in this process: paramiko's server mode on a loopback port, with a folder of the test behind it, that stops
answering where the test says.

    box = SftpBox(tmp_path / "there")
    box.hangs("read", after=65536)      # takes 65536 bytes of a file and then reads no more
    box.stuck.wait(5)                   # it has come to that point
    box.works()                         # answers again, what it was stuck at as well

Where it can stop: "greeting" (it takes the connection and says nothing), "login", "subsystem" (it takes the login and never
answers the request for SFTP), "read" (in the middle of a file; `of` names the one) and "name" (the file is there, its name is
not given). `renames` is what it lets be renamed: "posix" (OpenSSH's own rename, which replaces), "plain" (only to a free name),
"none" (an account that may write and nothing else) and "late" (it says so only when there is something to rename).
Needs paramiko (the proxy-sftp extra)."""
from __future__ import annotations

import io
import os
import socket
import threading
import time
from pathlib import Path

import paramiko

USER, PASSWORD = "tp", "a password for the test server"


def new_key() -> tuple:
    """An Ed25519 key made now: its private half as text (OpenSSH), and the paramiko key."""
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import ed25519
    text = ed25519.Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH, s.NoEncryption()).decode()
    return text, paramiko.Ed25519Key.from_private_key(io.StringIO(text))


class SftpBox:
    def __init__(self, root: Path, *, renames: str = "posix", second_step: bool = False, keepalive_s: float = 0) -> None:
        self.root, self.renames, self.second_step, self.keepalive_s = Path(root), renames, second_step, keepalive_s
        self.root.mkdir(parents=True, exist_ok=True)
        self.login_text, self.login_key = new_key()
        _, self.host_key = new_key()
        self.where, self.after, self.of, self.slow_s = "", 0, "", 0.0
        self.stuck, self._go = threading.Event(), [threading.Event()]
        self.connections, self.opened, self.late = 0, [], []         # opened: every file name opened for writing, in order
        self._open: list = []
        self._over = threading.Event()
        self._sock = socket.create_server(("127.0.0.1", 0))
        self._sock.settimeout(0.1)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def hangs(self, where: str, after: int = 0, of: str = "") -> None:
        self.stuck.clear()
        self._go.append(threading.Event())
        self.where, self.after, self.of = where, after, of

    def works(self) -> None:
        self.where = ""
        self.wakes(0)

    def wakes(self, but: int = 1) -> None:
        """What was stuck goes on; what the last hangs() stopped does not."""
        for go in self._go[:len(self._go) - but]:
            go.set()

    def at(self, where: str, done: int = 0, of: str = "") -> bool:
        """The server has come to this point: it waits here when the test said so. True when it did."""
        if self.where != where or done < self.after or (self.of and self.of != of):
            return False
        self.stuck.set()
        return self._go[-1].wait(60)

    def known_hosts(self, path: Path) -> str:
        path.write_text(f"[127.0.0.1]:{self.port} {self.host_key.get_name()} {self.host_key.get_base64()}\n")
        return str(path)

    def names(self) -> list:
        return sorted(p.name for p in self.root.iterdir())

    def _serve(self) -> None:
        while not self._over.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        self._open.append(conn)
        self.at("greeting")
        t = paramiko.Transport(conn)
        self._open.append(t)
        t.add_server_key(self.host_key)
        t.set_subsystem_handler("sftp", paramiko.SFTPServer, _Files, self)
        try:
            t.start_server(server=_Login(self))
            if self.keepalive_s:
                t.set_keepalive(self.keepalive_s)
        except (paramiko.SSHException, EOFError, OSError):
            t.close()

    def close(self) -> None:
        self._over.set()
        self.works()
        self._thread.join(timeout=5)
        self._sock.close()
        for c in self._open:
            c.close()


class _Login(paramiko.ServerInterface):
    def __init__(self, box: SftpBox) -> None:
        self.box = box

    def get_allowed_auths(self, username):
        return "keyboard-interactive" if self.box.second_step else "publickey,password"

    def check_auth_password(self, username, password):
        self.box.at("login")
        return paramiko.AUTH_SUCCESSFUL if (username, password) == (USER, PASSWORD) else paramiko.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        if (username, key.asbytes()) != (USER, self.box.login_key.asbytes()):
            return paramiko.AUTH_FAILED
        return paramiko.AUTH_PARTIALLY_SUCCESSFUL if self.box.second_step else paramiko.AUTH_SUCCESSFUL

    def check_auth_interactive(self, username, submethods):
        return paramiko.InteractiveQuery("A one-time code", "", ("Code: ", False))

    def check_auth_interactive_response(self, responses):
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_subsystem_request(self, channel, name):
        self.box.at("subsystem")
        return super().check_channel_subsystem_request(channel, name)


class _Handle(paramiko.SFTPHandle):
    box: SftpBox
    name = ""
    done = 0

    def write(self, offset, data):
        waited = self.box.at("read", self.done, self.name)
        if self.box.slow_s:
            time.sleep(self.box.slow_s)
        self.done += len(data)
        answer = super().write(offset, data)
        if waited:
            self.box.late.append(self.name)                          # written long after it was sent
        return answer

    def stat(self):
        return paramiko.SFTPAttributes.from_stat(os.fstat(self.writefile.fileno()))


class _Files(paramiko.SFTPServerInterface):
    def __init__(self, server, box: SftpBox) -> None:
        super().__init__(server)
        self.box = box

    def _at(self, path: str) -> Path:
        return self.box.root / path.lstrip("/")

    def open(self, path, flags, attr):
        try:
            f = open(self._at(path), "wb")
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)
        self.box.opened.append(os.path.basename(path))
        handle = _Handle(flags)
        handle.box, handle.name, handle.writefile = self.box, os.path.basename(path), f
        return handle

    def stat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(self._at(path)))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def _moved(self, how, old, new):
        self.box.at("name")
        try:
            how(self._at(old), self._at(new))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)
        return paramiko.SFTP_OK

    def posix_rename(self, oldpath, newpath):
        return self._moved(os.replace, oldpath, newpath) if self.box.renames == "posix" else paramiko.SFTP_OP_UNSUPPORTED

    def rename(self, oldpath, newpath):
        if self.box.renames == "none":
            return paramiko.SFTP_PERMISSION_DENIED
        if not self._at(oldpath).exists():
            return paramiko.SFTP_NO_SUCH_FILE
        if self.box.renames == "late":
            return paramiko.SFTP_PERMISSION_DENIED
        return paramiko.SFTP_FAILURE if self._at(newpath).exists() else self._moved(os.rename, oldpath, newpath)

    def remove(self, path):
        if self.box.renames == "none":
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            os.remove(self._at(path))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)
        return paramiko.SFTP_OK
