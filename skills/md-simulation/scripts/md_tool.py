#!/usr/bin/env python3
"""Self-contained runner script for the md-simulation skill (All-atom AMBER MD system preparation, GPU pipeline dispatch, and convergence auditing)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = str(REPO_ROOT / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
os.environ.setdefault("CADD_KIT_PROFILES_DIR", str(REPO_ROOT / "configs" / "profiles"))

import cadd_kit.tools  # noqa: F401
from cadd_kit.registry import REGISTRY

ALLOWED_TOOLS = ['prepare_md_system', 'submit_md_pipeline', 'analyze_md_output']


def main() -> None:
    parser = argparse.ArgumentParser(description="md-simulation: All-atom AMBER MD system preparation, GPU pipeline dispatch, and convergence auditing")
    parser.add_argument("tool", nargs="?", choices=ALLOWED_TOOLS, help="Tool name to invoke.")
    parser.add_argument("--list", action="store_true", help="List tools & JSON schemas bundled with this skill.")
    parser.add_argument("--args-json", default="{}", help="JSON object of tool arguments.")
    parser.add_argument("--args-file", default=None, help="Path to JSON file of tool arguments.")
    ns = parser.parse_args()

    if ns.list or not ns.tool:
        items = []
        for name in ALLOWED_TOOLS:
            t = REGISTRY.get(name)
            items.append({"name": t.name, "description": t.description, "inputSchema": t.input_model.model_json_schema()})
        print(json.dumps({"skill": "md-simulation", "tools": items}, indent=2, ensure_ascii=False))
        return

    raw_args = json.loads(Path(ns.args_file).read_text(encoding="utf-8")) if ns.args_file else json.loads(ns.args_json)
    res = REGISTRY.invoke(ns.tool, raw_args)
    print(json.dumps(res.model_dump(mode="json"), indent=2, ensure_ascii=False))
    if not res.ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
