"""74-DH1 (session-release, 2026-11-23): the container-health generator reads every container in ONE docker inspect.

Measured on the host: 482 containers x one `docker inspect` each (about 0.03 s) is 15 to 25 s, past the unit's TimeoutStartSec=20 at load 30; 64 runs were killed in 40 minutes and
docker_health.prom went stale at 11:07Z. The batched run read 482 in 0.7 s. The rules pinned here (each answered wrongly once by the CONTROL, the pre-DH1 script kept as a fixture):
  1. the number of docker calls does not grow with the fleet (a per-container loop FAILS this: the control makes 301 calls for 300 containers)
  2. the output is the SAME as the old script's, as a set of lines, on a fleet with every health value, restart counts, an exited container on policy "no" (a recorded stop: not
     reported) and one on unless-stopped (an unrecorded stop: reported)
  3. a container that vanishes between the list and the inspect does not fail the run (docker inspect exits 1 but prints the others)
  4. an inspect that returns NOTHING for a non-empty list fails the run and the last good file stays (an empty file is never written over a good one), no temp file left
  5. an empty fleet writes the headers only; a failed `docker ps` fails the run and the last good file stays
"""
import os
import pathlib
import subprocess

import pytest

HERE = pathlib.Path(__file__).resolve().parent
NEW = HERE.parents[2] / "monitoring" / "scripts" / "docker-health-textfile.sh"
OLD = HERE / "fixtures" / "docker-health-textfile.v0673-per-container.sh"


def shim(tmp_path, rows, inspect_exit=0, drop=(), ps_exit=0, inspect_prints=True):
    """A fake docker that answers BOTH call shapes: the old one (`inspect NAME --format F`: four fields) and the new batch (`inspect ID ID ... --format F`: the name first,
    with docker's leading slash). Every call is appended to calls.log. `drop` names containers that have vanished: not printed, and the exit is `inspect_exit`."""
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    rf = bin_dir / "rows.txt"
    rf.write_text("".join(f"{n}|{h}|{r}|{s}|{p}\n" for n, (h, r, s, p) in rows.items()))
    calls = tmp_path / "calls.log"
    (bin_dir / "docker").write_text(
        "#!/bin/sh\n"
        f'ROWS="{rf}"; echo "$1" >> "{calls}"\n'
        f'if [ "$1" = "ps" ]; then [ {ps_exit} -ne 0 ] && exit {ps_exit}; while IFS="|" read -r n h r s p; do [ -n "$n" ] && echo "$n"; done < "$ROWS"; exit 0; fi\n'
        'if [ "$1" = "inspect" ]; then\n'
        '  shift; fmt=""; ids=""\n'
        '  while [ $# -gt 0 ]; do if [ "$1" = "--format" ]; then fmt="$2"; shift 2; else ids="$ids $1"; shift; fi; done\n'
        f'  [ "{int(inspect_prints)}" = "0" ] && exit {inspect_exit}\n'
        '  for id in $ids; do\n'
        f'    case " {" ".join(drop)} " in *" $id "*) continue ;; esac\n'
        '    while IFS="|" read -r n h r s p; do\n'
        '      if [ "$n" = "$id" ]; then\n'
        '        case "$fmt" in *"{{.Name}}"*) printf "/%s|%s|%s|%s|%s\\n" "$n" "$h" "$r" "$s" "$p" ;; *) printf "%s|%s|%s|%s\\n" "$h" "$r" "$s" "$p" ;; esac\n'
        '      fi\n'
        '    done < "$ROWS"\n'
        '  done\n'
        f'  exit {inspect_exit}\n'
        'fi\n'
        'exit 1\n')
    (bin_dir / "docker").chmod(0o755)
    return dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}"), calls


def run(script, tmp_path, env, name):
    out = tmp_path / name; out.mkdir()
    r = subprocess.run(["bash", str(script)], env=dict(env, OUTDIR=str(out)), capture_output=True, text=True, timeout=120)
    return r, out


FLEET = {
    "eu-registry": ("healthy", 0, "running", "unless-stopped"),
    "eu-teg": ("unhealthy", 3, "running", "unless-stopped"),
    "sbx-warming": ("starting", 0, "running", "always"),
    "tool-no-healthcheck": ("none", 1, "running", "no"),
    "retired-on-purpose": ("none", 0, "exited", "no"),
    "stopped-unrecorded": ("none", 2, "exited", "unless-stopped"),
}


def lines(out): return set((out / "docker_health.prom").read_text().splitlines())


def test_the_docker_calls_do_not_grow_with_the_fleet_and_the_control_loop_does(tmp_path):
    big = {f"c{i:03d}": ("healthy", 0, "running", "unless-stopped") for i in range(300)}
    env, calls = shim(tmp_path, big)
    r, out = run(NEW, tmp_path, env, "new"); assert r.returncode == 0, r.stderr
    n_new = len(calls.read_text().split()); calls.write_text("")
    r2, out2 = run(OLD, tmp_path, env, "old"); assert r2.returncode == 0, r2.stderr
    n_old = len(calls.read_text().split())
    assert n_new <= 2, f"{n_new} docker calls for 300 containers: a per-container loop is back"
    assert n_old >= 300, f"the control made {n_old} calls: the guard could not fail"


def test_the_output_equals_the_old_scripts_as_a_set_of_lines(tmp_path):
    env, _ = shim(tmp_path, FLEET)
    rn, new = run(NEW, tmp_path, env, "new"); ro, old = run(OLD, tmp_path, env, "old")
    assert rn.returncode == 0 and ro.returncode == 0, (rn.stderr, ro.stderr)
    assert lines(new) == lines(old)
    text = "\n".join(sorted(lines(new)))
    assert 'docker_container_health{name="eu-teg",state="running"} 0' in text and 'docker_container_restart_count{name="eu-teg"} 3' in text
    assert 'name="retired-on-purpose"' not in text, "a recorded stop (policy no) must not be reported"
    assert 'docker_container_health{name="stopped-unrecorded",state="exited"} -2' in text, "an unrecorded stop must stay visible"
    assert 'docker_container_health{name="sbx-warming",state="running"} -1' in text


def test_a_container_that_vanishes_between_the_list_and_the_inspect_does_not_fail_the_run(tmp_path):
    env, _ = shim(tmp_path, FLEET, inspect_exit=1, drop=("eu-teg",))
    r, out = run(NEW, tmp_path, env, "new")
    assert r.returncode == 0, r.stderr                       # inspect exited 1, but it printed the others: stdout is read whatever the exit code
    text = (out / "docker_health.prom").read_text()
    assert 'name="eu-registry"' in text and 'name="eu-teg"' not in text


def test_an_inspect_that_returns_nothing_keeps_the_last_good_file_and_leaves_no_temp_file(tmp_path):
    env, _ = shim(tmp_path, FLEET, inspect_exit=1, inspect_prints=False)
    out = tmp_path / "textfile"; out.mkdir(); (out / "docker_health.prom").write_text("the last good file\n")
    r = subprocess.run(["bash", str(NEW)], env=dict(env, OUTDIR=str(out)), capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "returned nothing" in r.stderr
    assert (out / "docker_health.prom").read_text() == "the last good file\n"
    assert sorted(p.name for p in out.iterdir()) == ["docker_health.prom"]


def test_a_failed_docker_ps_keeps_the_last_good_file_and_an_empty_fleet_writes_the_headers_only(tmp_path):
    env, _ = shim(tmp_path, FLEET, ps_exit=1)
    out = tmp_path / "textfile"; out.mkdir(); (out / "docker_health.prom").write_text("the last good file\n")
    r = subprocess.run(["bash", str(NEW)], env=dict(env, OUTDIR=str(out)), capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and (out / "docker_health.prom").read_text() == "the last good file\n"
    env2, _ = shim(tmp_path / "empty", {}) if (tmp_path / "empty").mkdir() is None else (None, None)
    r2, out2 = run(NEW, tmp_path, env2, "empty_run")
    text = (out2 / "docker_health.prom").read_text()
    assert r2.returncode == 0 and text.count("# TYPE") == 2 and "docker_container_health{" not in text
