# Reusable observability-agent

Deploy this chart as an independent HelmRelease. It contains independently selectable Node Exporter, kube-state-metrics, process exporter, Blackbox Exporter, vmagent and Vector components; it does not deploy an Observability server. Cluster identity, endpoints and activation policy belong in GitOps values.

## Components and compatibility

| Values | Default | Role |
| --- | --- | --- |
| `nodeExporter.enabled` | true | Existing per-node exporter; `hostMetrics`/`hostNetwork` default false preserve the old container-only profile |
| `kubeStateMetrics.enabled` | false | One metadata collector with dedicated list/watch ServiceAccount |
| `processExporter.enabled` | false | One non-root host-process exporter per Linux node |
| `blackboxExporter.enabled` | false | Optional independent Blackbox probe Deployment; retained because dashboards require `probe_ssl_earliest_cert_expiry` (not emitted natively by OTel `httpcheckreceiver` in Prometheus `probe_*` schema) |
| `vmagent.enabled` | false | Scrapes explicit targets and remote-writes over verified HTTPS using an existing Secret |
| `otelCollector.enabled` | false | Isolated OTel Collector Lite Deployment (`NO` `hostNetwork`, `NO` `/host/proc`/`/host/sys`/`/host/root`), `memory_limiter` first in every pipeline, `file_storage` compaction, non-root `10001` |
| `vector.enabled`, `vector.mode` | true, console | Legacy local Node scrape→console; relay is explicitly configured and never a silent default |

Blackbox and vmagent belong to this agent HelmRelease; do not create parallel hand-managed Deployments. Enable them per environment with immutable image digests and explicit scrape/module values. vmagent requires a bounded ephemeral write buffer plus a pre-created credential Secret; the chart never creates credentials and has no TLS verification bypass. Probe targets and remote-write identity live in environment GitOps values, while the central observability server remains a separate release.

For a host Kubernetes profile enable Node `hostMetrics`, review/enable its `hostNetwork`, enable KSM/process, and disable console Vector when an existing server already scrapes those sources. The KSM/process defaults remain off in the parent Open Platform umbrella. Agent chart 1.2.1 is independently versioned; umbrella chart and its local dependency are versioned together to avoid overwriting immutable existing packages.

### Security and signal scope

All containers run non-root with dropped capabilities, no privilege escalation and read-only root filesystems. KSM alone receives a Kubernetes API token; its dedicated RBAC only allows list/watch on the reviewed nodes/namespaces/pods/services/PV/PVC/apps resources. Secrets and ConfigMaps are neither collected nor authorized. The collector is a service identity, not the independent audit identity.

Node host metrics require explicit read-only `/proc`, `/sys` and `/` mounts, with HostToContainer propagation for root filesystem mount statistics. Accurate host network counters require the separately explicit hostNetwork exception. Node never uses hostPID or a runtime socket. `listenOnNodeIP=true` binds only the Downward API host IP; otherwise `listenAddress` is configurable. With hostNetwork the metrics port is exposed on the node network and namespace NetworkPolicy may not constrain it. Verify the actual listener, node exposure and approved collector path; this chart never changes cloud or host firewalls. Before activation, check for an existing host exporter/Vector owner and listening port conflicts; choose one canonical producer/scrape path instead of starting duplicates. The legacy no-host-mount profile must not be called full host telemetry.

Process exporter only mounts `/proc` read-only and does not use hostPID/hostNetwork/privileged/root or API access. Group labels use `Comm`, not argv/environment/capture groups. smaps/threads/children are disabled. Host hidepid, ownership and LSM may restrict data: upstream explicitly states unreadable I/O becomes zero. The default non-root scrape policy therefore drops ownership-sensitive I/O/fd series and retains `namedprocess_scrape_errors`, `namedprocess_scrape_partial_errors` and `namedprocess_scrape_procread_errors`. A healthy HTTP endpoint is not proof that every host process is visible. Do not fix visibility by changing permissions or adding root. NetworkPolicy only enforces isolation when supported by the CNI; the process default permits same-namespace scrape and no egress, with a narrower collector selector available.

These hostPath/hostNetwork exceptions require namespace admission review; this chart does not weaken Pod Security admission or change host permissions. Run a real identity/read/denial check separately; template assertions do not establish production least privilege.

## Local server scrape contract

Use one existing collector/server to scrape KSM, Node/process Pod endpoints, and kubelet `/metrics` + `/metrics/cadvisor`. Every scrape must label `cluster`, `environment`, `node` (where applicable) and preserve namespace/pod/container dimensions. Node/process `instance` should be the real Kubernetes node name, not the exporter Pod IP. Set Node `nodename` to that same node name for the existing Node dashboard. KSM exposes metadata; cAdvisor provides container CPU/memory/network/filesystem and kubelet provides volume signals. No recording rules are required by the accompanying StarsL K8s dashboard. Node/process metrics need separate checks against their existing dashboards.

Direct kubelet scrape uses the collector ServiceAccount token and verified CA, never API proxy or an insecure TLS fallback. Kubelet serving-certificate/IP SAN trust must be proven on the real cluster. If it fails, repair that trust through the owning path rather than turning off verification.

## Optional cross-cluster Vector relay

Set `vector.mode=relay` and explicitly supply `vector.relay.*`. One relay Deployment reads the existing source VictoriaMetrics `/federate`, scoped by **exact** source cluster/environment and a metric-name allowlist, with `honor_labels=true`. This is a 30-second real-time resampling of already collected latest metrics, not per-sample forwarding or historical replay. It does not scrape exporters a second time.

The source request has bounded `max_lookback` and a filter rejects old/future timestamps and foreign identities before `prometheus_remote_write`. Source timestamps, `instance` and resource labels remain unchanged. The filter runs before buffering; delayed delivery retains original timestamps and must not be interpreted as fresh on the remote backend. Remote freshness must be queried by sample timestamp, not receive time or relay process health. Source stoppage and 30-minute continuity remain deployment acceptance tests.

Remote URL must be explicit HTTPS without credentials. Bearer/basic auth is injected with SecretKeyRef (`existingSecret` and configurable key names), with certificate/hostname verification always on and optional CA Secret. Source credentials are not supported in URLs; add a reviewed source-auth adapter separately if needed. Runtime credentials must come from the authorized Vault path; no Secret values are supplied by this chart.

Reject same source/remote authority and declared source aliases. `distinctBackendAcknowledged=true` is also required after independent verification of DNS aliases and actual backend identity; string checks cannot prove two hostnames address different stores. Do not relay a source that already includes the remote cluster, or write into the source backend. Remote target is not configured in the supplied cluster profile, so relay remains off. Memory buffering is bounded and is not a durable lossless queue.

## Verification

```sh
helm lint oci/charts/open-platform/charts/observability-agent
python3 .github/tests/test_observability_agent_chart.py
OBS_AGENT_RUNTIME_TESTS=1 python3 .github/tests/test_observability_agent_chart.py
```

The explicit runtime option uses the pinned Vector 0.41.1 image in an isolated non-root Docker container to validate the rendered config and test fresh/stale/foreign-cluster events. It is not target-cluster acceptance. Before rollout, prove one expected Node/process exporter per node, KSM list/watch without Secrets/ConfigMaps access, fresh `kube_node_info`, `node_uname_info`, `namedprocess_namegroup_num_procs` and container metrics, relevant error counters, and no duplicate series. For an existing process dashboard, check `namedprocess_namegroup_cpu_seconds_total`/`instance` independently of the K8s dashboard.

Upgrade/recovery: publish a reviewed new chart version, verify package/source and registry digest, pin the standalone HelmRelease, activate the expected scope, then verify source/data/denial and continuity. Roll back that release and its scrape config to previous immutable refs; keep backend data. Do not delete volumes, change DNS, transfer writers or rebuild the cluster.

Upstream references: [kube-state-metrics](https://github.com/kubernetes/kube-state-metrics), [Node Exporter](https://github.com/prometheus/node_exporter), [process-exporter v0.8.7 permissions](https://github.com/ncabatoff/process-exporter/blob/v0.8.7/README.md), [Vector 0.41.1 Prometheus parser](https://github.com/vectordotdev/vector/blob/v0.41.1/src/sources/prometheus/parser.rs), [Vector scrape](https://vector.dev/docs/reference/configuration/sources/prometheus_scrape/), [VictoriaMetrics federation](https://docs.victoriametrics.com/victoriametrics/#federation).


## Process health probe convergence (agent 1.1.1)

The pinned process-exporter 0.8.7 serves a fixed HTML landing page at `/`; `/metrics` invokes synchronous host-process collection. Probing `/metrics` with Kubernetes' implicit one-second timeout can restart an otherwise working low-CPU/non-root exporter. Production status-only evidence showed landing `/` at 0.002775 seconds and `/metrics` at 1.045892 seconds on the same Pod, matching that failure mechanism. An occasional Ready state is not stable recovery evidence.

`processExporter.probes.{startup,readiness,liveness}` select `mode: http` (documented landing `/`) or `mode: tcp`, with explicit initial delay, period, timeout and failure threshold. HTTP collection paths are rejected. Startup defaults to a 300-second budget (60 attempts, 5-second period, 3-second timeout), readiness uses 10 seconds/2-second timeout and liveness uses 20 seconds/3-second timeout/5 failures. This removes repeated health-triggered collection and permits startup convergence without changing CPU, host permissions, runtime identity or exporter image.

Landing/TCP health only proves that the process serves requests/listens; it does **not** prove metrics correctness or full host visibility. Independently measure real scrape duration, error counters, sample coverage/freshness and restart stability before activating server collection. Do not infer that a passing lightweight probe has repaired missing process metrics. No default scrape timeout is changed without target measurement.

## 2C4G convergence profile (`agent 1.3.0`)

Use `values-2c4g.yaml` as the reference profile for memory-constrained 2C4G nodes (total requests `60m / 136Mi`, limits `480m / 288Mi`):

- **Co-located Node DaemonSet**: set `processExporter.coLocateWithNodeExporter: true` to run `node-exporter` (`:9100`) and `process-exporter` (`:9256`, port name `process-metrics`) inside one Pod sharing a single read-only `/host/proc` mount while preserving independent probes and resources. `process-service.yaml` automatically switches its selector and `targetPort`. Base default remains `false` so existing releases do not replace separate DaemonSets unexpectedly.
- **Collector & process whitelists**: `nodeExporter.collectors.disableDefaults: true` enables only the 12 dashboard-required collectors (`cpu, meminfo, loadavg, filesystem, diskstats, netdev, netclass, netstat, sockstat, stat, filefd, uname`). `processExporter` defaults to `--threads=false --recheck=false` and a strict 13-group whitelist matching `prod-k3s-v6` workloads (no `.+` wildcard). `kubeStateMetrics.collectors` defaults to the 7 dashboard-required resources (`nodes, namespaces, pods, deployments, daemonsets, statefulsets, services`).
- **Go runtime tuning**: `GOMEMLIMIT` and `GOGC=50` are configurable via `<component>.env` on `nodeExporter` (`32MiB`), `processExporter` (`20MiB`), `kubeStateMetrics` (`32MiB`), `blackboxExporter` (`24MiB`), and `otelCollector` (`80MiB`).
- **Isolated `otelCollector`**: runs as a separate non-root (`10001`) `Recreate` Deployment with no host mounts or `hostNetwork`, `memory_limiter` (`limit_mib: 88`, `spike_limit_mib: 24`) first in every pipeline, `file_storage` compaction (`rebound_needed_threshold_mib: 64`, `rebound_trigger_threshold_mib: 128`, `max_transaction_size: 65536`), bounded `sending_queue` (`queue_size: 256`, `num_consumers: 2`), and parameterized `cadvisor` (`nodeIP`/`nodeHost`, never hardcoded). Pin `otelCollector.image.digest` after GHCR publish; roll back by overriding `repository` to `otel/opentelemetry-collector-contrib` (`0.114.0`).
- **Optional `blackboxExporter`**: retained as an independent optional Deployment (`enabled: false` in `values-2c4g.yaml`) because `source-grafana-general-0.yaml` queries `probe_ssl_earliest_cert_expiry`.
- **24-hour acceptance**: follow `docs/obs-agent-2c4g-24h-acceptance.md`.
