"""82-CA: the standup driver loads the AgentVault code its stack tree PINS, never the working tree beside it.

The host's shared AgentVault checkout stood at V0509 from 2026-10-01 while the stack pinned later cuts, and the driver
loaded services/frame_test_provisioner.py from that working tree: every frame the runner built since then was born with
30-day x509pop certificates. Each test builds a throwaway stack whose AgentVault working tree lags its pin.
Run: python3 -m pytest -q -p no:cacheprovider scripts/hetzner_demo/test_pinned_agentvault.py
"""
import importlib.util
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = "agentvault_registry/src/agentvault_registry"
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def _load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


P = _load_file("pinned_agentvault_t", os.path.join(HERE, "pinned_agentvault.py"))


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()


def write(root, rel, text):
    p = os.path.join(str(root), rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write(text)


OLD_PROV = 'VERSION = "c1"\nDAYS = 30\n'
NEW_PROV = ('from agentvault_registry.core import first_boot as _absolute\n'
            'VERSION = "c2"\n'
            'def x509pop_cert_days():\n    return 3650, 730\n'
            'def capture():\n    from ..core import first_boot as fb\n    return fb.WHO, _absolute.WHO\n'
            'def ops():\n    from agentvault_registry.services import spire_ops_client\n    return spire_ops_client.WHO\n')


def agentvault_repo(root):
    """c1 (the stale provisioner) and c2 (the pinned one); the working tree is checked out at c1, as on the host."""
    os.makedirs(root)
    git(root, "init", "-q", "-b", "main")
    write(root, f"{PKG}/__init__.py", "")
    write(root, f"{PKG}/core/__init__.py", "")
    write(root, f"{PKG}/core/first_boot.py", 'WHO = "first_boot"\n')
    write(root, f"{PKG}/services/__init__.py", 'raise ImportError("services/__init__ needs the image\'s packages")\n')
    write(root, f"{PKG}/services/frame_test_provisioner.py", OLD_PROV)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "c1")
    c1 = git(root, "rev-parse", "HEAD")
    write(root, f"{PKG}/services/frame_test_provisioner.py", NEW_PROV)
    write(root, f"{PKG}/services/spire_ops_client.py", 'WHO = "spire_ops_client"\n')
    write(root, f"{PKG}/static/new_registry_frontend/big.txt", "x" * 1000)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "c2")
    c2 = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "--detach", c1)
    return c1, c2


def stack_pinning(stack, sha, with_agentvault=None):
    """A stack git tree whose HEAD pins AgentVault at `sha` (a gitlink)."""
    os.makedirs(stack, exist_ok=True)
    git(stack, "init", "-q", "-b", "master")
    write(stack, "README", "stack\n")
    git(stack, "add", "README")
    git(stack, "update-index", "--add", "--cacheinfo", f"160000,{sha},AgentVault")
    git(stack, "commit", "-q", "-m", "pin")
    return stack


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    monkeypatch.setattr(P, "HOST_REPOSITORY", "/nonexistent/AgentVault")
    monkeypatch.delenv("AGENTVAULT_REPO", raising=False)
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        if name.split(".")[0] == "agentvault_registry":
            del sys.modules[name]


def driver_for(stack, monkeypatch):
    monkeypatch.setenv("FRAME_REPO_ROOT", str(stack))
    drv = _load_file("standup_driver_t", os.path.join(HERE, "standup_driver.py"))
    monkeypatch.setattr(drv.pinned_agentvault, "HOST_REPOSITORY", "/nonexistent/AgentVault")   # the driver's own copy
    return drv


def test_the_driver_loads_the_pinned_provisioner_not_the_lagging_working_tree(tmp_path, monkeypatch):
    stack = tmp_path / "stack"
    c1, c2 = agentvault_repo(str(stack / "AgentVault"))
    stack_pinning(str(stack), c2)
    assert git(stack / "AgentVault", "rev-parse", "HEAD") == c1            # the working tree lags, as on the host
    prov = driver_for(stack, monkeypatch).load_provisioner()
    assert prov.VERSION == "c2"
    assert prov.x509pop_cert_days() == (3650, 730)
    assert prov.capture() == ("first_boot", "first_boot")                 # `from ..core import x` resolves
    assert prov.ops() == "spire_ops_client"                               # a services submodule, no services/__init__


def test_each_load_executes_the_provisioner_afresh_and_its_imports_once(tmp_path, monkeypatch):
    """As the by-file load did: the provisioner reads its port defaults from the environment at import, and the port
    allocator sets that environment before the load (a plan and a run in one process each see their own)."""
    stack = tmp_path / "stack"
    c1, c2 = agentvault_repo(str(stack / "AgentVault"))
    stack_pinning(str(stack), c2)
    drv = driver_for(stack, monkeypatch)
    first = drv.load_provisioner()
    boot = sys.modules["agentvault_registry.core.first_boot"]
    second = drv.load_provisioner()
    assert first is not second and first.VERSION == second.VERSION == "c2"
    assert sys.modules["agentvault_registry.core.first_boot"] is boot


def test_a_stack_worktree_without_agentvault_reads_the_pin_from_a_repository_that_holds_it(tmp_path, monkeypatch):
    c1, c2 = agentvault_repo(str(tmp_path / "repo"))
    stack = stack_pinning(str(tmp_path / "wt"), c2)                       # no AgentVault/ content at all
    monkeypatch.setenv("AGENTVAULT_REPO", str(tmp_path / "repo"))
    src = P.code_source(stack)
    assert isinstance(src, P.CommitSource) and src.sha == c2
    assert P.load(src).VERSION == "c2"
    assert P.read_file(stack, f"{PKG}/services/frame_test_provisioner.py") == NEW_PROV
    root = P.source_root(stack)                                            # the census's export of the same commit
    assert open(os.path.join(root, PKG, "services", "frame_test_provisioner.py")).read() == NEW_PROV
    assert not os.path.exists(os.path.join(root, PKG, "static"))           # the console's assets are left out


def test_a_pin_no_repository_holds_is_refused_never_read_from_the_working_tree(tmp_path):
    stack = tmp_path / "stack"
    agentvault_repo(str(stack / "AgentVault"))
    stack_pinning(str(stack), "0123456789abcdef0123456789abcdef01234567")
    with pytest.raises(P.PinError, match="fetch it"):
        P.code_source(stack)


def test_a_kit_export_reads_its_own_tree(tmp_path):
    kit = tmp_path / "kit"                                                 # no git: the export IS the pinned tree
    write(kit, f"AgentVault/{PKG}/__init__.py", "")
    write(kit, f"AgentVault/{PKG}/core/__init__.py", "")
    write(kit, f"AgentVault/{PKG}/core/first_boot.py", 'WHO = "kit"\n')
    write(kit, f"AgentVault/{PKG}/services/__init__.py", "raise ImportError('not on the host')\n")
    write(kit, f"AgentVault/{PKG}/services/frame_test_provisioner.py",
          'VERSION = "kit"\ndef capture():\n    from ..core import first_boot as fb\n    return fb.WHO\n')
    assert P.pinned_commit(kit) == ("export", None)
    src = P.code_source(kit, commit="0" * 40)                               # a kit reads its own tree, whatever an image says
    assert isinstance(src, P.DirSource) and src.root == os.path.join(str(kit), "AgentVault")
    mod = P.load(src)
    assert (mod.VERSION, mod.capture()) == ("kit", "kit")


def test_a_second_tree_in_one_process_is_refused(tmp_path):
    for name in ("a", "b"):
        write(tmp_path / name, f"AgentVault/{PKG}/__init__.py", "")
        write(tmp_path / name, f"AgentVault/{PKG}/services/__init__.py", "")
        write(tmp_path / name, f"AgentVault/{PKG}/services/frame_test_provisioner.py", f'VERSION = "{name}"\n')
    assert P.load(P.code_source(tmp_path / "a")).VERSION == "a"
    with pytest.raises(P.PinError, match="already loaded"):
        P.load(P.code_source(tmp_path / "b"))


def test_the_driver_loads_the_provisioner_of_the_image_it_deploys(tmp_path, monkeypatch, capsys):
    """The stack's pin can lag the release (V0678 while V0681 ran): the image's revision label names the release's code."""
    stack = tmp_path / "stack"
    c1, c2 = agentvault_repo(str(stack / "AgentVault"))
    stack_pinning(str(stack), c1)                                         # the pin lags
    drv = driver_for(stack, monkeypatch)
    monkeypatch.setattr(drv.pinned_agentvault, "image_revision", lambda img: c2 if img == "reg:v0681" else None)
    assert drv.load_provisioner("reg:v0681").VERSION == "c2"
    assert f"provisioner: AgentVault {c2[:12]} (the revision of reg:v0681)" in capsys.readouterr().out             # log() writes stdout


def test_an_image_without_a_revision_gets_the_stacks_pin(tmp_path, monkeypatch, capsys):
    stack = tmp_path / "stack"
    c1, c2 = agentvault_repo(str(stack / "AgentVault"))
    stack_pinning(str(stack), c1)
    drv = driver_for(stack, monkeypatch)
    monkeypatch.setattr(drv.pinned_agentvault, "image_revision", lambda img: None)
    assert drv.load_provisioner("reg:unlabeled").VERSION == "c1"
    assert "names no revision" in capsys.readouterr().out


def test_an_image_whose_revision_no_repository_holds_is_refused(tmp_path, monkeypatch, capsys):
    stack = tmp_path / "stack"
    c1, c2 = agentvault_repo(str(stack / "AgentVault"))
    stack_pinning(str(stack), c2)
    drv = driver_for(stack, monkeypatch)
    monkeypatch.setattr(drv.pinned_agentvault, "image_revision", lambda img: "f" * 40)
    with pytest.raises(SystemExit):
        drv.load_provisioner("reg:elsewhere")
    err = capsys.readouterr().err
    assert "fetch it there" in err and "(the revision of reg:elsewhere)" in err


def test_the_revision_label_must_be_a_full_commit_id(monkeypatch):
    sha = "3ccdaaf6178fec" + "0" * 26
    for labels, want in (({P.REVISION_LABEL: sha}, sha), ({P.REVISION_LABEL: sha.upper()}, sha), ({P.REVISION_LABEL: "3ccdaaf61"}, None),
                         ({P.REVISION_LABEL: "unknown"}, None), ({}, None)):
        monkeypatch.setattr(P, "image_labels", lambda img, _l=labels: _l)
        assert P.image_revision("reg:x") == want, labels
    assert P.image_revision(None) is None and P.image_revision("") is None


def test_loading_from_a_commit_writes_nothing(tmp_path, monkeypatch):
    """A --plan promises no write on the host: the commit's modules are read from its objects, nothing is exported."""
    c1, c2 = agentvault_repo(str(tmp_path / "repo"))
    stack = stack_pinning(str(tmp_path / "wt"), c2)
    monkeypatch.setenv("AGENTVAULT_REPO", str(tmp_path / "repo"))

    def refused(*a, **k):
        raise AssertionError(f"a write: {a}")
    for name in ("mkdir", "makedirs"):
        monkeypatch.setattr(os, name, refused)
    monkeypatch.setattr(P.tempfile, "mkdtemp", refused)
    prov = P.load(P.code_source(stack))
    assert (prov.VERSION, prov.capture(), prov.ops()) == ("c2", ("first_boot", "first_boot"), "spire_ops_client")
    with pytest.raises(ModuleNotFoundError):                              # a name the commit lacks is not found anywhere else
        __import__("agentvault_registry.services.not_in_this_commit")


def _cert(path, days):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-subj", "/CN=t",
                    "-days", str(days), "-keyout", path + ".key", "-out", path], check=True, capture_output=True)


class _Prov:
    @staticmethod
    def x509pop_cert_days():
        return 3650, 730


def test_the_driver_refuses_x509pop_certificates_shorter_than_its_provisioner_says(tmp_path, monkeypatch, capsys):
    drv = driver_for(tmp_path, monkeypatch)
    certs = str(tmp_path / "x509pop-certs")
    os.makedirs(certs)
    _cert(os.path.join(certs, "attestation-ca.crt"), 3650)
    _cert(os.path.join(certs, "agent-attestation.crt"), 730)
    assert "3650 and 730 days" in drv.x509pop_lifetimes(_Prov, certs)
    _cert(os.path.join(certs, "agent-attestation.crt"), 30)               # V0509's lifetime
    with pytest.raises(SystemExit):
        drv.x509pop_lifetimes(_Prov, certs)
    assert "agent-attestation.crt lives 30 days" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        drv.x509pop_lifetimes(object(), certs)                            # a provisioner without x509pop_cert_days
    assert "predates V0550" in capsys.readouterr().err
