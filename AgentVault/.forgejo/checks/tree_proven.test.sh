#!/bin/sh
# Tests of tree_proven.sh (V0677 77-F34): a fake `docker` on PATH serves `docker run ... --mount type=bind,src=DIR,... --entrypoint cat IMG FILE`
# from DIR, so every case runs the function's real code. POSIX sh. Run: sh .forgejo/checks/tree_proven.test.sh (the sanity job does).
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/store"
cat > "$T/bin/docker" <<'EOF'
#!/bin/sh
[ "${FAKE_DOCKER_DOWN:-0}" = 1 ] && { echo "Cannot connect to the Docker daemon" >&2; exit 1; }
src=""; last=""
for a in "$@"; do
  case "$a" in type=bind,src=*) src=${a#type=bind,src=}; src=${src%%,*} ;; esac
  last=$a
done
[ -d "$src" ] || { echo "invalid mount config: bind source path does not exist: $src" >&2; exit 125; }
cat "$src/${last#/s/}"
EOF
chmod +x "$T/bin/docker"
PATH="$T/bin:$PATH"
SUITE_RESULTS_DIR="$T/store"
export PATH SUITE_RESULTS_DIR
. "$HERE/tree_proven.sh"

fails=0
check() {  # check <name> <want rc> <want stdout> <tree>
  got=$(tree_proven "$4" img); rc=$?
  if [ "$rc" = "$2" ] && [ "$got" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: rc=$rc out='$got' (want rc=$2 out='$3')"; fails=$((fails + 1)); fi
}
rec() {  # rec <tree> <verdict>: written the way suite_results.py writes it (json.dumps, indent=1)
  printf '{\n "tree": "%s",\n "kind": "build",\n "verdict": "%s",\n "at": "2026-11-25T19:00:00Z",\n "image": "0123456789ab"\n}\n' "$1" "$2" > "$T/store/$1.build.json"
}
A=1111111111111111111111111111111111111111; B=2222222222222222222222222222222222222222; C=3333333333333333333333333333333333333333
D=4444444444444444444444444444444444444444; E=5555555555555555555555555555555555555555
rec $A "VERDICT: CLEAN"
rec $B "VERDICT: CLEAN AFTER RERUN (1 file(s) failed in the whole run and passed when rerun alone: tests/test_x.py)"
rec $C "VERDICT: NOT CLEAN (failed again when rerun alone: tests/test_x.py)"
rec $D "VERDICT: CLEAN"; sed -i "s/$D/$E/" "$T/store/$D.build.json"          # a record that names another tree

check "a tree the build proved clean"             0 "VERDICT: CLEAN" $A
check "a tree the build proved after a rerun"     0 "VERDICT: CLEAN AFTER RERUN (1 file(s) failed in the whole run and passed when rerun alone: tests/test_x.py)" $B
check "a red record proves nothing"               1 "" $C
check "a record naming another tree proves nothing" 1 "" $D
check "no record: the suite runs"                 1 "" 6666666666666666666666666666666666666666
check "not a tree id"                             1 "" "../../etc/passwd"
check "a short id"                                1 "" 1111
FAKE_DOCKER_DOWN=1; export FAKE_DOCKER_DOWN
check "no daemon: the suite runs"                 1 "" $A
FAKE_DOCKER_DOWN=0; SUITE_RESULTS_DIR="$T/missing"
check "no store: the suite runs (never created)"  1 "" $A
[ ! -e "$T/missing" ] || { echo "FAIL the store was created"; fails=$((fails + 1)); }

defers() {  # defers <name> <want rc> <ref>
  cut_defers "$3"; rc=$?
  if [ "$rc" = "$2" ]; then echo "ok   $1"; else echo "FAIL $1: rc=$rc (want $2)"; fails=$((fails + 1)); fi
}
defers "a cut branch defers to the build"         0 v0677/cut
defers "a later release's cut too"                0 v0701/cut
defers "main runs"                                1 main
defers "a stack-cut style name runs"              1 v0677/stack-cut
defers "a branch inside a cut's name runs"        1 v0677/cut-fix
defers "an order branch runs"                     1 tester/77-f34
defers "an empty ref runs"                        1 ""

[ "$fails" = 0 ] && echo "tree_proven.sh: all cases pass" || { echo "tree_proven.sh: $fails case(s) failed"; exit 1; }
