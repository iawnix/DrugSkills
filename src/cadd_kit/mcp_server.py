"""Zero-dependency standard MCP Server (JSON-RPC 2.0 over stdio) exposing tools, Skills as resources/prompts, and cluster profiles."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_SRC_DIR = str(Path(__file__).resolve().parents[1])
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import cadd_kit.tools  # noqa: F401 - ensures all tools are registered
from cadd_kit import __version__
from cadd_kit.executors.profiles import list_profiles
from cadd_kit.registry import REGISTRY

SERVER_NAME = "cadd-agent-kit"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _discover_skills() -> dict[str, Path]:
    skills_dir = _repo_root() / "skills"
    found: dict[str, Path] = {}
    if skills_dir.exists():
        for md in sorted(skills_dir.glob("*/SKILL.md")):
            found[md.parent.name] = md
    return found


def _extract_skill_description(md_path: Path) -> str:
    text = md_path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if line.lower().startswith("description:"):
            return line.split(":", 1)[1].strip().strip('"').strip("'")
    return f"CADD workflow skill: {md_path.parent.name}"


class CaddMCPServer:
    """Pure-Python JSON-RPC 2.0 MCP server compatible with Antigravity, Codex, Claude Code, and DeepSeek Harness."""

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications have no id and expect no response
        if req_id is None:
            return None

        try:
            if method == "initialize":
                client_ver = params.get("protocolVersion", SUPPORTED_PROTOCOL_VERSIONS[0])
                chosen_ver = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
                return self._ok(req_id, {
                    "protocolVersion": chosen_ver,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": __version__},
                })

            if method == "ping":
                return self._ok(req_id, {})

            if method == "tools/list":
                return self._ok(req_id, {
                    "tools": [t.mcp_definition() for t in REGISTRY.list_tools()],
                })

            if method == "tools/call":
                name = params.get("name")
                arguments = params.get("arguments") or {}
                result = REGISTRY.invoke(name, arguments)
                payload_text = json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False)
                return self._ok(req_id, {
                    "content": [{"type": "text", "text": payload_text}],
                    "isError": not result.ok,
                })

            if method == "resources/list":
                resources = []
                for skill_name, md_path in _discover_skills().items():
                    resources.append({
                        "uri": f"cadd://skills/{skill_name}",
                        "name": f"skill:{skill_name}",
                        "description": _extract_skill_description(md_path),
                        "mimeType": "text/markdown",
                    })
                for prof_name, prof_path in sorted(list_profiles().items()):
                    resources.append({
                        "uri": f"cadd://profiles/{prof_name}",
                        "name": f"profile:{prof_name}",
                        "description": f"Cluster execution profile YAML ({prof_path.name})",
                        "mimeType": "text/yaml",
                    })
                return self._ok(req_id, {"resources": resources})

            if method == "resources/read":
                uri = str(params.get("uri", ""))
                if uri.startswith("cadd://skills/"):
                    skill_name = uri[len("cadd://skills/"):]
                    skills = _discover_skills()
                    if skill_name not in skills:
                        return self._err(req_id, -32602, f"Unknown skill resource: {uri}")
                    text = skills[skill_name].read_text(encoding="utf-8")
                    return self._ok(req_id, {
                        "contents": [{"uri": uri, "mimeType": "text/markdown", "text": text}],
                    })
                if uri.startswith("cadd://profiles/"):
                    prof_name = uri[len("cadd://profiles/"):]
                    profiles = list_profiles()
                    if prof_name not in profiles:
                        return self._err(req_id, -32602, f"Unknown profile resource: {uri}")
                    text = profiles[prof_name].read_text(encoding="utf-8")
                    return self._ok(req_id, {
                        "contents": [{"uri": uri, "mimeType": "text/yaml", "text": text}],
                    })
                return self._err(req_id, -32602, f"Unsupported resource URI: {uri}")

            if method == "prompts/list":
                prompts = []
                for skill_name, md_path in _discover_skills().items():
                    prompts.append({
                        "name": skill_name,
                        "description": _extract_skill_description(md_path),
                        "arguments": [],
                    })
                return self._ok(req_id, {"prompts": prompts})

            if method == "prompts/get":
                name = str(params.get("name", ""))
                skills = _discover_skills()
                if name not in skills:
                    return self._err(req_id, -32602, f"Unknown prompt/skill: {name}")
                text = skills[name].read_text(encoding="utf-8")
                return self._ok(req_id, {
                    "description": _extract_skill_description(skills[name]),
                    "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
                })

            return self._err(req_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            return self._err(req_id, -32603, f"Internal error: {type(exc).__name__}: {exc}")

    @staticmethod
    def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def serve_stdio(self) -> None:
        """Run newline-delimited JSON-RPC 2.0 MCP transport on stdin/stdout."""
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                resp = self._err(None, -32700, f"Parse error: {exc}")
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue
            resp = self.handle_request(msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def main() -> None:
    CaddMCPServer().serve_stdio()


if __name__ == "__main__":
    main()
