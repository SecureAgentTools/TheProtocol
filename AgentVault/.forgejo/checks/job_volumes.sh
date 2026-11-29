# V0674 74-CI1 (order gwo_347eddc0e4226518694e29e2): a CI job removes the throwaway containers it starts WITH their anonymous volumes, and fails when one is left.
#
# Sourced by a workflow step:   . .forgejo/checks/job_volumes.sh        (POSIX sh: the jobs run under busybox/dash `sh -e`, no bashisms)
#
#   jv_note NAME...   record the ANONYMOUS volumes the named containers mount (64 hex characters: the name docker gives one; a NAMED volume holds real
#                     data and is never recorded, removed or failed on)
#   jv_rm NAME        note them, then `docker rm -f -v NAME`
#   jv_verify         fail (status 1, naming each) when a recorded volume still exists after a short wait, and remove the survivor so it is not left
#                     either; clears the record, so the next step starts clean
#
# Why. postgres:16-alpine and postgres:18.6 declare a VOLUME, so every container made from them carries an anonymous data volume. `docker run --rm` does not
# save it (the removal races it) and `docker rm -f NAME` leaves it: on 2026-11-22 seven image-build runs on branches that still had the older removal line leaked one
# volume each (about 67 MB), matched to the second by the volume's creation time and the log's "accepting connections". Nothing in those jobs said so.
#
# `--rm` has the DAEMON remove the volume a moment after the container stops, so the verify waits up to JV_WAIT seconds (default 15) for a volume to disappear
# before it calls it a leak.
JV_FILE="${JV_FILE:-/tmp/job-volumes-${GITHUB_SHA:-local}.txt}"

jv_note() {
  for _jv_c in "$@"; do
    docker inspect -f '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}}{{"\n"}}{{end}}{{end}}' "$_jv_c" 2>/dev/null \
      | { grep -E '^[0-9a-f]{64}$' || true; } >> "$JV_FILE"
  done
  return 0
}

jv_rm() {
  jv_note "$1"
  docker rm -f -v "$1" >/dev/null 2>&1 || true
}

jv_verify() {
  [ -s "$JV_FILE" ] || { rm -f "$JV_FILE"; return 0; }
  _jv_bad=0
  for _jv_v in $(sort -u "$JV_FILE"); do
    _jv_i=0
    while docker volume inspect "$_jv_v" >/dev/null 2>&1 && [ "$_jv_i" -lt "${JV_WAIT:-15}" ]; do sleep 1; _jv_i=$((_jv_i + 1)); done
    if docker volume inspect "$_jv_v" >/dev/null 2>&1; then
      echo "FATAL: this job left the anonymous volume ${_jv_v} behind (a throwaway container was removed without -v): removing it, failing the job"
      docker volume rm -f "$_jv_v" >/dev/null 2>&1 || true
      _jv_bad=1
    fi
  done
  rm -f "$JV_FILE"
  return "$_jv_bad"
}
