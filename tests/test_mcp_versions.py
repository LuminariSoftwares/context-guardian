"""MCP protocol revisions (2026-12-17): the server is dual-era.

Legacy clients open with `initialize` (2025-11-25 and earlier) and are served
exactly as before. Modern clients (2026-07-28) send no handshake: every request
carries its protocol version in `_meta`, `server/discover` must answer, results
carry `resultType`, and an unsupported version gets UnsupportedProtocolVersion
(-32022) listing what is supported.
"""
import json
import subprocess
import sys
from pathlib import Path

import cg_mcp

ROOT = Path(__file__).resolve().parent.parent
META = "io.modelcontextprotocol/"
MODERN = "2026-07-28"


def _modern(method, params=None, version=MODERN, msg_id=1):
    p = dict(params or {})
    p["_meta"] = {META + "protocolVersion": version,
                  META + "clientInfo": {"name": "pytest", "version": "0"},
                  META + "clientCapabilities": {}}
    return cg_mcp.handle({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": p})


def test_initialize_accepts_2025_11_25():
    r = cg_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-11-25", "capabilities": {}}})
    assert r["result"]["protocolVersion"] == "2025-11-25"


def test_initialize_with_an_unknown_version_answers_the_newest_legacy_one():
    r = cg_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "1900-01-01", "capabilities": {}}})
    assert r["result"]["protocolVersion"] == "2025-11-25"


def test_older_legacy_versions_still_negotiate():
    for v in ("2025-06-18", "2025-03-26", "2024-11-05"):
        r = cg_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": v, "capabilities": {}}})
        assert r["result"]["protocolVersion"] == v


def test_server_discover_lists_versions_capabilities_and_identity():
    res = _modern("server/discover")["result"]
    assert res["resultType"] == "complete"
    assert res["supportedVersions"][0] == MODERN
    assert "2025-11-25" in res["supportedVersions"]
    assert "tools" in res["capabilities"]
    assert res["_meta"][META + "serverInfo"]["name"] == "context-guardian"
    assert isinstance(res["ttlMs"], int) and res["ttlMs"] > 0
    assert res["cacheScope"] in ("public", "private")


def test_server_discover_answers_a_bare_probe_too():
    r = cg_mcp.handle({"jsonrpc": "2.0", "id": 7, "method": "server/discover"})
    assert r["result"]["supportedVersions"][0] == MODERN


def test_modern_tools_list_is_cacheable_and_complete():
    res = _modern("tools/list")["result"]
    assert res["resultType"] == "complete"
    assert isinstance(res["ttlMs"], int) and res["cacheScope"] in ("public", "private")
    assert [t["name"] for t in res["tools"]] == [t["name"] for t in cg_mcp.TOOLS]


def test_modern_tools_call_marks_the_result_complete(tmp_path, monkeypatch):
    monkeypatch.setenv("GUARDIAN_SPAN_DIR", str(tmp_path))
    res = _modern("tools/call", {"name": "list_spans", "arguments": {}})["result"]
    assert res["resultType"] == "complete"
    assert res["_meta"][META + "serverInfo"]["name"] == "context-guardian"
    assert "content" in res


def test_unsupported_modern_version_is_error_32022_with_the_supported_list():
    r = _modern("tools/list", version="1900-01-01")
    assert r["error"]["code"] == -32022
    assert r["error"]["data"]["requested"] == "1900-01-01"
    assert MODERN in r["error"]["data"]["supported"]


def test_legacy_results_are_unchanged():
    r = cg_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert set(r["result"]) == {"tools"}


def test_a_dual_era_client_probe_over_stdio():
    """A dual-era client probes with server/discover first, then calls tools inline."""
    proc = subprocess.Popen([sys.executable, str(ROOT / "cg_mcp.py")], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    meta = {META + "protocolVersion": MODERN, META + "clientInfo": {"name": "t", "version": "0"},
            META + "clientCapabilities": {}}
    try:
        for i, method in enumerate(("server/discover", "tools/list"), start=1):
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method,
                                         "params": {"_meta": meta}}) + "\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            assert reply["id"] == i and reply["result"]["resultType"] == "complete"
    finally:
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
        proc.stdout.close()
        proc.stderr.close()
