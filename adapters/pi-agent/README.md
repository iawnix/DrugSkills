# Pi Agent Integration (CLI + Agent Skills, Zero MCP Overhead)

Pi Agent follows a minimalist philosophy (`bash` + file tools + `SKILL.md`). Because `cadd-agent-kit` provides a **dual-surface** design where every MCP tool is identically exposed via `cadd-cli` with JSON output, Pi Agent can use the full toolkit natively without running an MCP server.

## 1. Install or Expose `cadd-cli`
```bash
pip install -e /path/to/DrugSkills
# Or without installing into site-packages:
export PYTHONPATH="/path/to/DrugSkills/src:${PYTHONPATH:-}"
alias cadd-cli="python3 -m cadd_kit.cli"
```

## 2. Mount the Open-Standard Skills into Pi Agent
```bash
mkdir -p ~/.pi/agent/skills
for s in structure-prep mollib-curation hierarchical-docking md-simulation mmgbsa-mechanism hitopo retro-t5 cluster-dispatch; do
  ln -sfn "/path/to/DrugSkills/skills/$s" "$HOME/.pi/agent/skills/$s"
done
```

## 3. Usage Pattern Inside Pi Agent
Pi reads the `SKILL.md` workflow and invokes deterministic JSON commands directly:
```bash
cadd-cli env
cadd-cli tools
cadd-cli call audit_structure --args-json '{"pdb_path": "/path/to/complex.pdb"}'
cadd-cli call aggregate_screening_funnel --args-json '{"score_files": ["/path/to/scores.csv"], "top_k": 20}'
```
