"""Customer Intelligence, Automation Health, Ops Queues & Broadcast Studio Router (v2.20).

Exposes REST APIs and a standalone Premium SaaS Web UI (/intelligence) for:
  - Per-contact long-term memory dossiers & Hot/Warm/Cold lead scoring
  - Self-learned Admin Q&A patterns & communication style profile
  - Scheduled autonomous follow-ups
  - Automated Knowledge-Gap listing, on-demand scanning, and 1-click promotion to KB
  - Interactive Targeted Broadcast Studio (Dry-Run Preview, Safe Dispatch & History)
  - Unified Automation Health Grid with Live Per-Engine & Master AI Toggle Controls
  - Live Human-Takeover SLA Queue (1-click Resume AI) & Patient Care Ratings Wall
  - Live Failed-Outbound Delivery Recovery Inspector & Automation Audit Trail
  - Live Ops & Intelligence KPI summary synced with Light & Midnight Obsidian Dark mode
"""

from __future__ import annotations

import html as html_lib
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app import (
    clinic_schedule_guard,
    config_portability,
    adaptive_memory,
    appointment_reminders,
    automation_status,
    broadcast_engine,
    contact_profile,
    followup_engine,
    knowledge_gaps,
    ops_queues,
    health_doctor,
    prompt_versions,
    retry_queue,
)


class MemoryPatchPayload(BaseModel):
    admin_quoted_price: str | None = Field(default=None, max_length=80)
    pin_commitment: str | None = Field(default=None, max_length=240)
    reset_memory: bool = False


class KnowledgeGapResolvePayload(BaseModel):
    add_to_kb: bool = False
    title: str = Field(default="", max_length=160)
    answer: str = Field(default="", max_length=4000)
    category: str = Field(default="Auto-Learned", max_length=80)
    status: str = Field(default="resolved", max_length=24)


class BroadcastPreviewPayload(BaseModel):
    segment: str = Field(default="all_active", max_length=80)
    message_template: str = Field(..., min_length=3, max_length=2000)
    include_paused: bool = False
    max_recipients: int = Field(default=50, ge=1, le=200)


class BroadcastSendPayload(BroadcastPreviewPayload):
    title: str = Field(..., min_length=2, max_length=120)
    ignore_quiet_hours: bool = False


class AutomationTogglePayload(BaseModel):
    enabled: bool


class AppointmentStatusPayload(BaseModel):
    status: str = Field(..., max_length=24)


class ContactRenamePayload(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)


class ClinicScheduleUpdatePayload(BaseModel):
    closed_dates: list[str] | str | None = None
    daily_slot_limit: int | None = Field(default=None, ge=0, le=500)
    custom_notice: str | None = Field(default=None, max_length=500)


class ConfigBundleImportPayload(BaseModel):
    bundle: dict[str, Any]
    mode: str = Field(default="merge", pattern="^(merge|replace_kb)$")


class PromptSnapshotPayload(BaseModel):
    label: str = Field(default="", max_length=120)


def create_intelligence_router(
    repo: Any,
    require_auth: Callable[..., Any],
    require_admin: Callable[..., Any],
) -> APIRouter:
    """Create the Intelligence, Automation Health, Ops Queues & Broadcast router."""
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

        extra = ops_queues.get_contact_dossier(repo, contact_id) or {}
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
            "is_placeholder_name": bool(extra.get("is_placeholder_name", False)),
            "lead_score": {
                "tier": score.tier,
                "score": score.score,
                "reasons": score.reasons,
            },
            "long_term_memory": ltm,
            "memory": ltm,
            "leads": extra.get("leads", []),
            "reminders": extra.get("reminders", []),
            "feedback": extra.get("feedback", []),
            "message_stats": extra.get("message_stats", {"total": len(messages), "inbound": 0, "outbound": 0, "failed": 0}),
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

    @router.get("/api/intelligence/knowledge-gaps")
    def get_knowledge_gaps(
        min_occurrences: int = 1,
        limit: int = 30,
        _user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        gaps = knowledge_gaps.list_open_knowledge_gaps(
            repo,
            min_occurrences=max(1, int(min_occurrences or 1)),
            limit=max(1, min(100, int(limit or 30))),
        )
        return {"gaps": gaps, "count": len(gaps)}

    @router.post("/api/intelligence/knowledge-gaps/scan")
    async def scan_knowledge_gaps_now(_admin: dict = Depends(require_admin)) -> dict[str, Any]:
        stats = await knowledge_gaps.scan_and_alert_knowledge_gaps(repo)
        return {"ok": True, **stats}

    @router.post("/api/intelligence/knowledge-gaps/{gap_id}/resolve")
    def resolve_single_knowledge_gap(
        gap_id: int,
        payload: KnowledgeGapResolvePayload,
        _admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        if payload.add_to_kb and not (payload.answer or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Answer text is required when publishing to Knowledge Base.",
            )
        result = knowledge_gaps.resolve_knowledge_gap(
            repo,
            gap_id,
            add_to_kb=bool(payload.add_to_kb),
            title=payload.title,
            answer=payload.answer,
            category=payload.category or "Auto-Learned",
            status=payload.status or "resolved",
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Knowledge gap not found.")
        return {"ok": True, **result}

    @router.get("/api/intelligence/ops-summary")
    def get_ops_summary(_user: dict = Depends(require_auth)) -> dict[str, Any]:
        adaptive_memory.ensure_tables(repo)
        followup_engine.ensure_tables(repo)
        knowledge_gaps.ensure_tables(repo)
        settings = repo.get_all_settings(masked=True)
        ai_master_enabled = str(settings.get("ai_master_enabled", "true")).lower() != "false"

        with repo.connect() as conn:
            open_gaps = int(
                conn.execute("SELECT COUNT(*) AS c FROM knowledge_gaps WHERE status = 'open'").fetchone()["c"]
            )
            pending_followups = int(
                conn.execute("SELECT COUNT(*) AS c FROM scheduled_followups WHERE status = 'pending'").fetchone()["c"]
            )
            learned_qa_count = int(
                conn.execute("SELECT COUNT(*) AS c FROM admin_learned_patterns").fetchone()["c"]
            )
            paused_contacts = int(
                conn.execute("SELECT COUNT(*) AS c FROM contacts WHERE ai_paused = 1").fetchone()["c"]
            )
            open_leads = int(
                conn.execute("SELECT COUNT(*) AS c FROM leads WHERE status IN ('new', 'confirmed')").fetchone()["c"]
            )
            kb_enabled_count = int(
                conn.execute("SELECT COUNT(*) AS c FROM knowledge_base WHERE enabled = 1").fetchone()["c"]
            )

        return {
            "ai_master_enabled": ai_master_enabled,
            "open_knowledge_gaps": open_gaps,
            "pending_followups": pending_followups,
            "learned_qa_count": learned_qa_count,
            "paused_contacts": paused_contacts,
            "open_leads": open_leads,
            "kb_enabled_count": kb_enabled_count,
        }

    @router.get("/api/intelligence/automations/health")
    def get_automations_health(_user: dict = Depends(require_auth)) -> dict[str, Any]:
        return automation_status.collect_automation_health(repo)

    @router.patch("/api/intelligence/automations/{engine_id}/toggle")
    def toggle_automation_engine(
        engine_id: str,
        payload: AutomationTogglePayload,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        try:
            res = automation_status.set_automation_engine_enabled(
                repo,
                engine_id,
                payload.enabled,
                actor=str(admin.get("username") or "admin"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, **res}

    @router.get("/api/intelligence/sla-queue")
    def get_sla_queue(limit: int = 50, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        return ops_queues.list_paused_sla_queue(repo, limit=limit)

    @router.post("/api/intelligence/sla-queue/{contact_id}/resume")
    def resume_sla_contact(contact_id: int, user: dict = Depends(require_auth)) -> dict[str, Any]:
        try:
            res = ops_queues.resume_contact_ai(
                repo,
                contact_id,
                actor=str(user.get("username") or "staff"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return {"ok": True, **res}

    @router.get("/api/intelligence/patient-feedback")
    def get_patient_feedback(
        limit: int = 30,
        max_rating: int | None = None,
        _user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        return ops_queues.list_patient_feedback(repo, limit=limit, max_rating=max_rating)

    @router.get("/api/intelligence/retry-queue")
    def get_retry_queue(limit: int = 30, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        return ops_queues.list_failed_outbound_deliveries(repo, limit=limit)

    @router.post("/api/intelligence/retry-queue/run")
    async def run_retry_queue_now(
        request: Request,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        realtime = getattr(request.app.state, "realtime", None)
        stats = await retry_queue.process_failed_outbound_retries(repo, realtime=realtime)
        if hasattr(repo, "add_webhook_log"):
            actor = str(admin.get("username") or "admin")
            repo.add_webhook_log(
                "system",
                "manual_retry_run",
                200,
                f"{actor} triggered delivery recovery: checked={stats.get('checked', 0)}, recovered={stats.get('recovered', 0)}, deferred={stats.get('deferred', 0)}",
            )
        return {"ok": True, **stats}

    @router.get("/api/intelligence/audit-trail")
    def get_audit_trail(limit: int = 30, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        return ops_queues.list_ops_audit_trail(repo, limit=limit)

    @router.post("/api/intelligence/contacts/refresh-fb-names")
    async def refresh_fb_contact_names(
        limit: int = 25,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        stats = await contact_profile.refresh_placeholder_messenger_names(
            repo,
            repo.get_all_settings(masked=False),
            limit=limit,
        )
        if hasattr(repo, "add_webhook_log"):
            actor = str(admin.get("username") or "admin")
            repo.add_webhook_log(
                "system",
                "fb_names_refresh",
                200,
                f"{actor} refreshed FB names: checked={stats['checked']}, resolved={stats['resolved']}, failed={stats['failed']}",
            )
        return {"ok": True, **stats}

    @router.get("/api/intelligence/appointments")
    def get_upcoming_appointments(limit: int = 40, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        return ops_queues.list_upcoming_appointments(repo, limit=limit)

    @router.patch("/api/intelligence/appointments/{lead_id}/status")
    def patch_appointment_status(
        lead_id: int,
        payload: AppointmentStatusPayload,
        user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        try:
            res = ops_queues.update_appointment_status(
                repo,
                lead_id,
                payload.status,
                actor=str(user.get("username") or "staff"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return {"ok": True, **res}

    @router.post("/api/intelligence/appointments/run-reminders")
    async def run_appointment_reminders_now(
        request: Request,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        realtime = getattr(request.app.state, "realtime", None)
        stats = await appointment_reminders.process_appointment_reminders(repo, realtime=realtime)
        if hasattr(repo, "add_webhook_log"):
            actor = str(admin.get("username") or "admin")
            repo.add_webhook_log(
                "system",
                "manual_reminder_run",
                200,
                f"{actor} triggered pre-visit reminders: sent={stats.get('reminders_sent', 0)}, roster={stats.get('roster_sent', False)}",
            )
        return {"ok": True, **stats}

    @router.patch("/api/intelligence/contacts/{contact_id}/name")
    def rename_contact_api(
        contact_id: int,
        payload: ContactRenamePayload,
        user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        updated = repo.update_contact_display_name(contact_id, payload.display_name)
        if not updated:
            raise HTTPException(status_code=404, detail="Contact not found or invalid name.")
        if hasattr(repo, "add_webhook_log"):
            repo.add_webhook_log(
                updated.get("platform") or "system",
                "contact_renamed",
                200,
                f"Contact #{contact_id} renamed to '{updated['display_name']}' by {user.get('username', 'staff')}",
            )
        return {"ok": True, "contact": updated}

    @router.get("/api/intelligence/clinic-schedule")
    def get_clinic_schedule_api(
        days: int = Query(default=7, ge=1, le=30),
        _user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        return clinic_schedule_guard.get_upcoming_schedule_overview(repo, settings, days=days)

    @router.post("/api/intelligence/clinic-schedule")
    def update_clinic_schedule_api(
        payload: ClinicScheduleUpdatePayload,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        actor = str(admin.get("username") or "admin")
        overview = clinic_schedule_guard.update_clinic_schedule_config(
            repo,
            closed_dates=payload.closed_dates,
            daily_slot_limit=payload.daily_slot_limit,
            custom_notice=payload.custom_notice,
            actor=actor,
        )
        return {"ok": True, **overview}

    @router.get("/api/intelligence/wa-bridge/health")
    async def get_wa_bridge_health_api(
        probe_live: bool = Query(default=True),
        _user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        return await ops_queues.get_wa_bridge_live_health(repo, settings, probe_live=probe_live)

    @router.get("/api/intelligence/export/bundle")
    def export_config_bundle_api(
        _admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        return config_portability.export_safe_bundle(repo)

    @router.post("/api/intelligence/import/bundle")
    def import_config_bundle_api(
        payload: ConfigBundleImportPayload,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        actor = str(admin.get("username") or "admin")
        try:
            prev_settings = repo.get_all_settings(masked=False)
            summary = config_portability.import_safe_bundle(
                repo,
                payload.bundle,
                mode=payload.mode,
                actor=actor,
            )
            prompt_versions.capture_if_changed(
                repo,
                prev_settings,
                repo.get_all_settings(masked=False),
                source="bundle_import",
                actor=actor,
                label="JSON Bundle Import",
            )
            return {"ok": True, **summary}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/api/intelligence/prompt-versions")
    def list_prompt_versions_api(
        limit: int = Query(default=25, ge=1, le=100),
        _user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        return prompt_versions.list_prompt_versions(repo, limit=limit)

    @router.post("/api/intelligence/prompt-versions")
    def create_prompt_snapshot_api(
        payload: PromptSnapshotPayload,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        settings = repo.get_all_settings(masked=False)
        snap = prompt_versions.capture_prompt_version(
            repo,
            system_prompt=str(settings.get("system_prompt") or ""),
            ai_fallback_message=str(settings.get("ai_fallback_message") or ""),
            label=payload.label.strip() or "Manual checkpoint",
            source="manual",
            actor=str(admin.get("username") or "admin"),
            deduplicate=False,
        )
        return {"ok": True, "version": snap}

    @router.get("/api/intelligence/prompt-versions/{version_id}/diff")
    def diff_prompt_version_api(
        version_id: int,
        _user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        try:
            return prompt_versions.diff_prompt_version(repo, version_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/api/intelligence/prompt-versions/{version_id}/rollback")
    def rollback_prompt_version_api(
        version_id: int,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        try:
            res = prompt_versions.rollback_to_version(
                repo,
                version_id,
                actor=str(admin.get("username") or "admin"),
            )
            return {"ok": True, **res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.delete("/api/intelligence/prompt-versions/{version_id}")
    def delete_prompt_version_api(
        version_id: int,
        _admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        if not prompt_versions.delete_prompt_version(repo, version_id):
            raise HTTPException(status_code=404, detail="Prompt version not found.")
        return {"ok": True, "deleted_id": version_id}

    @router.get("/api/intelligence/doctor")
    def production_health_doctor_api(
        probe_bridge: bool = True,
        _user: dict = Depends(require_auth),
    ) -> dict[str, Any]:
        return health_doctor.run_production_doctor(
            repo,
            probe_bridge=probe_bridge,
        )

    @router.post("/api/intelligence/broadcasts/preview")
    def preview_broadcast(
        payload: BroadcastPreviewPayload,
        _admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        try:
            return broadcast_engine.preview_broadcast_audience(
                repo,
                segment=payload.segment,
                message_template=payload.message_template,
                include_paused=payload.include_paused,
                max_recipients=payload.max_recipients,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/api/intelligence/broadcasts")
    async def send_broadcast(
        payload: BroadcastSendPayload,
        request: Request,
        admin: dict = Depends(require_admin),
    ) -> dict[str, Any]:
        realtime = getattr(request.app.state, "realtime", None)
        try:
            res = await broadcast_engine.dispatch_broadcast_campaign(
                repo,
                title=payload.title,
                segment=payload.segment,
                message_template=payload.message_template,
                created_by=str(admin.get("username") or "admin"),
                include_paused=payload.include_paused,
                max_recipients=payload.max_recipients,
                ignore_quiet_hours=payload.ignore_quiet_hours,
                realtime=realtime,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, **res}

    @router.get("/api/intelligence/broadcasts")
    def get_broadcasts(limit: int = 25, _user: dict = Depends(require_auth)) -> dict[str, Any]:
        campaigns = broadcast_engine.list_broadcast_campaigns(repo, limit=limit)
        return {"campaigns": campaigns, "count": len(campaigns)}

    @router.get("/intelligence", response_class=HTMLResponse)
    def intelligence_control_page(_user: dict = Depends(require_auth)) -> HTMLResponse:
        settings = repo.get_all_settings(masked=True)
        biz = html_lib.escape(settings.get("business_name") or "OmniAI Hub")
        page = f"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <meta name="theme-color" content="#059669" />
  <title>Intelligence & Knowledge Hub — {biz}</title>
  <script>
    (function() {{
      try {{
        var saved = localStorage.getItem('omni_ui_theme');
        if (saved === 'dark' || saved === 'light') {{
          document.documentElement.setAttribute('data-theme', saved);
        }} else if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {{
          document.documentElement.setAttribute('data-theme', 'dark');
        }}
      }} catch (e) {{}}
    }})();
  </script>
  <style>
    :root {{
      --bg: #f7f9f8;
      --surface: #ffffff;
      --surface-soft: #f1f5f4;
      --surface-2: #f1f5f4;
      --glass: rgba(255, 255, 255, 0.86);
      --border: #e2e8e6;
      --text: #0f172a;
      --muted: #64748b;
      --accent: #059669;
      --accent-soft: rgba(5, 150, 105, 0.13);
      --success: #059669;
      --success-soft: rgba(5, 150, 105, 0.12);
      --warn: #d97706;
      --warn-soft: rgba(217, 119, 6, 0.14);
      --danger: #dc2626;
      --danger-soft: rgba(220, 38, 38, 0.12);
      --shadow: 0 10px 28px -12px rgba(15, 23, 42, 0.12);
    }}
    html[data-theme="dark"] {{
      --bg: #070b14;
      --surface: #0f172a;
      --surface-soft: #162033;
      --surface-2: #162033;
      --glass: rgba(15, 23, 42, 0.84);
      --border: #233046;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #10b981;
      --accent-soft: rgba(16, 185, 129, 0.18);
      --success: #10b981;
      --success-soft: rgba(16, 185, 129, 0.18);
      --warn: #f59e0b;
      --warn-soft: rgba(245, 158, 11, 0.18);
      --danger: #f87171;
      --danger-soft: rgba(248, 113, 113, 0.18);
      --shadow: 0 14px 32px -12px rgba(0, 0, 0, 0.55);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Inter", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Hind Siliguri", "Noto Sans Bengali", "SolaimanLipi", "Kalpurush", "Nirmala UI", sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
      transition: background 0.2s ease, color 0.2s ease;
    }}
    header {{
      position: sticky;
      top: 0;
      z-index: 30;
      background: var(--glass);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      border-bottom: 1px solid var(--border);
      padding: 14px 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }}
    .brand {{ display: flex; align-items: center; gap: 10px; }}
    .brand-dot {{
      width: 11px; height: 11px; border-radius: 999px;
      background: linear-gradient(135deg, #2563eb, #10b981);
      box-shadow: 0 0 0 4px var(--accent-soft);
    }}
    header h1 {{ margin: 0; font-size: 1.08rem; font-weight: 700; letter-spacing: -0.01em; }}
    .pill {{
      display: inline-flex; align-items: center; gap: 5px;
      padding: 3px 10px; border-radius: 999px; font-size: .74rem; font-weight: 700;
      background: var(--accent-soft); color: var(--accent);
    }}
    .pill-warn {{ background: var(--warn-soft); color: var(--warn); }}
    .pill-ok {{ background: var(--success-soft); color: var(--success); }}
    .pill-danger {{ background: var(--danger-soft); color: var(--danger); }}
    .pill-muted {{ background: var(--surface-soft); color: var(--muted); border: 1px solid var(--border); }}
    .header-actions {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
    a.back, .btn-ghost {{
      color: var(--text); background: var(--surface-soft); border: 1px solid var(--border);
      border-radius: 8px; padding: 7px 12px; text-decoration: none; font-weight: 600;
      font-size: .83rem; cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
    }}
    a.back:hover, .btn-ghost:hover {{ border-color: var(--accent); color: var(--accent); }}
    .wrap {{ max-width: 1220px; margin: 22px auto 44px; padding: 0 18px; }}
    .kpi-grid {{
      display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 18px;
    }}
    @media (max-width: 900px) {{ .kpi-grid {{ grid-template-columns: repeat(2, 1fr); }} }}
    @media (max-width: 520px) {{ .kpi-grid {{ grid-template-columns: 1fr; }} }}
    .kpi {{
      background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
      padding: 15px 17px; box-shadow: var(--shadow);
    }}
    .kpi-label {{ font-size: .76rem; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; }}
    .kpi-val {{ font-size: 1.65rem; font-weight: 800; margin-top: 4px; letter-spacing: -0.02em; }}
    .kpi-sub {{ font-size: .78rem; color: var(--muted); margin-top: 2px; }}
    .engine-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }}
    @media (max-width: 960px) {{ .engine-grid {{ grid-template-columns: repeat(2, 1fr); }} }}
    @media (max-width: 600px) {{ .engine-grid {{ grid-template-columns: 1fr; }} }}
    .engine-tile {{
      border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px;
      background: var(--surface-soft); display: flex; flex-direction: column; gap: 5px;
    }}
    .engine-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
    .engine-foot {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-top: 4px; }}
    .engine-name {{ font-size: .86rem; font-weight: 700; }}
    .engine-metric {{ font-size: .82rem; font-weight: 600; color: var(--accent); }}
    .engine-detail {{ font-size: .76rem; color: var(--muted); }}
    .btn-toggle {{
      border: 1px solid var(--border); border-radius: 999px; padding: 3px 10px;
      font-size: .73rem; font-weight: 700; cursor: pointer;
      background: var(--surface); color: var(--text);
    }}
    .btn-toggle:hover {{ border-color: var(--accent); color: var(--accent); }}
    .btn-toggle-off {{ background: var(--success-soft); color: var(--success); border-color: transparent; }}
    .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin-top: 18px; }}
    @media (max-width: 900px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
    .card {{
      background: var(--surface); border: 1px solid var(--border); border-radius: 16px;
      padding: 20px; box-shadow: var(--shadow);
    }}
    .card + .card, .grid-2 + .card {{ margin-top: 18px; }}
    .card-head {{
      display: flex; justify-content: space-between; align-items: center; gap: 10px;
      margin-bottom: 14px; flex-wrap: wrap;
    }}
    .card h2 {{ margin: 0; font-size: 1.02rem; font-weight: 700; display: flex; align-items: center; gap: 8px; }}
    .item {{
      border: 1px solid var(--border); border-radius: 12px; padding: 13px 14px;
      margin-bottom: 11px; background: var(--surface-soft);
    }}
    .item .meta {{
      font-size: .77rem; color: var(--muted); margin-bottom: 6px;
      display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;
    }}
    .item-q {{ font-weight: 600; margin-bottom: 4px; }}
    .item-a {{ font-size: .88rem; color: var(--muted); }}
    .btn {{
      background: var(--accent); color: #fff; border: none; border-radius: 8px;
      padding: 7px 13px; cursor: pointer; font-size: .82rem; font-weight: 600;
    }}
    .btn:hover {{ opacity: 0.92; }}
    .btn-ok {{ background: var(--success); color: #fff; border: none; border-radius: 8px; padding: 6px 11px; cursor: pointer; font-size: .78rem; font-weight: 600; }}
    .btn-del {{ background: var(--danger-soft); color: var(--danger); border: none; border-radius: 7px; padding: 5px 9px; cursor: pointer; font-size: .76rem; font-weight: 600; }}
    .gap-form {{
      margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--border);
      display: none; flex-direction: column; gap: 8px;
    }}
    .gap-form.open {{ display: flex; }}
    .field-input, .gap-form input, .gap-form textarea {{
      width: 100%; background: var(--surface); color: var(--text);
      border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px;
      font: inherit; font-size: .86rem;
    }}
    .gap-form textarea, textarea.field-input {{ min-height: 76px; resize: vertical; }}
    .bc-grid {{ display: grid; grid-template-columns: 1.2fr 1fr 110px; gap: 10px; margin-bottom: 10px; }}
    @media (max-width: 760px) {{ .bc-grid {{ grid-template-columns: 1fr; }} }}
    @media (max-width: 760px) {{
      html, body {{ max-width: 100%; overflow-x: clip; }}
      .wrap, .container, main {{ padding: 12px !important; max-width: 100% !important; }}
      header, .topbar, .hub-header {{ flex-direction: column !important; align-items: stretch !important; gap: 10px !important; }}
      .header-actions, .hub-actions, .tab-bar, .hub-tabs {{ display: flex !important; flex-wrap: nowrap !important; overflow-x: auto !important; -webkit-overflow-scrolling: touch; gap: 6px !important; padding-bottom: 4px; }}
      .header-actions > *, .hub-actions > *, .tab-btn {{ flex-shrink: 0 !important; white-space: nowrap !important; }}
      .card {{ padding: 14px !important; overflow-x: auto; -webkit-overflow-scrolling: touch; }}
      table {{ display: block; overflow-x: auto; -webkit-overflow-scrolling: touch; max-width: 100%; }}
      input, select, textarea {{ font-size: 16px !important; }}
    }}
    .bc-checks {{ display: flex; gap: 16px; flex-wrap: wrap; font-size: .82rem; color: var(--muted); margin: 8px 0 10px; }}
    .bc-checks label {{ display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }}
    .preview-box {{
      margin-top: 12px; padding: 12px 14px; border-radius: 10px;
      border: 1px dashed var(--accent); background: var(--accent-soft);
      font-size: .84rem; display: none;
    }}
    .preview-box.open {{ display: block; }}
    .row-actions {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 8px; }}
    .empty {{ color: var(--muted); font-size: .88rem; padding: 10px 0; }}
    #toast {{
      position: fixed; right: 20px; bottom: 20px; z-index: 50;
      background: var(--surface); color: var(--text); border: 1px solid var(--border);
      border-left: 4px solid var(--accent); border-radius: 10px; padding: 11px 16px;
      box-shadow: var(--shadow); font-size: .86rem; font-weight: 600; display: none;
    }}

    html[data-accent="emerald"] {{ --accent: #059669; --accent-soft: rgba(5, 150, 105, 0.13); }}
    html[data-accent="ocean"] {{ --accent: #0284c7; --accent-soft: rgba(2, 132, 199, 0.13); }}
    html[data-accent="indigo"] {{ --accent: #4f46e5; --accent-soft: rgba(79, 70, 229, 0.13); }}
    html[data-accent="graphite"] {{ --accent: #475569; --accent-soft: rgba(71, 85, 105, 0.14); }}
    html[data-theme="dark"][data-accent="emerald"] {{ --accent: #10b981; --accent-soft: rgba(16, 185, 129, 0.18); }}
    html[data-theme="dark"][data-accent="ocean"] {{ --accent: #38bdf8; --accent-soft: rgba(56, 189, 248, 0.18); }}
    html[data-theme="dark"][data-accent="indigo"] {{ --accent: #818cf8; --accent-soft: rgba(129, 140, 248, 0.18); }}
    html[data-theme="dark"][data-accent="graphite"] {{ --accent: #94a3b8; --accent-soft: rgba(148, 163, 184, 0.18); }}
    .accent-picker {{
      display: inline-flex; align-items: center; gap: 5px; padding: 4px 8px;
      border-radius: 999px; border: 1px solid var(--border); background: var(--surface-soft);
    }}
    .accent-swatch {{
      width: 14px; height: 14px; border-radius: 999px; border: 2px solid transparent;
      padding: 0; cursor: pointer; transition: transform .14s ease;
    }}
    .accent-swatch:hover {{ transform: scale(1.18); }}
    .accent-swatch.active {{ border-color: var(--surface); box-shadow: 0 0 0 2px var(--text); }}
    .accent-swatch[data-accent="emerald"] {{ background: #059669; }}
    .accent-swatch[data-accent="ocean"] {{ background: #0284c7; }}
    .accent-swatch[data-accent="indigo"] {{ background: #4f46e5; }}
    .accent-swatch[data-accent="graphite"] {{ background: #475569; }}
    .intel-tabs {{
      display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 18px;
      padding: 6px; border-radius: 14px; background: var(--surface);
      border: 1px solid var(--border); box-shadow: var(--shadow);
    }}
    .intel-tab-btn {{
      border: 1px solid transparent; background: transparent; color: var(--muted);
      border-radius: 10px; padding: 8px 14px; font-size: .84rem; font-weight: 700;
      cursor: pointer; transition: all .15s ease; font-family: inherit;
    }}
    .intel-tab-btn:hover {{ color: var(--text); background: var(--surface-soft); }}
    .intel-tab-btn.active {{
      background: var(--accent); color: #ffffff;
      box-shadow: 0 4px 12px -4px var(--accent-soft);
    }}
    .intel-hidden {{ display: none !important; }}
    @keyframes intelPulse {{
      0% {{ box-shadow: 0 0 0 0 var(--accent-soft); }}
      70% {{ box-shadow: 0 0 0 7px rgba(5, 150, 105, 0); }}
      100% {{ box-shadow: 0 0 0 0 rgba(5, 150, 105, 0); }}
    }}
    .brand-dot {{ background: var(--accent); animation: intelPulse 2.4s infinite; }}
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <span class="brand-dot"></span>
      <h1>OmniAI Hub v2.0 — Intelligence & Knowledge Hub ({biz})</h1>
      <span class="pill">v2.26</span>
    </div>
    <div class="header-actions">
      <div id="intel-accent-picker" class="accent-picker" role="group" aria-label="Accent Colour">
        <button type="button" class="accent-swatch active" data-accent="emerald" onclick="setAccent('emerald')" title="Clinical Emerald"></button>
        <button type="button" class="accent-swatch" data-accent="ocean" onclick="setAccent('ocean')" title="Ocean Blue"></button>
        <button type="button" class="accent-swatch" data-accent="indigo" onclick="setAccent('indigo')" title="Royal Indigo"></button>
        <button type="button" class="accent-swatch" data-accent="graphite" onclick="setAccent('graphite')" title="Warm Graphite"></button>
      </div>
      <button id="refresh-fb-btn" class="btn-ghost" type="button" onclick="refreshFbNames()">Sync FB Names</button>
      <button id="theme-toggle-btn" class="btn-ghost" type="button" onclick="toggleTheme()">Theme</button>
      <a class="back" href="/">&larr; Back to Dashboard</a>
    </div>
  </header>

  <div class="wrap">
    <section class="kpi-grid" aria-label="Live Operations Summary">
      <div class="kpi">
        <div class="kpi-label">Open Knowledge Gaps</div>
        <div class="kpi-val" id="kpi-gaps">—</div>
        <div class="kpi-sub">Unanswered customer FAQs</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">AI Paused (Human SLA)</div>
        <div class="kpi-val" id="kpi-paused">—</div>
        <div class="kpi-sub" id="kpi-ai-state">Checking AI status...</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Pending Follow-Ups</div>
        <div class="kpi-val" id="kpi-fups">—</div>
        <div class="kpi-sub" id="kpi-leads">Active leads: —</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Learned Q&A / KB</div>
        <div class="kpi-val" id="kpi-qa">—</div>
        <div class="kpi-sub" id="kpi-kb">Enabled KB entries: —</div>
      </div>
    </section>

    <nav id="intel-tabs" class="intel-tabs" role="tablist" aria-label="Intelligence Hub Sections">
      <button type="button" class="intel-tab-btn active" data-tab="overview" onclick="setIntelTab('overview')">Overview &amp; Health</button>
      <button type="button" class="intel-tab-btn" data-tab="clinic" onclick="setIntelTab('clinic')">Clinic &amp; Slots</button>
      <button type="button" class="intel-tab-btn" data-tab="queues" onclick="setIntelTab('queues')">Queues &amp; Feedback</button>
      <button type="button" class="intel-tab-btn" data-tab="broadcast" onclick="setIntelTab('broadcast')">Broadcast &amp; Backup</button>
      <button type="button" class="intel-tab-btn" data-tab="all" onclick="setIntelTab('all')">All Panels</button>
    </nav>

    <section class="card" data-intel-group="overview">
      <div class="card-head">
        <h2>Autonomous Engines Health <span id="auto-health-badge" class="pill">Loading...</span></h2>
        <div class="header-actions">
          <button id="master-ai-toggle-btn" class="btn-ghost" type="button" onclick="toggleMasterAi()">Master AI: ...</button>
          <button class="btn-ghost" type="button" onclick="loadAll()">Refresh Telemetry</button>
        </div>
      </div>
      <div id="auto-health-grid" class="engine-grid"><div class="empty">Loading automation telemetry...</div></div>
    </section>

    <section class="card" data-intel-group="clinic">
      <div class="card-head">
        <h2>Clinic Appointment Roster & Pre-Visit Reminders <span id="appt-roster-badge" class="pill">Loading...</span></h2>
        <button class="btn" type="button" onclick="runAppointmentReminders()">Run Pre-Visit Reminders Now</button>
      </div>
      <div id="appt-roster-list" class="empty">Loading active clinic appointments...</div>
    </section>

    <div class="grid-2" data-intel-group="queues">
      <section class="card">
        <div class="card-head">
          <h2>Human-Takeover SLA Queue <span id="sla-queue-badge" class="pill">Loading...</span></h2>
        </div>
        <div id="sla-queue-list" class="empty">Loading paused chats...</div>
      </section>
      <section class="card">
        <div class="card-head">
          <h2>Patient Care Ratings & Feedback <span id="feedback-badge" class="pill">Loading...</span></h2>
          <button id="fb-filter-btn" class="btn-ghost" type="button" onclick="toggleFeedbackFilter()">Low Ratings (&le;2&#9733;)</button>
        </div>
        <div id="feedback-list" class="empty">Loading patient feedback...</div>
      </section>
    </div>

    <div class="grid-2" data-intel-group="queues">
      <section class="card">
        <div class="card-head">
          <h2>Failed-Outbound Delivery Recovery <span id="retry-queue-badge" class="pill">Loading...</span></h2>
          <button class="btn" type="button" onclick="runRetryQueue()">Run Recovery Now</button>
        </div>
        <div id="retry-queue-list" class="empty">Loading failed outbound deliveries...</div>
      </section>
      <section class="card">
        <div class="card-head">
          <h2>Automation & Ops Audit Trail <span id="audit-trail-badge" class="pill pill-muted">Recent</span></h2>
        </div>
        <div id="audit-trail-list" class="empty">Loading ops audit trail...</div>
      </section>
    </div>

    <section class="card" data-intel-group="queues">
      <div class="card-head">
        <h2>Knowledge-Gap Remediation Queue <span id="gap-badge" class="pill pill-warn">Loading...</span></h2>
        <button class="btn" type="button" onclick="scanGaps()">Scan Unanswered Chats Now</button>
      </div>
      <div id="gap-list" class="empty">Loading open knowledge gaps...</div>
    </section>

    <section class="card" data-intel-group="broadcast">
      <div class="card-head">
        <h2>Targeted Broadcast Studio <span class="pill pill-ok">Opt-Out & Quiet-Hours Safe</span></h2>
      </div>
      <div class="bc-grid">
        <input id="bc-title" class="field-input" type="text" placeholder="Campaign title (e.g. শুক্রবার ক্লিনিক সময়সূচী)" />
        <select id="bc-segment" class="field-input" onchange="toggleCustomTag()">
          <option value="confirmed_leads">Confirmed Appointments / Leads</option>
          <option value="new_leads">New Leads</option>
          <option value="completed_leads">Completed Patients / Orders</option>
          <option value="whatsapp">All WhatsApp Contacts</option>
          <option value="messenger">All Messenger Contacts</option>
          <option value="all_active">All Active Contacts</option>
          <option value="custom_tag">Custom CRM Tag (tag:...)</option>
        </select>
        <input id="bc-max" class="field-input" type="number" min="1" max="200" value="50" title="Max recipients (1-200)" />
      </div>
      <input id="bc-custom-tag" class="field-input" type="text" placeholder="Enter CRM tag name (e.g. vip)" style="display:none; margin-bottom:10px;" />
      <textarea id="bc-msg" class="field-input" placeholder="Announcement message... Use {{name}} to personalize (e.g. আসসালামু আলাইকুম {{name}}, শুক্রবার বিকাল ৩টায় কাটখাল সেন্টার খোলা থাকবে।)"></textarea>
      <div class="bc-checks">
        <label><input id="bc-inc-paused" type="checkbox" /> Include AI-paused contacts</label>
        <label><input id="bc-ignore-quiet" type="checkbox" /> Override quiet night hours</label>
      </div>
      <div class="row-actions">
        <button class="btn-ghost" type="button" onclick="previewBroadcast()">Dry-Run Preview</button>
        <button class="btn-ok" type="button" onclick="sendBroadcast()">Send Targeted Broadcast</button>
      </div>
      <div id="bc-preview-box" class="preview-box"></div>
      <div style="margin-top:16px;">
        <div class="kpi-label" style="margin-bottom:8px;">Recent Broadcast Campaigns</div>
        <div id="bc-history" class="empty">Loading recent campaigns...</div>
      </div>
    </section>

    <div class="grid-2" data-intel-group="clinic">
      <section class="card">
        <div class="card-head">
          <h2>Clinic Holiday &amp; Daily Slot Guard <span id="schedule-next-open" class="pill">Loading...</span></h2>
          <button class="btn" type="button" onclick="loadClinicSchedule()">Refresh</button>
        </div>
        <div id="schedule-days-grid" class="empty">Loading 7-day slot occupancy...</div>
        <div style="margin-top:12px; display:grid; gap:8px;">
          <label class="small muted">Closed / Holiday Dates (YYYY-MM-DD, comma-separated)
            <input id="schedule-closed-input" type="text" placeholder="2026-03-20, 2026-03-21" style="width:100%; margin-top:4px; padding:8px; border-radius:8px; border:1px solid var(--border); background:var(--surface-2); color:var(--text);" />
          </label>
          <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:flex-end;">
            <label class="small muted" style="flex:1; min-width:140px;">Daily Slot Cap (0 = Unlimited)
              <input id="schedule-limit-input" type="number" min="0" max="500" value="0" style="width:100%; margin-top:4px; padding:8px; border-radius:8px; border:1px solid var(--border); background:var(--surface-2); color:var(--text);" />
            </label>
            <label class="small muted" style="flex:2; min-width:180px;">Custom Holiday Notice (Optional)
              <input id="schedule-notice-input" type="text" placeholder="ঈদের ছুটিতে ক্লিনিক বন্ধ থাকবে..." style="width:100%; margin-top:4px; padding:8px; border-radius:8px; border:1px solid var(--border); background:var(--surface-2); color:var(--text);" />
            </label>
            <button class="btn btn-primary" type="button" onclick="saveClinicSchedule()">Save Guard</button>
          </div>
        </div>
      </section>

      <section class="card" data-intel-group="overview broadcast">
        <div class="card-head">
          <h2>WhatsApp QR Bridge &amp; Queue <span id="wa-bridge-badge" class="pill">Checking...</span></h2>
          <button class="btn" type="button" onclick="loadWaBridgeHealth()">Check Live</button>
        </div>
        <div id="wa-bridge-box" class="empty">Checking WhatsApp QR Bridge status...</div>
        <div style="margin-top:14px; padding-top:12px; border-top:1px solid var(--border);">
          <div class="card-head" style="margin-bottom:8px;">
            <h3 style="margin:0; font-size:15px;">KB &amp; Settings Safe JSON Backup</h3>
            <button class="btn" type="button" onclick="downloadSafeBundle()">Export JSON</button>
          </div>
          <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
            <select id="import-bundle-mode" style="padding:7px 10px; border-radius:8px; border:1px solid var(--border); background:var(--surface-2); color:var(--text);">
              <option value="merge">Merge (Keep Existing KB)</option>
              <option value="replace_kb">Replace KB Rows</option>
            </select>
            <input id="import-bundle-file" type="file" accept=".json,application/json" style="flex:1; font-size:12px;" />
            <button class="btn btn-primary" type="button" onclick="uploadSafeBundle()">Import JSON</button>
          </div>
        </div>
      </section>
    </div>

    <section class="card" data-intel-group="overview">
      <div class="card-head">
        <h2>Production Health Doctor &amp; Pre-Flight Readiness <span id="doctor-score-badge" class="pill">Checking...</span></h2>
        <div class="header-actions">
          <button class="btn btn-primary" type="button" onclick="loadHealthDoctor(true)">Re-Run Diagnostics</button>
        </div>
      </div>
      <div id="doctor-summary-bar" class="muted" style="font-size:13px; margin-bottom:10px;">Running pre-flight checks across database, security, AI engine, and channels...</div>
      <div id="doctor-checks-list" class="empty">Loading diagnostics...</div>
    </section>

    <section class="card" data-intel-group="broadcast overview">
      <div class="card-head">
        <h2>AI Prompt Version History &amp; 1-Click Rollback <span id="prompt-ver-badge" class="pill">Loading...</span></h2>
        <div class="header-actions">
          <input id="prompt-snap-label" class="field-input" type="text" placeholder="Checkpoint label (e.g. Before Eid offer)" style="width:230px; padding:6px 10px;" />
          <button class="btn" type="button" onclick="savePromptSnapshot()">Save Snapshot</button>
        </div>
      </div>
      <div id="prompt-ver-diff-box" class="preview-box" style="white-space:pre-wrap; font-family:monospace; font-size:.78rem;"></div>
      <div id="prompt-ver-list" class="empty">Loading prompt version history...</div>
    </section>

    <div class="grid-2" data-intel-group="queues">
      <section class="card">
        <div class="card-head">
          <h2>Self-Learned Admin Q&A Bank <span id="style-badge" class="pill">Loading...</span></h2>
        </div>
        <div id="qa-list" class="empty">Loading learned patterns...</div>
      </section>
      <section class="card">
        <div class="card-head">
          <h2>Autonomous Follow-Ups</h2>
          <button class="btn" type="button" onclick="runFollowups()">Run Due Now</button>
        </div>
        <div id="fup-list" class="empty">Loading scheduled follow-ups...</div>
      </section>
    </div>
  </div>

  <div id="toast" role="status" aria-live="polite"></div>

  <script>
    window.__aiMasterEnabled = true;
    window.__lowRatingOnly = false;
    function esc(s) {{ const d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; }}
    function showToast(msg) {{
      const t = document.getElementById('toast');
      t.textContent = msg;
      t.style.display = 'block';
      clearTimeout(window.__toastTimer);
      window.__toastTimer = setTimeout(() => {{ t.style.display = 'none'; }}, 3400);
    }}
    function syncThemeBtn() {{
      const mode = document.documentElement.getAttribute('data-theme') || 'light';
      const btn = document.getElementById('theme-toggle-btn');
      if (btn) btn.textContent = mode === 'dark' ? 'Light Mode' : 'Obsidian Dark';
    }}
    function toggleTheme() {{
      const cur = document.documentElement.getAttribute('data-theme') || 'light';
      const next = cur === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      try {{ localStorage.setItem('omni_ui_theme', next); }} catch (e) {{}}
      syncThemeBtn();
    }}
    function setAccent(accent) {{
      const valid = ['emerald', 'ocean', 'indigo', 'graphite'];
      const chosen = valid.includes(accent) ? accent : 'emerald';
      document.documentElement.setAttribute('data-accent', chosen);
      try {{ localStorage.setItem('omni_ui_accent', chosen); }} catch (e) {{}}
      document.querySelectorAll('#intel-accent-picker .accent-swatch').forEach(sw => {{
        sw.classList.toggle('active', sw.getAttribute('data-accent') === chosen);
      }});
    }}
    function setIntelTab(tab) {{
      const chosen = tab || 'overview';
      try {{ localStorage.setItem('omni_intel_tab', chosen); }} catch (e) {{}}
      document.querySelectorAll('#intel-tabs .intel-tab-btn').forEach(btn => {{
        btn.classList.toggle('active', btn.getAttribute('data-tab') === chosen);
      }});
      document.querySelectorAll('[data-intel-group]').forEach(el => {{
        const groups = (el.getAttribute('data-intel-group') || '').split(/\\s+/);
        const show = chosen === 'all' || groups.includes(chosen);
        el.classList.toggle('intel-hidden', !show);
      }});
    }}
    (function initIntelUiPrefs() {{
      try {{
        setAccent(localStorage.getItem('omni_ui_accent') || 'emerald');
        setIntelTab(localStorage.getItem('omni_intel_tab') || 'overview');
      }} catch (e) {{
        setAccent('emerald');
        setIntelTab('overview');
      }}
    }})();

    async function toggleEngine(engineId, nextEnabled) {{
      const r = await fetch('/api/intelligence/automations/' + encodeURIComponent(engineId) + '/toggle', {{
        method: 'PATCH',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ enabled: !!nextEnabled }})
      }});
      if (r.ok) {{
        showToast(`${{engineId}} ${{nextEnabled ? 'enabled' : 'paused'}}.`);
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Admin permission required to toggle automations.');
      }}
    }}
    function toggleMasterAi() {{
      toggleEngine('ai_master', !window.__aiMasterEnabled);
    }}
    async function resumeSlaContact(contactId) {{
      const r = await fetch('/api/intelligence/sla-queue/' + contactId + '/resume', {{ method: 'POST' }});
      if (r.ok) {{
        showToast(`AI resumed for contact #${{contactId}}.`);
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Could not resume AI for this contact.');
      }}
    }}
    async function runRetryQueue() {{
      const r = await fetch('/api/intelligence/retry-queue/run', {{ method: 'POST' }});
      if (r.ok) {{
        const j = await r.json();
        showToast(`Recovery done: recovered=${{j.recovered || 0}}, deferred=${{j.deferred || 0}}, skipped=${{j.skipped || 0}}`);
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Admin access required to run delivery recovery.');
      }}
    }}
    async function refreshFbNames() {{
      const r = await fetch('/api/intelligence/contacts/refresh-fb-names', {{ method: 'POST' }});
      if (r.ok) {{
        const j = await r.json();
        showToast(`FB Names synced: resolved=${{j.resolved || 0}}/${{j.checked || 0}}`);
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Admin access required to sync Facebook names.');
      }}
    }}
    async function runAppointmentReminders() {{
      const r = await fetch('/api/intelligence/appointments/run-reminders', {{ method: 'POST' }});
      if (r.ok) {{
        const j = await r.json();
        showToast(`Pre-visit reminders processed: sent=${{j.reminders_sent || 0}}`);
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Admin access required to run reminders.');
      }}
    }}
    async function setAppointmentStatus(leadId, status) {{
      const r = await fetch('/api/intelligence/appointments/' + leadId + '/status', {{
        method: 'PATCH',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ status }})
      }});
      if (r.ok) {{
        showToast(`Appointment #${{leadId}} marked ${{status}}.`);
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Could not update appointment status.');
      }}
    }}
    function toggleFeedbackFilter() {{
      window.__lowRatingOnly = !window.__lowRatingOnly;
      const btn = document.getElementById('fb-filter-btn');
      if (btn) btn.textContent = window.__lowRatingOnly ? 'Show All Ratings' : 'Low Ratings (≤2★)';
      loadAll();
    }}
    function toggleGapEditor(id) {{
      const form = document.getElementById('gap-form-' + id);
      if (form) form.classList.toggle('open');
    }}
    function toggleCustomTag() {{
      const sel = document.getElementById('bc-segment').value;
      document.getElementById('bc-custom-tag').style.display = sel === 'custom_tag' ? 'block' : 'none';
    }}
    function resolveSegment() {{
      const sel = document.getElementById('bc-segment').value;
      if (sel === 'custom_tag') {{
        const tag = document.getElementById('bc-custom-tag').value.trim();
        return tag ? 'tag:' + tag : '';
      }}
      return sel;
    }}
    async function previewBroadcast() {{
      const segment = resolveSegment();
      const message_template = document.getElementById('bc-msg').value.trim();
      const include_paused = document.getElementById('bc-inc-paused').checked;
      const max_recipients = parseInt(document.getElementById('bc-max').value || '50', 10);
      if (!segment || message_template.length < 3) {{
        showToast('Select a valid segment and write a message first.');
        return;
      }}
      const r = await fetch('/api/intelligence/broadcasts/preview', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ segment, message_template, include_paused, max_recipients }})
      }});
      const box = document.getElementById('bc-preview-box');
      if (!r.ok) {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Preview failed (Admin required).');
        return;
      }}
      const d = await r.json();
      const samples = (d.samples || []).map(s => `<div>• <b>${{esc(s.display_name || 'Customer')}}</b> (${{esc(s.platform)}}): ${{esc(s.rendered_message)}}</div>`).join('');
      box.innerHTML = `
        <div><b>Matched:</b> ${{d.matched_count}} · <b>Skipped Opt-Out:</b> ${{d.skipped_opt_out}} · <b>Skipped Paused:</b> ${{d.skipped_paused}}${{d.quiet_hours_active ? ' · <b>Quiet Night Hours Active</b>' : ''}}</div>
        ${{samples ? '<div style="margin-top:6px;">' + samples + '</div>' : '<div style="margin-top:6px;">No eligible contacts matched this segment.</div>'}}
      `;
      box.classList.add('open');
    }}
    async function sendBroadcast() {{
      const title = document.getElementById('bc-title').value.trim();
      const segment = resolveSegment();
      const message_template = document.getElementById('bc-msg').value.trim();
      const include_paused = document.getElementById('bc-inc-paused').checked;
      const ignore_quiet_hours = document.getElementById('bc-ignore-quiet').checked;
      const max_recipients = parseInt(document.getElementById('bc-max').value || '50', 10);
      if (title.length < 2 || !segment || message_template.length < 3) {{
        showToast('Enter campaign title, segment, and message before sending.');
        return;
      }}
      if (!confirm(`Send broadcast "${{title}}" to segment "${{segment}}" (cap ${{max_recipients}})?`)) return;
      const r = await fetch('/api/intelligence/broadcasts', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ title, segment, message_template, include_paused, max_recipients, ignore_quiet_hours }})
      }});
      if (r.ok) {{
        const j = await r.json();
        showToast(`Broadcast #${{j.campaign_id}} [${{j.status}}]: sent=${{j.sent_count}}, failed=${{j.failed_count}}`);
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Broadcast failed.');
      }}
    }}
    async function loadAll() {{
      const fbUrl = window.__lowRatingOnly ? '/api/intelligence/patient-feedback?max_rating=2' : '/api/intelligence/patient-feedback';
      const [opsRes, healthRes, apptRes, slaRes, fbRes, retryRes, auditRes, gapRes, bcRes, qaRes, fupRes] = await Promise.all([
        fetch('/api/intelligence/ops-summary'),
        fetch('/api/intelligence/automations/health'),
        fetch('/api/intelligence/appointments'),
        fetch('/api/intelligence/sla-queue'),
        fetch(fbUrl),
        fetch('/api/intelligence/retry-queue'),
        fetch('/api/intelligence/audit-trail'),
        fetch('/api/intelligence/knowledge-gaps'),
        fetch('/api/intelligence/broadcasts'),
        fetch('/api/intelligence/learned-qa'),
        fetch('/api/intelligence/followups')
      ]);
      if (opsRes.ok) {{
        const ops = await opsRes.json();
        document.getElementById('kpi-gaps').textContent = ops.open_knowledge_gaps;
        document.getElementById('kpi-paused').textContent = ops.paused_contacts;
        document.getElementById('kpi-ai-state').textContent = ops.ai_master_enabled ? 'Master AI: Active' : 'Master AI: Paused';
        document.getElementById('kpi-fups').textContent = ops.pending_followups;
        document.getElementById('kpi-leads').textContent = 'Active leads: ' + ops.open_leads;
        document.getElementById('kpi-qa').textContent = ops.learned_qa_count;
        document.getElementById('kpi-kb').textContent = 'Enabled KB entries: ' + ops.kb_enabled_count;
      }}
      if (healthRes.ok) {{
        const h = await healthRes.json();
        window.__aiMasterEnabled = !!h.ai_master_enabled;
        const mBtn = document.getElementById('master-ai-toggle-btn');
        if (mBtn) mBtn.textContent = h.ai_master_enabled ? 'Pause Master AI' : 'Resume Master AI';
        const badge = document.getElementById('auto-health-badge');
        const sum = h.summary || {{}};
        badge.textContent = `${{sum.enabled_engines || 0}}/${{sum.total_engines || 0}} active · ${{(h.overall_status || 'healthy').toUpperCase()}}`;
        badge.className = h.overall_status === 'healthy' ? 'pill pill-ok' : (h.overall_status === 'attention' ? 'pill pill-warn' : 'pill pill-muted');
        const grid = document.getElementById('auto-health-grid');
        grid.innerHTML = (h.engines || []).map(e => {{
          const cls = e.status === 'healthy' ? 'pill pill-ok' : (e.status === 'attention' ? 'pill pill-warn' : 'pill pill-muted');
          const toggleBtn = e.toggleable
            ? `<button class="btn-toggle ${{e.setting_enabled ? '' : 'btn-toggle-off'}}" type="button" onclick="toggleEngine('${{esc(e.id)}}', ${{!e.setting_enabled}})">${{e.setting_enabled ? 'Pause' : 'Enable'}}</button>`
            : '<span class="engine-detail">Core</span>';
          return `
            <div class="engine-tile">
              <div class="engine-top">
                <span class="engine-name">${{esc(e.name)}}</span>
                <span class="${{cls}}">${{esc(e.status)}}</span>
              </div>
              <div class="engine-metric">${{esc(e.metric_label)}}</div>
              <div class="engine-foot">
                <span class="engine-detail">${{esc(e.detail)}}</span>
                ${{toggleBtn}}
              </div>
            </div>`;
        }}).join('');
      }}
      if (apptRes.ok) {{
        const ap = await apptRes.json();
        const sum = ap.summary || {{}};
        const badge = document.getElementById('appt-roster-badge');
        badge.textContent = sum.total_active ? `${{sum.today_count}} today · ${{sum.tomorrow_count}} tomorrow · ${{sum.total_active}} active` : 'No Active Bookings';
        badge.className = sum.today_count > 0 ? 'pill pill-ok' : 'pill pill-muted';
        const el = document.getElementById('appt-roster-list');
        const list = ap.appointments || [];
        if (!list.length) {{
          el.innerHTML = '<div class="empty">No active clinic appointments scheduled right now.</div>';
        }} else {{
          el.innerHTML = list.slice(0, 12).map(a => {{
            const bCls = a.bucket === 'today' ? 'pill pill-ok' : (a.bucket === 'tomorrow' ? 'pill pill-warn' : 'pill pill-muted');
            const remTxt = (a.reminders_sent || []).length ? `Reminders: ${{esc(a.reminders_sent.join(', '))}}` : 'No reminder sent yet';
            return `
              <div class="item">
                <div class="meta">
                  <span><b>#${{a.lead_id}} ${{esc(a.customer_name)}}</b> ${{a.phone ? '· ' + esc(a.phone) : ''}} (${{esc(a.platform)}})</span>
                  <span class="${{bCls}}">${{esc((a.bucket || 'upcoming').toUpperCase())}}${{a.visit_date ? ' · ' + esc(a.visit_date) : ''}}</span>
                </div>
                <div class="item-a">${{esc(a.notes || a.product || 'Clinic appointment')}} · <b>${{esc(a.status)}}</b> · ${{remTxt}}</div>
                <div class="row-actions">
                  ${{a.status !== 'confirmed' ? `<button class="btn-ghost" type="button" onclick="setAppointmentStatus(${{a.lead_id}}, 'confirmed')">Confirm</button>` : ''}}
                  <button class="btn-ok" type="button" onclick="setAppointmentStatus(${{a.lead_id}}, 'completed')">Mark Completed</button>
                </div>
              </div>`;
          }}).join('');
        }}
      }}
      if (slaRes.ok) {{
        const sla = await slaRes.json();
        const list = sla.paused_contacts || [];
        const badge = document.getElementById('sla-queue-badge');
        badge.textContent = list.length ? `${{sla.waiting_for_human}} waiting · ${{list.length}} paused` : 'All Clear';
        badge.className = sla.waiting_for_human > 0 ? 'pill pill-warn' : 'pill pill-ok';
        const el = document.getElementById('sla-queue-list');
        if (!list.length) {{
          el.innerHTML = '<div class="empty">No AI-paused chats in Human-Takeover queue.</div>';
        }} else {{
          el.innerHTML = list.map(c => `
            <div class="item">
              <div class="meta">
                <span><b>${{esc(c.display_name)}}</b> (${{esc(c.platform)}}) · ${{c.waiting_minutes}}m ago</span>
                <span class="${{c.needs_human_reply ? 'pill pill-warn' : 'pill pill-muted'}}">${{c.needs_human_reply ? 'Waiting for Reply' : 'Staff Replied'}}</span>
              </div>
              <div class="item-a">${{esc(c.last_message_preview || 'No messages yet')}}</div>
              <div class="row-actions">
                <button class="btn-ok" type="button" onclick="resumeSlaContact(${{c.contact_id}})">Resume AI</button>
              </div>
            </div>`).join('');
        }}
      }}
      if (fbRes.ok) {{
        const fb = await fbRes.json();
        const sum = fb.summary || {{}};
        const badge = document.getElementById('feedback-badge');
        badge.textContent = sum.rated_count ? `${{sum.avg_rating}}★ (${{sum.rated_count}})` : 'No ratings yet';
        badge.className = sum.negative_count > 0 ? 'pill pill-warn' : 'pill pill-ok';
        const el = document.getElementById('feedback-list');
        const items = fb.items || [];
        if (!items.length) {{
          el.innerHTML = '<div class="empty">No patient feedback recorded yet.</div>';
        }} else {{
          el.innerHTML = items.slice(0, 10).map(f => {{
            const sCls = f.sentiment === 'negative' || (f.rating != null && f.rating <= 2) ? 'pill pill-danger' : (f.sentiment === 'positive' || (f.rating != null && f.rating >= 4) ? 'pill pill-ok' : 'pill pill-muted');
            return `
              <div class="item">
                <div class="meta">
                  <span><b>${{esc(f.display_name)}}</b> (${{esc(f.platform)}}) · ${{f.rating != null ? f.rating + '★' : 'Unrated'}}</span>
                  <span class="${{sCls}}">${{esc(f.sentiment)}}</span>
                </div>
                <div class="item-a">${{esc(f.comment || '(Rating only)')}}</div>
              </div>`;
          }}).join('');
        }}
      }}
      if (retryRes.ok) {{
        const rq = await retryRes.json();
        const sum = rq.summary || {{}};
        const badge = document.getElementById('retry-queue-badge');
        badge.textContent = sum.total_failed ? `${{sum.retrying_count}} retrying · ${{sum.total_failed}} failed` : 'All Delivered';
        badge.className = sum.retrying_count > 0 ? 'pill pill-warn' : 'pill pill-ok';
        const el = document.getElementById('retry-queue-list');
        const items = rq.items || [];
        if (!items.length) {{
          el.innerHTML = '<div class="empty">No failed outbound deliveries in queue.</div>';
        }} else {{
          el.innerHTML = items.slice(0, 8).map(m => `
            <div class="item">
              <div class="meta">
                <span><b>${{esc(m.display_name)}}</b> (${{esc(m.platform)}}) · Attempt ${{m.attempt_count}}</span>
                <span class="${{m.tracker_status === 'exhausted' ? 'pill pill-danger' : 'pill pill-warn'}}">${{esc(m.tracker_status)}}</span>
              </div>
              <div class="item-q">${{esc(m.content_preview)}}</div>
              <div class="item-a">Error: ${{esc(m.error_detail)}}</div>
            </div>`).join('');
        }}
      }}
      if (auditRes.ok) {{
        const au = await auditRes.json();
        const events = au.events || [];
        document.getElementById('audit-trail-badge').textContent = `${{events.length}} event(s)`;
        const el = document.getElementById('audit-trail-list');
        if (!events.length) {{
          el.innerHTML = '<div class="empty">No automation or SLA audit events logged yet.</div>';
        }} else {{
          el.innerHTML = events.slice(0, 10).map(ev => `
            <div class="item">
              <div class="meta">
                <span><b>${{esc(ev.event_type)}}</b></span>
                <span>${{esc(ev.created_at)}}</span>
              </div>
              <div class="item-a">${{esc(ev.summary)}}</div>
            </div>`).join('');
        }}
      }}
      if (gapRes.ok) {{
        const data = await gapRes.json();
        const gaps = data.gaps || [];
        const badge = document.getElementById('gap-badge');
        badge.textContent = gaps.length ? `${{gaps.length}} open` : 'All Clear';
        badge.className = gaps.length ? 'pill pill-warn' : 'pill pill-ok';
        const el = document.getElementById('gap-list');
        if (!gaps.length) {{
          el.innerHTML = '<div class="empty">No open knowledge gaps found. Your Knowledge Base is covering recent customer questions.</div>';
        }} else {{
          el.innerHTML = gaps.map(g => `
            <div class="item">
              <div class="meta">
                <span><b>#${{g.id}}</b> · Asked <b>${{g.occurrences}}x</b> · Keywords: ${{esc(g.suggested_keywords || '-')}}</span>
                <span>Last seen: ${{esc(g.last_seen_at)}}</span>
              </div>
              <div class="item-q">Q: ${{esc(g.sample_question)}}</div>
              <div class="item-a">AI fallback reply: ${{esc(g.sample_ai_reply)}}</div>
              <div class="row-actions">
                <button class="btn-ok" type="button" onclick="toggleGapEditor(${{g.id}})">Promote to Knowledge Base</button>
                <button class="btn-del" type="button" onclick="dismissGap(${{g.id}})">Dismiss</button>
              </div>
              <div id="gap-form-${{g.id}}" class="gap-form">
                <input id="gap-title-${{g.id}}" type="text" value="${{esc(g.sample_question)}}" placeholder="KB Title" />
                <input id="gap-cat-${{g.id}}" type="text" value="Auto-Learned" placeholder="Category (e.g. Pricing, Clinic FAQ)" />
                <textarea id="gap-ans-${{g.id}}" placeholder="Write the verified Bengali/English answer to publish into Knowledge Base..."></textarea>
                <div class="row-actions">
                  <button class="btn" type="button" onclick="publishGap(${{g.id}})">Save & Publish to KB</button>
                  <button class="btn-ghost" type="button" onclick="toggleGapEditor(${{g.id}})">Cancel</button>
                </div>
              </div>
            </div>`).join('');
        }}
      }}
      if (bcRes.ok) {{
        const data = await bcRes.json();
        const items = data.campaigns || [];
        const el = document.getElementById('bc-history');
        if (!items.length) {{
          el.innerHTML = '<div class="empty">No broadcast campaigns sent yet. Use Dry-Run Preview above to test your audience.</div>';
        }} else {{
          el.innerHTML = items.slice(0, 8).map(c => `
            <div class="item">
              <div class="meta">
                <span><b>#${{c.id}} ${{esc(c.title)}}</b> · Segment: ${{esc(c.segment)}} · Status: <b>${{esc(c.status)}}</b></span>
                <span>Sent: ${{c.sent_count}} / Matched: ${{c.total_matched}} · Failed: ${{c.failed_count}} · Skipped: ${{c.skipped_count}}</span>
              </div>
              <div class="item-a">${{esc(c.message_template)}}</div>
            </div>`).join('');
        }}
      }}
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
              <div class="meta"><span>#${{p.id}} · ${{esc(p.category)}} ${{p.quoted_prices ? '· ' + esc(p.quoted_prices) : ''}}</span><button class="btn-del" type="button" onclick="delQa(${{p.id}})">Delete</button></div>
              <div class="item-q">Q: ${{esc(p.question_text)}}</div>
              <div class="item-a"><b>Admin:</b> ${{esc(p.admin_reply)}}</div>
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
              <div class="meta"><span>Step ${{f.step_number}} · ${{esc((f.lead_tier || '').toUpperCase())}} (${{f.lead_score}}) · ${{esc(f.status)}}</span>${{f.status === 'pending' ? `<button class="btn-del" type="button" onclick="cancelFup(${{f.id}})">Cancel</button>` : ''}}</div>
              <div>${{esc(f.message_text)}}</div>
              <div class="meta" style="margin-top:6px;"><span>Due: ${{esc(f.due_at)}}</span><span>Platform: ${{esc(f.platform)}}</span></div>
            </div>`).join('');
        }}
      }}
    }}
    async function scanGaps() {{
      const r = await fetch('/api/intelligence/knowledge-gaps/scan', {{ method: 'POST' }});
      if (r.ok) {{
        const j = await r.json();
        showToast(`Scanned ${{j.scanned_messages}} chats · ${{j.gaps_recorded}} gap(s) recorded`);
        loadAll();
      }} else {{
        showToast('Scan requires Admin access.');
      }}
    }}
    async function publishGap(id) {{
      const title = document.getElementById('gap-title-' + id).value.trim();
      const category = document.getElementById('gap-cat-' + id).value.trim() || 'Auto-Learned';
      const answer = document.getElementById('gap-ans-' + id).value.trim();
      if (!answer) {{ showToast('Please write an answer before publishing to Knowledge Base.'); return; }}
      const r = await fetch('/api/intelligence/knowledge-gaps/' + id + '/resolve', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ add_to_kb: true, title, category, answer, status: 'resolved' }})
      }});
      if (r.ok) {{
        showToast('Published to Knowledge Base and marked resolved.');
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Could not publish gap.');
      }}
    }}
    async function dismissGap(id) {{
      const r = await fetch('/api/intelligence/knowledge-gaps/' + id + '/resolve', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ add_to_kb: false, status: 'dismissed' }})
      }});
      if (r.ok) {{
        showToast('Knowledge gap dismissed.');
        loadAll();
      }}
    }}
    async function delQa(id) {{ await fetch('/api/intelligence/learned-qa/' + id, {{ method: 'DELETE' }}); showToast('Learned pattern deleted.'); loadAll(); }}
    async function cancelFup(id) {{ await fetch('/api/intelligence/followups/' + id, {{ method: 'DELETE' }}); showToast('Follow-up cancelled.'); loadAll(); }}
    async function runFollowups() {{ const r = await fetch('/api/intelligence/followups/run', {{ method: 'POST' }}); const j = await r.json(); showToast('Processed follow-ups: ' + (j.sent || 0) + ' sent'); loadAll(); }}
    async function loadClinicSchedule() {{
      const box = document.getElementById('schedule-days-grid');
      const pill = document.getElementById('schedule-next-open');
      if (!box) return;
      try {{
        const r = await fetch('/api/intelligence/clinic-schedule?days=7');
        if (!r.ok) throw new Error('Failed');
        const data = await r.json();
        if (pill) pill.textContent = data.next_available_date ? ('Next Open: ' + data.next_available_date) : 'Check Dates';
        const closedIn = document.getElementById('schedule-closed-input');
        const limitIn = document.getElementById('schedule-limit-input');
        const noticeIn = document.getElementById('schedule-notice-input');
        if (closedIn) closedIn.value = (data.closed_dates || []).join(', ');
        if (limitIn) limitIn.value = String(data.daily_slot_limit || 0);
        if (noticeIn) noticeIn.value = data.custom_notice || '';
        const days = data.days || [];
        if (!days.length) {{ box.innerHTML = '<div class="empty">No schedule data.</div>'; return; }}
        box.innerHTML = '<div style="display:grid; grid-template-columns:repeat(auto-fit,minmax(92px,1fr)); gap:8px;">' + days.map(d => {{
          const cls = d.is_closed ? 'danger' : (d.is_full ? 'warn' : 'ok');
          const sub = d.is_closed ? 'CLOSED' : (d.daily_slot_limit > 0 ? (d.booked_count + '/' + d.daily_slot_limit + ' booked') : (d.booked_count + ' booked'));
          return '<div style="padding:8px; border-radius:10px; border:1px solid var(--border); background:var(--surface-2);">'
            + '<div style="font-weight:700; font-size:12px;">' + esc(d.label) + ' <span class="muted">(' + esc(d.weekday) + ')</span></div>'
            + '<div class="small muted">' + esc(d.date) + '</div>'
            + '<div class="pill ' + cls + '" style="margin-top:6px; display:inline-block;">' + esc(sub) + '</div>'
            + '</div>';
        }}).join('') + '</div>';
      }} catch (e) {{
        box.innerHTML = '<div class="empty">Could not load clinic schedule.</div>';
      }}
    }}

    async function saveClinicSchedule() {{
      const closedRaw = (document.getElementById('schedule-closed-input')?.value || '').trim();
      const limitVal = parseInt(document.getElementById('schedule-limit-input')?.value || '0', 10) || 0;
      const noticeVal = (document.getElementById('schedule-notice-input')?.value || '').trim();
      const r = await fetch('/api/intelligence/clinic-schedule', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ closed_dates: closedRaw, daily_slot_limit: limitVal, custom_notice: noticeVal }})
      }});
      if (r.ok) {{
        showToast('Clinic holiday & slot guard saved.');
        loadClinicSchedule();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Could not save clinic schedule.');
      }}
    }}

    async function loadWaBridgeHealth() {{
      const box = document.getElementById('wa-bridge-box');
      const badge = document.getElementById('wa-bridge-badge');
      if (!box) return;
      try {{
        const r = await fetch('/api/intelligence/wa-bridge/health?probe_live=true');
        if (!r.ok) throw new Error('Failed');
        const data = await r.json();
        const st = data.health_state || 'unknown';
        if (badge) {{
          badge.textContent = st.toUpperCase();
          badge.className = 'pill ' + (st === 'healthy' ? 'ok' : (st === 'unconfigured' ? '' : 'warn'));
        }}
        const q = data.queue || {{}};
        const live = data.live || {{}};
        const evs = (data.recent_events || []).slice(0, 3);
        box.innerHTML = '<div style="display:grid; gap:6px; font-size:13px;">'
          + '<div><strong>Mode:</strong> ' + esc(data.mode || 'cloud_api') + ' &middot; <strong>Bridge:</strong> ' + esc(data.bridge_url || 'Not configured') + '</div>'
          + '<div><strong>Live Status:</strong> ' + esc(live.status || 'unknown') + (live.phone ? (' (' + esc(live.phone) + ')') : '') + '</div>'
          + '<div><strong>WA Queue:</strong> ' + esc(q.pending_wa_retries || 0) + ' pending retries &middot; ' + esc(q.failed_wa_messages || 0) + ' failed</div>'
          + (evs.length ? ('<div class="small muted" style="margin-top:4px;">Latest: ' + esc(evs[0].event_type) + ' — ' + esc((evs[0].summary || '').slice(0, 90)) + '</div>') : '')
          + '</div>';
      }} catch (e) {{
        box.innerHTML = '<div class="empty">Could not check WhatsApp QR Bridge.</div>';
      }}
    }}

    async function downloadSafeBundle() {{
      const r = await fetch('/api/intelligence/export/bundle');
      if (!r.ok) {{ showToast('Admin permission required to export.'); return; }}
      const data = await r.json();
      const blob = new Blob([JSON.stringify(data, null, 2)], {{ type: 'application/json' }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'omni-ai-hub-safe-backup-' + new Date().toISOString().slice(0, 10) + '.json';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast('Safe JSON backup downloaded (' + (data.knowledge_base || []).length + ' KB items, secrets stripped).');
    }}

    async function uploadSafeBundle() {{
      const fileInput = document.getElementById('import-bundle-file');
      const mode = document.getElementById('import-bundle-mode')?.value || 'merge';
      const file = fileInput && fileInput.files && fileInput.files[0];
      if (!file) {{ showToast('Select a JSON backup file first.'); return; }}
      try {{
        const text = await file.text();
        const bundle = JSON.parse(text);
        const r = await fetch('/api/intelligence/import/bundle', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ bundle, mode }})
        }});
        const res = await r.json().catch(() => ({{}}));
        if (r.ok) {{
          showToast('Imported: ' + (res.settings_updated || 0) + ' settings, ' + (res.kb_added || 0) + ' KB added.');
          loadAll();
          loadClinicSchedule();
        }} else {{
          showToast(res.detail || 'Import failed.');
        }}
      }} catch (e) {{
        showToast('Invalid JSON file.');
      }}
    }}

    async function loadPromptVersions() {{
      const box = document.getElementById('prompt-ver-list');
      const badge = document.getElementById('prompt-ver-badge');
      if (!box) return;
      try {{
        const r = await fetch('/api/intelligence/prompt-versions?limit=20');
        if (!r.ok) throw new Error('Failed');
        const data = await r.json();
        const list = data.versions || [];
        if (badge) badge.textContent = `${{data.total_versions || 0}} saved · ${{data.active_char_count || 0}} chars`;
        if (!list.length) {{
          box.innerHTML = '<div class="empty">No prompt snapshots yet. Click Save Snapshot or edit your System Prompt to start versioning.</div>';
          return;
        }}
        box.innerHTML = list.slice(0, 10).map(v => `
          <div class="item">
            <div class="meta">
              <span><b>#${{v.id}} ${{esc(v.label)}}</b> · ${{esc(v.source)}} by ${{esc(v.actor)}} · ${{v.char_count}} chars</span>
              <span>${{v.is_active ? '<span class="pill pill-ok">ACTIVE</span> ' : ''}}${{esc(v.created_at)}}</span>
            </div>
            <div class="item-a">${{esc(v.preview || '(empty prompt)')}}</div>
            <div class="row-actions">
              <button class="btn-ghost" type="button" onclick="inspectPromptDiff(${{v.id}})">Diff vs Active</button>
              ${{!v.is_active ? `<button class="btn-ok" type="button" onclick="rollbackPromptVersion(${{v.id}})">Restore Version</button>` : ''}}
              <button class="btn-del" type="button" onclick="deletePromptVersion(${{v.id}})">Delete</button>
            </div>
          </div>`).join('');
      }} catch (e) {{
        box.innerHTML = '<div class="empty">Could not load prompt version history.</div>';
      }}
    }}

    async function savePromptSnapshot() {{
      const input = document.getElementById('prompt-snap-label');
      const label = (input?.value || '').trim();
      const r = await fetch('/api/intelligence/prompt-versions', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ label }})
      }});
      if (r.ok) {{
        if (input) input.value = '';
        showToast('Prompt checkpoint saved.');
        loadPromptVersions();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Admin permission required to save snapshot.');
      }}
    }}

    async function inspectPromptDiff(versionId) {{
      const box = document.getElementById('prompt-ver-diff-box');
      if (!box) return;
      const r = await fetch('/api/intelligence/prompt-versions/' + versionId + '/diff');
      if (!r.ok) {{ showToast('Could not load diff.'); return; }}
      const d = await r.json();
      box.textContent = d.identical
        ? `Version #${{d.version_id}} ("${{d.label}}") is identical to the active System Prompt.`
        : `Diff vs Active (+${{d.added_lines}} / -${{d.removed_lines}} lines):\n${{d.unified_diff}}`;
      box.classList.add('open');
    }}

    async function rollbackPromptVersion(versionId) {{
      if (!confirm(`Restore System Prompt from version #${{versionId}}?`)) return;
      const r = await fetch('/api/intelligence/prompt-versions/' + versionId + '/rollback', {{ method: 'POST' }});
      if (r.ok) {{
        const j = await r.json();
        showToast(`Restored System Prompt from #${{j.restored_from_id}} (new #${{j.new_version_id}}).`);
        loadPromptVersions();
        loadAll();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Admin permission required to rollback.');
      }}
    }}

    async function deletePromptVersion(versionId) {{
      const r = await fetch('/api/intelligence/prompt-versions/' + versionId, {{ method: 'DELETE' }});
      if (r.ok) {{
        showToast(`Prompt snapshot #${{versionId}} deleted.`);
        loadPromptVersions();
      }} else {{
        const err = await r.json().catch(() => ({{}}));
        showToast(err.detail || 'Admin permission required.');
      }}
    }}

    async function loadHealthDoctor(manual) {{
      const badge = document.getElementById('doctor-score-badge');
      const bar = document.getElementById('doctor-summary-bar');
      const box = document.getElementById('doctor-checks-list');
      if (!box) return;
      if (manual && badge) badge.textContent = 'Scanning...';
      try {{
        const r = await fetch('/api/intelligence/doctor?probe_bridge=true');
        if (!r.ok) {{
          box.innerHTML = '<div class="empty">Unable to load Production Health Doctor.</div>';
          return;
        }}
        const d = await r.json();
        const st = (d.status || 'degraded').toUpperCase();
        if (badge) {{
          badge.textContent = `${{d.score}}% · ${{st}}`;
          badge.style.background = d.status === 'healthy' ? 'rgba(16,185,129,.16)' : (d.status === 'critical' ? 'rgba(239,68,68,.18)' : 'rgba(245,158,11,.16)');
          badge.style.color = d.status === 'healthy' ? '#10b981' : (d.status === 'critical' ? '#ef4444' : '#f59e0b');
        }}
        if (bar) {{
          const s = d.summary || {{}};
          bar.textContent = `Checks: ${{s.ok || 0}} OK · ${{s.warn || 0}} Warnings · ${{s.fail || 0}} Critical · OmniAI Hub v${{d.version || ''}}`;
        }}
        const rows = (d.checks || []).map(c => {{
          const col = c.status === 'ok' ? '#10b981' : (c.status === 'fail' ? '#ef4444' : '#f59e0b');
          const hint = c.fix_hint ? `<div class="muted" style="font-size:12px; margin-top:4px;">Fix: <code>${{esc(c.fix_hint)}}</code></div>` : '';
          return `<div class="item" style="border-left:3px solid ${{col}}; padding-left:12px;">
            <div style="display:flex; justify-content:space-between; gap:8px; flex-wrap:wrap;">
              <strong>${{esc(c.title)}}</strong>
              <span class="pill" style="color:${{col}}; font-size:11px;">${{esc((c.status || '').toUpperCase())}} · ${{esc(c.category)}}</span>
            </div>
            <div style="font-size:13px; margin-top:3px;">${{esc(c.detail)}}</div>
            ${{hint}}
          </div>`;
        }}).join('');
        box.className = '';
        box.innerHTML = rows || '<div class="empty">No diagnostic checks returned.</div>';
        if (manual) showToast(`Health Doctor: ${{d.score}}% (${{st}})`);
      }} catch (e) {{
        box.innerHTML = '<div class="empty">Error running Health Doctor diagnostics.</div>';
      }}
    }}

    syncThemeBtn();
    loadAll();
    loadClinicSchedule();
    loadWaBridgeHealth();
    loadPromptVersions();
    loadHealthDoctor(false);
  </script>
</body>
</html>"""
        return HTMLResponse(page)

    return router
