{{- define "shoplite.databaseUrl" -}}
{{- if .Values.postgres.enabled -}}
postgresql+psycopg://{{ .Values.postgres.user }}:$(POSTGRES_PASSWORD)@postgres:5432/{{ .Values.postgres.database }}
{{- else -}}
{{ required "database.url is required when postgres.enabled is false" .Values.database.url }}
{{- end -}}
{{- end -}}

{{- define "shoplite.redisUrl" -}}
{{- if .Values.redis.enabled -}}redis://redis:6379/0{{- else -}}{{ required "redisExternal.url is required when redis.enabled is false" .Values.redisExternal.url }}{{- end -}}
{{- end -}}

{{- define "shoplite.passwordSecret" -}}
{{- if .Values.postgres.existingSecret -}}{{ .Values.postgres.existingSecret }}{{- else -}}shoplite-postgres{{- end -}}
{{- end -}}
