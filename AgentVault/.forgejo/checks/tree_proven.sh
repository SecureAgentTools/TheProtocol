# One proof per tree (V0677 77-F34, order gwo_56645e2c9b1c5783eb858004, PLAN_2026-11-25_FASTER_PROOFS.md step F3): the release build's
# suite in the image is a cut's proof. The build records it on this host by the git TREE it ran (the stack's scripts/suites/suite_results.py,
# /opt/theprotocol/suite-results/<tree>.build.json), and a CI run of the same tree reads that record instead of running the whole registry
# suite again. POSIX sh (the jobs run under busybox and dash). Sourced:
#
#     . .forgejo/checks/tree_proven.sh
#     if V=$(tree_proven "$(git rev-parse 'HEAD^{tree}')" "<an image with cat>"); then ...the tree is proven, V is the record's verdict...; fi
#
# The record is read through the host daemon (the job holds its socket), from a read-only bind mount of the store: a store that does not
# exist is an error, never created. Anything unexpected (no daemon, no store, no record, a verdict that proves nothing) answers 1: the
# suite runs, as before this check. Only "VERDICT: CLEAN" and "VERDICT: CLEAN AFTER RERUN (...)" prove a tree. Tests: tree_proven.test.sh.

tree_proven() {
  _tp_tree=$1
  _tp_image=$2
  case "$_tp_tree" in
    *[!0-9a-f]* | "") return 1 ;;
  esac
  [ "${#_tp_tree}" -eq 40 ] || return 1
  _tp_rec=$(docker run --rm --network none \
    --mount "type=bind,src=${SUITE_RESULTS_DIR:-/opt/theprotocol/suite-results},dst=/s,readonly" \
    --entrypoint cat "$_tp_image" "/s/${_tp_tree}.build.json" 2>/dev/null) || return 1
  _tp_v=$(printf '%s\n' "$_tp_rec" | sed -n 's/^ *"verdict": "\(.*\)",\{0,1\}$/\1/p' | head -n 1)
  _tp_t=$(printf '%s\n' "$_tp_rec" | sed -n 's/^ *"tree": "\([0-9a-f]*\)",\{0,1\}$/\1/p' | head -n 1)
  [ "$_tp_t" = "$_tp_tree" ] || return 1
  case "$_tp_v" in
    "VERDICT: CLEAN" | "VERDICT: CLEAN AFTER RERUN ("*) printf '%s\n' "$_tp_v"; return 0 ;;
  esac
  return 1
}

# One cut, one proof (V0677 77-F34 follow-up, PLAN_2026-11-25_FASTER_PROOFS.md step F3, decided at work room seq 2174): a push to a release cut branch itself
# (exactly v0NNN/cut) defers its whole registry suite to the release build, whose suite in the image is the cut's proof and is recorded by
# its tree; main, the nightly schedule and every other branch run the suite whenever no record proves their tree. cut_defers <ref name>:
# 0 for a cut branch, 1 for anything else.
cut_defers() {
  printf '%s\n' "$1" | grep -Eq '^v0[0-9]{3}/cut$'
}
