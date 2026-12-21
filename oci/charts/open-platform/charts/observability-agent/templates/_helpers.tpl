{{/*
Expand the name of the chart.
*/}}
{{- define "observability-agent.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "observability-agent.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "observability-agent.labels" -}}
helm.sh/chart: {{ include "observability-agent.name" . }}-{{ .Chart.Version | replace "+" "_" }}
app.kubernetes.io/name: {{ include "observability-agent.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/component: observability-agent
{{- end }}

{{/*
Selector labels
*/}}
{{- define "observability-agent.selectorLabels" -}}
app.kubernetes.io/name: {{ include "observability-agent.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: observability-agent
{{- end }}

{{- define "process-exporter.name" -}}
{{- default "process-exporter" .Values.processExporter.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- define "process-exporter.fullname" -}}
{{- default (printf "%s-process" (include "observability-agent.fullname" .)) .Values.processExporter.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- define "process-exporter.selectorLabels" -}}
app.kubernetes.io/name: {{ include "process-exporter.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
{{- define "process-exporter.serviceAccountName" -}}
{{- default (include "process-exporter.fullname" .) .Values.processExporter.serviceAccount.name -}}
{{- end -}}

{{- define "observability-agent.blackbox.fullname" -}}
{{- printf "%s-blackbox" (include "observability-agent.fullname" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- define "observability-agent.vmagent.fullname" -}}
{{- printf "%s-vmagent" (include "observability-agent.fullname" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- define "observability-agent.blackbox.selectorLabels" -}}
app.kubernetes.io/name: {{ include "observability-agent.blackbox.fullname" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: blackbox-exporter
{{- end -}}
{{- define "observability-agent.vmagent.selectorLabels" -}}
app.kubernetes.io/name: {{ include "observability-agent.vmagent.fullname" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: vmagent
{{- end -}}

{{- define "observability-agent.processCoLocated" -}}
{{- if and .Values.processExporter.enabled .Values.nodeExporter.enabled .Values.processExporter.coLocateWithNodeExporter -}}true{{- end -}}
{{- end -}}

{{- define "observability-agent.otelCollector.fullname" -}}
{{- if .Values.otelCollector.fullnameOverride -}}
{{- .Values.otelCollector.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else if .Values.otelCollector.nameOverride -}}
{{- .Values.otelCollector.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-otel-collector" (include "observability-agent.fullname" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- define "observability-agent.otelCollector.selectorLabels" -}}
{{- if .Values.otelCollector.service.selectorLabels -}}
{{- toYaml .Values.otelCollector.service.selectorLabels -}}
{{- else -}}
app.kubernetes.io/name: {{ include "observability-agent.otelCollector.fullname" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: otel-collector
{{- end -}}
{{- end -}}
{{- define "observability-agent.otelCollector.serviceAccountName" -}}
{{- default (include "observability-agent.otelCollector.fullname" .) .Values.otelCollector.rbac.serviceAccountName -}}
{{- end -}}
{{- define "observability-agent.otelCollector.pvcName" -}}
{{- if .Values.otelCollector.persistence.existingClaim -}}
{{- .Values.otelCollector.persistence.existingClaim -}}
{{- else if .Values.otelCollector.persistence.name -}}
{{- .Values.otelCollector.persistence.name -}}
{{- else -}}
{{- printf "%s-queue" (include "observability-agent.otelCollector.fullname" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/* Lightweight process-exporter HTTP landing page or TCP listener probe. */}}
{{- define "observability-agent.processProbe" -}}
{{- $port := default "metrics" .port -}}
{{- if eq .mode "http" }}
httpGet:
  path: {{ .path | quote }}
  port: {{ $port }}
{{- else }}
tcpSocket:
  port: {{ $port }}
{{- end }}
initialDelaySeconds: {{ .initialDelaySeconds }}
periodSeconds: {{ .periodSeconds }}
timeoutSeconds: {{ .timeoutSeconds }}
failureThreshold: {{ .failureThreshold }}
{{- end }}
