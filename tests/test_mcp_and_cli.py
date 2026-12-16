"""End-to-end JSON-RPC 2.0 stdio MCP server and CLI tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = str(REPO_ROOT / "src")


def _env() -> dict[str, str]:
    e = dict(os.environ)
    e["PYTHONPATH"] = SRC_DIR + (os.pathsep + e["PYTHONPATH"] if e.get("PYTHONPATH") else "")
    return e


def test_mcp_stdio_protocol_roundtrip():
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_cluster_profiles", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 6, "method": "resources/read", "params": {"uri": "cadd://skills/hierarchical-docking"}},
        {"jsonrpc": "2.0", "id": 7, "method": "prompts/list"},
        {"jsonrpc": "2.0", "id": 8, "method": "prompts/get", "params": {"name": "structure-prep"}},
    ]
    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"

    proc = subprocess.run(
        [sys.executable, "-m", "cadd_kit.mcp_server"],
        input=stdin_payload,
        capture_output=True,
        text=True,
        env=_env(),
        check=True,
    )
    responses = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    by_id = {r["id"]: r for r in responses}

    assert by_id[1]["result"]["serverInfo"]["name"] == "cadd-agent-kit"
    assert by_id[2]["result"] == {}
    assert len(by_id[3]["result"]["tools"]) == 26

    call_payload = json.loads(by_id[4]["result"]["content"][0]["text"])
    assert call_payload["ok"] is True
    assert any(p["name"] == "pbs_amber_gpu" for p in call_payload["data"]["profiles"])

    uris = [r["uri"] for r in by_id[5]["result"]["resources"]]
    assert "cadd://skills/structure-prep" in uris
    assert "cadd://skills/md-simulation" in uris
    assert "cadd://skills/mmgbsa-mechanism" in uris
    assert "cadd://skills/hitopo" in uris
    assert "cadd://skills/retro-t5" in uris
    assert "cadd://profiles/pbs_gpu" in uris

    skill_md = by_id[6]["result"]["contents"][0]["text"]
    assert "Hierarchical Molecular Docking" in skill_md

    prompt_names = [p["name"] for p in by_id[7]["result"]["prompts"]]
    assert "cluster-dispatch" in prompt_names
    assert "Structure Preparation" in by_id[8]["result"]["messages"][0]["content"]["text"]


def test_cli_env_tools_and_call():
    proc = subprocess.run(
        [sys.executable, "-m", "cadd_kit.cli", "tools"],
        capture_output=True,
        text=True,
        env=_env(),
        check=True,
    )
    data = json.loads(proc.stdout)
    assert data["tool_count"] == 26

    proc2 = subprocess.run(
        [sys.executable, "-m", "cadd_kit.cli", "call", "detect_environment", "--args-json", '{"profile_name": "pbs_gpu"}'],
        capture_output=True,
        text=True,
        env=_env(),
        check=True,
    )
    res = json.loads(proc2.stdout)
    assert res["ok"] is True
    assert res["data"]["active_profile"] == "pbs_gpu"
