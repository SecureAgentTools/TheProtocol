"""The AgentVault code a stack tree pins, read from that commit's objects, never from a working tree that can lag it.

82-CA (2026-12-04): the frame runner's standup driver loaded services/frame_test_provisioner.py by file from the host's
shared AgentVault checkout. That working tree has stood at V0509 (66887c080) since 2026-10-01 while the stack's pin moved
on, so every frame the runner stood up since then ran V0509's provisioner: 30-day x509pop attestation certificates
(fixed in V0550), and five later provisioner changes missing. A stack tree names the AgentVault commit it was tested
with (its gitlink); the runners and drivers that run AgentVault code on the host read that commit through this module.

  pinned_commit(stack_root)   ("commit", sha) for the gitlink of the stack's HEAD; ("tree", None) when AgentVault is a
                              plain directory of the stack's own git tree; ("export", None) when stack_root is no git
                              tree's top (a kit export: its AgentVault/ IS the pinned tree)
  image_revision(image)       the AgentVault commit an image was built from (its org.opencontainers.image.revision label), or None
  repository_with(sha, ...)   the first AgentVault repository on this host that holds the commit (objects only)
  code_source(stack_root)     where the code is read from: the commit's objects (CommitSource; commit= names another commit,
                              a release image's revision, for a git stack) or, for "tree" and "export", <stack_root>/AgentVault
                              (DirSource; a kit export always reads its own tree)
  read_file(stack_root, rel)  one file's text at the pin (or at commit=)
  load(source, dotted)        a registry module with its package context, served from the source by an import finder: it
                              writes nothing (a --plan stays read-only), `from ..core import x` resolves, and no package's
                              __init__ runs (services/__init__.py imports the webhook and two-factor services, which need the
                              image's packages; the host's python has none of them)
  source_root(stack_root)     a directory holding the tree's paths, for a tool that walks files (the posture census): an export
                              of the commit (removed at exit), or <stack_root>/AgentVault itself for "tree" and "export"

Standard library, git and tar. No fallback: a pin no repository here holds is refused, never read from a working tree.
"""
from __future__ import annotations

import atexit
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import json
import linecache
import os
import re
import shutil
import subprocess
import sys
import tempfile

TOP = "agentvault_registry"
SRC_REL = "agentvault_registry/src"
PKG_REL = f"{SRC_REL}/{TOP}"
PROVISIONER = f"{TOP}.services.frame_test_provisioner"
# the console's built assets and sources: 338 MB of the package's 363 at V0678's pin, and nothing a host script loads
EXCLUDE = (f"{PKG_REL}/static",)
HOST_REPOSITORY = "/opt/theprotocol/stack/Agentvault2/AgentVault"
REVISION_LABEL = "org.opencontainers.image.revision"
_SHA = re.compile(r"^[0-9a-f]{40}$")


class PinError(RuntimeError):
    """The pinned AgentVault code cannot be read; nothing may fall back to a working tree."""


def _git(cwd, *args) -> tuple[int, str]:
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    return r.returncode, r.stdout


def pinned_commit(stack_root) -> tuple[str, str | None]:
    root = os.path.realpath(str(stack_root))
    rc, top = _git(root, "rev-parse", "--show-toplevel")
    if rc != 0 or os.path.realpath(top.strip()) != root:
        return "export", None
    rc, out = _git(root, "ls-tree", "HEAD", "AgentVault")
    parts = out.split()
    if rc != 0 or len(parts) < 3:
        raise PinError(f"{root}: its HEAD has no AgentVault entry")
    return ("commit", parts[2]) if parts[1] == "commit" else ("tree", None)


def image_labels(image: str) -> dict:
    r = subprocess.run(["docker", "image", "inspect", image, "--format", "{{json .Config.Labels}}"], capture_output=True, text=True)
    if r.returncode != 0:
        return {}
    try:
        return json.loads(r.stdout or "null") or {}
    except ValueError:
        return {}


def image_revision(image) -> str | None:
    """The full commit id in the image's revision label (the release images carry the AgentVault commit they were built
    from); None for no image, no docker, no label or a label that is not a full commit id."""
    if not image:
        return None
    try:
        rev = str(image_labels(image).get(REVISION_LABEL) or "").strip().lower()
    except OSError:          # no docker binary
        return None
    return rev if _SHA.match(rev) else None


def repository_with(sha: str, stack_root, repository=None) -> str:
    """$AGENTVAULT_REPO, <stack_root>/AgentVault, then the host's, in that order: the first git repository holding the
    commit. A stack worktree carries no AgentVault content; every worktree of the host's repository shares its objects."""
    seen = []
    for cand in (repository, os.environ.get("AGENTVAULT_REPO"), os.path.join(str(stack_root), "AgentVault"), HOST_REPOSITORY):
        if not cand or cand in seen:
            continue
        seen.append(cand)
        if _git(cand, "cat-file", "-e", f"{sha}^{{commit}}")[0] == 0:
            return cand
    raise PinError(f"the stack pins AgentVault {sha[:12]}, which none of {', '.join(seen)} holds: fetch it there")


def export(repository: str, sha: str, paths=(PKG_REL,), exclude=EXCLUDE) -> str:
    """`git archive` of the commit's paths into a private directory (0700), removed when the process exits."""
    d = tempfile.mkdtemp(prefix=f"agentvault-{sha[:12]}-")
    atexit.register(shutil.rmtree, d, True)
    spec = list(paths) + [f":(exclude){x}" for x in exclude]
    arc = subprocess.Popen(["git", "-C", repository, "archive", "--format=tar", sha, "--", *spec],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    untar = subprocess.run(["tar", "-x", "-C", d], stdin=arc.stdout, capture_output=True)
    arc.stdout.close()
    err = arc.stderr.read().decode(errors="replace")
    if arc.wait() != 0 or untar.returncode != 0:
        raise PinError(f"git archive {sha[:12]} from {repository}: {(err or untar.stderr.decode(errors='replace')).strip()[:300]}")
    for p in paths:
        if not os.path.exists(os.path.join(d, p)):
            raise PinError(f"AgentVault {sha[:12]} has no {p}")
    return d


def source_root(stack_root, repository=None, paths=(PKG_REL,), commit=None) -> str:
    kind, sha = pinned_commit(stack_root)
    sha = commit or sha
    if kind != "commit":
        root = os.path.join(str(stack_root), "AgentVault")
        for rel in paths:
            if not os.path.isdir(os.path.join(root, rel)):
                raise PinError(f"{root} holds no {rel} (a {kind} without that source)")
        return root
    return export(repository_with(sha, stack_root, repository), sha, paths=paths)


class DirSource:
    """A tree on disk: a kit export's AgentVault/ (it IS the release's tree) or a stack whose AgentVault is a directory."""

    def __init__(self, root: str):
        self.root = str(root)
        self.key = os.path.realpath(self.root)

    def is_dir(self, rel: str) -> bool:
        return os.path.isdir(os.path.join(self.root, rel))

    def text(self, rel: str):
        p = os.path.join(self.root, rel)
        if not os.path.isfile(p):
            return None
        with open(p, encoding="utf-8") as fh:
            return fh.read()

    def label(self, rel: str) -> str:
        return os.path.join(self.root, rel)


class CommitSource:
    """A commit's objects in a repository: read with git, nothing is checked out or written."""

    def __init__(self, repository: str, sha: str):
        self.repository, self.sha = str(repository), sha
        self.key = f"{os.path.realpath(self.repository)}@{sha}"

    def is_dir(self, rel: str) -> bool:
        rc, out = _git(self.repository, "cat-file", "-t", f"{self.sha}:{rel}")
        return rc == 0 and out.strip() == "tree"

    def text(self, rel: str):
        r = subprocess.run(["git", "-C", self.repository, "cat-file", "blob", f"{self.sha}:{rel}"], capture_output=True)
        return r.stdout.decode("utf-8") if r.returncode == 0 else None

    def label(self, rel: str) -> str:
        return f"{self.repository}@{self.sha[:12]}/{rel}"


def code_source(stack_root, repository=None, commit=None):
    kind, sha = pinned_commit(stack_root)
    if kind != "commit":
        root = os.path.join(str(stack_root), "AgentVault")
        if not os.path.isdir(os.path.join(root, PKG_REL)):
            raise PinError(f"{root} holds no {PKG_REL} (a {kind} without the registry's source)")
        return DirSource(root)
    sha = commit or sha
    src = CommitSource(repository_with(sha, stack_root, repository), sha)
    if not src.is_dir(PKG_REL):
        raise PinError(f"AgentVault {sha[:12]} has no {PKG_REL}")
    return src


def read_file(stack_root, rel: str, repository=None, commit=None) -> str:
    text = code_source(stack_root, repository, commit).text(rel)
    if text is None:
        raise PinError(f"AgentVault {(commit or pinned_commit(stack_root)[1] or 'tree')[:12]} has no {rel}")
    return text


class _Loader(importlib.abc.Loader):
    def __init__(self, text: str, origin: str):
        self.text, self.origin = text, origin

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        linecache.cache[self.origin] = (len(self.text), None, self.text.splitlines(True), self.origin)   # tracebacks show the lines
        exec(compile(self.text, self.origin, "exec"), module.__dict__)


class _Finder(importlib.abc.MetaPathFinder):
    """Answers every name under agentvault_registry from one source, and only from it: a package is a namespace (its
    __init__ never runs), a module the source's text, and a name the source lacks is not found (never another tree's)."""

    def __init__(self, source):
        self.source = source

    def find_spec(self, fullname, path=None, target=None):
        if fullname != TOP and not fullname.startswith(TOP + "."):
            return None
        rel = f"{SRC_REL}/{fullname.replace('.', '/')}"
        if self.source.is_dir(rel):
            spec = importlib.machinery.ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = [self.source.label(rel)]
            return spec
        text = self.source.text(rel + ".py")
        if text is None:
            raise ModuleNotFoundError(f"No module named {fullname!r} in {self.source.key}", name=fullname)
        origin = self.source.label(rel + ".py")
        spec = importlib.util.spec_from_loader(fullname, _Loader(text, origin), origin=origin)
        spec.has_location = True
        return spec


def load(source, dotted: str = PROVISIONER):
    """The module `dotted` from `source` (a DirSource, a CommitSource, or a directory path), executed afresh on every call
    as the by-file load did (the provisioner reads its port defaults from the environment at import); the modules it
    imports load once. One tree per process: a second one is refused, because its modules would mix with the first's."""
    if isinstance(source, (str, os.PathLike)):
        source = DirSource(str(source))
    have = sys.modules.get(TOP)
    if have is not None:
        was = getattr(have, "__agentvault_source__", None)
        if was != source.key:
            raise PinError(f"{TOP} is already loaded from {was or getattr(have, '__path__', None)}, not {source.key}")
    else:
        sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, _Finder)]
        sys.meta_path.insert(0, _Finder(source))
        importlib.import_module(TOP).__agentvault_source__ = source.key
    sys.modules.pop(dotted, None)
    return importlib.import_module(dotted)


if __name__ == "__main__":     # python3 -I pinned_agentvault.py [STACK_ROOT]: what a driver here would load
    stack = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    kind, sha = pinned_commit(stack)
    print(f"{stack}: {kind}" + (f" {sha} from {repository_with(sha, stack)}" if sha else f" ({os.path.join(stack, 'AgentVault')})"))
