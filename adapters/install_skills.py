#!/usr/bin/env python3
"""Emit or apply Harness integration configs for self-contained DrugSkills."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = REPO_ROOT / "skills"
SRC_DIR = str(REPO_ROOT / "src")
PROFILES_DIR = str(REPO_ROOT / "configs" / "profiles")


def _python_cmd() -> str:
    venv_py = REPO_ROOT / ".venv" / "bin" / "python"
    return str(venv_py) if venv_py.exists() else "python3"


def emit(harness: str) -> str:
    skill_dirs = sorted(p.parent for p in SKILLS_DIR.glob("*/SKILL.md"))
    py = _python_cmd()
    if harness == "antigravity":
        return json.dumps({
            "mcpServers": {
                "drug-skills": {
                    "command": py,
                    "args": ["-m", "cadd_kit.mcp_server"],
                    "env": {
                        "PYTHONPATH": SRC_DIR,
                        "CADD_KIT_PROFILES_DIR": PROFILES_DIR,
                    },
                }
            },
            "skillsDir": str(SKILLS_DIR),
        }, indent=2)
    if harness == "codex":
        lines = [
            "[mcp_servers.drug_skills]",
            f'command = "{py}"',
            'args = ["-m", "cadd_kit.mcp_server"]',
            "",
            "[mcp_servers.drug_skills.env]",
            f'PYTHONPATH = "{SRC_DIR}"',
            f'CADD_KIT_PROFILES_DIR = "{PROFILES_DIR}"',
            "",
            "# Symlink all 6 DrugSkills into Codex:",
            "mkdir -p ~/.agents/skills ~/.codex/skills",
        ]
        for sd in skill_dirs:
            lines.append(f'ln -sfn "{sd}" "$HOME/.agents/skills/{sd.name}"')
            lines.append(f'ln -sfn "{sd}" "$HOME/.codex/skills/{sd.name}"')
        return "\n".join(lines) + "\n"
    if harness == "pi-agent":
        lines = [
            f'export PYTHONPATH="{SRC_DIR}:${{PYTHONPATH:-}}"',
            f'export CADD_KIT_PROFILES_DIR="{PROFILES_DIR}"',
            f'alias cadd-cli="{py} -m cadd_kit.cli"',
            "mkdir -p ~/.pi/agent/skills",
        ]
        for sd in skill_dirs:
            lines.append(f'ln -sfn "{sd}" "$HOME/.pi/agent/skills/{sd.name}"')
        return "\n".join(lines) + "\n"
    if harness == "deepseek-harness":
        return json.dumps({
            "mcpServers": {
                "drug-skills": {
                    "transport": "stdio",
                    "command": py,
                    "args": ["-m", "cadd_kit.mcp_server"],
                    "env": {
                        "PYTHONPATH": SRC_DIR,
                        "CADD_KIT_PROFILES_DIR": PROFILES_DIR,
                    },
                }
            },
            "skillResources": [f"cadd://skills/{sd.name}" for sd in skill_dirs],
            "localSkillsDir": str(SKILLS_DIR),
        }, indent=2)
    raise ValueError(f"Unknown harness: {harness}")


def apply_install(harness: str) -> None:
    skill_dirs = sorted(p.parent for p in SKILLS_DIR.glob("*/SKILL.md"))
    home = Path.home()
    py = _python_cmd()

    if harness == "codex":
        for target_root in (home / ".agents" / "skills", home / ".codex" / "skills"):
            target_root.mkdir(parents=True, exist_ok=True)
            for sd in skill_dirs:
                link = target_root / sd.name
                if link.is_symlink() or link.exists():
                    link.unlink()
                os.symlink(sd, link)
        cfg_path = home / ".codex" / "config.toml"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        existing = cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else ""
        if "[mcp_servers.drug_skills]" not in existing:
            snippet = (
                "\n[mcp_servers.drug_skills]\n"
                f'command = "{py}"\n'
                'args = ["-m", "cadd_kit.mcp_server"]\n\n'
                "[mcp_servers.drug_skills.env]\n"
                f'PYTHONPATH = "{SRC_DIR}"\n'
                f'CADD_KIT_PROFILES_DIR = "{PROFILES_DIR}"\n'
            )
            cfg_path.write_text(existing + snippet, encoding="utf-8")
            print(f"[OK] Appended [mcp_servers.drug_skills] to {cfg_path}")
        else:
            print(f"[OK] [mcp_servers.drug_skills] already present in {cfg_path}")
        print(f"[OK] Symlinked {len(skill_dirs)} skills into ~/.agents/skills and ~/.codex/skills")
    elif harness == "pi-agent":
        target_root = home / ".pi" / "agent" / "skills"
        target_root.mkdir(parents=True, exist_ok=True)
        for sd in skill_dirs:
            link = target_root / sd.name
            if link.is_symlink() or link.exists():
                link.unlink()
            os.symlink(sd, link)
        print(f"[OK] Symlinked {len(skill_dirs)} skills into {target_root}")
    else:
        print(emit(harness))
        print(f"\n# Note: paste the JSON above into your {harness} MCP configuration.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Emit or apply Harness integration for DrugSkills.")
    parser.add_argument("harness", choices=["antigravity", "codex", "pi-agent", "deepseek-harness"])
    parser.add_argument("--apply", action="store_true", help="Write symlinks and MCP config directly (codex / pi-agent).")
    args = parser.parse_args()
    if args.apply:
        apply_install(args.harness)
    else:
        print(emit(args.harness))


if __name__ == "__main__":
    main()
