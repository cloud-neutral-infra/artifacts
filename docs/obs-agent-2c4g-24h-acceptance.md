# `observability-agent` v1.3.0 — 2C4G Node 24h Acceptance Checklist

This checklist validates the converged `observability-agent` v1.3.0 profile (`node-exporter` + co-located `process-exporter`, slimmed `kube-state-metrics`, optional `blackbox-exporter`, and isolated `otelcol-lite`) alongside the host baseline (`journald` limits + `1.5 GiB` `zstd` zram).

## Target Budget (`values-2c4g.yaml`)

| Component | Requests (CPU / Mem) | Limits (CPU / Mem) | Go Runtime Tuning |
| --- | --- | --- | --- |
| `node-exporter` (12 collectors) | `15m / 24Mi` | `100m / 48Mi` | `GOMEMLIMIT=32MiB`, `GOGC=50` |
| `process-exporter` (co-located, 13 groups) | `10m / 16Mi` | `80m / 48Mi` | `GOMEMLIMIT=20MiB`, `GOGC=50` |
| `kube-state-metrics` (7 resources) | `15m / 32Mi` | `100m / 64Mi` | `GOMEMLIMIT=32MiB`, `GOGC=50` |
| `otelcol-lite` (isolated Deployment) | `20m / 64Mi` | `200m / 128Mi` | `GOMEMLIMIT=80MiB`, `GOGC=50` |
| **Total** | **`60m / 136Mi`** | **`480m / 288Mi`** | `memory_limiter`: `88 MiB / 24 MiB` |

*(Pre-change baseline on `prod-k3s-v6`: `140m / 240Mi` requests, `650m / 544Mi` limits, actual `12m / 151Mi` without `process-exporter`.)*

---

## 1. Shell Baseline & 24h Comparison Commands

Run at **T+0 (pre-change)**, **T+1h**, **T+6h**, and **T+24h**:

```bash
# Node & Pod resource snapshot
kubectl top nodes
kubectl top pods -n observability-prod --containers

# Restart counts & readiness
kubectl get pods -n observability-prod -o wide
systemctl show k3s -p NRestarts -p ActiveState -p MemoryCurrent

# Journald disk & zram / swap state
journalctl --disk-usage
zramctl
swapon --show
free -h

# Container runtime & image/cgroup health
crictl pods --namespace observability-prod
crictl ps --namespace observability-prod
for id in $(crictl ps -q --namespace observability-prod); do
  name=$(crictl inspect "$id" | jq -r '.status.metadata.name')
  echo "=== $name ($id) ==="
  crictl stats --output json "$id" | jq -c '.stats[0] | {cpu:.cpu.usageCoreNanoSeconds.value, mem:.memory.workingSetBytes.value}'
done

# Cgroup v2 memory watermark & OOM kills across observability-prod pods
for d in /sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/*/*.scope; do
  [ -r "$d/memory.events" ] || continue
  oom=$(awk '/^oom_kill /{print $2}' "$d/memory.events")
  [ "${oom:-0}" -gt 0 ] && echo "OOM_KILL $d: $oom"
done
find /sys/fs/cgroup -maxdepth 4 -name memory.peak -exec sh -c '
  for f; do
    cur=$(cat "${f%peak}current" 2>/dev/null || echo 0)
    peak=$(cat "$f" 2>/dev/null || echo 0)
    echo "$cur $peak $f"
  done
' _ {} + | sort -rn -k2 | head -n 15
```

---

## 2. PromQL Queries (Dashboards & Central Store)

Verify against `obs-ingest` / Grafana over a `24h` range:

```promql
# 1. Working Set, RSS, and PSS per observability container
sum by (pod, container) (container_memory_working_set_bytes{namespace="observability-prod"})
sum by (pod, container) (container_memory_rss{namespace="observability-prod"})
sum by (pod, container) (namedprocess_namegroup_memory_bytes{memtype="proportionalResident"})

# 2. Go runtime GC frequency & heap pressure
rate(go_gc_cycles_total{job=~"node-exporter|process-exporter|kube-state-metrics"}[5m])
go_memstats_alloc_bytes{job=~"node-exporter|process-exporter|kube-state-metrics"}
go_memstats_heap_inuse_bytes{job=~"node-exporter|process-exporter|kube-state-metrics"}
go_memstats_sys_bytes{job=~"node-exporter|process-exporter|kube-state-metrics"}

# 3. Active series cardinality by job (confirm collector/resource slimming)
count by (job) ({job=~"node-exporter|process-exporter|kube-state-metrics|kubelet-cadvisor"})
count(node_cpu_seconds_total)
count(namedprocess_namegroup_num_procs)

# 4. OTel Collector queue & export health
otelcol_exporter_queue_size
otelcol_exporter_queue_capacity
increase(otelcol_exporter_send_failed_metric_points_total[1h])
increase(otelcol_exporter_send_failed_log_records_total[1h])
increase(otelcol_exporter_send_failed_spans_total[1h])
otelcol_processor_refused_metric_points_total

# 5. Process exporter scrape errors (non-root visibility baseline)
namedprocess_scrape_errors
namedprocess_scrape_partial_errors
namedprocess_scrape_procread_errors
```

---

## 3. Pass / Fail Criteria (T+24h)

- [ ] **Zero OOMKills** (`oom_kill == 0`) across `observability-prod` containers and `k3s.service` (`NRestarts` unchanged).
- [ ] **Zero unexpected restarts** on `observability-agent` (`node-exporter` + `process-exporter`), `observability-agent-state`, and `observability-otel-collector` over 24h.
- [ ] **`otelcol-lite` Working Set** stays under `96 MiB` steady-state (below `limit_mib: 88` soft limit + spike headroom, limit `128 MiB`).
- [ ] **`otelcol_exporter_queue_size == 0`** steady-state and `send_failed_*` does not grow continuously.
- [ ] **`journalctl --disk-usage`** stays `<= 220M` (configured `SystemMaxUse=200M`).
- [ ] **`zram0`** active (`swapon --show` shows `PRIO 100`, `zstd`), `vm.swappiness=100`, `vm.page-cluster=0`.
- [ ] **All required dashboards** (`source-grafana-general-0`, `starsl-k8s-dashboard`, `xconnect-topology-roi-dashboard`) render all `node_*`, `kube_*`, and `namedprocess_*` panels with no missing series.
- [ ] **Active series count** reduced vs pre-change baseline (only 12 `node-exporter` collectors, 7 KSM resources, 13 process groups).
- [ ] **Rollback verified**: overriding `otelCollector.image.repository` to `otel/opentelemetry-collector-contrib` (`0.114.0` digest) and setting `processExporter.coLocateWithNodeExporter: false` remain documented and valid via `helm template`.
