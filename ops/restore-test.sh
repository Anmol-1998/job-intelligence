#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 /absolute/path/to/job-intelligence-*.dump" >&2
  exit 2
fi

dump_path="$1"
if [[ ! -f "$dump_path" ]]; then
  echo "backup does not exist: $dump_path" >&2
  exit 2
fi

case "$(basename "$dump_path")" in
  job-intelligence-*.dump) ;;
  *) echo "refusing unexpected backup filename: $dump_path" >&2; exit 2 ;;
esac

restore_db="job_intelligence_restore_test_$(date -u +%Y%m%d%H%M%S)_$$"
container_dump="/tmp/${restore_db}.dump"

cleanup() {
  docker compose exec -T postgres dropdb -U job_intelligence --if-exists "$restore_db" >/dev/null 2>&1 || true
  docker compose exec -T postgres rm -f "$container_dump" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker compose cp "$dump_path" "postgres:${container_dump}"
docker compose exec -T postgres pg_restore --list "$container_dump" >/dev/null
docker compose exec -T postgres createdb -U job_intelligence "$restore_db"
docker compose exec -T postgres pg_restore -U job_intelligence -d "$restore_db" --exit-on-error "$container_dump"

tables=(companies jobs raw_job_observations crawl_runs crawl_attempts verification_attempts company_discovery_sources)
for table in "${tables[@]}"; do
  source_count="$(docker compose exec -T postgres psql -U job_intelligence -d job_intelligence -Atc "SELECT count(*) FROM ${table}")"
  restored_count="$(docker compose exec -T postgres psql -U job_intelligence -d "$restore_db" -Atc "SELECT count(*) FROM ${table}")"
  if [[ "$source_count" != "$restored_count" ]]; then
    echo "count mismatch for ${table}: source=${source_count} restored=${restored_count}" >&2
    exit 1
  fi
  echo "${table}=${restored_count}"
done

echo "restore_test=PASS database=${restore_db}"
