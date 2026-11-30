#!/usr/bin/env bash
set -Eeuo pipefail

project_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$project_dir"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is required for the isolated PostgreSQL release gate" >&2
  exit 1
fi
if ! command -v systemd-analyze >/dev/null 2>&1; then
  echo "systemd-analyze is required for the service-file release gate" >&2
  exit 1
fi

python_bin=.venv/bin/python
pytest_bin=.venv/bin/pytest
alembic_bin=.venv/bin/alembic
python_path=.
if [[ -x .deps/bin/pytest && -x .deps/bin/alembic ]]; then
  python_bin=$(sed -n '1s/^#!//' .deps/bin/pytest)
  pytest_bin=.deps/bin/pytest
  alembic_bin=.deps/bin/alembic
  python_path=.deps:.
fi
if [[ ! -x "$pytest_bin" || ! -x "$alembic_bin" ]]; then
  echo "Install the project test environment before running the release gate" >&2
  exit 1
fi

compose=(docker compose -f "$project_dir/compose.yaml" --project-directory "$project_dir")

echo "== static and deployment-file checks =="
"${compose[@]}" config --quiet
systemd-analyze verify ops/systemd/*.service ops/systemd/*.timer
"$project_dir/ops/validate-production-config.sh" "$project_dir"
PYTHONPATH="$python_path" "$python_bin" -m compileall -q job_intelligence migrations tests
git diff --check

echo "== isolated PostgreSQL checks on 127.0.0.1:54330 =="
POSTGRES_TEST_PASSWORD=test-local-only "${compose[@]}" up -d postgres-test
ready=0
for attempt in $(seq 1 30); do
  if "${compose[@]}" exec -T postgres-test pg_isready -U job_intelligence -d job_intelligence_test >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then
  echo "postgres-test did not become ready" >&2
  exit 1
fi

export JOB_INTELLIGENCE_DATABASE_URL=postgresql+psycopg://job_intelligence:test-local-only@127.0.0.1:54330/job_intelligence_test
export PYTHONPATH="$python_path"
"$alembic_bin" upgrade head
"$pytest_bin" -q
"$alembic_bin" check

echo "release checks passed"
