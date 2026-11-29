"""V0674 74-CI1 (order gwo_347eddc0e4226518694e29e2): a CI job removes the throwaway containers it starts WITH their anonymous volumes, and a check fails the job when one is left.

Measured 2026-11-23 on this box (71-DK1's census, then the CI task logs): postgres:16-alpine declares a VOLUME, so every container made from it carries an anonymous data
volume (about 67 MB); `docker run --rm` does not save it (the removal races it) and `docker rm -f NAME` leaves it. The cut's CI step already removes the container with
`docker rm -f -v`; the 7 image-build runs of 2026-11-22 on branches that still carried the older line (`docker rm -f "$PG"`) leaked one volume EACH (7 of 7, matched to the
second by the volume's creation time and the log's "accepting connections"), the 13 on the fixed line none. Nothing in the job could have told the run that left one.

What `.forgejo/checks/job_volumes.sh` adds (sourced by a step; POSIX sh, the jobs run under busybox/dash `sh -e`):
  jv_note NAME...   records the ANONYMOUS volumes (64 hex characters: a named volume holds real data and is never touched) the containers mount
  jv_rm NAME        notes them, then `docker rm -f -v NAME`
  jv_verify         fails (status 1, naming each) when a noted volume still exists after a short wait for a daemon-side `--rm`, and removes the survivor so it is not left either

Pinned here with a scripted `docker` (a stub first on PATH, with a state directory): the removal form, the wait, the named volume kept, a survivor failing the job, the OLD removal form
(`docker rm -f` without -v) being caught by the same verify (the control: the check has teeth), and the workflow itself using the helper at both of its container sites.
RED on 8cd852d30 (origin/v0673/cut): the helper does not exist.
"""
from __future__ import annotations

import os
import pathlib
import stat
import subprocess
import textwrap

import pytest

HERE = pathlib.Path(__file__).resolve().parent


def _root() -> pathlib.Path:
    """The directory holding `.forgejo`: a checkout (<repo>/agentvault_registry/tests) or CI's staged layout (/w/tests, with the registry step staging `.forgejo` beside it:
    ci.yml does it, and a test below pins that, so this file runs in CI instead of skipping there and needing an ALLOW entry)."""
    for base in (HERE.parent.parent, HERE.parent):
        if (base / ".forgejo" / "checks" / "job_volumes.sh").exists():
            return base
    return HERE.parent.parent


REPO = _root()
HELPER = REPO / ".forgejo" / "checks" / "job_volumes.sh"
CI_YML = REPO / ".forgejo" / "workflows" / "ci.yml"

ANON_A = "a" * 64
ANON_B = "b" * 64
NAMED = "pgdata_named_volume"

STUB = textwrap.dedent("""\
    #!/bin/sh
    # a scripted docker: containers are files in $D/c (one volume name per line), volumes are files in $D/v, every call is logged
    D="$STUB_DIR"
    echo "$*" >> "$D/calls"
    case "$1 $2" in
      "volume inspect") [ -e "$D/v/$3" ]; exit $? ;;
      "volume rm") shift 2; for a in "$@"; do case "$a" in -*) ;; *) rm -f "$D/v/$a";; esac; done; exit 0 ;;
    esac
    case "$1" in
      inspect) shift; while [ "$1" = "-f" ]; do shift 2; done; [ -e "$D/c/$1" ] || exit 1; cat "$D/c/$1"; exit 0 ;;
      rm)
        shift; v=0; names=""
        for a in "$@"; do case "$a" in -*v*|--volumes) v=1;; -*) ;; *) names="$names $a";; esac; done
        for n in $names; do
          [ -e "$D/c/$n" ] || continue
          if [ "$v" = 1 ] && [ "$STUB_LEAK" != 1 ]; then while read -r vol; do [ "${#vol}" -eq 64 ] && rm -f "$D/v/$vol"; done < "$D/c/$n"; fi
          rm -f "$D/c/$n"
        done; exit 0 ;;
    esac
    exit 0
""")


@pytest.fixture
def rig(tmp_path):
    d = tmp_path / "stub"
    (d / "c").mkdir(parents=True)
    (d / "v").mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    dk = bindir / "docker"
    dk.write_text(STUB)
    dk.chmod(dk.stat().st_mode | stat.S_IEXEC)

    class Rig:
        def container(self, name, *vols):
            (d / "c" / name).write_text("".join(v + "\n" for v in vols))
            for v in vols:
                (d / "v" / v).write_text("data")

        def volumes(self):
            return sorted(p.name for p in (d / "v").iterdir())

        def calls(self):
            return (d / "calls").read_text().splitlines() if (d / "calls").exists() else []

        def run(self, script, leak=False, wait=1):
            env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "STUB_DIR": str(d), "JV_WAIT": str(wait),
                   "JV_FILE": str(tmp_path / "noted.txt"), "STUB_LEAK": "1" if leak else "0"}
            return subprocess.run(["sh", "-e", "-c", f". '{HELPER}'\n{script}"], env=env, capture_output=True, text=True, timeout=60)
    return Rig()


def test_a_container_is_removed_with_its_anonymous_volumes_and_the_check_passes(rig):
    rig.container("pg", ANON_A, ANON_B)
    r = rig.run("jv_note pg\njv_rm pg\njv_verify")
    assert r.returncode == 0, r.stdout + r.stderr
    assert rig.volumes() == [], "both anonymous volumes went with the container"
    assert any(c.startswith("rm ") and " -v " in f" {c} " and " -f " in f" {c} " for c in rig.calls()), rig.calls()


def test_a_volume_that_survives_the_removal_fails_the_job_naming_it_and_is_removed(rig):
    rig.container("pg", ANON_A)
    r = rig.run("jv_rm pg\njv_verify", leak=True)
    assert r.returncode == 1
    assert ANON_A[:12] in r.stdout + r.stderr, "the survivor is named"
    assert rig.volumes() == [], "the survivor is not left behind either"


def test_the_control_the_old_removal_form_leaves_a_volume_and_the_same_check_catches_it(rig):
    """What 7 of the 11-22 runs did: `docker rm -f NAME` with no -v. The check must fail it."""
    rig.container("pg", ANON_A)
    r = rig.run("jv_note pg\ndocker rm -f pg\njv_verify")
    assert r.returncode == 1, "a plain `docker rm -f` leaves the anonymous volume and the verify says so"
    assert ANON_A[:12] in r.stdout + r.stderr


def test_a_named_volume_is_never_noted_removed_or_failed_on(rig):
    rig.container("pg", NAMED, ANON_A)
    r = rig.run("jv_note pg\njv_rm pg\njv_verify")
    assert r.returncode == 0, r.stdout + r.stderr
    assert rig.volumes() == [NAMED], "a named volume holds real data: it is not the job's to remove"


def test_a_container_with_no_volume_passes_and_so_does_a_job_that_noted_nothing(rig):
    rig.container("tmpfs-pg")
    assert rig.run("jv_note tmpfs-pg\njv_rm tmpfs-pg\njv_verify").returncode == 0
    assert rig.run("jv_verify").returncode == 0


def test_a_container_that_is_already_gone_is_not_an_error(rig):
    r = rig.run("jv_note nothing\njv_rm nothing\njv_verify")
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_verify_waits_for_a_daemon_side_removal_before_it_fails_a_job(rig, tmp_path):
    """`--rm` has the DAEMON drop the volume a moment after the container stops: a volume that disappears inside the wait is not a leak."""
    rig.container("pg", ANON_A)
    script = f"jv_note pg\n( sleep 2; rm -f '{tmp_path}/stub/v/{ANON_A}' ) &\njv_verify"
    r = rig.run(script, leak=True, wait=10)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_state_is_cleared_by_the_verify_so_the_next_step_starts_clean(rig):
    rig.container("pg", ANON_A)
    assert rig.run("jv_note pg\njv_rm pg\njv_verify").returncode == 0
    rig.container("pg2", ANON_B)
    r = rig.run("jv_rm pg2\njv_verify")
    assert r.returncode == 0 and rig.volumes() == []


# ── the workflow uses it at both of its container sites ─────────────────────────────────────────────────────────────
def _ci():
    return CI_YML.read_text()


def test_the_workflow_sources_the_helper_and_verifies_at_both_container_sites():
    t = _ci()
    assert t.count(". .forgejo/checks/job_volumes.sh") >= 2, "the registry test container and the TEG step's Postgres both go through the helper"
    assert t.count("jv_verify") >= 2
    assert "jv_rm \"$PG\"" in t and "jv_rm \"$CID\"" in t


def test_the_throwaway_postgres_mounts_no_anonymous_volume_at_all():
    """Structural, not only cleaned up: the data directory is a tmpfs, so the image's VOLUME is never an anonymous volume."""
    t = _ci()
    block = t[t.index('PG="tegpg-'):]
    run = block[block.index("docker run -d"):][:400]
    assert "--tmpfs /var/lib/postgresql/data" in run, run
    assert "postgres:16-alpine" in run


# ── the static gate: .forgejo/checks/docker_rm_volumes.py ────────────────────────────────────────────────────────────
def _gate():
    import importlib.util
    path = REPO / ".forgejo" / "checks" / "docker_rm_volumes.py"
    spec = importlib.util.spec_from_file_location("_docker_rm_volumes_v0674", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_gate_refuses_a_removal_without_v_and_accepts_every_spelling_of_v():
    g = _gate()
    bad = 'cleanup() { docker rm -f "$PG" >/dev/null 2>&1 || true; }'
    assert g.offenders_in(bad, "x.sh") and "x.sh:1" in g.offenders_in(bad, "x.sh")[0]
    assert g.offenders_in("docker container rm -f pg", "x.sh") and g.offenders_in("docker rm pg", "x.sh")
    for ok in ('docker rm -f -v "$PG"', "docker rm -fv pg", "docker rm -vf pg", "docker rm --force --volumes pg", "docker container rm -v pg"):
        assert not g.offenders_in(ok, "x.sh"), ok


def test_the_gate_reads_code_not_comments_and_takes_an_explained_exception():
    g = _gate()
    assert not g.offenders_in("# docker rm -f pg leaves the volume", "x.sh")
    assert not g.offenders_in("docker rm -v pg  # docker rm -f is the old form", "x.sh")
    assert not g.offenders_in("docker rm -f data-less  # volumes-ok: a container from an image that declares no VOLUME", "x.sh")
    assert g.offenders_in("docker rm -f pg  # volumes-ok:", "x.sh"), "an exception that gives no reason is not one"
    assert not g.offenders_in("docker rmi image && docker network rm n && docker volume rm v", "x.sh"), "other docker removals are not container removals"


def test_the_trees_own_workflow_and_shell_files_pass_the_gate():
    g = _gate()
    files = [REPO / ".forgejo" / "workflows" / "ci.yml", REPO / ".forgejo" / "checks" / "job_volumes.sh"]
    bad = [b for f in files if f.exists() for b in g.offenders_in(f.read_text(encoding="utf-8"), f.name)]
    assert not bad, bad


def test_the_old_workflow_line_is_the_one_the_gate_exists_for():
    """The control: the line seven runs of 2026-11-22 carried, in the shape of the step that carried it."""
    g = _gate()
    old = 'cleanup() { docker rm -f "$PG" >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true; }'
    assert g.offenders_in(old, "ci.yml")


def test_the_workflow_runs_the_gate_in_the_sanity_job():
    t = _ci()
    assert "python3 .forgejo/checks/docker_rm_volumes.py" in t


def test_the_registry_test_step_stages_the_forgejo_tree_so_these_tests_run_in_ci_instead_of_skipping():
    """CI stages tests, alembic, scripts and config into /w: without `.forgejo` beside them every test above would skip there and the skip census (ALLOW) would refuse the step."""
    t = _ci()
    assert 'cp -a .forgejo "$STAGE/"' in t


# ── 74-CI2's fold-in (the lead's review of 74-CI1): a gate that reads nothing proves nothing ───────────────────────────
def _run_gate(root, *extra):
    return subprocess.run(["python3", "-I", str(REPO / ".forgejo" / "checks" / "docker_rm_volumes.py"), str(root), *extra],
                          capture_output=True, text=True, timeout=60)


def test_a_plain_export_with_no_git_is_still_read_and_a_bare_removal_in_it_fails(tmp_path):
    """The gate listed files with `git ls-files`: in an export (git archive, a staged copy) that is nothing, and it printed 'read 0 files' and exited 0."""
    wf = tmp_path / ".forgejo" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text('jobs:\n  x:\n    steps:\n      - run: |\n          docker rm -f "$PG"\n')
    r = _run_gate(tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "ci.yml:5" in r.stdout, "it names the file and the line"


def test_a_plain_export_with_only_clean_removals_passes_and_says_how_many_files_it_read(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "a.sh").write_text('docker rm -f -v "$X"\n')
    r = _run_gate(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 tracked workflow and shell files read" in r.stdout or "1 workflow and shell files read" in r.stdout


def test_a_gate_that_reads_no_file_fails_saying_so(tmp_path):
    """The 'a zero is a claim about the probe' class: nothing to read is a failure, never a pass."""
    r = _run_gate(tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "read 0 files" in r.stdout + r.stderr


def test_the_export_walk_skips_the_tests_directory_and_node_modules(tmp_path):
    for d in ("agentvault_registry/tests", "node_modules/x"):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "t.sh").write_text("docker rm -f pg\n")
    (tmp_path / "ok.sh").write_text("docker rm -fv pg\n")
    r = _run_gate(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr

