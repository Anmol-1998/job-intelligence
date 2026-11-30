#!/usr/bin/env bash
set -euo pipefail

project_dir=/home/anmol/job-intelligence

if [[ ! -f "$project_dir/.env" ]]; then
  echo "Missing $project_dir/.env" >&2
  exit 1
fi

if [[ ! -x "$project_dir/.venv/bin/career-crawler" ]]; then
  echo "Missing project virtual environment; run .venv/bin/python -m pip install -e '.[test]'" >&2
  exit 1
fi

chmod 0600 "$project_dir/.env"
docker compose -f "$project_dir/compose.yaml" --project-directory "$project_dir" up -d postgres

sudo install -m 0644 "$project_dir/ops/systemd/career-crawler.service" /etc/systemd/system/career-crawler.service
sudo install -m 0644 "$project_dir/ops/systemd/career-crawler.timer" /etc/systemd/system/career-crawler.timer
sudo install -m 0644 "$project_dir/ops/systemd/job-intelligence-web.service" /etc/systemd/system/job-intelligence-web.service
sudo install -m 0644 "$project_dir/ops/systemd/job-intelligence-worker.service" /etc/systemd/system/job-intelligence-worker.service
sudo install -m 0644 "$project_dir/ops/systemd/job-intelligence-worker.timer" /etc/systemd/system/job-intelligence-worker.timer
sudo systemctl daemon-reload
sudo systemctl enable --now job-intelligence-web.service
sudo systemctl enable --now job-intelligence-worker.timer
sudo systemctl enable --now career-crawler.timer

echo "Web UI enabled at http://127.0.0.1:8090/ui"
echo "Crawler timer enabled: first run after boot, then every 30 minutes while the system is on"
echo "Inspect crawler runs with:"
echo "  systemctl list-timers career-crawler.timer"
echo "  journalctl -u career-crawler.service --since today --no-pager"
