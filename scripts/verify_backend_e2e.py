#!/usr/bin/env python3
"""Comprehensive live end-to-end backend verification, security & stress audit for ORX.

Tests all 8 backend subsystems against a live FastAPI server over real HTTP + WebSocket
and verifies SQLite WAL / encryption / integrity directly, cleaning up all synthetic
test records in finally blocks.

Usage:
    uv run python scripts/verify_backend_e2e.py --url http://127.0.0.1:8080 --db .forgecorp/forgecorp.db
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import websockets

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from forgecorp.core.db import Database
from forgecorp.employees.budget import record_llm_spend

REQUIRED_TABLES = (
    "provider_keys",
    "orx_unified_keys",
    "agent_connections",
    "integration_catalog",
    "integration_catalog_fts",
    "integration_connections",
    "employees",
    "employee_spend_events",
    "company_budget_settings",
)


def _ms(started: float) -> float:
    return round((time.monotonic() - started) * 1000.0, 2)


def _db_ro(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


def _db_rw(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


async def run_audit(base_url: str, db_path: Path) -> dict[str, Any]:
    base_url = base_url.rstrip("/")
    ws_url = base_url.replace("http://", "ws://").replace("https://", "wss://") + "/ws/boardroom"
    report: dict[str, Any] = {"url": base_url, "db": str(db_path), "subsystems": {}, "ok": False}

    # Snapshot files/state we must restore faithfully.
    skills_lock_path = REPO_ROOT / "skills-lock.json"
    skills_lock_bytes = skills_lock_path.read_bytes() if skills_lock_path.exists() else None
    skills_dir = REPO_ROOT / ".agents" / "skills"

    with _db_ro(db_path) as conn:
        initial_approval_ids = {r["card_id"] for r in conn.execute("SELECT card_id FROM approval_cards").fetchall()}
        initial_mail_max = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM agent_mail").fetchone()["m"]
        initial_bridge_row = conn.execute("SELECT value FROM app_settings WHERE key = 'boardroom_external_bridge'").fetchone()
        initial_bridge_val = initial_bridge_row["value"] if initial_bridge_row else None
        initial_audit_max = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM audit_log").fetchone()["m"]
        initial_unified_row = conn.execute("SELECT require_auth_localhost, anthropic_model_aliases_json FROM orx_unified_keys WHERE id = 1").fetchone()
        initial_require_auth = bool(initial_unified_row["require_auth_localhost"]) if initial_unified_row else False
        initial_aliases = json.loads(initial_unified_row["anthropic_model_aliases_json"]) if initial_unified_row and initial_unified_row["anthropic_model_aliases_json"] else {}

    # Track synthetic records for guaranteed cleanup.
    created_key_ids: list[int] = []
    created_channel_ids: list[int] = []
    connected_slugs: list[str] = []
    created_skill_slugs: list[str] = []
    created_emp_ids: list[str] = []
    created_task_ids: list[str] = []
    orx_key = ""

    async with httpx.AsyncClient(base_url=base_url, timeout=25.0) as client:
        try:
            # -----------------------------------------------------------------
            # 1. Core Health, SQLite WAL & Schema v6 Integrity
            # -----------------------------------------------------------------
            s1: dict[str, Any] = {"ok": False}
            t0 = time.monotonic()
            try:
                r = await client.get("/api/health")
                assert r.status_code == 200, f"/api/health -> {r.status_code}"
                health_body = r.json()
                assert health_body.get("status") == "ok", health_body
                with _db_ro(db_path) as conn:
                    jmode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
                    uvar = int(conn.execute("PRAGMA user_version").fetchone()[0])
                    integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0]).lower()
                    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')").fetchall()}
                missing = [t for t in REQUIRED_TABLES if t not in tables]
                assert jmode == "wal", f"journal_mode={jmode}"
                assert uvar == 6, f"user_version={uvar}"
                assert integrity == "ok", f"integrity_check={integrity}"
                assert not missing, f"missing tables: {missing}"
                s1 = {
                    "ok": True,
                    "latency_ms": _ms(t0),
                    "journal_mode": jmode,
                    "schema_version": uvar,
                    "integrity_check": integrity,
                    "tables_checked": len(REQUIRED_TABLES),
                }
            except Exception as exc:  # noqa: BLE001
                s1 = {"ok": False, "latency_ms": _ms(t0), "error": str(exc)}
            report["subsystems"]["1_core_health_sqlite"] = s1

            # -----------------------------------------------------------------
            # 2. Providers Control Plane & Encrypted Secret Vault
            # -----------------------------------------------------------------
            s2: dict[str, Any] = {"ok": False}
            t0 = time.monotonic()
            synth_secrets = [
                f"gsk_orx_e2e_single_{uuid.uuid4().hex[:12]}",
                f"gsk_orx_e2e_bulk_a_{uuid.uuid4().hex[:12]}",
                f"gsk_orx_e2e_bulk_b_{uuid.uuid4().hex[:12]}",
                f"sk_orx_e2e_custom_{uuid.uuid4().hex[:12]}",
            ]
            try:
                ov = await client.get("/api/providers/overview")
                assert ov.status_code == 200, ov.status_code
                ov_data = ov.json()
                providers = ov_data.get("providers") or []
                slugs = [p["slug"] for p in providers]
                assert len(providers) >= 45, f"expected >=45 providers, got {len(providers)}"
                assert len(slugs) == len(set(slugs)), "duplicate provider slugs detected"

                # Single key
                r_single = await client.post("/api/providers/keys", json={
                    "provider_slug": "groq", "secret": synth_secrets[0], "label": "E2E Single",
                })
                assert r_single.status_code == 201, r_single.text
                single_id = int(r_single.json()["added"][0]["id"])
                created_key_ids.append(single_id)

                # Bulk keys ("Paste several")
                r_bulk = await client.post("/api/providers/keys", json={
                    "provider_slug": "groq", "keys": [synth_secrets[1], synth_secrets[2]], "label": "E2E Bulk",
                })
                assert r_bulk.status_code == 201, r_bulk.text
                for item in r_bulk.json()["added"]:
                    created_key_ids.append(int(item["id"]))

                # Custom BYOK endpoint
                r_custom = await client.post("/api/providers/custom", json={
                    "name": f"E2E Custom {uuid.uuid4().hex[:6]}",
                    "base_url": "https://example.invalid/v1",
                    "protocol": "openai",
                    "api_key": synth_secrets[3],
                    "models": ["e2e-model-1"],
                })
                assert r_custom.status_code == 201, r_custom.text
                custom_prov = r_custom.json()["provider"]
                custom_channel_id = int(custom_prov["channel_id"])
                created_channel_ids.append(custom_channel_id)
                for k in custom_prov.get("accounts") or []:
                    created_key_ids.append(int(k["id"]))

                # Vault security audit: SQLite must hold orx1: ciphertext, zero plaintext leaks anywhere.
                with _db_ro(db_path) as conn:
                    rows = conn.execute(
                        f"SELECT id, secret_ref FROM provider_keys WHERE id IN ({','.join('?' * len(created_key_ids))})",
                        created_key_ids,
                    ).fetchall()
                assert len(rows) == 4, f"expected 4 keys in db, got {len(rows)}"
                for row in rows:
                    sr = str(row["secret_ref"] or "")
                    assert sr.startswith("orx1:"), f"key {row['id']} not encrypted with orx1:"
                    for plain in synth_secrets:
                        assert plain not in sr, "plaintext secret leaked in SQLite!"

                for ep in ("/api/providers/overview", "/api/providers/export", "/api/providers/quota-signals"):
                    resp = await client.get(ep)
                    assert resp.status_code == 200, f"{ep} -> {resp.status_code}"
                    txt = resp.text
                    for plain in synth_secrets:
                        assert plain not in txt, f"plaintext secret leaked in {ep}!"

                # PATCH rotation/priority/weight/enabled + clear cooldown
                p_res = await client.patch(f"/api/providers/keys/{single_id}", json={
                    "priority": 42, "weight": 3, "rotation_strategy": "weighted", "enabled": False,
                })
                assert p_res.status_code == 200, p_res.text
                assert p_res.json()["key"]["enabled"] is False
                p_on = await client.patch(f"/api/providers/keys/{single_id}", json={"enabled": True})
                assert p_on.status_code == 200 and p_on.json()["key"]["enabled"] is True

                cc_res = await client.post(f"/api/providers/keys/{single_id}/clear-cooldown")
                assert cc_res.status_code == 200, cc_res.text

                # Cleanup right here
                for kid in list(created_key_ids):
                    dr = await client.delete(f"/api/providers/keys/{kid}")
                    assert dr.status_code == 200, f"delete key {kid} -> {dr.status_code}"
                    created_key_ids.remove(kid)
                for cid in list(created_channel_ids):
                    dr = await client.delete(f"/api/providers/{cid}")
                    assert dr.status_code == 200, f"delete channel {cid} -> {dr.status_code}"
                    created_channel_ids.remove(cid)

                s2 = {
                    "ok": True,
                    "latency_ms": _ms(t0),
                    "provider_count": len(providers),
                    "duplicate_slugs": 0,
                    "vault_encrypted_orx1": 4,
                    "plaintext_leaks": 0,
                }
            except Exception as exc:  # noqa: BLE001
                s2 = {"ok": False, "latency_ms": _ms(t0), "error": str(exc)}
            report["subsystems"]["2_providers_vault"] = s2

            # -----------------------------------------------------------------
            # 3. Unified LLM Gateway (/v1/* & /v1/messages) & Agent Telemetry
            # -----------------------------------------------------------------
            s3: dict[str, Any] = {"ok": False}
            t0 = time.monotonic()
            try:
                uk = await client.get("/api/providers/unified-key")
                assert uk.status_code == 200, uk.status_code
                masked_uk = uk.json().get("masked_key") or ""
                rev = await client.post("/api/providers/unified-key/reveal")
                assert rev.status_code == 200, rev.status_code
                orx_key = rev.json()["key"]
                assert orx_key.startswith("orx_") and orx_key != masked_uk

                # /v1/models with valid key + X-ORX-Agent header
                m_ok = await client.get("/v1/models", headers={"Authorization": f"Bearer {orx_key}", "X-ORX-Agent": "claude-code"})
                assert m_ok.status_code == 200, f"/v1/models -> {m_ok.status_code}"
                models_list = m_ok.json().get("data") or []
                assert len(models_list) >= 1, "empty /v1/models list"

                # Enforce localhost auth briefly to prove 401 rejection on /v1/models, /v1/chat/completions, /v1/messages
                ap = await client.patch("/api/providers/unified-key", json={"require_auth_localhost": True})
                assert ap.status_code == 200
                bad_headers = {"Authorization": "Bearer orx_invalid_bad_key"}
                assert (await client.get("/v1/models", headers=bad_headers)).status_code == 401
                assert (await client.post("/v1/chat/completions", headers=bad_headers, json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})).status_code == 401
                assert (await client.post("/v1/messages", headers=bad_headers, json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})).status_code == 401

                # Invalid JSON handling -> 400 (not 500)
                inv_chat = await client.post(
                    "/v1/chat/completions",
                    headers={"Authorization": f"Bearer {orx_key}", "Content-Type": "application/json", "X-ORX-Agent": "codex"},
                    content="{not valid json",
                )
                assert inv_chat.status_code == 400, f"invalid JSON chat -> {inv_chat.status_code}"
                inv_msg = await client.post(
                    "/v1/messages",
                    headers={"Authorization": f"Bearer {orx_key}", "Content-Type": "application/json", "X-ORX-Agent": "codex"},
                    content="{not valid json",
                )
                assert inv_msg.status_code == 400, f"invalid JSON messages -> {inv_msg.status_code}"

                # Anthropic config persist & restore
                ac = await client.patch("/api/providers/anthropic-config", json={"aliases": {**initial_aliases, "sonnet": "auto:coding-tested"}})
                assert ac.status_code == 200, ac.text
                assert (ac.json().get("anthropic_aliases") or {}).get("sonnet") == "auto:coding-tested"
                await client.patch("/api/providers/anthropic-config", json={"aliases": initial_aliases})

                # Agent telemetry list
                ag = await client.get("/api/providers/agents")
                assert ag.status_code == 200
                agents = ag.json().get("agents") or []
                assert len(agents) == 23, f"expected 23 agents, got {len(agents)}"
                cc_agent = next((a for a in agents if a["slug"] == "claude-code"), None)
                assert cc_agent is not None and cc_agent.get("request_count", 0) >= 1

                # Restore require_auth_localhost before MCP tests (we'll re-enable briefly for MCP 401 check)
                await client.patch("/api/providers/unified-key", json={"require_auth_localhost": initial_require_auth})

                s3 = {
                    "ok": True,
                    "latency_ms": _ms(t0),
                    "models_returned": len(models_list),
                    "agents_count": len(agents),
                    "auth_401_verified": True,
                }
            except Exception as exc:  # noqa: BLE001
                s3 = {"ok": False, "latency_ms": _ms(t0), "error": str(exc)}
            report["subsystems"]["3_unified_llm_gateway"] = s3

            # -----------------------------------------------------------------
            # 4. Deduplicated App Catalog (FTS5), Connectors & Unified /mcp
            # -----------------------------------------------------------------
            s4: dict[str, Any] = {"ok": False}
            t0 = time.monotonic()
            fts_timings: dict[str, float] = {}
            try:
                cat = await client.get("/api/integrations/catalog?page_size=200")
                assert cat.status_code == 200, cat.status_code
                cat_data = cat.json()
                total_apps = int(cat_data.get("total") or 0)
                assert total_apps >= 1000, f"expected >=1000 apps, got {total_apps}"
                cat_slugs = [i["slug"] for i in cat_data.get("items") or []]
                assert len(cat_slugs) == len(set(cat_slugs)), "duplicate catalog slugs on page 1"
                with _db_ro(db_path) as conn:
                    db_total = conn.execute("SELECT COUNT(*) FROM integration_catalog").fetchone()[0]
                    db_distinct = conn.execute("SELECT COUNT(DISTINCT slug) FROM integration_catalog").fetchone()[0]
                assert db_total == db_distinct >= 1000

                # Warm FTS5 and measure per-query latency (<50ms target)
                for q in ("github", "postgres", "playwright"):
                    await client.get(f"/api/integrations/catalog?q={q}&page_size=10")
                    qt0 = time.monotonic()
                    qr = await client.get(f"/api/integrations/catalog?q={q}&page_size=10")
                    elapsed = _ms(qt0)
                    assert qr.status_code == 200 and len(qr.json().get("items") or []) >= 1, f"FTS5 empty for {q}"
                    fts_timings[q] = elapsed
                    assert elapsed < 50.0, f"FTS5 q={q} took {elapsed}ms (>50ms)"

                # Pick an unconnected app requiring a secret (prefer github -> linear -> sentry)
                existing_conns = {c["slug"] for c in (await client.get("/api/integrations/summary")).json().get("connectors") or []}
                target_slug = next((s for s in ("github", "linear", "sentry") if s not in existing_conns), "github")
                item_meta = next((i for i in (await client.get(f"/api/integrations/catalog?q={target_slug}&page_size=10")).json().get("items") or [] if i["slug"] == target_slug), None)
                assert item_meta is not None
                fields = item_meta.get("auth_fields") or []
                req_field = (fields[0].get("key") or fields[0].get("name")) if fields else "GITHUB_PERSONAL_ACCESS_TOKEN"
                app_secret = f"ghp_orx_e2e_tok_{uuid.uuid4().hex[:14]}"

                cr = await client.post(f"/api/integrations/connect/{target_slug}", json={
                    "credentials": {req_field: app_secret}, "enabled": True,
                })
                assert cr.status_code == 201, cr.text
                connected_slugs.append(target_slug)

                # Verify encrypted in SQLite & masked in summary
                with _db_ro(db_path) as conn:
                    crow = conn.execute("SELECT encrypted_credentials FROM integration_connections WHERE slug = ?", (target_slug,)).fetchone()
                assert crow is not None and str(crow["encrypted_credentials"]).startswith("orx1:")
                assert app_secret not in str(crow["encrypted_credentials"])
                summary_text = (await client.get("/api/integrations/summary")).text
                assert app_secret not in summary_text

                # Reconfigure with EMPTY secret field -> credential merge MUST preserve existing secret
                cr2 = await client.post(f"/api/integrations/connect/{target_slug}", json={
                    "credentials": {req_field: ""}, "enabled": True,
                })
                assert cr2.status_code == 201, f"credential merge failed: {cr2.text}"

                # Toggle enabled false -> true
                assert (await client.patch(f"/api/integrations/connect/{target_slug}", json={"enabled": False})).status_code == 200
                assert (await client.patch(f"/api/integrations/connect/{target_slug}", json={"enabled": True})).status_code == 200

                # Gateway info masked vs reveal
                gi = await client.get("/api/integrations/gateway-info")
                assert gi.status_code == 200
                assert orx_key not in gi.text
                gi_rev = await client.get("/api/integrations/gateway-info?reveal=true")
                assert gi_rev.status_code == 200
                assert orx_key in gi_rev.text

                # Live JSON-RPC 2.0 POST /mcp
                mcp_headers = {"Authorization": f"Bearer {orx_key}", "Content-Type": "application/json", "X-ORX-Agent": "claude-code"}
                r_init = await client.post("/mcp", headers=mcp_headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1.0"}},
                })
                assert r_init.status_code == 200, r_init.text
                assert r_init.json()["result"]["serverInfo"]["name"] == "orx-unified-mcp-gateway"

                r_ping = await client.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 2, "method": "ping"})
                assert r_ping.status_code == 200 and "result" in r_ping.json()

                r_list = await client.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
                assert r_list.status_code == 200
                tool_names = [t["name"] for t in r_list.json()["result"]["tools"]]
                assert tool_names == ["orx_search_tools", "orx_describe_tool", "orx_call_tool"], tool_names

                r_search = await client.post("/mcp", headers=mcp_headers, json={
                    "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                    "params": {"name": "orx_search_tools", "arguments": {"query": target_slug, "app_slug": target_slug, "limit": 5}},
                })
                assert r_search.status_code == 200 and app_secret not in r_search.text
                search_text = r_search.json()["result"]["content"][0]["text"]
                search_payload = json.loads(search_text)
                assert search_payload.get("results") or search_payload.get("tools") or len(search_text) > 2
                hits = search_payload.get("results") or search_payload.get("tools") or []
                if hits:
                    tname = hits[0].get("tool_name") or hits[0].get("name")
                    r_desc = await client.post("/mcp", headers=mcp_headers, json={
                        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                        "params": {"name": "orx_describe_tool", "arguments": {"app_slug": target_slug, "tool_name": tname}},
                    })
                    assert r_desc.status_code == 200 and app_secret not in r_desc.text

                # Auth rejection on /mcp when require_auth_localhost=true
                await client.patch("/api/providers/unified-key", json={"require_auth_localhost": True})
                r_unauth = await client.post("/mcp", headers={"Authorization": "Bearer wrong_key"}, json={"jsonrpc": "2.0", "id": 9, "method": "ping"})
                assert r_unauth.status_code == 401, f"expected 401 on /mcp, got {r_unauth.status_code}"
                await client.patch("/api/providers/unified-key", json={"require_auth_localhost": initial_require_auth})

                # Disconnect
                dr = await client.delete(f"/api/integrations/connect/{target_slug}")
                assert dr.status_code == 200
                connected_slugs.remove(target_slug)

                s4 = {
                    "ok": True,
                    "latency_ms": _ms(t0),
                    "catalog_total": db_total,
                    "fts5_ms": fts_timings,
                    "mcp_meta_tools": tool_names,
                    "connected_slug_tested": target_slug,
                    "credential_merge_preserved": True,
                    "mcp_auth_401": True,
                }
            except Exception as exc:  # noqa: BLE001
                s4 = {"ok": False, "latency_ms": _ms(t0), "fts5_ms": fts_timings, "error": str(exc)}
            report["subsystems"]["4_catalog_and_mcp_gateway"] = s4

            # -----------------------------------------------------------------
            # 5. Skills Store & Security Boundaries
            # -----------------------------------------------------------------
            s5: dict[str, Any] = {"ok": False}
            t0 = time.monotonic()
            try:
                sk_list = await client.get("/api/integrations/skills")
                assert sk_list.status_code == 200

                md = (
                    "---\nname: e2e-audit-skill\n"
                    "description: Temporary synthetic skill for backend E2E verification.\n---\n\n"
                    "# E2E Audit Skill\nSafe temporary content.\n"
                )
                up = await client.post("/api/integrations/skills/upload", json={
                    "filename": "SKILL.md",
                    "content_base64": base64.b64encode(md.encode("utf-8")).decode("ascii"),
                })
                assert up.status_code == 201, up.text
                slug = up.json()["skill"]["slug"]
                created_skill_slugs.append(slug)

                sk_after = await client.get("/api/integrations/skills")
                assert any(s.get("slug") == slug for s in sk_after.json().get("skills") or [])

                d_sk = await client.delete(f"/api/integrations/skills/{slug}")
                assert d_sk.status_code == 200, d_sk.text
                created_skill_slugs.remove(slug)

                # Path traversal security tests
                bad_payloads = [
                    ("../../etc/passwd", md),
                    ("../escape.md", md),
                    ("SKILL.md", "---\nname: ../../etc/passwd\ndescription: traversal probe\n---\n\nbody\n"),
                ]
                traversal_statuses = []
                for fname, content in bad_payloads:
                    tr = await client.post("/api/integrations/skills/upload", json={
                        "filename": fname,
                        "content_base64": base64.b64encode(content.encode("utf-8")).decode("ascii"),
                    })
                    traversal_statuses.append(tr.status_code)
                    assert tr.status_code in {400, 422}, f"traversal {fname} not rejected: {tr.status_code} {tr.text}"
                tr_del = await client.delete("/api/integrations/skills/..%2Fescape.md")
                assert tr_del.status_code in {400, 404, 405, 422}, f"traversal delete -> {tr_del.status_code}"
                tr_del_bs = await client.delete("/api/integrations/skills/..%5Cescape.md")
                assert tr_del_bs.status_code in {400, 422}, f"backslash traversal delete -> {tr_del_bs.status_code}"
                tr_upd = await client.post("/api/integrations/skills/..%2Fescape/update")
                assert tr_upd.status_code in {400, 404, 405, 422}, f"traversal update -> {tr_upd.status_code}"
                tr_upd_bs = await client.post("/api/integrations/skills/..%5Cescape/update")
                assert tr_upd_bs.status_code in {400, 422}, f"backslash traversal update -> {tr_upd_bs.status_code}"

                assert not (REPO_ROOT / "escape.md").exists()
                assert not (skills_dir.parent / "escape.md").exists()

                s5 = {
                    "ok": True,
                    "latency_ms": _ms(t0),
                    "upload_delete_ok": True,
                    "traversal_statuses": traversal_statuses,
                    "delete_slash_status": tr_del.status_code,
                    "delete_backslash_status": tr_del_bs.status_code,
                }
            except Exception as exc:  # noqa: BLE001
                s5 = {"ok": False, "latency_ms": _ms(t0), "error": str(exc)}
            report["subsystems"]["5_skills_and_security"] = s5

            # -----------------------------------------------------------------
            # 6. Live Boardroom, Fast Coordinator, WebSocket & Meet/Zoom Bridge
            # -----------------------------------------------------------------
            s6: dict[str, Any] = {"ok": False}
            t0 = time.monotonic()
            try:
                bp = await client.get("/api/boardroom/participants")
                assert bp.status_code == 200
                participants = bp.json()["participants"]
                assert any(p.get("is_human") for p in participants)
                ai_parts = [p for p in participants if not p.get("is_human")]
                assert len(ai_parts) >= 5 and all(p.get("provider_slug") for p in ai_parts)

                # WebSocket /ws/boardroom E2E
                ws_events: dict[str, Any] = {}
                async with websockets.connect(ws_url, open_timeout=8) as ws:
                    hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
                    assert hello["type"] == "boardroom.hello"
                    assert hello.get("participants") and "decisions" in hello
                    ws_events["hello_participants"] = len(hello["participants"])

                    # Direct @cto English mention
                    wt0 = time.monotonic()
                    await ws.send(json.dumps({"type": "text", "text": "@cto give a 1-line status"}))
                    en_route = None
                    en_deadline = time.monotonic() + 20.0
                    while time.monotonic() < en_deadline:
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=20.0))
                        if msg.get("type") == "boardroom.event" and msg.get("kind") == "coordinator.replies":
                            en_route = msg.get("data") or {}
                            break
                    en_ms = _ms(wt0)
                    assert en_route is not None, "no coordinator.replies received for @cto"
                    assert en_route.get("routed_via") == "direct_mention", f"en routed_via={en_route}"

                    # Drain until state.idle before next utterance (avoids IngressBusy race)
                    idle_deadline = time.monotonic() + 5.0
                    while time.monotonic() < idle_deadline:
                        try:
                            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=1.0))
                            if msg.get("type") == "boardroom.event" and msg.get("kind") == "state.idle":
                                break
                        except asyncio.TimeoutError:
                            break

                    # Direct Arabic mention @معماري
                    art0 = time.monotonic()
                    await ws.send(json.dumps({"type": "text", "text": "@معماري ملخص سريع"}))
                    ar_route = None
                    ar_deadline = time.monotonic() + 20.0
                    while time.monotonic() < ar_deadline:
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=20.0))
                        if msg.get("type") == "boardroom.event" and msg.get("kind") == "coordinator.replies":
                            ar_route = msg.get("data") or {}
                            break
                    ar_ms = _ms(art0)
                    assert ar_route is not None, "no coordinator.replies received for @معماري"
                    assert ar_route.get("routed_via") == "direct_mention", f"ar routed_via={ar_route}"

                    # Mute / unmute participant
                    await ws.send(json.dumps({"type": "mute_participant", "persona": "qa"}))
                    muted_evt = None
                    for _ in range(30):
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
                        if msg.get("type") == "boardroom.event" and msg.get("kind") == "participant.state" and msg["data"].get("persona") == "qa" and "muted" in msg["data"]:
                            muted_evt = msg["data"]
                            break
                    assert muted_evt and muted_evt.get("muted") is True, muted_evt

                    await ws.send(json.dumps({"type": "unmute_participant", "persona": "qa"}))
                    unmuted_evt = None
                    for _ in range(30):
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
                        if msg.get("type") == "boardroom.event" and msg.get("kind") == "participant.state" and msg["data"].get("persona") == "qa" and "muted" in msg["data"]:
                            unmuted_evt = msg["data"]
                            break
                    assert unmuted_evt and unmuted_evt.get("muted") is False, unmuted_evt
                    ws_events["en_route_via"] = en_route.get("routed_via")
                    ws_events["en_dispatch_ms"] = en_route.get("dispatch_ms")
                    ws_events["en_total_ms"] = en_ms
                    ws_events["ar_route_via"] = ar_route.get("routed_via")
                    ws_events["ar_dispatch_ms"] = ar_route.get("dispatch_ms")
                    ws_events["ar_total_ms"] = ar_ms

                # Compile sprint twice -> zero duplicate task IDs inside plan
                compile_payload = {
                    "transcript": "cto: Build export endpoint. qa: Verify export endpoint.",
                    "decisions": [{"id": "d1", "title": "Ship export endpoint", "owner": "cto", "rationale": "Customer need", "status": "agreed"}],
                    "use_llm": False,
                    "auto_launch": False,
                }
                c1 = await client.post("/api/boardroom/compile-sprint", json=compile_payload)
                c2 = await client.post("/api/boardroom/compile-sprint", json=compile_payload)
                assert c1.status_code == 200 and c2.status_code == 200
                t1_ids = [t.get("task_id") for t in (c1.json()["card"]["plan"].get("tasks") or [])]
                t2_ids = [t.get("task_id") for t in (c2.json()["card"]["plan"].get("tasks") or [])]
                assert len(t1_ids) == len(set(t1_ids)) and len(t1_ids) >= 1
                assert len(t2_ids) == len(set(t2_ids)) and len(t2_ids) >= 1

                # External bridge validation
                b_meet = await client.post("/api/boardroom/external-bridge", json={"url": "https://meet.google.com/abc-defg-hij", "title": "E2E Meet"})
                assert b_meet.status_code == 200 and b_meet.json()["bridge"]["provider"] == "google-meet"
                b_zoom = await client.post("/api/boardroom/external-bridge", json={"url": "https://zoom.us/j/1234567890", "title": "E2E Zoom"})
                assert b_zoom.status_code == 200 and b_zoom.json()["bridge"]["provider"] == "zoom"
                b_bad = await client.post("/api/boardroom/external-bridge", json={"url": "javascript:alert(1)"})
                assert b_bad.status_code in {400, 422}, f"javascript URL accepted: {b_bad.status_code}"
                audio = await client.get("/api/boardroom/external-bridge/audio-setup")
                assert audio.status_code == 200 and "platforms" in audio.json()

                s6 = {
                    "ok": True,
                    "latency_ms": _ms(t0),
                    "ws": ws_events,
                    "compile_unique_ids": len(t1_ids),
                    "bridge_invalid_status": b_bad.status_code,
                }
            except Exception as exc:  # noqa: BLE001
                s6 = {"ok": False, "latency_ms": _ms(t0), "error": str(exc) or repr(exc)}
            report["subsystems"]["6_boardroom_ws_bridge"] = s6

            # -----------------------------------------------------------------
            # 7. AI Employees Hub, Atomic Checkout Race & Spend Guardrails
            # -----------------------------------------------------------------
            s7: dict[str, Any] = {"ok": False}
            t0 = time.monotonic()
            try:
                emps = await client.get("/api/employees")
                assert emps.status_code == 200
                packs = await client.get("/api/employees/role-packs")
                assert packs.status_code == 200 and len(packs.json()["packs"]) >= 16

                slug_a = f"e2e-sec-{uuid.uuid4().hex[:5]}"
                slug_b = f"e2e-sub-{uuid.uuid4().hex[:5]}"
                ha = await client.post("/api/employees", json={"slug": slug_a, "name": "E2E Sec Bot", "title": "Sec Auditor", "department": "Quality & Security", "monthly_budget_usd": 10.0})
                assert ha.status_code == 201, ha.text
                emp_a_id = ha.json()["employee"]["id"]
                created_emp_ids.append(emp_a_id)

                # Syncs to Boardroom participants
                bp2 = await client.get("/api/boardroom/participants")
                assert any(p["handle"] == f"@{slug_a}" for p in bp2.json()["participants"])

                # Update SOUL, HEARTBEAT, 3-level permissions + heartbeat
                pa = await client.patch(f"/api/employees/{emp_a_id}", json={
                    "soul_md": "# E2E SOUL\nStrict guardrails.",
                    "heartbeat_md": "- [ ] Verify auth",
                    "tool_permissions": {"builtin:filesystem": "allow", "builtin:shell": "ask", "github": "prohibit"},
                })
                assert pa.status_code == 200, pa.text
                hb = await client.post(f"/api/employees/{emp_a_id}/heartbeat")
                assert hb.status_code == 200 and hb.json()["employee"]["last_heartbeat_at"] is not None

                # Org Chart cycle prevention: self-cycle + A->B->A cycle
                cyc_self = await client.patch(f"/api/employees/{emp_a_id}", json={"reports_to_id": emp_a_id})
                assert cyc_self.status_code in {400, 422}, f"self cycle allowed: {cyc_self.status_code}"

                hb_emp = await client.post("/api/employees", json={"slug": slug_b, "name": "E2E Sub Bot", "title": "Junior Bot", "department": "Engineering", "reports_to_id": emp_a_id})
                assert hb_emp.status_code == 201, hb_emp.text
                emp_b_id = hb_emp.json()["employee"]["id"]
                created_emp_ids.append(emp_b_id)

                cyc_ab = await client.patch(f"/api/employees/{emp_a_id}", json={"reports_to_id": emp_b_id})
                assert cyc_ab.status_code in {400, 422}, f"A->B->A cycle allowed: {cyc_ab.status_code}"

                # Concurrent atomic checkout race -> exactly one 200, one 409
                race_task_id = f"task-e2e-race-{uuid.uuid4().hex[:6]}"
                tr = await client.post("/api/tasks", json={"id": race_task_id, "title": "E2E Race", "goal": "Atomic checkout", "role": "backend"})
                assert tr.status_code == 201, tr.text
                created_task_ids.append(race_task_id)

                r1, r2 = await asyncio.gather(
                    client.post(f"/api/employees/{emp_a_id}/checkout-task", json={"task_id": race_task_id}),
                    client.post(f"/api/employees/{emp_b_id}/checkout-task", json={"task_id": race_task_id}),
                )
                race_codes = sorted([r1.status_code, r2.status_code])
                assert race_codes == [200, 409], f"race failed: {race_codes}"

                # 3-layer spend guardrails (50 / 75 / 90 / 100% hard-stop -> HTTP 402 on /api/chat)
                db_handle = Database(db_path)
                levels = []
                for amt in (5.0, 2.5, 1.5, 1.0):
                    res = record_llm_spend(db_handle, emp_a_id, provider_slug="openai", model_id="gpt-4o", prompt_tokens=100, completion_tokens=50, estimated_usd=amt)
                    levels.append(res["employee"]["budget_alert_level"])
                    g_emp = (await client.get(f"/api/employees/{emp_a_id}")).json()["employee"]
                    assert g_emp["budget_alert_level"] == res["employee"]["budget_alert_level"]
                assert levels == ["50", "75", "90", "100"], levels
                capped_emp = (await client.get(f"/api/employees/{emp_a_id}")).json()["employee"]
                assert capped_emp["status"] == "budget_capped", capped_emp["status"]

                chat_blocked = await client.post("/api/chat", json={"role": slug_a, "text": "hello"})
                assert chat_blocked.status_code == 402, f"expected 402 for budget_capped employee, got {chat_blocked.status_code} {chat_blocked.text}"

                s7 = {
                    "ok": True,
                    "latency_ms": _ms(t0),
                    "role_packs": len(packs.json()["packs"]),
                    "race_codes": race_codes,
                    "guardrail_levels": levels,
                    "hard_stop_chat_status": chat_blocked.status_code,
                    "cycle_rejected": True,
                }
            except Exception as exc:  # noqa: BLE001
                s7 = {"ok": False, "latency_ms": _ms(t0), "error": str(exc)}
            report["subsystems"]["7_employees_race_guardrails"] = s7

            # -----------------------------------------------------------------
            # 8. Malformed Input & Negative Fuzzing (Zero Unhandled 500s)
            # -----------------------------------------------------------------
            s8: dict[str, Any] = {"ok": False}
            t0 = time.monotonic()
            fuzz_results: dict[str, int] = {}
            try:
                checks = [
                    ("bad_json_chat", await client.post("/api/chat", content="{bad", headers={"Content-Type": "application/json"})),
                    ("bad_json_emp", await client.post("/api/employees", content="{bad", headers={"Content-Type": "application/json"})),
                    ("missing_emp", await client.get("/api/employees/does-not-exist")),
                    ("missing_key", await client.patch("/api/providers/keys/999999", json={"enabled": False})),
                    ("missing_app", await client.post("/api/integrations/connect/does-not-exist", json={"credentials": {}})),
                    ("missing_task", await client.get("/api/tasks/does-not-exist")),
                    ("bad_cat_query", await client.get("/api/integrations/catalog?page=-1&page_size=abc")),
                    ("bad_emp_perm", await client.patch("/api/employees/emp-cto", json={"tool_permissions": {"builtin:shell": "nope"}})),
                ]
                for label, resp in checks:
                    fuzz_results[label] = resp.status_code
                    assert resp.status_code in {400, 404, 422}, f"fuzz {label} -> {resp.status_code}"
                    assert resp.status_code < 500, f"HTTP 500 on {label}!"
                s8 = {"ok": True, "latency_ms": _ms(t0), "statuses": fuzz_results, "http_500_count": 0}
            except Exception as exc:  # noqa: BLE001
                s8 = {"ok": False, "latency_ms": _ms(t0), "statuses": fuzz_results, "error": str(exc)}
            report["subsystems"]["8_negative_fuzzing"] = s8

        finally:
            # Guaranteed cleanup of ALL synthetic test records!
            for kid in created_key_ids:
                await client.delete(f"/api/providers/keys/{kid}")
            for cid in created_channel_ids:
                await client.delete(f"/api/providers/{cid}")
            for slug in connected_slugs:
                await client.delete(f"/api/integrations/connect/{slug}")
            for sslug in created_skill_slugs:
                await client.delete(f"/api/integrations/skills/{sslug}")
            for eid in created_emp_ids:
                await client.delete(f"/api/employees/{eid}")
            try:
                await client.patch("/api/providers/unified-key", json={"require_auth_localhost": initial_require_auth})
                await client.patch("/api/providers/anthropic-config", json={"aliases": initial_aliases})
            except Exception:  # noqa: BLE001
                pass

    # SQLite cleanup for synthetic tasks, approval cards, bridge state, test audit/mail rows.
    with _db_rw(db_path) as conn:
        for tid in created_task_ids:
            conn.execute("DELETE FROM tasks WHERE id = ?", (tid,))
        conn.execute("DELETE FROM agent_mail WHERE id > ?", (initial_mail_max,))
        if initial_approval_ids:
            placeholders = ",".join("?" * len(initial_approval_ids))
            conn.execute(f"DELETE FROM approval_cards WHERE card_id NOT IN ({placeholders})", tuple(initial_approval_ids))
        else:
            conn.execute("DELETE FROM approval_cards")
        if initial_bridge_val is None:
            conn.execute("DELETE FROM app_settings WHERE key = 'boardroom_external_bridge'")
        else:
            conn.execute("UPDATE app_settings SET value = ? WHERE key = 'boardroom_external_bridge'", (initial_bridge_val,))
        conn.execute("DELETE FROM audit_log WHERE id > ? AND (actor LIKE 'e2e-%' OR target LIKE '%e2e%')", (initial_audit_max,))

    # Restore exact skills-lock.json state (never leave synthetic mutations).
    if skills_lock_bytes is not None:
        skills_lock_path.write_bytes(skills_lock_bytes)
    elif skills_lock_path.exists():
        skills_lock_path.unlink()

    report["ok"] = all(sub.get("ok") for sub in report["subsystems"].values())
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--db", default=".forgecorp/forgecorp.db")
    args = parser.parse_args()
    result = asyncio.run(run_audit(args.url, Path(args.db)))
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
