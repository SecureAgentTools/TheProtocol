"""95-KF2: no default name of ours can be answered by Docker Hub. Docker reads a name without a host (theprotocol/registry) as
Docker Hub's, where anybody may hold it. What is built here carries a name that is only local; what is published, its address."""
import importlib.util
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
DIST = ROOT / "scripts" / "distribution"
SIX = "registry|teg-layer|event-store|auditor|directory|cert-writer"
# one of our six under a namespace without a host in front of it
BARE = re.compile(rf"(?<![\w./@])(?:theprotocol|agentvault2)/(?:{SIX}|\{{(?:n|name|registry)\b|\$|<name>|\*)")
SHIPPED = [*DIST.rglob("*"), *(ROOT / "scripts" / "frame_kit").rglob("*"), *(ROOT / "scripts" / "hetzner_demo").rglob("*"),
           *(ROOT / "templates").rglob("*"), *(ROOT / "tools").rglob("*")]


def host_of(ref):
    """The host Docker asks for this name: its own rule (the first part, when it has a dot or a colon or is localhost)."""
    first, slash, _rest = ref.partition("/")
    return first if slash and ("." in first or ":" in first or first == "localhost") else "docker.io"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_95kf2", DIST / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def compose_defaults(text):
    """Each image line as it reads when nothing is set."""
    for ref in re.findall(r"^\s*image:\s*(\S+)", text, re.M):
        while (m := re.search(r"\$\{\w+(?::-([^${}]*))?[^${}]*\}", ref)):
            ref = ref[:m.start()] + (m.group(1) or "") + ref[m.end():]
        yield ref


def test_dockers_rule_is_read_as_docker_reads_it():
    assert host_of("theprotocol/registry:stable") == host_of("postgres:16") == "docker.io"
    assert host_of("localhost/theprotocol/registry:stable") == "localhost"
    assert host_of("images.theprotocol.cloud/theprotocol/registry:1") == "images.theprotocol.cloud"
    assert BARE.search("image: theprotocol/registry:stable") and BARE.search("${X:-theprotocol/event-store:1}")
    assert not BARE.search("localhost/theprotocol/registry") and not BARE.search("images.theprotocol.cloud/theprotocol/<name>")


def test_the_standalone_stack_runs_our_images_from_this_machine_only():
    refs = list(compose_defaults((DIST / "docker-compose.standalone.yml").read_text()))
    ours = [r for r in refs if "theprotocol" in r]
    assert len(ours) == 4 and {host_of(r) for r in ours} == {"localhost"}, refs


def test_every_compose_file_names_ours_with_a_host():
    files = [*DIST.rglob("*.yml"), *(ROOT / "templates").rglob("*.yml*")]
    for f in files:
        for ref in compose_defaults(f.read_text()):
            assert "theprotocol" not in ref or host_of(ref) != "docker.io", (f.name, ref)


def test_the_build_and_the_commands_agree_on_the_local_name():
    local = re.search(r'^REGISTRY="\$\{REGISTRY:-([^}]+)\}"$', (DIST / "build.sh").read_text(), re.M).group(1)
    assert host_of(local + "/registry:1") == "localhost"
    assert load("frame-doctor").LOCAL_IMAGES_PREFIX == local
    assert f'IMAGE_REGISTRY:-{local}}}' in (DIST / "docker-compose.standalone.yml").read_text()
    publisher = ROOT / "scripts" / "frame_kit" / "publish.py"   # ours alone: neither the public repository nor the kit carries it
    if publisher.is_file():
        assert f'BUILT_IMAGES = "{local}"' in publisher.read_text()
    assert f'else ("{local}", "dev")' in (DIST / "frame-sandbox.py").read_text()
    assert f'"--images-prefix", default="{local}"' in (DIST / "frame-runner-install.py").read_text()


def test_no_shipped_file_names_ours_without_a_host():
    found, read = [], 0
    for f in SHIPPED:
        if not f.is_file() or "tests" in f.parts or f.name.startswith("test_") or f.suffix in (".pyc", ".png", ".gz") or "node_modules" in f.parts:
            continue
        try:
            text = f.read_text()
        except UnicodeDecodeError:
            continue
        read += 1
        found += [f"{f.relative_to(ROOT)}:{n}: {line.strip()[:120]}" for n, line in enumerate(text.split("\n"), 1)
                  if BARE.search(line) and "/run/" not in line and "/lib/" not in line]
    assert read > 100 and found == []


@pytest.mark.parametrize("there", [True, False])
def test_a_missing_local_image_is_built_and_never_pulled(monkeypatch, there):
    import argparse
    fu, asked = load("frame-up"), []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    def run(argv, **_kw):
        asked.append(argv)
        r = Done()
        r.returncode = 0 if there or argv[1] != "image" else 1
        return r
    monkeypatch.setattr(fu.subprocess, "run", run)
    monkeypatch.setattr(fu, "log", lambda *_a: None)
    fu.pull_images(argparse.Namespace(images_prefix="localhost/theprotocol", version="1"))
    assert not [a for a in asked if a[1] == "pull" and "theprotocol" in a[-1]]
    fu.pull_images(argparse.Namespace(images_prefix="images.theprotocol.cloud/theprotocol", version="1"))
    assert bool([a for a in asked if a[1] == "pull" and "images.theprotocol.cloud" in a[-1]]) is not there
