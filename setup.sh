#!/usr/bin/env bash
set -euo pipefail

# DrugSkills One-Click Setup & Verification Script
# Usage:
#   ./setup.sh                  # Create .venv (uv or venv), install editable package, run checks
#   ./setup.sh --with-chem      # Also install rdkit + vina + pandas into .venv
#   ./setup.sh --conda          # Create Conda/Mamba env from env/environment.yml (includes OpenBabel + RDKit + Vina)
#   ./setup.sh --check          # Zero-network check using active/system Python + run pytest & skill script smoke test
#   ./setup.sh --install-codex  # Also mount Skills + MCP into ~/.codex and ~/.agents/skills
#   ./setup.sh --install-pi     # Also symlink Skills into ~/.pi/agent/skills

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE="venv"
WITH_CHEM=0
INSTALL_CODEX=0
INSTALL_PI=0

for arg in "$@"; do
  case "$arg" in
    --check) MODE="check" ;;
    --conda) MODE="conda" ;;
    --with-chem) WITH_CHEM=1 ;;
    --install-codex) INSTALL_CODEX=1 ;;
    --install-pi) INSTALL_PI=1 ;;
    -h|--help)
      sed -n '3,11p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

PYTHON_BIN="python3"

if [[ "$MODE" == "conda" ]]; then
  CONDA_CMD="$(command -v mamba || command -v micromamba || command -v conda || true)"
  if [[ -z "$CONDA_CMD" ]]; then
    echo "Error: neither mamba, micromamba, nor conda found in PATH." >&2
    exit 1
  fi
  echo "[setup] Creating/updating Conda environment 'drugskills' via ${CONDA_CMD} ..."
  "${CONDA_CMD}" env update -f "${REPO_ROOT}/env/environment.yml" --prune || \
    "${CONDA_CMD}" env create -f "${REPO_ROOT}/env/environment.yml"
  echo "[setup] Done. Activate with: conda activate drugskills"
  exit 0
fi

if [[ "$MODE" == "venv" ]]; then
  VENV_DIR="${REPO_ROOT}/.venv"
  if command -v uv >/dev/null 2>&1; then
    echo "[setup] Creating virtual environment with uv at ${VENV_DIR} ..."
    uv venv "${VENV_DIR}" --allow-existing
    EXTRAS=""
    [[ "$WITH_CHEM" -eq 1 ]] && EXTRAS="[chem,dev]" || EXTRAS="[dev]"
    uv pip install --python "${VENV_DIR}/bin/python" -e "${REPO_ROOT}${EXTRAS}"
  else
    echo "[setup] Creating virtual environment with python3 -m venv at ${VENV_DIR} ..."
    python3 -m venv "${VENV_DIR}"
    EXTRAS=""
    [[ "$WITH_CHEM" -eq 1 ]] && EXTRAS="[chem,dev]" || EXTRAS="[dev]"
    "${VENV_DIR}/bin/pip" install --upgrade pip
    "${VENV_DIR}/bin/pip" install -e "${REPO_ROOT}${EXTRAS}"
  fi
  PYTHON_BIN="${VENV_DIR}/bin/python"
fi

echo "[check] Verifying environment & 26 MCP/CLI tools with ${PYTHON_BIN} ..."
export PYTHONPATH="${REPO_ROOT}/src:${PYTHONPATH:-}"
export CADD_KIT_PROFILES_DIR="${REPO_ROOT}/configs/profiles"

"${PYTHON_BIN}" "${REPO_ROOT}/src/cadd_kit/cli.py" env

echo "[check] Smoke-testing all 8 bundled Skill scripts ..."
for s in \
  skills/cluster-dispatch/scripts/cluster_tool.py \
  skills/structure-prep/scripts/structure_tool.py \
  skills/mollib-curation/scripts/mollib_tool.py \
  skills/hierarchical-docking/scripts/docking_tool.py \
  skills/md-simulation/scripts/md_tool.py \
  skills/mmgbsa-mechanism/scripts/mmgbsa_tool.py \
  skills/hitopo/scripts/hitopo_tool.py \
  skills/retro-t5/scripts/retro_t5_tool.py; do
  "${PYTHON_BIN}" "${REPO_ROOT}/${s}" --list >/dev/null
  echo "  [OK] ${s}"
done

if "${PYTHON_BIN}" -m pytest --version >/dev/null 2>&1; then
  echo "[check] Running pytest test suite ..."
  (cd "${REPO_ROOT}" && "${PYTHON_BIN}" -m pytest -q)
else
  echo "[warn] pytest not installed in ${PYTHON_BIN}; skipping test suite."
fi

if [[ "$INSTALL_CODEX" -eq 1 ]]; then
  "${PYTHON_BIN}" "${REPO_ROOT}/adapters/install_skills.py" codex --apply
fi
if [[ "$INSTALL_PI" -eq 1 ]]; then
  "${PYTHON_BIN}" "${REPO_ROOT}/adapters/install_skills.py" pi-agent --apply
fi

echo "[OK] DrugSkills environment check complete."
