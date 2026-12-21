# `otelcol-lite` (OCB Minimal OpenTelemetry Collector)

Minimal OpenTelemetry Collector distribution built with the [OpenTelemetry Collector Builder (OCB)](https://github.com/open-telemetry/opentelemetry-collector/tree/v0.114.0/cmd/builder) to replace `otel/opentelemetry-collector-contrib:0.114.0` on resource-constrained 2C4G Kubernetes nodes (such as `prod-k3s-v6-ulhost`).

Image published to:

```text
ghcr.io/ai-workspace-infra/otelcol-lite:0.114.0
```

## Component Inventory (Aligned to `v0.114.0`)

All module paths and versions match the upstream `otelcol-contrib` `v0.114.0` release manifest (`providers` use the paired `v1.20.0` core confmap release).

| Category | Module | Version | Purpose |
| --- | --- | --- | --- |
| Receiver | `go.opentelemetry.io/collector/receiver/otlpreceiver` | `v0.114.0` | OTLP gRPC (`:4317`) and HTTP (`:4318`) ingestion |
| Receiver | `github.com/open-telemetry/opentelemetry-collector-contrib/receiver/prometheusreceiver` | `v0.114.0` | Scrapes Traefik, `node-exporter`, `kube-state-metrics`, kubelet cAdvisor, `postgres-exporter` |
| Processor | `go.opentelemetry.io/collector/processor/memorylimiterprocessor` | `v0.114.0` | First processor in every pipeline to cap heap spikes |
| Processor | `go.opentelemetry.io/collector/processor/batchprocessor` | `v0.114.0` | Batches telemetry before OTLP/HTTP export |
| Processor | `github.com/open-telemetry/opentelemetry-collector-contrib/processor/resourceprocessor` | `v0.114.0` | Adds cluster/environment attributes (`resource/cluster`) |
| Exporter | `go.opentelemetry.io/collector/exporter/otlphttpexporter` | `v0.114.0` | Gzip-compressed proto export to `obs-ingest` |
| Extension | `github.com/open-telemetry/opentelemetry-collector-contrib/extension/storage/filestorage` | `v0.114.0` | Persistent retry queue under `/var/lib/otelcol/queue` |
| Extension | `github.com/open-telemetry/opentelemetry-collector-contrib/extension/healthcheckextension` | `v0.114.0` | Liveness/readiness endpoint (`:13133`) |
| Extension | `github.com/open-telemetry/opentelemetry-collector-contrib/extension/basicauthextension` | `v0.114.0` | Basic auth header injection (`basicauth/obs_ingest`) |
| Provider | `go.opentelemetry.io/collector/confmap/provider/envprovider` | `v1.20.0` | Expands `${env:...}` secrets and endpoints |
| Provider | `go.opentelemetry.io/collector/confmap/provider/fileprovider` | `v1.20.0` | Loads `--config=/etc/otelcol/config.yaml` |
| Provider | `go.opentelemetry.io/collector/confmap/provider/yamlprovider` | `v1.20.0` | Supports inline `yaml:` config references in tests/CLI |

> **Optional component (`httpcheckreceiver`)**: Commented out in [`builder-config.yaml`](builder-config.yaml). Only enable it for environments that do not depend on `blackbox_exporter`'s `probe_*` metric schema (specifically `probe_ssl_earliest_cert_expiry`).
>
> **OCB `v0.114.0` schema note**: `dist.otelcol_version` was deprecated in `v0.113.0` and triggers a build error in `v0.114.0`. Leave it omitted and pin every module version explicitly in `gomod`.

## Comparison vs `otel/opentelemetry-collector-contrib:0.114.0`

| Aspect | `otelcol-contrib:0.114.0` | `otelcol-lite:0.114.0` |
| --- | --- | --- |
| Bundled components | 200+ receivers/processors/exporters/extensions/connectors | 9 pipeline components + 3 local confmap providers |
| Runtime base | `scratch` (upstream contrib binary) | `gcr.io/distroless/static-debian12:nonroot` (CA bundle + tzdata, no shell) |
| Runtime user | Configured by pod `securityContext` | `10001:10001` default (matches live `observability-otel-collector`) |
| Pre-created queue dir | Not guaranteed if `emptyDir` | `/var/lib/otelcol/queue` owned `10001:10001` |
| Remote config providers | `httpprovider`, `httpsprovider` included | Omitted to reduce binary size and attack surface |
| Build flags | Upstream release flags | `CGO_ENABLED=0`, `-trimpath`, `-ldflags="-s -w"` |
| Expected footprint | Larger binary and idle Go metadata/RSS overhead | Substantially smaller image & binary (exact sizes printed in CI job summary) |

## Local Build & Verification

```bash
# Build for the local host architecture
docker build -t otelcol-lite:0.114.0-local oci/otelcol-lite

# Verify version and compiled-in components
docker run --rm otelcol-lite:0.114.0-local --version
docker run --rm otelcol-lite:0.114.0-local components

# Multi-arch build (no push)
docker buildx build \
  --platform linux/amd64,linux/arm64 \
  -t ghcr.io/ai-workspace-infra/otelcol-lite:0.114.0 \
  oci/otelcol-lite
```

## Runtime Security & Memory Settings

Recommended Kubernetes settings (matching the `observability-agent` v1.3.0 `otelCollector` component):

- Run as non-root `10001:10001` with `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, and `capabilities.drop: ["ALL"]`.
- Mount config read-only at `/etc/otelcol/config.yaml` and a writable queue PVC (or `emptyDir`) at `/var/lib/otelcol/queue`.
- Set Go runtime bounds for 2C4G nodes:
  - `GOMEMLIMIT=80MiB`
  - `GOGC=50`
- Keep `memory_limiter` as the **first** processor in every pipeline (`limit_mib: 88`, `spike_limit_mib: 24`), and enable `file_storage` compaction (`on_start: true`, `on_rebound: true`) with bounded `sending_queue`.
- Keep the collector Pod isolated from host mounts (`/proc`, `/sys`, `/host/root`) and `hostNetwork: false`.

## Rollback to Upstream Image

`otelcol-lite` is a strict subset of `otelcol-contrib:0.114.0` using identical component names, config syntax, ports (`4317`, `4318`, `13133`), queue directory (`/var/lib/otelcol/queue`), and UID (`10001`). To roll back immediately without changing the ConfigMap or PVC, override the image back to:

```text
otel/opentelemetry-collector-contrib:0.114.0@sha256:37fa87091cfaaec7234a27e4e395a40c31c2bfaea97a349a4afef6d9e9681197
```
