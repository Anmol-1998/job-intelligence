#!/usr/bin/env bash
set -euo pipefail

project_dir=${1:-/home/anmol/job-intelligence}
env_file="$project_dir/.env"

if [[ ! -f "$env_file" ]]; then
  echo "Missing $env_file" >&2
  exit 1
fi

mode=$(stat -c '%a' "$env_file")
if [[ "$mode" != "600" ]]; then
  echo "$env_file must have mode 0600 (found $mode)" >&2
  exit 1
fi

value_for() {
  local key=$1 line value
  line=$(grep -E "^${key}=" "$env_file" | tail -n 1 || true)
  if [[ -z "$line" ]]; then
    echo "Missing $key in $env_file" >&2
    exit 1
  fi
  value=${line#*=}
  value=${value#\"}
  value=${value%\"}
  printf '%s' "$value"
}

reject_placeholder() {
  local key=$1 value
  value=$(value_for "$key")
  if [[ -z "$value" || "$value" == *replace-with* || "$value" == *local-development-only* ]]; then
    echo "$key is empty or still uses a development placeholder" >&2
    exit 1
  fi
  if [[ ${#value} -lt 32 ]]; then
    echo "$key must contain at least 32 characters" >&2
    exit 1
  fi
}

reject_placeholder POSTGRES_PASSWORD
reject_placeholder JOB_INTELLIGENCE_API_TOKEN
reject_placeholder JOB_INTELLIGENCE_UI_SESSION_SECRET

bind_host=$(value_for JOB_INTELLIGENCE_BIND_HOST)
cookie_secure=$(value_for JOB_INTELLIGENCE_UI_COOKIE_SECURE)
if [[ "$bind_host" != "127.0.0.1" && "$bind_host" != "::1" && "$cookie_secure" != "true" ]]; then
  echo "Non-loopback binding requires JOB_INTELLIGENCE_UI_COOKIE_SECURE=true behind HTTPS" >&2
  exit 1
fi

database_url=$(value_for JOB_INTELLIGENCE_DATABASE_URL)
if [[ "$database_url" == *54330* || "$database_url" == *job_intelligence_test* ]]; then
  echo "Production DATABASE_URL points at the isolated test database" >&2
  exit 1
fi

echo "production configuration preflight passed"
