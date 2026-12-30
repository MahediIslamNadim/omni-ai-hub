"""Customer Intelligence & Self-Learning Control Panel Router (v2.0).

Exposes REST APIs and a standalone Web UI (/intelligence) for inspecting and
managing per-contact long-term memory, Hot/Warm/Cold lead scores, Admin-learned
Q&A patterns, and scheduled autonomous follow-ups.
"""

from __future__ import annotations

import html as html_lib
import json
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app import adaptive_memory, followup_engine


class MemoryPatchPayload(BaseModel):
    admin_quoted_price: str | None = Field(default=None, max_length=80)
    pin_commitment: str | None = Field(default=None, max_length=240)
    reset_memory: bool = False


def create_intelligence_router(
    repo: Any,
    require_auth: Callable[..., Any],
    require_admin: Callable[..., Any],
) -> APIRouter:
    """Create the v2.0 Intelligence & Memory Control Panel router."""
    router = APIRouter(tags=["intelligence-v2"])

    @router.get("/api/intelligence/contacts/{contact_id}/dossier")
    def get_contact_dossier(contact_id: int, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        contact = repo.get_contact(contact_id)
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")

        adaptive_memory.sync_adaptive_memory(repo)
        ltm = adaptive_memory.get_contact_long_term_memory(repo, contact_id)
        messages = repo.get_contact_messages(contact_id, limit=60)
        leads = repo.list_leads(limit=50)
        score = followup_engine.compute_lead_score(contact=contact, messages=messages, leads=leads)
        pending_followups = followup_engine.list_followups(repo, status="pending", contact_id=contact_id, limit=5)

        return {
            "contact": {
                "id": contact["id"],
                "display_name": contact["display_name"],
                "platform": contact["platform"],
                "external_id": contact["external_id"],
                "tags": contact.get("tags", ""),
                "notes": contact.get("notes", ""),
                "ai_paused": bool(contact.get("ai_paused")),
            },
            "lead_score": {
                "tier": score.tier,
                "score": score.score,
                "reasons": score.reasons,
            },
            "long_term_memory": ltm,
            "pending_followups": pending_followups,
        }

    @router.patch("/api/intelligence/contacts/{contact_id}/memory")
    def patch_contact_memory(
        contact_id: int,
        payload: MemoryPatchPayload,
        _admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        contact = repo.get_contact(contact_id)
        if not contact:
            raise HTTPException(status_code=404, detail="Contact not found.")

        adaptive_memory.ensure_tables(repo)
        with repo.connect() as conn:
            if payload.reset_memory:
                conn.execute("DELETE FROM contact_long_term_memory WHERE contact_id = ?", (contact_id,))
                return {"ok": True, "reset": True, "long_term_memory": adaptive_memory.get_contact_long_term_memory(repo, contact_id)}

            mem = adaptive_memory._load_contact_memory_row(conn, contact_id)
            if payload.admin_quoted_price is not None:
                val = payload.admin_quoted_price.strip()
                if val:
                    mem["facts"]["admin_quoted_price"] = val
                else:
                    mem["facts"].pop("admin_quoted_price", None)
            if payload.pin_commitment and payload.pin_commitment.strip():
                mem["admin_commitments"] = adaptive_memory._append_unique_str(
                    mem["admin_commitments"],
                    f"Admin pinned: {payload.pin_commitment.strip()}",
                    12,
                )
            adaptive_memory._save_contact_memory_row(conn, contact_id, mem)

        return {"ok": True, "long_term_memory": adaptive_memory.get_contact_long_term_memory(repo, contact_id)}

    @router.get("/api/intelligence/learned-qa")
    def list_learned_qa(limit: int = 50, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        adaptive_memory.sync_adaptive_memory(repo)
        style = adaptive_memory.build_admin_style_profile(repo)
        safe_limit = max(1, min(200, int(limit or 50)))
        with repo.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, question_text, admin_reply, category, quoted_prices,
                       times_referenced, quality_score, created_at
                FROM admin_learned_patterns
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return {
            "style_profile": {
                "sample_count": style.sample_count,
                "avg_chars": style.avg_chars,
                "verbosity": style.verbosity,
                "preferred_script": style.preferred_script,
                "signature_habits": style.signature_habits,
            },
            "patterns": [dict(r) for r in rows],
        }

    @router.delete("/api/intelligence/learned-qa/{pattern_id}")
    def delete_learned_qa(pattern_id: int, _admin: dict = Depends(require_admin)) -> dict[str, Any]:
        adaptive_memory.ensure_tables(repo)
        with repo.connect() as conn:
            cur = conn.execute("DELETE FROM admin_learned_patterns WHERE id = ?", (pattern_id,))
            if not cur.rowcount:
                raise HTTPException(status_code=404, detail="Learned pattern not found.")
        return {"ok": True, "deleted_id": pattern_id}

    @router.get("/api/intelligence/followups")
    def get_followups(status: str | None = None, limit: int = 100, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        items = followup_engine.list_followups(repo, status=status, limit=max(1, min(200, limit)))
        return {"followups": items}

    @router.delete("/api/intelligence/followups/{followup_id}")
    def cancel_single_followup(followup_id: int, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        followup_engine.ensure_tables(repo)
        with repo.connect() as conn:
            cur = conn.execute(
                "UPDATE scheduled_followups SET status = 'cancelled', error_detail = 'manual_cancel' WHERE id = ? AND status = 'pending'",
                (followup_id,),
            )
            if not cur.rowcount:
                raise HTTPException(status_code=404, detail="Pending follow-up not found.")
        return {"ok": True, "cancelled_id": followup_id}

    @router.post("/api/intelligence/followups/run")
    async def trigger_due_followups(request: Request, _admin: dict = Depends(require_admin)) -> dict[str, Any]:
        realtime = getattr(request.app.state, "realtime", None)
        stats = await followup_engine.process_due_followups(repo, realtime=realtime, ignore_quiet_hours=True)
        return {"ok": True, **stats}

    @router.get("/intelligence", response_class=HTMLResponse)
    def intelligence_control_page(_user: dict = Depends(require_auth)) -> HTMLResponse:
        settings = repo.get_all_settings(masked=True)
        biz = html_lib.escape(settings.get("business_name") or "OmniAI Hub")
        page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Intelligence & Memory Hub — {biz}</title>
  <style>
    :root {{ --bg:#f5f7fb; --card:#ffffff; --border:#e2e8f0; --text:#0f172a; --muted:#64748b; --accent:#2563eb; --hot:#dc2626; --warm:#d97706; --cold:#64748b; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--text); }}
    header {{ background:#fff; border-bottom:1px solid var(--border); padding:14px 22px; display:flex; justify-content:space-between; align-items:center; }}
    header h1 {{ margin:0; font-size:1.15rem; }}
    a.back {{ color:var(--accent); text-decoration:none; font-weight:600; font-size:.9rem; }}
    main {{ max-width:1160px; margin:20px auto; padding:0 16px; display:grid; grid-template-columns:1fr 1fr; gap:18px; }}
    @media (max-width:860px) {{ main {{ grid-template-columns:1fr; }} }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px; }}
    .card h2 {{ margin:0 0 12px; font-size:1rem; display:flex; justify-content:space-between; align-items:center; }}
    .badge {{ display:inline-block; padding:3px 9px; border-radius:999px; font-size:.75rem; font-weight:600; background:#eff6ff; color:var(--accent); }}
    .item {{ border:1px solid var(--border); border-radius:8px; padding:10px 12px; margin-bottom:10px; background:#fafcff; }}
    .item .meta {{ font-size:.78rem; color:var(--muted); margin-bottom:4px; display:flex; justify-content:space-between; }}
    .btn {{ background:var(--accent); color:#fff; border:none; border-radius:6px; padding:6px 12px; cursor:pointer; font-size:.82rem; font-weight:600; }}
    .btn-del {{ background:#fee2e2; color:#b91c1c; border:none; border-radius:6px; padding:4px 8px; cursor:pointer; font-size:.75rem; }}
    .empty {{ color:var(--muted); font-size:.88rem; padding:12px 0; }}
  </style>
</head>
<body>
  <header>
    <h1>OmniAI Hub v2.0 — Intelligence & Self-Learning Memory ({biz})</h1>
    <a class="back" href="/">&larr; Back to Dashboard</a>
  </header>
  <main>
    <section class="card">
      <h2>Self-Learned Admin Q&A Bank <span id="style-badge" class="badge">Loading...</span></h2>
      <div id="qa-list" class="empty">Loading learned patterns...</div>
    </section>
    <section class="card">
      <h2>Autonomous Follow-Ups <button class="btn" onclick="runFollowups()">Run Due Now</button></h2>
      <div id="fup-list" class="empty">Loading scheduled follow-ups...</div>
    </section>
  </main>
  <script>
    function esc(s) {{ const d = document.createElement('div'); d.textContent = s || ''; return d.innerHTML; }}
    async function loadAll() {{
      const [qaRes, fupRes] = await Promise.all([
        fetch('/api/intelligence/learned-qa'),
        fetch('/api/intelligence/followups')
      ]);
      if (qaRes.ok) {{
        const data = await qaRes.json();
        const st = data.style_profile || {{}};
        document.getElementById('style-badge').textContent = st.sample_count ? `${{st.sample_count}} Admin replies (${{st.verbosity}})` : 'Learning...';
        const el = document.getElementById('qa-list');
        if (!data.patterns || !data.patterns.length) {{
          el.innerHTML = '<div class="empty">No Admin Q&A patterns learned yet. Reply to a customer from Inbox or WhatsApp phone to start auto-learning.</div>';
        }} else {{
          el.innerHTML = data.patterns.map(p => `
            <div class="item">
              <div class="meta"><span>#${{p.id}} · ${{esc(p.category)}} ${{p.quoted_prices ? '· ' + esc(p.quoted_prices) : ''}}</span><button class="btn-del" onclick="delQa(${{p.id}})">Delete</button></div>
              <div><b>Q:</b> ${{esc(p.question_text)}}</div>
              <div><b>Admin:</b> ${{esc(p.admin_reply)}}</div>
            </div>`).join('');
        }}
      }}
      if (fupRes.ok) {{
        const data = await fupRes.json();
        const el = document.getElementById('fup-list');
        if (!data.followups || !data.followups.length) {{
          el.innerHTML = '<div class="empty">No follow-ups scheduled yet. Warm & Hot leads are auto-scheduled after AI replies.</div>';
        }} else {{
          el.innerHTML = data.followups.map(f => `
            <div class="item">
              <div class="meta"><span>Step ${{f.step_number}} · ${{esc(f.lead_tier.toUpperCase())}} (${{f.lead_score}}) · ${{esc(f.status)}}</span>${{f.status === 'pending' ? `<button class="btn-del" onclick="cancelFup(${{f.id}})">Cancel</button>` : ''}}</div>
              <div>${{esc(f.message_text)}}</div>
              <div class="meta" style="margin-top:4px;"><span>Due: ${{esc(f.due_at)}}</span><span>Platform: ${{esc(f.platform)}}</span></div>
            </div>`).join('');
        }}
      }}
    }}
    async function delQa(id) {{ await fetch('/api/intelligence/learned-qa/' + id, {{ method: 'DELETE' }}); loadAll(); }}
    async function cancelFup(id) {{ await fetch('/api/intelligence/followups/' + id, {{ method: 'DELETE' }}); loadAll(); }}
    async function runFollowups() {{ const r = await fetch('/api/intelligence/followups/run', {{ method: 'POST' }}); const j = await r.json(); alert('Processed: ' + JSON.stringify(j)); loadAll(); }}
    loadAll();
  </script>
</body>
</html>"""
        return HTMLResponse(page)

    return router
