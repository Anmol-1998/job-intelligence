#!/usr/bin/env bash
set -euo pipefail
backup_dir="${1:-/home/anmol/job-intelligence/backups}"
mkdir -p "$backup_dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
docker compose exec -T postgres pg_dump -U job_intelligence -d job_intelligence -Fc > "$backup_dir/job-intelligence-$stamp.dump"
find "$backup_dir" -type f -name 'job-intelligence-*.dump' -mtime +14 -delete
