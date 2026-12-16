#!/usr/bin/env bash
set -euo pipefail

# One-command deployment of DrugSkills to a remote HPC login node (e.g. hpc.example.edu)
# Usage: ./env/deploy_to_hpc.sh <ssh_host_or_alias> [remote_dir]

SSH_TARGET="${1:?Usage: ./env/deploy_to_hpc.sh <ssh_host_or_alias> [remote_dir]}"
REMOTE_DIR="${2:-~/soft/DrugSkills}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "[1/3] Creating remote directory ${SSH_TARGET}:${REMOTE_DIR} ..."
ssh -o BatchMode=yes "${SSH_TARGET}" "mkdir -p ${REMOTE_DIR}"

echo "[2/3] Syncing DrugSkills via rsync (excluding .venv / caches) ..."
rsync -az --delete \
  --exclude '.venv/' \
  --exclude '.pytest_cache/' \
  --exclude '__pycache__/' \
  --exclude '.cadd_jobs/' \
  "${REPO_ROOT}/" "${SSH_TARGET}:${REMOTE_DIR}/"

echo "[3/3] Running remote environment sanity check ..."
ssh -o BatchMode=yes "${SSH_TARGET}" "cd ${REMOTE_DIR} && ./setup.sh --check"
echo "[OK] DrugSkills deployed to ${SSH_TARGET}:${REMOTE_DIR}"
