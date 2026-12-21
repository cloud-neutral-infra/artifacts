# Minimal OpenTelemetry Collector (otelcol-lite) built via OCB.
#
# Targets 2C4G edge nodes by compiling only the components declared in
# builder-config.yaml, reducing binary/image size and baseline RSS compared to
# the upstream otel/opentelemetry-collector-contrib:0.114.0 distribution.
#
# Build-time cross-compilation runs OCB on BUILDPLATFORM with --skip-compilation
# and invokes `go build` directly for TARGETOS/TARGETARCH so arm64 builds avoid
# slow QEMU emulation and consistently apply CGO_ENABLED=0 and -ldflags="-s -w".
ARG GO_VERSION=1.23
ARG OCB_VERSION=v0.114.0

FROM --platform=${BUILDPLATFORM} golang:${GO_VERSION}-alpine AS builder

ARG OCB_VERSION
ARG BUILDOS
ARG BUILDARCH
ARG TARGETOS
ARG TARGETARCH

RUN apk add --no-cache ca-certificates git

# Install OpenTelemetry Collector Builder (OCB) for the host build platform.
RUN CGO_ENABLED=0 GOOS="${BUILDOS}" GOARCH="${BUILDARCH}" \
    go install "go.opentelemetry.io/collector/cmd/builder@${OCB_VERSION}"

WORKDIR /build
COPY builder-config.yaml /build/builder-config.yaml

# Generate Go source tree for the custom collector without compiling yet.
RUN builder --config=/build/builder-config.yaml --skip-compilation

# Cross-compile static stripped binary for the target platform.
WORKDIR /build/dist
RUN CGO_ENABLED=0 GOOS="${TARGETOS}" GOARCH="${TARGETARCH}" \
    go build -trimpath -ldflags="-s -w" -o /out/otelcol-lite . \
    && mkdir -p /out/queue

FROM gcr.io/distroless/static-debian12:nonroot

LABEL org.opencontainers.image.title="otelcol-lite" \
      org.opencontainers.image.description="Minimal OpenTelemetry Collector built with OCB for 2C4G edge nodes" \
      org.opencontainers.image.source="https://github.com/ai-workspace-infra/artifacts" \
      org.opencontainers.image.vendor="ai-workspace-infra"

# Match the live observability-otel-collector Deployment UID/GID (10001:10001)
# so /var/lib/otelcol/queue is writable both with emptyDir and fsGroup PVCs.
COPY --from=builder --chown=10001:10001 /out/queue /var/lib/otelcol/queue
COPY --from=builder --chmod=0755 /out/otelcol-lite /otelcol-lite

USER 10001:10001

EXPOSE 4317 4318 13133

ENTRYPOINT ["/otelcol-lite"]
CMD ["--config=/etc/otelcol/config.yaml"]
