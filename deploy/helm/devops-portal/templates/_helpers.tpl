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
envFrom:
  - configMapRef:
      name: {{ include "portal.fullname" . }}
  - secretRef:
      name: {{ .Values.existingSecret }}
{{- if .Values.database.host }}
env:
  - name: PORTAL_DATABASE_PASSWORD
    valueFrom:
      secretKeyRef:
        name: {{ .Values.database.passwordSecret.name | default .Values.existingSecret }}
        key: {{ .Values.database.passwordSecret.key }}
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

{{/* Connectors (see api/app/connectors/store.py): the ConfigMap plus every Secret a connector's
     secretRef names, mounted read-only into the api and the worker. */}}
{{- define "portal.connectorSecrets" -}}
{{- $names := list -}}
{{- range .Values.connectors -}}
{{- with .secretRef -}}
{{- $names = append $names .name -}}
{{- end -}}
{{- end -}}
{{- toJson (uniq $names) -}}
{{- end -}}

{{- define "portal.connectorMounts" -}}
{{- if .Values.connectors }}
- { name: connectors, mountPath: /etc/portal/connectors, readOnly: true }
{{- range (include "portal.connectorSecrets" . | fromJsonArray) }}
- { name: secret-{{ . }}, mountPath: /etc/portal/secrets/{{ . }}, readOnly: true }
{{- end }}
{{- end }}
{{- end -}}

{{- define "portal.connectorVolumes" -}}
{{- if .Values.connectors }}
- name: connectors
  configMap:
    name: {{ include "portal.fullname" . }}-connectors
{{- range (include "portal.connectorSecrets" . | fromJsonArray) }}
- name: secret-{{ . }}
  secret:
    secretName: {{ . }}
{{- end }}
{{- end }}
{{- end -}}
