#!/usr/bin/env python3
"""Standalone chart producers, security boundaries and optional real Vector checks."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import copy
import os
import re
import subprocess
import tempfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "oci/charts/open-platform/charts/observability-agent"
VALUES_2C4G = CHART / "values-2c4g.yaml"
ALL = {"nodeExporter": {"hostMetrics": True, "hostNetwork": True}, "kubeStateMetrics": {"enabled": True}, "processExporter": {"enabled": True}, "vector": {"enabled": False}}
RELAY = {"nodeExporter": {"enabled": False}, "vector": {"enabled": True, "mode": "relay", "relay": {"sourceBaseUrl": "http://metrics.example.test:8428", "sourceCluster": "example", "sourceEnvironment": "uat", "remoteWriteUrl": "https://remote.example.test/api/v1/write", "distinctBackendAcknowledged": True, "auth": {"existingSecret": "remote-writer"}}}}
PROBES = {
    "blackboxExporter": {"enabled": True, "modules": {"http_2xx": {"prober": "http", "timeout": "5s", "http": {"preferred_ip_protocol": "ip4", "valid_status_codes": [200]}}}},
    "vmagent": {
        "enabled": True,
        "externalLabels": {"cluster": "example-cluster", "environment": "sit"},
        "scrapeConfigs": [{"job_name": "blackbox", "metrics_path": "/probe", "params": {"module": ["http_2xx"]}, "static_configs": [{"targets": ["https://example.test/healthz"]}], "relabel_configs": [{"source_labels": ["__address__"], "target_label": "__param_target"}, {"source_labels": ["__param_target"], "target_label": "instance"}, {"target_label": "__address__", "replacement": "agent-observability-agent-blackbox:9115"}]}],
        "remoteWrite": {"url": "https://metrics.example.test/api/v1/write", "secretName": "remote-writer"},
    },
}
EXPECTED_NODE_COLLECTORS = [
    "cpu", "meminfo", "loadavg", "filesystem", "diskstats", "netdev",
    "netclass", "netstat", "sockstat", "stat", "filefd", "uname",
]
EXPECTED_KSM_RESOURCES = [
    "nodes", "namespaces", "pods", "deployments", "daemonsets", "statefulsets", "services",
]
EXPECTED_PROCESS_GROUPS = {
    "k3s-server", "containerd", "coredns", "metrics-server", "vault", "traefik",
    "postgres", "cloudflared", "flux-controllers", "external-secrets", "flagger",
    "otelcol", "web-saas-apps",
}


def render(values=None, values_file=None):
    if values_file is not None:
        return subprocess.run(
            ["helm", "template", "agent", str(CHART), "--namespace", "monitoring", "-f", str(values_file)],
            capture_output=True,
            text=True,
        )
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as f:
        yaml.safe_dump(values or {}, f)
        f.flush()
        return subprocess.run(
            ["helm", "template", "agent", str(CHART), "--namespace", "monitoring", "-f", f.name],
            capture_output=True,
            text=True,
        )


def objects(values=None, values_file=None):
    result = render(values, values_file=values_file)
    if result.returncode:
        raise AssertionError(result.stderr)
    return [d for d in yaml.safe_load_all(result.stdout) if d]


class ObservabilityAgentChartTest(unittest.TestCase):
    def test_legacy_defaults_do_not_enable_new_cluster_producers(self):
        docs = objects()
        self.assertFalse(any(d["kind"] in ("ClusterRole", "Deployment") for d in docs))
        pod = next(d for d in docs if d["kind"] == "DaemonSet")["spec"]["template"]["spec"]
        self.assertEqual([c["name"] for c in pod["containers"]], ["node-exporter", "vector"])
        self.assertFalse(any("hostPath" in v for v in pod.get("volumes", [])))

    def test_node_exporter_collector_whitelist_and_ksm_7_resources(self):
        docs = objects(ALL)
        ds = next(d for d in docs if d["kind"] == "DaemonSet" and d["metadata"]["name"] == "agent-observability-agent")
        node = next(c for c in ds["spec"]["template"]["spec"]["containers"] if c["name"] == "node-exporter")
        self.assertIn("--collector.disable-defaults", node["args"])
        enabled = [a.removeprefix("--collector.") for a in node["args"] if a.startswith("--collector.") and a != "--collector.disable-defaults"]
        self.assertEqual(enabled, EXPECTED_NODE_COLLECTORS)
        env = {e["name"]: e["value"] for e in node["env"] if "value" in e}
        self.assertEqual(env["GOMEMLIMIT"], "32MiB")
        self.assertEqual(env["GOGC"], "50")

        ksm_deploy = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-state"))
        ksm = ksm_deploy["spec"]["template"]["spec"]["containers"][0]
        self.assertIn("--resources=" + ",".join(EXPECTED_KSM_RESOURCES), ksm["args"])
        ksm_env = {e["name"]: e["value"] for e in ksm["env"] if "value" in e}
        self.assertEqual(ksm_env["GOMEMLIMIT"], "32MiB")
        self.assertEqual(ksm_env["GOGC"], "50")

    def test_colocated_daemonset_shares_proc_and_service_selector(self):
        docs = objects(values_file=VALUES_2C4G)
        daemonsets = [d for d in docs if d["kind"] == "DaemonSet"]
        self.assertEqual(len(daemonsets), 1)
        ds = daemonsets[0]
        pod = ds["spec"]["template"]["spec"]
        self.assertEqual([c["name"] for c in pod["containers"]], ["node-exporter", "process-exporter"])

        # Shared single read-only /host/proc hostPath volume.
        proc_vols = [v for v in pod["volumes"] if v.get("hostPath", {}).get("path") == "/proc"]
        self.assertEqual(len(proc_vols), 1)
        for c in pod["containers"]:
            mounts = {m["mountPath"]: m for m in c["volumeMounts"]}
            self.assertTrue(mounts["/host/proc"]["readOnly"])
            self.assertEqual(mounts["/host/proc"]["name"], proc_vols[0]["name"])

        proc = next(c for c in pod["containers"] if c["name"] == "process-exporter")
        self.assertIn("--procfs=/host/proc", proc["args"])
        self.assertIn("--threads=false", proc["args"])
        self.assertIn("--recheck=false", proc["args"])
        self.assertIn("--children=false", proc["args"])
        self.assertIn("--gather-smaps=false", proc["args"])
        proc_env = {e["name"]: e["value"] for e in proc["env"] if "value" in e}
        self.assertEqual(proc_env["GOMEMLIMIT"], "20MiB")
        self.assertEqual(proc_env["GOGC"], "50")
        self.assertEqual(proc["ports"][0]["name"], "process-metrics")
        self.assertEqual(proc["ports"][0]["containerPort"], 9256)
        for name in ("startupProbe", "readinessProbe", "livenessProbe"):
            self.assertEqual(proc[name]["httpGet"], {"path": "/", "port": "process-metrics"})

        # Service targets the co-located DaemonSet pod selector and process-metrics port.
        proc_svc = next(d for d in docs if d["kind"] == "Service" and d["metadata"]["name"].endswith("-process"))
        self.assertEqual(proc_svc["spec"]["selector"], ds["spec"]["selector"]["matchLabels"])
        self.assertEqual(proc_svc["spec"]["ports"][0]["port"], 9256)
        self.assertEqual(proc_svc["spec"]["ports"][0]["targetPort"], "process-metrics")

        # Strict process whitelist: all expected groups, valid RE2-like regex, no ".+" wildcard.
        cm = next(d for d in docs if d["kind"] == "ConfigMap" and "config.yaml" in d["data"] and d["metadata"]["name"].endswith("-process"))
        names = yaml.safe_load(cm["data"]["config.yaml"])["process_names"]
        self.assertEqual({entry["name"] for entry in names}, EXPECTED_PROCESS_GROUPS)
        for entry in names:
            for pattern in entry.get("cmdline", []):
                self.assertNotEqual(pattern, ".+")
                re.compile(pattern)

    def test_colocated_networkpolicy_when_not_host_network(self):
        values = copy.deepcopy(ALL)
        values["nodeExporter"]["hostNetwork"] = False
        values["processExporter"]["coLocateWithNodeExporter"] = True
        docs = objects(values)
        ds = next(d for d in docs if d["kind"] == "DaemonSet")
        np = next(d for d in docs if d["kind"] == "NetworkPolicy")
        self.assertEqual(np["spec"]["podSelector"]["matchLabels"], ds["spec"]["selector"]["matchLabels"])
        ports = {p["port"] for p in np["spec"]["ingress"][0]["ports"]}
        self.assertEqual(ports, {9100, 9256})

    def test_otel_collector_2c4g_is_isolated_safe_and_non_root(self):
        docs = objects(values_file=VALUES_2C4G)
        deploy = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "observability-otel-collector")
        self.assertEqual(deploy["spec"]["strategy"]["type"], "Recreate")
        pod = deploy["spec"]["template"]["spec"]
        self.assertFalse(pod.get("hostNetwork", False))
        self.assertFalse(pod.get("hostPID", False))
        self.assertFalse(pod.get("hostIPC", False))
        self.assertFalse(any("hostPath" in v for v in pod.get("volumes", [])))
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertEqual(pod["securityContext"]["runAsUser"], 10001)
        self.assertEqual(pod["securityContext"]["runAsGroup"], 10001)
        self.assertEqual(pod["securityContext"]["fsGroup"], 10001)

        c = pod["containers"][0]
        self.assertTrue(c["image"].startswith("ghcr.io/cloud-neutral-infra/otelcol-lite:0.114.0"))
        self.assertFalse(c["securityContext"]["allowPrivilegeEscalation"])
        self.assertTrue(c["securityContext"]["readOnlyRootFilesystem"])
        self.assertEqual(c["securityContext"]["capabilities"]["drop"], ["ALL"])
        env = {e["name"]: e for e in c["env"]}
        self.assertEqual(env["GOMEMLIMIT"]["value"], "80MiB")
        self.assertEqual(env["GOGC"]["value"], "50")
        self.assertEqual(env["OBS_INGEST_USERNAME"]["valueFrom"]["secretKeyRef"]["name"], "obs-ingest-writer")
        self.assertEqual(env["OBS_INGEST_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"], "obs-ingest-writer")

        # Existing PVC reused without rendering a new PVC.
        self.assertFalse(any(d["kind"] == "PersistentVolumeClaim" for d in docs))
        queue_vol = next(v for v in pod["volumes"] if v["name"] == "queue")
        self.assertEqual(queue_vol["persistentVolumeClaim"]["claimName"], "otel-collector-queue")

        # Service preserves caller ports 4317/4318.
        svc = next(d for d in docs if d["kind"] == "Service" and d["metadata"]["name"] == "observability-otel-collector")
        self.assertEqual({p["port"] for p in svc["spec"]["ports"]}, {4317, 4318})

        # ConfigMap invariants: memory_limiter first in every pipeline + file_storage compaction.
        cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "observability-otel-collector-config")
        cfg = yaml.safe_load(cm["data"]["config.yaml"])
        for pipeline_name, pipeline in cfg["service"]["pipelines"].items():
            self.assertEqual(pipeline["processors"][0], "memory_limiter", pipeline_name)
        self.assertEqual(cfg["processors"]["memory_limiter"]["limit_mib"], 88)
        self.assertEqual(cfg["processors"]["memory_limiter"]["spike_limit_mib"], 24)
        compaction = cfg["extensions"]["file_storage/obs_ingest_queue"]["compaction"]
        self.assertTrue(compaction["on_start"])
        self.assertTrue(compaction["on_rebound"])
        self.assertEqual(compaction["rebound_needed_threshold_mib"], 64)
        self.assertEqual(compaction["rebound_trigger_threshold_mib"], 128)
        self.assertEqual(compaction["max_transaction_size"], 65536)
        q = cfg["exporters"]["otlphttp/obs_ingest"]["sending_queue"]
        self.assertEqual(q["queue_size"], 256)
        self.assertEqual(q["num_consumers"], 2)
        self.assertEqual(q["storage"], "file_storage/obs_ingest_queue")

        # Blackbox stays disabled by default in 2C4G profile.
        self.assertFalse(any(d["kind"] == "Deployment" and "blackbox" in d["metadata"]["name"] for d in docs))

    def test_otel_collector_validation_and_cadvisor_rbac(self):
        base = {
            "otelCollector": {
                "enabled": True,
                "exporter": {"endpoint": "https://obs-ingest.example.test/ingest/otlp", "basicAuth": {"enabled": True, "existingSecret": "obs-ingest-writer"}},
                "scrape": {"cadvisor": {"enabled": True, "nodeIP": "10.0.0.10", "nodeName": "node-a"}},
            }
        }
        docs = objects(base)
        roles = [d for d in docs if d["kind"] == "ClusterRole"]
        self.assertEqual(len(roles), 1)
        self.assertEqual(roles[0]["rules"], [{"apiGroups": [""], "resources": ["nodes/metrics"], "verbs": ["get"]}])
        self.assertTrue(any(d["kind"] == "PersistentVolumeClaim" for d in docs))
        cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("-otel-collector-config"))
        self.assertIn("10.0.0.10:10250", cm["data"]["config.yaml"])

        for bad in (
            {"otelCollector": {"enabled": True}},
            {"otelCollector": {"enabled": True, "exporter": {"endpoint": "http://obs-ingest.example.test/ingest/otlp", "basicAuth": {"enabled": True, "existingSecret": "s"}}}},
            {"otelCollector": {"enabled": True, "exporter": {"endpoint": "https://obs-ingest.example.test/ingest/otlp", "basicAuth": {"enabled": True, "existingSecret": ""}}}},
            {"otelCollector": {"enabled": True, "exporter": {"endpoint": "https://obs-ingest.example.test/ingest/otlp", "basicAuth": {"enabled": True, "existingSecret": "s"}}, "memoryLimiter": {"limitMib": 24, "spikeLimitMib": 24}}},
            {"otelCollector": {"enabled": True, "exporter": {"endpoint": "https://obs-ingest.example.test/ingest/otlp", "basicAuth": {"enabled": True, "existingSecret": "s"}}, "scrape": {"cadvisor": {"enabled": True}}}},
            {"otelCollector": {"enabled": True, "image": {"digest": "invalid"}, "exporter": {"endpoint": "https://obs-ingest.example.test/ingest/otlp", "basicAuth": {"enabled": True, "existingSecret": "s"}}}},
            {"otelCollector": {"enabled": True, "podSecurityContext": {"runAsNonRoot": False, "runAsUser": 0}, "exporter": {"endpoint": "https://obs-ingest.example.test/ingest/otlp", "basicAuth": {"enabled": True, "existingSecret": "s"}}}},
        ):
            with self.subTest(bad=bad):
                self.assertNotEqual(render(bad).returncode, 0)

    def test_blackbox_and_vmagent_are_optional_secure_agent_release_components(self):
        docs = objects(PROBES)
        deployments = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Deployment"}
        self.assertEqual(set(deployments), {"agent-observability-agent-blackbox", "agent-observability-agent-vmagent"})
        services = {d["metadata"]["name"] for d in docs if d["kind"] == "Service"}
        self.assertTrue({"agent-observability-agent-blackbox", "agent-observability-agent-vmagent"}.issubset(services))
        configmaps = [d for d in docs if d["kind"] == "ConfigMap"]
        blackbox = next(d["data"]["blackbox.yml"] for d in configmaps if "blackbox.yml" in d["data"])
        self.assertIn("http_2xx", blackbox)
        blackbox_env = {e["name"]: e["value"] for e in deployments["agent-observability-agent-blackbox"]["spec"]["template"]["spec"]["containers"][0]["env"]}
        self.assertEqual(blackbox_env["GOMEMLIMIT"], "24MiB")
        self.assertEqual(blackbox_env["GOGC"], "50")
        scrape = next(d["data"]["scrape.yml"] for d in configmaps if "scrape.yml" in d["data"])
        self.assertIn("https://example.test/healthz", scrape)
        self.assertIn("example-cluster", scrape)
        vmagent = deployments["agent-observability-agent-vmagent"]["spec"]["template"]["spec"]
        container = vmagent["containers"][0]
        self.assertTrue(vmagent["securityContext"]["runAsNonRoot"])
        self.assertEqual(vmagent["securityContext"]["fsGroup"], 65534)
        self.assertFalse(vmagent["automountServiceAccountToken"])
        self.assertIn("-remoteWrite.url=https://metrics.example.test/api/v1/write", container["args"])
        self.assertIn("-remoteWrite.basicAuth.passwordFile=/etc/vmagent/auth/password", container["args"])
        self.assertIn("-remoteWrite.maxDiskUsagePerURL=1Gi", container["args"])
        self.assertNotIn("tlsInsecureSkipVerify", " ".join(container["args"]))
        self.assertEqual(vmagent["volumes"][1]["secret"]["secretName"], "remote-writer")
        self.assertTrue(all(d["kind"] != "Secret" for d in docs))

    def test_probe_configuration_fails_closed(self):
        for patch in (
            {"vmagent": {"enabled": True}},
            {"vmagent": {"enabled": True, "scrapeConfigs": [{"job_name": "x"}], "remoteWrite": {"url": "http://metrics.example.test/write", "secretName": "writer"}}},
            {"vmagent": {"enabled": True, "scrapeConfigs": [{"job_name": "x"}], "remoteWrite": {"url": "https://user:pass@metrics.example.test/write", "secretName": "writer"}}},
            {"vmagent": {"enabled": True, "scrapeConfigs": [{"job_name": "x", "static_configs": [{"targets": ["https://example.test"], "labels": {"password": "plaintext"}}]}], "remoteWrite": {"url": "https://metrics.example.test/write", "secretName": "writer"}}},
            {"vmagent": {"enabled": True, "scrapeConfigs": [{"job_name": "x", "scheme": "https", "tls_config": {"insecure_skip_verify": True}}], "remoteWrite": {"url": "https://metrics.example.test/write", "secretName": "writer"}}},
            {"blackboxExporter": {"enabled": True}},
        ):
            with self.subTest(patch=patch):
                self.assertNotEqual(render(patch).returncode, 0)

    def test_enabled_producers_have_scoped_permissions(self):
        docs = objects(ALL)
        roles = [d for d in docs if d["kind"] == "ClusterRole"]
        self.assertEqual(len(roles), 1)
        for rule in roles[0]["rules"]:
            self.assertFalse(set(rule["resources"]) & {"secrets", "configmaps", "nodes/proxy"})
            self.assertEqual(rule["verbs"], ["list", "watch"])
        for d in docs:
            if d["kind"] not in ("DaemonSet", "Deployment"):
                continue
            pod = d["spec"]["template"]["spec"]
            self.assertTrue(pod["securityContext"]["runAsNonRoot"])
            self.assertNotEqual(pod["securityContext"]["runAsUser"], 0)
            self.assertFalse(pod.get("hostPID", False))
            for c in pod["containers"]:
                self.assertTrue(all(isinstance(e, dict) and "name" in e for e in c.get("env", [])))
                self.assertTrue(all(isinstance(a, str) for a in c.get("args", [])))
                self.assertFalse(c["securityContext"]["allowPrivilegeEscalation"])
                self.assertEqual(c["securityContext"]["capabilities"]["drop"], ["ALL"])
                self.assertTrue(all(v["readOnly"] for v in c.get("volumeMounts", [])))
        process = next(d for d in docs if d["kind"] == "DaemonSet" and d["metadata"]["name"].endswith("-process"))["spec"]["template"]["spec"]
        self.assertFalse(process["hostNetwork"])
        self.assertFalse(process["automountServiceAccountToken"])
        self.assertEqual([v["hostPath"]["path"] for v in process["volumes"] if "hostPath" in v], ["/proc"])
        config = next(d for d in docs if d["kind"] == "ConfigMap" and "config.yaml" in d["data"])
        process_names = yaml.safe_load(config["data"]["config.yaml"])["process_names"]
        self.assertEqual({entry["name"] for entry in process_names}, EXPECTED_PROCESS_GROUPS)
        self.assertFalse(any(".+" in entry.get("cmdline", []) for entry in process_names))

    def test_process_health_is_lightweight_with_startup_budget(self):
        docs = objects(ALL)
        process = next(d for d in docs if d["kind"] == "DaemonSet" and d["metadata"]["name"].endswith("-process"))
        c = process["spec"]["template"]["spec"]["containers"][0]
        for name in ("startupProbe", "readinessProbe", "livenessProbe"):
            self.assertEqual(c[name]["httpGet"], {"path": "/", "port": "metrics"})
            self.assertGreaterEqual(c[name]["timeoutSeconds"], 2)
        self.assertEqual(c["startupProbe"]["periodSeconds"] * c["startupProbe"]["failureThreshold"], 300)
        values = copy.deepcopy(ALL)
        values["processExporter"]["probes"] = {name: {"mode": "tcp"} for name in ("startup", "readiness", "liveness")}
        docs = objects(values)
        process = next(d for d in docs if d["kind"] == "DaemonSet" and d["metadata"]["name"].endswith("-process"))
        c = process["spec"]["template"]["spec"]["containers"][0]
        for name in ("startupProbe", "readinessProbe", "livenessProbe"):
            self.assertEqual(c[name]["tcpSocket"], {"port": "metrics"})
            self.assertNotIn("httpGet", c[name])

    def test_expensive_or_invalid_health_probes_are_rejected(self):
        for patch in ({"path": "/metrics"}, {"mode": "exec"}, {"timeoutSeconds": 0}, {"periodSeconds": 0}, {"failureThreshold": 0}):
            values = copy.deepcopy(ALL)
            values["processExporter"]["probes"] = {"liveness": patch}
            self.assertNotEqual(render(values).returncode, 0, patch)

    @unittest.skipUnless(os.environ.get("OBS_AGENT_RUNTIME_TESTS") == "1", "explicit local/CI Docker runtime check")
    def test_pinned_process_image_landing_and_tcp_are_not_metrics_collection(self):
        import json
        import socket
        import time
        import urllib.request
        image = yaml.safe_load((CHART / "values.yaml").read_text())["processExporter"]["image"]
        ref = image["repository"] + ":" + image["tag"] + "@" + image["digest"]
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            cfg.write_text(yaml.safe_dump({"process_names": [{"name": "{{.Comm}}", "cmdline": [".+"]}]}))
            command = ["docker", "run", "-d", "--user", "65534:65534", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--cpus", "0.2", "--memory", "256m", "-p", "127.0.0.1::9256", "-v", "/proc:/host/proc:ro", "-v", f"{cfg}:/etc/process-exporter/config.yaml:ro", ref, "--procfs=/host/proc", "--config.path=/etc/process-exporter/config.yaml", "--children=false", "--threads=false", "--gather-smaps=false"]
            container = subprocess.check_output(command, text=True).strip()
            try:
                info = json.loads(subprocess.check_output(["docker", "inspect", container], text=True))[0]
                port = int(info["NetworkSettings"]["Ports"]["9256/tcp"][0]["HostPort"])
                url = f"http://127.0.0.1:{port}"
                deadline = time.monotonic() + 30
                while True:
                    try:
                        with urllib.request.urlopen(url + "/", timeout=2) as response:
                            body = response.read().decode()
                        break
                    except Exception:
                        if time.monotonic() > deadline:
                            raise
                        time.sleep(0.2)
                self.assertIn("Named Process Exporter", body)
                self.assertNotIn("# HELP", body)
                durations = []
                for _ in range(10):
                    start = time.monotonic()
                    with urllib.request.urlopen(url + "/", timeout=2) as response:
                        self.assertEqual(response.status, 200)
                        self.assertIn(b"Named Process Exporter", response.read())
                    durations.append(time.monotonic() - start)
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    pass
                start = time.monotonic()
                with urllib.request.urlopen(url + "/metrics", timeout=45) as response:
                    metric_body = response.read().decode()
                self.assertIn("namedprocess_scrape_errors", metric_body)
                print(json.dumps({"process_probe_runtime": "local Docker, UID65534, 0.2CPU", "landing_max_seconds": round(max(durations), 4), "metrics_seconds": round(time.monotonic() - start, 4), "landing_requests": 11}))
            finally:
                subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=True)

    def test_global_scheduling_applies_to_all_producers_and_relay(self):
        selector = {"kubernetes.io/os": "linux", "workload": "monitoring"}
        tolerations = [{"key": "dedicated", "operator": "Equal", "value": "monitoring", "effect": "NoSchedule"}]
        for profile in (ALL, RELAY):
            values = copy.deepcopy(profile)
            values.update(nodeSelector=selector, tolerations=tolerations)
            for d in objects(values):
                if d["kind"] in ("DaemonSet", "Deployment"):
                    pod = d["spec"]["template"]["spec"]
                    self.assertEqual(pod["nodeSelector"], selector)
                    self.assertEqual(pod["tolerations"], tolerations)

    def test_secret_collectors_root_and_argv_names_are_rejected(self):
        for values in ({"kubeStateMetrics": {"enabled": True, "collectors": ["secrets"]}}, {"kubeStateMetrics": {"enabled": True, "collectors": ["configmaps"]}}, {"processExporter": {"enabled": True, "podSecurityContext": {"runAsUser": 0}}}, {"processExporter": {"enabled": True, "image": {"digest": ""}}}, {"processExporter": {"enabled": True, "processNames": [{"name": "{{.Cmdline}}", "cmdline": [".+"]}]}}):
            with self.subTest(values=values):
                self.assertNotEqual(render(values).returncode, 0)

    def test_relay_preserves_identity_and_credentials_are_secret_refs(self):
        docs = objects(RELAY)
        self.assertFalse(any(d["kind"] == "DaemonSet" for d in docs))
        config = next(d for d in docs if d["kind"] == "ConfigMap")["data"]["vector.toml"]
        self.assertIn("honor_labels = true", config)
        self.assertIn('max_lookback = ["60s"]', config)
        self.assertIn('to_unix_timestamp!(.timestamp)', config)
        pod = next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(pod["containers"][0]["env"][0]["valueFrom"]["secretKeyRef"]["name"], "remote-writer")
        self.assertIn("verify_certificate = true", config)
        self.assertIn("verify_hostname = true", config)

    def test_missing_identity_loop_plaintext_or_unacknowledged_backend_is_rejected(self):
        for patch in ({"sourceCluster": ""}, {"remoteWriteUrl": "http://remote.example.test/write"}, {"remoteWriteUrl": "https://metrics.example.test:8428/write"}, {"distinctBackendAcknowledged": False}, {"remoteWriteUrl": "https://user:password@remote.example.test/write"}, {"sourceBackendAliases": ["remote.example.test"]}, {"scrapeIntervalSeconds": 2}, {"maxSampleAgeSeconds": 3600}):
            values = copy.deepcopy(RELAY)
            values["vector"]["relay"].update(patch)
            self.assertNotEqual(render(values).returncode, 0, patch)

    @unittest.skipUnless(os.environ.get("OBS_AGENT_RUNTIME_TESTS") == "1", "explicit local/CI Docker runtime check")
    def test_actual_pinned_vector_validates_and_rejects_stale_cross_cluster_metrics(self):
        docs = objects(RELAY)
        config = next(d for d in docs if d["kind"] == "ConfigMap")["data"]["vector.toml"]
        now = datetime.now(timezone.utc)
        def case(name, age, cluster, passes):
            stamp = (now - timedelta(seconds=age)).isoformat()
            text = f'\n[[tests]]\nname = "{name}"\n'
            if not passes:
                text += 'no_outputs_from = ["fresh_source"]\n'
            text += f'[tests.input]\ninsert_at = "fresh_source"\ntype = "metric"\n[tests.input.metric]\nname = "up"\nkind = "absolute"\ntimestamp = "{stamp}"\n[tests.input.metric.gauge]\nvalue = 1.0\n[tests.input.metric.tags]\ncluster = "{cluster}"\nenvironment = "uat"\ninstance = "original-node"\n'
            if passes:
                text += '[[tests.outputs]]\nextract_from = "fresh_source"\n[[tests.outputs.conditions]]\ntype = "vrl"\nsource = \'assert_eq!(.tags.instance, "original-node")\'\n'
            return text
        config += case("fresh identity preserved", 0, "example", True) + case("stale input is not re-timestamped", 180, "example", False) + case("other cluster is not relayed", 0, "other", False)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vector.toml"
            path.write_text(config)
            image = yaml.safe_load((CHART / "values.yaml").read_text())["vector"]["image"]
            prefix = ["docker", "run", "--rm", "--network", "none", "--user", "65534:65534", "--read-only", "-e", "VECTOR_REMOTE_WRITE_TOKEN=fixture-not-a-secret", "-v", f"{path}:/etc/vector/test.toml:ro", image["repository"] + ":" + image["tag"]]
            for args in (["validate", "--skip-healthchecks", "--no-environment", "/etc/vector/test.toml"], ["test", "/etc/vector/test.toml"]):
                result = subprocess.run(prefix + args, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    if os.environ.get("WEBSAAS_RENDER_DIR"):
        out = Path(os.environ["WEBSAAS_RENDER_DIR"])
        out.mkdir(parents=True, exist_ok=True)
        for name, values in (("legacy", {}), ("producers", ALL), ("relay", RELAY)):
            result = render(values)
            if result.returncode:
                raise RuntimeError(result.stderr)
            (out / f"observability-agent-{name}.yaml").write_text(result.stdout)
    unittest.main()
