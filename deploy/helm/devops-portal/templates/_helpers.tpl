{{- define "portal.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "portal.labels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{- define "portal.selector" -}}
app.kubernetes.io/name: {{ .root.Chart.Name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "portal.image" -}}
{{- $tag := .root.Values.image.tag | default .root.Chart.AppVersion -}}
{{- if .root.Values.image.registry -}}
{{- printf "%s/%s:%s" .root.Values.image.registry .name $tag -}}
{{- else -}}
{{- printf "%s:%s" .name $tag -}}
{{- end -}}
{{- end -}}

{{- define "portal.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- .Values.serviceAccount.name | default (include "portal.fullname" .) -}}
{{- else -}}
{{- .Values.serviceAccount.name | default "default" -}}
{{- end -}}
{{- end -}}

{{- define "portal.apiEnv" -}}
{{- include "portal.env" (dict "root" . "values" dict) }}
{{- end -}}

{{/* envFrom + env for one component: (dict "root" $ "values" .Values.api). The shared ConfigMap
     and Secret, the database password, then the component's own `env` and `extraEnvFrom`. */}}
{{- define "portal.env" -}}
{{- $root := .root -}}
envFrom:
  - configMapRef:
      name: {{ include "portal.fullname" $root }}
  - secretRef:
      name: {{ $root.Values.existingSecret }}
  {{- with .values.extraEnvFrom }}
  {{- toYaml . | nindent 2 }}
  {{- end }}
{{- if or $root.Values.database.host .values.env }}
env:
  {{- if $root.Values.database.host }}
  - name: PORTAL_DATABASE_PASSWORD
    valueFrom:
      secretKeyRef:
        name: {{ $root.Values.database.passwordSecret.name | default $root.Values.existingSecret }}
        key: {{ $root.Values.database.passwordSecret.key }}
  {{- end }}
  {{- range $k, $v := .values.env }}
  - { name: {{ $k }}, value: {{ $v | quote }} }
  {{- end }}
{{- end }}
{{- end -}}

{{/* The database CA bundle (e.g. the RDS global bundle), when one is configured. */}}
{{- define "portal.dbCaMounts" -}}
{{- with .Values.database.caBundle }}
{{- if or .configMap .secret }}
- { name: db-ca, mountPath: /etc/portal/db-ca, readOnly: true }
{{- end }}
{{- end }}
{{- end -}}

{{- define "portal.dbCaVolumes" -}}
{{- with .Values.database.caBundle }}
{{- if .configMap }}
- name: db-ca
  configMap:
    name: {{ .configMap }}
{{- else if .secret }}
- name: db-ca
  secret:
    secretName: {{ .secret }}
{{- end }}
{{- end }}
{{- end -}}

{{/* Connectors (see api/app/connectors/store.py): the ConfigMap in the api and the agent, and
     each Secret a connector's secretRef names mounted only where that connector runs:
     the agent's connector types (portal.agentConnectorTypes) in the agent pod, the rest (llm,
     embeddings) in the api (and the separate worker). Keep the list in step with
     `runs_in="agent"` in api/app/connectors/types.py and app/agent/adapters/. */}}
{{- define "portal.agentConnectorTypes" -}}
{{- toJson (list "kubernetes" "argocd" "jenkins" "prometheus" "loki" "elasticsearch" "cloudwatch" "aws" "nexus_iq" "bitbucket" "azure_devops") -}}
{{- end -}}

{{/* call with (dict "root" $ "side" "api"|"agent") */}}
{{- define "portal.connectorSecrets" -}}
{{- $agentTypes := include "portal.agentConnectorTypes" . | fromJsonArray -}}
{{- $names := list -}}
{{- range .root.Values.connectors -}}
{{- $isAgent := has .type $agentTypes -}}
{{- /* the agent also calls the LLM (and embeddings): it gets those Secrets too */ -}}
{{- if or (eq $.side "agent") (not $isAgent) -}}
{{- with .secretRef -}}
{{- $names = append $names .name -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- toJson (uniq $names) -}}
{{- end -}}

{{- define "portal.connectorMounts" -}}
{{- if .root.Values.connectors }}
- { name: connectors, mountPath: /etc/portal/connectors, readOnly: true }
{{- range (include "portal.connectorSecrets" . | fromJsonArray) }}
- { name: secret-{{ . }}, mountPath: /etc/portal/secrets/{{ . }}, readOnly: true }
{{- end }}
{{- end }}
{{- end -}}

{{- define "portal.connectorVolumes" -}}
{{- if .root.Values.connectors }}
- name: connectors
  configMap:
    name: {{ include "portal.fullname" .root }}-connectors
{{- range (include "portal.connectorSecrets" . | fromJsonArray) }}
- name: secret-{{ . }}
  secret:
    secretName: {{ . }}
{{- end }}
{{- end }}
{{- end -}}

{{- define "portal.agentServiceAccountName" -}}
{{- if .Values.agent.serviceAccount.create -}}
{{- .Values.agent.serviceAccount.name | default (printf "%s-agent" (include "portal.fullname" .)) -}}
{{- else -}}
{{- .Values.agent.serviceAccount.name | default "default" -}}
{{- end -}}
{{- end -}}
