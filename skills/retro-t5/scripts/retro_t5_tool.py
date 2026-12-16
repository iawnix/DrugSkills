#!/usr/bin/env python3
"""Zero-dependency HTTP + SSH helper client for the Retro T5 retrosynthesis skill."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_URL = os.environ.get("RETRO_T5_URL", "http://127.0.0.1:9007")
DEFAULT_SSH_HOST = "hpc.example.edu"
DEFAULT_REMOTE_REPO = "/path/to/retro_t5"


def _opener(url: str) -> urllib.request.OpenerDirector:
    # Bypass HTTP proxy for localhost requests per references/http-api.md
    if "127.0.0.1" in url or "localhost" in url or "::1" in url:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _http_json(method: str, url: str, payload: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _opener(url).open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return {"ok": True, "status": resp.status, "data": json.loads(body) if body else {}}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(err_body)
        except Exception:
            parsed = err_body
        return {"ok": False, "status": exc.code, "error": parsed}
    except Exception as exc:
        return {"ok": False, "status": None, "error": f"{type(exc).__name__}: {exc}"}


def cmd_list() -> dict[str, Any]:
    return {
        "skill": "retro-t5",
        "default_url": DEFAULT_URL,
        "default_remote": f"{DEFAULT_SSH_HOST}:{DEFAULT_REMOTE_REPO}",
        "commands": [
            {"name": "health", "description": "GET /health on RETRO_T5_URL (checks model_loaded and max_candidates)."},
            {"name": "remote-health", "description": "Check Retro T5 HTTP /health and repo presence on hpc.example.edu via SSH."},
            {"name": "predict", "description": "POST /api/predict single-step retrosynthesis prediction."},
            {"name": "cancel-predict", "description": "POST /api/cancel for a running prediction request_id."},
            {"name": "create-plan", "description": "POST /api/plans multi-step retrosynthesis route planning."},
            {"name": "get-plan", "description": "GET /api/plans/{id} poll plan status and route steps."},
            {"name": "cancel-plan", "description": "POST /api/plans/{id}/cancel."},
            {"name": "continue-plan", "description": "POST /api/plans/{id}/continue on an open leaf."},
            {"name": "molecules", "description": "POST /api/molecules canonical SMILES, formula, and MW lookup."},
        ],
    }


def cmd_remote_health(ssh_host: str, remote_repo: str, remote_port: int) -> dict[str, Any]:
    cmd = (
        f"test -f {remote_repo}/retro_mcp.py && echo REPO_OK || echo REPO_MISSING; "
        f"curl --noproxy '*' --silent --show-error --max-time 5 http://127.0.0.1:{remote_port}/health || echo SERVICE_DOWN"
    )
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", ssh_host, cmd],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    repo_ok = "REPO_OK" in lines
    health_payload: Any = None
    service_up = False
    for ln in lines:
        if ln.startswith("{"):
            try:
                health_payload = json.loads(ln)
                service_up = True
            except Exception:
                pass
    return {
        "ok": proc.returncode == 0 and repo_ok,
        "ssh_host": ssh_host,
        "remote_repo": remote_repo,
        "repo_found": repo_ok,
        "service_up": service_up,
        "health": health_payload,
        "stderr": proc.stderr.strip()[:300] if proc.returncode != 0 else "",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Retro T5 HTTP & remote-health client.")
    parser.add_argument(
        "action",
        nargs="?",
        choices=[
            "health", "remote-health", "predict", "cancel-predict",
            "create-plan", "get-plan", "cancel-plan", "continue-plan", "molecules",
        ],
    )
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--url", default=DEFAULT_URL, help="Retro T5 HTTP base URL (default: RETRO_T5_URL or http://127.0.0.1:9007).")
    parser.add_argument("--ssh-host", default=DEFAULT_SSH_HOST)
    parser.add_argument("--remote-repo", default=DEFAULT_REMOTE_REPO)
    parser.add_argument("--remote-port", type=int, default=9007)
    parser.add_argument("--plan-id", default=None, help="Plan UUID for get-plan / cancel-plan / continue-plan.")
    parser.add_argument("--args-json", default="{}", help="JSON request body for POST endpoints.")
    parser.add_argument("--timeout", type=int, default=60)
    ns = parser.parse_args()

    if ns.list or not ns.action:
        print(json.dumps(cmd_list(), indent=2, ensure_ascii=False))
        return

    base = ns.url.rstrip("/")
    payload = json.loads(ns.args_json) if ns.args_json else {}

    if ns.action == "health":
        res = _http_json("GET", f"{base}/health", timeout=min(ns.timeout, 15))
    elif ns.action == "remote-health":
        res = cmd_remote_health(ns.ssh_host, ns.remote_repo, ns.remote_port)
    elif ns.action == "predict":
        res = _http_json("POST", f"{base}/api/predict", payload=payload, timeout=max(ns.timeout, 180))
    elif ns.action == "cancel-predict":
        res = _http_json("POST", f"{base}/api/cancel", payload=payload, timeout=15)
    elif ns.action == "create-plan":
        res = _http_json("POST", f"{base}/api/plans", payload=payload, timeout=30)
    elif ns.action == "get-plan":
        if not ns.plan_id:
            raise SystemExit("--plan-id is required for get-plan")
        res = _http_json("GET", f"{base}/api/plans/{ns.plan_id}", timeout=30)
    elif ns.action == "cancel-plan":
        if not ns.plan_id:
            raise SystemExit("--plan-id is required for cancel-plan")
        res = _http_json("POST", f"{base}/api/plans/{ns.plan_id}/cancel", payload={}, timeout=30)
    elif ns.action == "continue-plan":
        if not ns.plan_id:
            raise SystemExit("--plan-id is required for continue-plan")
        res = _http_json("POST", f"{base}/api/plans/{ns.plan_id}/continue", payload=payload, timeout=30)
    elif ns.action == "molecules":
        res = _http_json("POST", f"{base}/api/molecules", payload=payload, timeout=30)
    else:
        raise SystemExit(f"Unsupported action: {ns.action}")

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("ok", False):
        sys.exit(1)


if __name__ == "__main__":
    main()
