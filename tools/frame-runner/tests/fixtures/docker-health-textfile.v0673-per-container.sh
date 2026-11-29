#!/usr/bin/env bash
# ============================================================
# Docker Healthcheck → Prometheus textfile metrics
# ------------------------------------------------------------
# §pass20 (2026-05-16) — exposes Docker HEALTHCHECK status per
# container as docker_container_health gauge for node-exporter
# textfile collector. Closes the gap surfaced by the 4-week
# silent SPIRE agent unhealthy state.
#
# Runs every 30s via systemd timer. Output:
#   /var/lib/node_exporter/textfile_collector/docker_health.prom
#
# Metrics:
#   docker_container_health{name,state} — 1 healthy / 0 unhealthy
#                                          / -1 starting / -2 none
#   docker_container_restart_count{name} — restart counter
# ============================================================
set -euo pipefail

# V0660 (j): the default is the collector's real home; a test overrides it so the convention this script
# carries (a stopped container on restart policy "no" is a RECORDED stop and not unhealthy) can be proven
# both ways instead of trusted.
OUTDIR="${OUTDIR:-/var/lib/node_exporter/textfile_collector}"
OUT="$OUTDIR/docker_health.prom"
TMP="$OUT.$$"
# V0666: a run that fails under set -e exits before its mv; the temp file goes whatever happens (100,562 were left, 4.3 GB)
trap 'rm -f "$TMP"' EXIT
mkdir -p "$OUTDIR"

{
  echo "# HELP docker_container_health Docker HEALTHCHECK status (1=healthy, 0=unhealthy, -1=starting, -2=none)"
  echo "# TYPE docker_container_health gauge"
  echo "# HELP docker_container_restart_count Restart counter (cumulative since container creation)"
  echo "# TYPE docker_container_restart_count counter"

  docker ps -a --format '{{.Names}}' | while read -r name; do
    [[ -z "$name" ]] && continue
    info=$(docker inspect "$name" \
      --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}|{{.RestartCount}}|{{.State.Status}}|{{.HostConfig.RestartPolicy.Name}}' \
      2>/dev/null || echo 'unknown|0|unknown')
    health=$(echo "$info" | cut -d'|' -f1)
    restarts=$(echo "$info" | cut -d'|' -f2)
    state=$(echo "$info" | cut -d'|' -f3)
    policy=$(echo "$info" | cut -d'|' -f4)
    # §LEGACYSTOP 2026-09-25: a container that is not running AND carries restart policy "no" was retired on
    # purpose (restart=no is the recorded decision); it is not unhealthy, so it is not reported. An exited
    # container still on unless-stopped/always keeps alerting: an unrecorded stop must stay visible (§CANARYFIX).
    if [[ "$state" != "running" && "$policy" == "no" ]]; then continue; fi
    case "$health" in
      healthy)   val=1 ;;
      unhealthy) val=0 ;;
      starting)  val=-1 ;;
      *)         val=-2 ;;
    esac
    printf 'docker_container_health{name="%s",state="%s"} %s\n' "$name" "$state" "$val"
    printf 'docker_container_restart_count{name="%s"} %s\n' "$name" "$restarts"
  done
} > "$TMP" && mv "$TMP" "$OUT"
