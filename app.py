import asyncio
import os
import platform
from datetime import date
from datetime import datetime
from datetime import timedelta
import re
import json
from zoneinfo import ZoneInfo

import functools
from flask import Flask, jsonify, redirect, render_template, request, session, url_for
import httpx
from openai import AsyncAzureOpenAI
from werkzeug.security import check_password_hash, generate_password_hash

from settings_loader import load_local_settings

load_local_settings()


def _configure_odbc_environment() -> None:
    """Set safe ODBC defaults for local macOS runs.

    This avoids runtime driver resolution errors when the app is started
    without ODBCSYSINI/ODBCINSTINI exported in the shell.
    """
    if platform.system() != "Darwin":
        return

    homebrew_odbc_dir = "/opt/homebrew/etc"
    intel_odbc_dir = "/usr/local/etc"

    if "ODBCSYSINI" not in os.environ:
        if os.path.isdir(homebrew_odbc_dir):
            os.environ["ODBCSYSINI"] = homebrew_odbc_dir
        elif os.path.isdir(intel_odbc_dir):
            os.environ["ODBCSYSINI"] = intel_odbc_dir

    os.environ.setdefault("ODBCINSTINI", "odbcinst.ini")


_configure_odbc_environment()

db = None
handle_admin_query = None
backend_error = None

try:
    from shared import db as _db
    from shared.ai import handle_admin_query as _handle_admin_query
    from shared.config import seed_integrations_from_env as _seed_integrations_from_env

    db = _db
    handle_admin_query = _handle_admin_query
    try:
        _seed_integrations_from_env()
    except Exception:
        # Keep startup resilient: config loading must not block app boot.
        pass
except Exception as exc:
    backend_error = str(exc)


FALLBACK_SYSTEM_PROMPT = (
    "You are Bomet, an admin assistant for engineering portfolio oversight. "
    "Be concise, practical, and explicit when data is missing."
)

NAIROBI_TZ = ZoneInfo("Africa/Nairobi")
DEFAULT_WRIKE_FOLDER_NAME = "Tech Studio"

app = Flask(__name__, template_folder="templates")
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-secret-key-change-in-production")
app.config["SESSION_TYPE"] = "filesystem"


THEME_DEFINITIONS = {
    "classic": {
        "name": "Classic",
        "font_body": "Inter, sans-serif",
        "font_heading": "Manrope, sans-serif",
        "colors": {
            "primary": "#000767",
            "primary_strong": "#1b247f",
            "accent": "#bb0014",
            "background": "#fbf8ff",
            "surface": "#ffffff",
            "surface_soft": "#f4f2ff",
            "text": "#000767",
            "text_muted": "#5e3f3c",
            "border": "#e8bcb7",
            "success": "#15803d",
            "warning": "#b45309",
            "danger": "#bb0014",
        },
    },
    "azure": {
        "name": "Azure",
        "font_body": "'Segoe UI', Tahoma, Geneva, Verdana, sans-serif",
        "font_heading": "'Segoe UI', Tahoma, Geneva, Verdana, sans-serif",
        "colors": {
            "primary": "#004f8f",
            "primary_strong": "#0067b8",
            "accent": "#4ca0ff",
            "background": "#fbf9f9",
            "surface": "#ffffff",
            "surface_soft": "#f5f3f3",
            "text": "#1b1c1c",
            "text_muted": "#414751",
            "border": "#c1c7d3",
            "success": "#15803d",
            "warning": "#b45309",
            "danger": "#ba1a1a",
        },
    },
}


# ── Auth helpers ──────────────────────────────────────────────────────────────

def _current_user():
    """Return logged-in principal from session, or None."""
    user_type = session.get("user_type")
    engineer_id = session.get("engineer_id")
    stakeholder_id = session.get("stakeholder_id")

    if not user_type:
        if engineer_id:
            user_type = "engineer"
        elif stakeholder_id:
            user_type = "stakeholder"

    if not user_type:
        return None

    user_id = engineer_id if user_type == "engineer" else stakeholder_id

    return {
        "id": user_id,
        "name": session.get("user_name") or session.get("engineer_name") or session.get("stakeholder_name") or "",
        "email": session.get("user_email") or session.get("engineer_email") or session.get("stakeholder_email") or "",
        "role": session.get("user_role") or session.get("engineer_role") or session.get("stakeholder_role") or "",
        "user_type": user_type,
        "stakeholder_id": stakeholder_id,
        "stakeholder_view_id": session.get("stakeholder_view_id"),
    }


def login_required(fn):
    """Decorator: redirect to /login if not authenticated."""
    @functools.wraps(fn)
    def _wrapped(*args, **kwargs):
        if not (session.get("engineer_id") or session.get("stakeholder_id")):
            return redirect(url_for("login_page", next=request.path))
        return fn(*args, **kwargs)
    return _wrapped


def _is_admin_user(user: dict) -> bool:
    if not user:
        return False
    if user.get("user_type") != "engineer":
        return False

    role = (user.get("role") or "").lower()
    admin_email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
    user_email = (user.get("email") or "").strip().lower()
    return user_email == admin_email or "head" in role or "admin" in role


def engineer_required(fn):
    @functools.wraps(fn)
    def _wrapped(*args, **kwargs):
        user = _current_user()
        if not user:
            return redirect(url_for("login_page", next=request.path))
        if user.get("user_type") != "engineer":
            return jsonify({"error": "Engineer access required."}), 403
        return fn(*args, **kwargs)

    return _wrapped


def admin_required(fn):
    @functools.wraps(fn)
    def _wrapped(*args, **kwargs):
        user = _current_user()
        if not user:
            return redirect(url_for("login_page", next=request.path))
        if not _is_admin_user(user):
            return jsonify({"error": "Admin access required."}), 403
        return fn(*args, **kwargs)

    return _wrapped


def stakeholder_required(fn):
    @functools.wraps(fn)
    def _wrapped(*args, **kwargs):
        user = _current_user()
        if not user:
            return redirect(url_for("login_page", next=request.path))
        if user.get("user_type") != "stakeholder":
            return jsonify({"error": "Stakeholder access required."}), 403
        return fn(*args, **kwargs)

    return _wrapped


def _page_kwargs(active_page: str, **extra):
    """Build common template kwargs including current_user."""
    active_theme = "classic"
    if db is not None:
        try:
            active_theme = db.get_active_theme()
        except Exception:
            active_theme = "classic"

    if active_theme not in THEME_DEFINITIONS:
        active_theme = "classic"

    theme_def = THEME_DEFINITIONS[active_theme]
    return dict(
        bot_name=os.environ.get("BOT_NAME", "Bomet"),
        active_page=active_page,
        current_user=_current_user(),
        active_theme=active_theme,
        theme_name=theme_def["name"],
        theme_tokens=theme_def,
        available_themes=[
            {"key": key, "name": value["name"], "colors": value["colors"]}
            for key, value in THEME_DEFINITIONS.items()
        ],
        **extra,
    )


def _norm(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _match_entity(question: str, items: list):
    q = _norm(question)
    best = None
    best_score = 0
    for item in items:
        name = item.get("name") or ""
        n = _norm(name)
        if not n:
            continue

        score = 0
        if n in q:
            score += 100 + len(n)
        tokens = [t for t in n.split() if len(t) > 2]
        score += sum(10 for t in set(tokens) if t in q)

        if score > best_score:
            best_score = score
            best = item

    if best_score <= 0:
        return None
    return best


def _find_matching_stakeholders(question: str, stakeholders: list) -> list:
    """Return all stakeholders that plausibly match the question, sorted by score descending."""
    q = _norm(question)
    scored = []
    for s in stakeholders:
        name = s.get("name") or ""
        org = s.get("organisation") or ""
        n = _norm(name)
        o = _norm(org)
        if not n:
            continue

        score = 0
        # Full name exact substring match
        if n in q:
            score += 100 + len(n)
        # Individual name tokens (first name, last name)
        name_tokens = [t for t in n.split() if len(t) > 2]
        score += sum(15 for t in name_tokens if re.search(rf"\b{re.escape(t)}\b", q))
        # Organisation tokens
        org_tokens = [t for t in o.split() if len(t) > 2]
        score += sum(10 for t in org_tokens if re.search(rf"\b{re.escape(t)}\b", q))

        if score > 0:
            scored.append((score, s))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [s for _, s in scored]


def _find_matching_clients(question: str, clients: list) -> list:
    q = _norm(question)
    scored = []
    for c in clients:
        name = c.get("name") or ""
        n = _norm(name)
        if not n:
            continue

        score = 0
        if n in q:
            score += 100 + len(n)
        tokens = [t for t in n.split() if len(t) > 2]
        score += sum(15 for t in tokens if re.search(rf"\b{re.escape(t)}\b", q))

        if score > 0:
            scored.append((score, c))

    if not scored:
        fallback = _match_entity(question, clients)
        return [fallback] if fallback else []

    scored.sort(key=lambda x: x[0], reverse=True)
    top_score = scored[0][0]
    return [c for s, c in scored if s >= max(15, top_score - 20)]


def _strip_test_suffix(text: str) -> str:
    """Remove [Test] suffix from text."""
    if not text:
        return text
    return text.replace("[Test]", "").strip()


def _truncate_engineering_lead(lead: str) -> str:
    """Truncate engineering lead to first name only (before /, (, or ,)."""
    if not lead:
        return lead
    # Split by /, (, or comma and take first part
    import re
    match = re.search(r"^([^/\(,]+)", lead)
    if match:
        return match.group(1).strip()
    return lead.strip()


def _build_client_weekly_report_text(client_reports: list) -> str:
    if not client_reports:
        return "No report data found for the requested client."

    report_date = str(date.today())
    client_names = [r.get("client", {}).get("name") for r in client_reports if r.get("client", {}).get("name")]
    title_client = ", ".join(client_names)

    lines = []
    lines.append(f"Weekly Project Report — {title_client}")
    lines.append(f"Date: {report_date}")
    lines.append("")
    lines.append("PROJECTS OVERVIEW")
    lines.append("-----------------")

    all_projects = []
    for report in client_reports:
        all_projects.extend(report.get("projects", []))

    if all_projects:
        for p in all_projects:
            project_name = _strip_test_suffix(p.get('project_name') or '')
            engineering_lead = _truncate_engineering_lead(p.get('engineering_lead') or 'Unassigned')
            latest_update = _strip_test_suffix(p.get('latest_update') or 'No recent updates')
            lines.append(
                f"• {project_name} | Stage: {p.get('stage') or 'Unknown'} | Lead: {engineering_lead}"
            )
            lines.append(f"  Latest: {latest_update}")
    else:
        lines.append("• No projects found")

    lines.append("")
    lines.append("COMPLIANCE & REMINDERS")
    lines.append("----------------------")
    all_forms = []
    for report in client_reports:
        all_forms.extend(report.get("compliance_reminders", []))

    if all_forms:
        seen_form_names = set()
        for f in all_forms:
            form_name = _strip_test_suffix(f.get('form_name') or '')
            # Deduplicate by cleaned form name
            if form_name in seen_form_names:
                continue
            seen_form_names.add(form_name)
            lines.append(
                f"• {form_name} — Due {f.get('due_date') or 'N/A'} — {f.get('status')}"
            )
    else:
        lines.append("• No overdue or upcoming compliance items")

    lines.append("")
    lines.append("STAKEHOLDERS")
    lines.append("------------")
    seen = set()
    stakeholders = []
    for report in client_reports:
        for s in report.get("stakeholders", []):
            sid = s.get("id")
            if sid in seen:
                continue
            seen.add(sid)
            stakeholders.append(s)

    if stakeholders:
        for s in stakeholders:
            lines.append(f"• {s.get('name')} — {s.get('role') or 'Stakeholder'}")
    else:
        lines.append("• No linked stakeholders")

    return "\n".join(lines)


def _build_stakeholder_weekly_bulletin(context: dict) -> str:
    stakeholder = context.get("stakeholder", {})
    projects = context.get("projects", [])

    stakeholder_name = stakeholder.get("name") or "Stakeholder"
    stakeholder_org = stakeholder.get("organisation") or "Unknown Organisation"

    lines = []
    lines.append(f"Weekly Project Report -- {stakeholder_name} ({stakeholder_org})")
    lines.append(f"Week of {date.today()}")
    lines.append("")
    lines.append("PROJECT UPDATES")
    lines.append("---------------")

    if projects:
        for p in projects:
            project_name = _strip_test_suffix(p.get("project_name") or "Unknown Project")
            client_name = _strip_test_suffix(p.get("client") or "Unknown Client")
            stage = p.get("stage") or "Unknown"
            lead = _truncate_engineering_lead(p.get("engineering_lead") or "Unassigned")
            updates = p.get("recent_updates") or []
            latest = _strip_test_suffix(updates[0].get("update_text")) if updates else "No recent updates"

            lines.append(f"• {project_name} ({client_name}) -- Stage: {stage}")
            lines.append(f"  Lead: {lead}")
            lines.append(f"  Latest: {latest}")
    else:
        lines.append("• No linked projects found")

    lines.append("")
    lines.append("COMPLIANCE REMINDERS")
    lines.append("--------------------")

    reminder_lines = []
    seen_reminders = set()
    for p in projects:
        for f in p.get("overdue_compliance_forms", []) or []:
            form_name = _strip_test_suffix(f.get("form_name") or "Compliance form")
            due_date = f.get("due_date") or "N/A"
            status = f.get("status") or "Pending"
            reminder_key = (form_name, due_date, status)
            if reminder_key in seen_reminders:
                continue
            seen_reminders.add(reminder_key)
            reminder_lines.append(f"• {form_name} -- Due: {due_date} -- {status}")

    if reminder_lines:
        lines.extend(reminder_lines)
    else:
        lines.append("No pending compliance items")

    lines.append("")
    lines.append("Prepared by Tech COE")
    return "\n".join(lines)


def _resolve_weekly_report_targets(
    stakeholder_id: int = None,
    stakeholder_name: str = None,
    organisation: str = None,
    question: str = None,
) -> list:
    all_stakeholders = db.get_all_stakeholders()

    if stakeholder_id is not None:
        return [s for s in all_stakeholders if int(s.get("id")) == int(stakeholder_id)]

    if stakeholder_name or organisation:
        n_name = _norm(stakeholder_name or "")
        n_org = _norm(organisation or "")

        # Prefer direct name+org filtering before fuzzy scoring.
        if n_name:
            filtered = []
            for s in all_stakeholders:
                s_name = _norm(s.get("name") or "")
                s_org = _norm(s.get("organisation") or "")
                if n_name not in s_name:
                    continue
                if n_org and n_org not in s_org:
                    continue
                filtered.append(s)
            if filtered:
                return filtered

        scored = []
        for s in all_stakeholders:
            s_name = _norm(s.get("name") or "")
            s_org = _norm(s.get("organisation") or "")
            score = 0
            if n_name and n_name in s_name:
                score += 100 + len(n_name)
            if n_org and n_org in s_org:
                score += 80 + len(n_org)
            if n_name and n_name and s_name == n_name:
                score += 40
            if n_org and s_org == n_org:
                score += 30
            if score > 0:
                scored.append((score, s))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [s for _, s in scored]

    if question:
        return _find_matching_stakeholders(question, all_stakeholders)

    return []


def _is_form_overdue(form: dict) -> bool:
    status = (form.get("status") or "").strip().lower()
    if status == "submitted":
        return False
    if status == "overdue":
        return True

    due_date_raw = form.get("due_date")
    if not due_date_raw:
        return False

    due_date = _coerce_to_date(due_date_raw)
    if not due_date:
        return False
    return due_date < date.today()


def _coerce_to_date(value):
    if not value:
        return None
    if isinstance(value, date):
        return value

    raw = str(value).strip()
    if not raw:
        return None

    # Try full ISO first, then date-only prefix fallback.
    try:
        return datetime.fromisoformat(raw).date()
    except ValueError:
        pass

    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _format_nairobi_datetime(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        # Treat naive DB datetimes as UTC before converting to Nairobi.
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(NAIROBI_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _serialize_nairobi_datetimes(obj):
    if isinstance(obj, dict):
        return {k: _serialize_nairobi_datetimes(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_serialize_nairobi_datetimes(v) for v in obj]
    return _format_nairobi_datetime(obj)


def _build_compliance_due_lists(window_days: int = 14):
    today = date.today()
    cutoff = today + timedelta(days=window_days)
    all_forms = db.get_compliance_forms_api_list() or []
    overdue = []
    upcoming = []

    for form in all_forms:
        due_date = _coerce_to_date(form.get("due_date"))
        if not due_date:
            continue

        status = (form.get("status") or "").strip().lower()
        if status == "submitted":
            continue

        base_item = {
            "form_name": form.get("form_name") or "Compliance form",
            "assigned_engineer": form.get("assigned_engineer") or "Unassigned",
            "due_date": str(due_date),
            "project_name": form.get("project_name") or "N/A",
        }

        if status == "pending" and due_date < today:
            overdue.append(base_item)
            continue

        if due_date <= cutoff:
            upcoming.append(
                {
                    **base_item,
                    "days_remaining": (due_date - today).days,
                }
            )

    overdue.sort(key=lambda item: item.get("due_date") or "9999-12-31")
    upcoming.sort(key=lambda item: item.get("due_date") or "9999-12-31")
    return overdue, upcoming


def _build_weekly_report_context(stakeholder_id: int):
    structured = db.get_stakeholder_weekly_report(stakeholder_id)
    if not structured:
        return None

    forms = db.get_compliance_forms_api_list() or []
    projects = []

    for project in structured.get("projects", []):
        project_id = project.get("project_id")
        raw_updates = db.get_project_updates_by_project(int(project_id), limit=3) if project_id else []
        recent_updates = [
            {
                "update_text": u.get("update_text"),
                "engineer_name": u.get("engineer_name"),
                "update_date": str(u.get("update_date")) if u.get("update_date") else None,
            }
            for u in raw_updates
        ]

        overdue_forms = []
        for f in forms:
            if f.get("project_id") != project_id:
                continue
            if not _is_form_overdue(f):
                continue
            overdue_forms.append(
                {
                    "form_name": f.get("form_name"),
                    "due_date": str(f.get("due_date")) if f.get("due_date") else None,
                    "status": f.get("status"),
                    "assigned_engineer": f.get("assigned_engineer") or "Unassigned",
                }
            )

        projects.append(
            {
                "project_id": project_id,
                "project_name": project.get("project_name"),
                "client": project.get("client"),
                "stage": project.get("stage"),
                "engineering_lead": project.get("engineering_lead"),
                "recent_updates": recent_updates,
                "overdue_compliance_forms": overdue_forms,
            }
        )

    return {
        "stakeholder": structured.get("stakeholder", {}),
        "generated_at": structured.get("generated_at"),
        "summary": structured.get("summary", {}),
        "projects": projects,
    }


def _fallback_weekly_report_text(context: dict) -> str:
    stakeholder = context.get("stakeholder", {})
    projects = context.get("projects", [])
    summary = context.get("summary", {})

    lines = []
    lines.append(f"Hello {stakeholder.get('name') or 'Stakeholder'},")
    lines.append("")
    lines.append("Please find your weekly status update below.")
    lines.append("")
    for p in projects:
        lines.append(f"- {p.get('project_name') or 'Project'} ({p.get('stage') or 'Unknown stage'})")
        updates = p.get("recent_updates", [])
        if updates:
            lines.append(f"  Recent progress: {updates[0].get('update_text')}")
        else:
            lines.append("  Recent progress: No new updates captured.")
        overdue = p.get("overdue_compliance_forms", [])
        if overdue:
            lines.append(f"  Risk: {len(overdue)} overdue compliance form(s).")
    lines.append("")
    lines.append(
        f"Overall: {summary.get('total_projects', 0)} project(s), {summary.get('overdue_forms', 0)} overdue form(s)."
    )
    lines.append("")
    lines.append("Best regards,")
    lines.append("Engineering Team")
    return "\n".join(lines)


async def _generate_weekly_report_text(context: dict) -> str:
    stakeholder = context.get("stakeholder", {})
    stakeholder_name = stakeholder.get("name") or "Stakeholder"
    stakeholder_org = stakeholder.get("organisation") or "their organisation"

    instruction = (
        f"Generate a professional weekly status report email to send to {stakeholder_name} at {stakeholder_org}.\n"
        "The report should:\n"
        "- Open with a professional greeting\n"
        "- Summarise the status of each project they are linked to\n"
        "- Mention any recent progress (from updates)\n"
        "- Flag any risks or overdue items\n"
        "- Close professionally\n"
        "Use a clear, concise, client-friendly tone."
    )

    client = AsyncAzureOpenAI(
        azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        api_version="2024-08-01-preview",
    )
    response = await client.chat.completions.create(
        model=os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o"),
        messages=[
            {
                "role": "system",
                "content": "You are a senior engineering program manager writing client-ready weekly status emails.",
            },
            {
                "role": "user",
                "content": (
                    instruction
                    + "\n\nUse only the context below. Do not invent project facts.\n"
                    + json.dumps(context, indent=2, default=str)
                ),
            },
        ],
        temperature=0.2,
    )
    return (response.choices[0].message.content or "").strip()


def _fallback_stakeholder_view_summary(snapshot: dict) -> str:
    stakeholder = (snapshot or {}).get("stakeholder") or {}
    summary = (snapshot or {}).get("summary") or {}
    projects = (snapshot or {}).get("projects") or []
    issues = (snapshot or {}).get("github_items") or []

    stakeholder_name = stakeholder.get("name") or "Stakeholder"
    lines = [
        f"Weekly update for {stakeholder_name}:",
        f"- Projects in scope: {summary.get('projects_total', 0)}",
        f"- GitHub items in scope: {summary.get('issues_total', 0)}",
        f"- Open items: {summary.get('issues_open', 0)}",
        f"- Closed items: {summary.get('issues_closed', 0)}",
    ]

    blocked = summary.get("blocked_items", 0)
    if blocked:
        lines.append(f"- Blockers flagged: {blocked}")

    top_projects = [p.get("name") for p in projects[:3] if p.get("name")]
    if top_projects:
        lines.append("Top active projects: " + ", ".join(top_projects))

    open_issue_titles = [i.get("title") for i in issues if (i.get("state") or "").lower() == "open" and i.get("title")]
    if open_issue_titles:
        lines.append("Open focus items: " + "; ".join(open_issue_titles[:3]))

    lines.append("Overall: progress is being tracked against current project scope and active issue work.")
    return "\n".join(lines)


async def _generate_stakeholder_view_summary_text(snapshot: dict) -> str:
    stakeholder = (snapshot or {}).get("stakeholder") or {}
    stakeholder_name = stakeholder.get("name") or "Stakeholder"
    stakeholder_org = stakeholder.get("organisation") or "their organisation"

    instruction = (
        f"Generate a concise stakeholder update for {stakeholder_name} ({stakeholder_org}).\n"
        "The update must include: overall progress, key achievements, blockers/risks, and next expected actions.\n"
        "Only use the supplied dashboard data. Do not invent details."
    )

    client = AsyncAzureOpenAI(
        azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        api_version="2024-08-01-preview",
    )
    response = await client.chat.completions.create(
        model=os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o"),
        messages=[
            {
                "role": "system",
                "content": "You are a senior engineering delivery lead writing client-ready status briefs.",
            },
            {
                "role": "user",
                "content": (
                    instruction
                    + "\n\nDashboard data:\n"
                    + json.dumps(snapshot, indent=2, default=str)
                ),
            },
        ],
        temperature=0.2,
    )
    return (response.choices[0].message.content or "").strip()


def _generate_and_save_stakeholder_view_summary(stakeholder_id: int, view_id: int):
    snapshot = db.get_stakeholder_view_snapshot_preview(stakeholder_id=stakeholder_id, view_id=view_id)
    if not snapshot:
        raise ValueError("No stakeholder view snapshot available.")

    summary_text = _fallback_stakeholder_view_summary(snapshot)
    summary_source = "pattern_fallback"
    try:
        ai_text = asyncio.run(_generate_stakeholder_view_summary_text(snapshot))
        if ai_text:
            summary_text = ai_text
            summary_source = "azure_openai"
    except Exception:
        pass

    db.save_stakeholder_view_summary(
        stakeholder_id=stakeholder_id,
        view_id=view_id,
        summary_text=summary_text,
        summary_source=summary_source,
        context_json=json.dumps(snapshot, default=str),
    )
    return {
        "summary_text": summary_text,
        "summary_source": summary_source,
        "latest": db.get_latest_stakeholder_view_summary(stakeholder_id, view_id),
    }


def _scheduler_authorized() -> bool:
    secret = (os.environ.get("SCHEDULER_SECRET") or "").strip()
    if not secret:
        return False
    incoming = (request.headers.get("X-Scheduler-Secret") or "").strip()
    return bool(incoming and incoming == secret)


def _extract_focus_phrase(question: str) -> str:
    q = _norm(question)
    for marker in ["status of", "status for", "update on"]:
        if marker in q:
            phrase = q.split(marker, 1)[1].strip()
            return phrase.strip(" ?.")
    return ""


def _match_engineer_from_question(question: str, engineers: list):
    q = _norm(question)

    # Prefer exact full-name match first.
    for engineer in engineers:
        name = _norm(engineer.get("name") or "")
        if name and re.search(rf"\b{re.escape(name)}\b", q):
            return engineer

    # If a unique first name appears in the question, use it.
    first_name_map = {}
    for engineer in engineers:
        name = _norm(engineer.get("name") or "")
        if not name:
            continue
        first = name.split()[0]
        if len(first) < 3:
            continue
        first_name_map.setdefault(first, []).append(engineer)

    for first, matches in first_name_map.items():
        if len(matches) == 1 and re.search(rf"\b{re.escape(first)}\b", q):
            return matches[0]

    return _match_entity(question, engineers)


def _get_projects_for_engineer(engineer_id: int):
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                p.id,
                p.name AS project_name,
                c.name AS client,
                p.stage
            FROM engineer_projects ep
            JOIN projects p ON p.id = ep.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE ep.engineer_id = ?
            ORDER BY p.name
            """,
            engineer_id,
        )
        rows = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]
        for row in rows:
            row["name"] = row.get("project_name")
        return rows


def _get_engineers_for_project(project_id: int):
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                e.id,
                e.name,
                e.role,
                e.email
            FROM engineer_projects ep
            JOIN engineers e ON e.id = ep.engineer_id
            WHERE ep.project_id = ?
            ORDER BY e.name
            """,
            project_id,
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def _match_project_from_question(question: str, projects: list):
    q = _norm(question)

    for project in projects:
        name = _norm(project.get("name") or "")
        if name and name in q:
            return project

    tail = q
    for marker in ["working on", "assigned to", "on", "for", "project"]:
        if marker in q:
            tail = q.split(marker, 1)[1].strip()
            break

    best = None
    best_score = 0
    tail_tokens = [t for t in tail.split() if len(t) > 1]

    for project in projects:
        name = _norm(project.get("name") or "")
        if not name:
            continue

        score = 0
        if tail and tail in name:
            score += 200 + len(tail)

        name_tokens = set(name.split())
        score += sum(15 for t in set(tail_tokens) if t in name_tokens)

        if score > best_score:
            best_score = score
            best = project

    if best_score > 0:
        return best

    return _match_entity(question, projects)


def _project_match_tokens(text: str):
    stop = {
        "the", "and", "for", "with", "from", "into", "onto", "on", "in", "to", "by",
        "project", "client", "work", "working", "blocked", "blocker", "issue", "update", "status",
    }
    return [t for t in re.split(r"[^a-z0-9]+", _norm(text)) if t and t not in stop]


def _extract_project_focus(question: str) -> str:
    q = _norm(question)
    m = re.search(r"\bon\s+([a-z0-9][a-z0-9\s\-/&]{1,60}?)\s+project\b", q)
    if m:
        return _norm(m.group(1))
    for marker in ["working on", "on", "for"]:
        if marker in q:
            tail = q.split(marker, 1)[1].strip()
            tokens = _project_match_tokens(tail)
            if tokens:
                return " ".join(tokens[:4])
    return ""


def _score_project_candidate(question: str, project_name: str, focus: str = "") -> int:
    q_norm = _norm(question)
    p_norm = _norm(project_name)
    if not p_norm:
        return -1

    p_tokens = _project_match_tokens(p_norm)
    focus_tokens = _project_match_tokens(focus) or _project_match_tokens(q_norm)
    if not p_tokens:
        return -1

    score = 0

    # Highest confidence: full explicit project-name mention.
    if p_norm in q_norm:
        score += 500

    # Strong signal: extracted phrase such as "on Obrio project".
    if focus and _norm(focus) in p_norm:
        score += 200

    exact_overlap = set(focus_tokens) & set(p_tokens)
    score += 70 * len(exact_overlap)

    partial_overlap = 0
    for token in focus_tokens:
        if token in exact_overlap:
            continue
        if any((token in pt or pt in token) for pt in p_tokens):
            partial_overlap += 1
    score += 22 * partial_overlap

    # Prefer names that start with the leading keyword (e.g. "Obrio ...").
    if focus_tokens and p_tokens and focus_tokens[0] == p_tokens[0]:
        score += 45

    # For ambiguous single-keyword references, favor canonical delivery projects
    # over exploratory/trial naming variants.
    if len(focus_tokens) <= 1:
        canonical_keywords = {"v1", "v2", "v3", "relaunch", "platform", "rebuild", "maintenance", "migration"}
        exploratory_keywords = {"pov", "pilot", "trial", "market", "lens", "commercialization"}
        score += 18 * sum(1 for t in p_tokens if t in canonical_keywords)
        score -= 10 * sum(1 for t in p_tokens if t in exploratory_keywords)

    # Tie-breaker: less noisy names when evidence is similar.
    score -= max(0, len(p_tokens) - len(focus_tokens or p_tokens)) * 5

    return score


def _resolve_project_for_update(question: str, engineer: dict, all_projects: list):
    focus = _extract_project_focus(question)
    q_norm = _norm(question)
    engineer_id = engineer.get("id") if isinstance(engineer, dict) else None

    ranked = []
    seen_ids = set()

    if engineer_id is not None:
        assigned = _get_projects_for_engineer(int(engineer_id))
        for p in assigned:
            pid = p.get("id")
            if pid is None:
                continue
            pname = p.get("project_name") or p.get("name") or ""
            score = _score_project_candidate(question, pname, focus)
            if score > 0:
                # Prefer already-assigned projects when ambiguity exists.
                score += 120
                ranked.append((score, len(_norm(pname)), {"id": pid, "name": pname}, "assigned"))
            seen_ids.add(pid)

    for p in all_projects or []:
        pid = p.get("id")
        if pid in seen_ids:
            continue
        pname = p.get("name") or ""
        score = _score_project_candidate(question, pname, focus)
        if score > 0:
            ranked.append((score, len(_norm(pname)), {"id": pid, "name": pname}, "catalog"))

    ranked.sort(key=lambda x: (-x[0], x[1]))
    if not ranked:
        resolved = db.resolve_project_from_update_text(question)
        if resolved:
            proj = {"id": resolved.get("project_id"), "name": resolved.get("project_name")}
            auto_resolved = bool(proj.get("name")) and _norm(proj.get("name")) not in q_norm
            return {"project": proj, "auto_resolved": auto_resolved, "source": "fallback"}
        return None

    best = ranked[0]
    proj = best[2]
    auto_resolved = bool(proj.get("name")) and _norm(proj.get("name")) not in q_norm
    return {"project": proj, "auto_resolved": auto_resolved, "source": best[3]}


def _latest_pending_project_confirmation(history: list):
    for msg in reversed(history or []):
        if msg.get("role") not in {"ai", "assistant"}:
            continue
        data = msg.get("data") or {}
        if not data.get("requires_confirmation"):
            continue
        saved = data.get("saved_update") or {}
        if saved.get("id") is None:
            continue
        return {
            "saved_update": saved,
            "engineer": data.get("engineer") or saved.get("engineer") or {},
            "project": data.get("project") or saved.get("project") or {},
            "query_type": msg.get("query_type") or "log_update",
        }
    return None


def _build_stale_project_items(reminders: list):
    items = []
    for r in reminders:
        project_id = r.get("project_id")
        if not project_id:
            continue

        details = db.get_project_by_id_full(int(project_id))
        if not details:
            continue

        p = details.get("project", {})
        # Prefer the date already computed by get_proactive_reminders; fall back
        # to a separate query only when the reminder predates the last_update_date field.
        last_update = r.get("last_update_date")
        if last_update is None:
            latest = db.get_project_updates_by_project(int(project_id), limit=1)
            last_update = str(latest[0].get("update_date")) if latest else None

        items.append({
            "type": "project",
            "id": p.get("id"),
            "name": p.get("name", "Unknown"),
            "client": p.get("client_name", "N/A"),
            "stage": p.get("stage", "unknown"),
            "lead": p.get("engineering_lead", "unassigned"),
            "last_update": last_update,
        })
    return items


def _detect_query_type_debug(question: str, context_query_type: str = None) -> dict:
    q = _norm(question)

    # Standup intents — must come before log_blocker which intercepts "blockers"
    if any(k in q for k in [
        "generate today s standup",
        "generate standup",
        "today s standup",
        "todays standup",
        "daily standup",
        "standup report",
        "standup for today",
    ]):
        return {
            "query_type": "standup_report",
            "reason": "matched standup generation phrase",
            "normalized_question": q,
        }

    if any(k in q for k in ["who hasn t logged", "who hasnt logged", "who has not logged", "not updated today", "no update today"]):
        return {
            "query_type": "standup_not_updated",
            "reason": "matched not-updated query",
            "normalized_question": q,
        }

    if any(k in q for k in ["today s blockers", "todays blockers", "what are today s blockers", "blockers today"]):
        return {
            "query_type": "standup_blockers",
            "reason": "matched today's blockers query",
            "normalized_question": q,
        }

    # Free-form update logging intent
    if any(k in q for k in ["status update by", "update from"]):
        return {
            "query_type": "log_update",
            "reason": "matched update logging phrase",
            "normalized_question": q,
        }

    # Explicit blocker logging intent
    if any(k in q for k in ["blocked", "blocker", "stuck on", "waiting for"]):
        return {
            "query_type": "log_blocker",
            "reason": "matched blocker logging phrase",
            "normalized_question": q,
        }

    # Narrative update intent with person + work verb.
    if re.search(r"\b[a-z]{3,}\s+(worked on|completed|is blocked|was blocked|is working on|working on)\b", q):
        return {
            "query_type": "log_update",
            "reason": "matched narrative update pattern",
            "normalized_question": q,
        }

    # Team summary
    if any(k in q for k in [
        "give me a team overview",
        "team overview",
        "who is on the team",
        "list all engineers",
        "team summary",
        "heaviest workload",
        "most workload",
        "most projects",
    ]):
        return {
            "query_type": "team_summary",
            "reason": "matched team summary prompt",
            "normalized_question": q,
        }

    # Portfolio risks and blockers
    if any(k in q for k in [
        "what are the risks",
        "show me project risks",
        "any blockers",
        "what are the dependencies",
        "risks across",
        "risks",
        "blockers",
    ]):
        return {
            "query_type": "project_risks",
            "reason": "matched project risks/blockers prompt",
            "normalized_question": q,
        }

    # Project links (repo/staging/prod)
    if any(k in q for k in ["link for", "links for", "repo link", "staging link", "prod link", "production link", "what are the links"]):
        return {
            "query_type": "project_links",
            "reason": "matched project links prompt",
            "normalized_question": q,
        }

    # Client contacts and stakeholders
    if any(k in q for k in [
        "contacts for",
        "stakeholders for",
        "who do i contact",
        "who do we contact",
        "client contacts",
    ]):
        return {
            "query_type": "client_contacts",
            "reason": "matched client contacts prompt",
            "normalized_question": q,
        }

    # Stakeholder weekly report prompts
    if (
        "report" in q
        and any(k in q for k in ["weekly", "produce", "generate", "send"])
        and any(k in q for k in ["report for", "for ", "report to", "to "])
    ):
        return {
            "query_type": "stakeholder_report",
            "reason": "matched stakeholder weekly report prompt",
            "normalized_question": q,
        }

    # Weekly report (check first to avoid being swallowed by client_summary or other patterns)
    _REPORT_PHRASES = [
        "weekly report",
        "weekly update for",
        "produce a weekly report",
        "produce a report",
        "bulletin for",
        "generate a report",
        "report for",
    ]
    if any(k in q for k in _REPORT_PHRASES) or ("send to" in q and "report" in q):
        return {
            "query_type": "weekly_report",
            "reason": "matched weekly report keyword",
            "normalized_question": q,
        }

    # Knowledge base / document search queries
    if any(k in q for k in ["guideline", "policy", "procedures", "checklist", "ways of working", "process", "handbook", "standard", "rule"]):
        return {
            "query_type": "knowledge_base",
            "reason": "matched knowledge base keyword",
            "normalized_question": q,
        }

    # Overdue compliance forms (check before general "list" pattern)
    if any(k in q for k in ["overdue", "overdue compliance", "overdue forms"]) and any(k in q for k in ["compliance", "form", "forms"]):
        return {
            "query_type": "overdue_compliance",
            "reason": "matched overdue compliance keyword",
            "normalized_question": q,
        }

    # Stale projects (check before list_context)
    if any(k in q for k in [
        "haven t been updated",
        "haven t had updates",
        "not been updated",
        "no recent updates",
        "no updates in the last 7 days",
        "stale",
        "without updates",
    ]):
        return {
            "query_type": "stale_projects",
            "reason": "matched stale/updates keyword",
            "normalized_question": q,
        }

    # Engineer projects: "What projects is X handling?" "What projects is X on?"
    if any(k in q for k in ["what projects", "all projects for", "projects is", "projects are", "projects does"]) and any(k in q for k in ["handling", "on", "assigned to"]):
        return {
            "query_type": "engineer_projects",
            "reason": "matched engineer projects pattern",
            "normalized_question": q,
        }

    # Project engineers: "Who is working on X?" "Who is assigned to X?"
    if any(k in q for k in [
        "who is working on",
        "who are working on",
        "who works on",
        "who is assigned to",
        "who are assigned to",
        "who is on",
        "which engineer is on",
        "which engineers are on",
    ]):
        return {
            "query_type": "project_engineers",
            "reason": "matched project engineers pattern",
            "normalized_question": q,
        }

    if any(k in q for k in [
        "who are the stakeholders on",
        "who are the stakeholders for",
        "stakeholders on",
        "stakeholders for",
    ]):
        return {
            "query_type": "project_stakeholders",
            "reason": "matched project stakeholders pattern",
            "normalized_question": q,
        }

    # Client summary: bulletin, overview, all projects for client, etc.
    if any(k in q for k in ["bulletin", "overview", "summary", "all projects for", "projects of", "all"]) and ("project" in q or "client" in q):
        return {
            "query_type": "client_summary",
            "reason": "matched client summary pattern (bulletin/overview/summary)",
            "normalized_question": q,
        }

    if any(k in q for k in ["projects do we have for", "summary of all", "for client", "client summary"]) and "projects" in q:
        return {
            "query_type": "client_summary",
            "reason": "matched client summary pattern",
            "normalized_question": q,
        }

    if (
        "status of" in q
        or "update on" in q
        or "project status" in q
        or "status for" in q
    ) and not any(k in q for k in ["engineer", "where is", "working on"]):
        return {
            "query_type": "project_status",
            "reason": "matched project status phrase",
            "normalized_question": q,
        }

    if any(k in q for k in ["overdue", "deadline", "deadlines", "coming up", "due", "reminder"]):
        return {
            "query_type": "overdue_reminders",
            "reason": "matched reminder/deadline keyword",
            "normalized_question": q,
        }

    # Handle follow-up questions using context from previous query
    _FOLLOWUP_PHRASES = [
        "list them", "list all", "give me list", "show them", "show all", "what are they",
        "which ones", "show me", "give me more", "more detail", "tell me more", "expand", "name them",
        "expand on that", "give me more detail",
        "who are they", "who are they?",
        "who are they assigned to",
        "who is responsible", "who's responsible", "responsible for them", "who owns them",
        "how many", "how much", "count", "total number", "what is the count",
        "which ones are live", "show me the live ones", "which ones are in development",
        "give me names", "list the names", "list names",
    ]
    if context_query_type and any(k in q for k in _FOLLOWUP_PHRASES):
        return {
            "query_type": "list_context",
            "reason": "follow-up question detected",
            "normalized_question": q,
            "context_type": context_query_type,
        }

    if any(k in q for k in ["what is", "where is", "working on", "engineer"]):
        return {
            "query_type": "engineer_status",
            "reason": "matched engineer-status phrase",
            "normalized_question": q,
        }

    if "project" in q or "projects" in q:
        return {
            "query_type": "project_status",
            "reason": "project keyword heuristic fallback",
            "normalized_question": q,
        }

    return {
        "query_type": "unknown",
        "reason": "no known intent matched",
        "normalized_question": q,
    }


def _detect_query_type(question: str, context_query_type: str = None) -> str:
    detection = _detect_query_type_debug(question, context_query_type)
    app.logger.info(
        "intent_detection query=%r normalized=%r query_type=%s reason=%s",
        question,
        detection.get("normalized_question"),
        detection.get("query_type"),
        detection.get("reason"),
    )
    return detection["query_type"]


def _build_ai_query_response(question: str, engineer_id=None, detection: dict = None, context_data=None, history=None):
    detection = detection or _detect_query_type_debug(question)
    query_type = detection["query_type"]
    q = _norm(question)
    catalog = db.get_lookup_catalog()
    context_data = context_data or {}
    history = history or []

    def _extract_blocker_text(raw_text: str) -> str:
        text = (raw_text or "").strip()
        lower = text.lower()
        patterns = [
            r"blocked by\s+([^\.\n]+)",
            r"stuck waiting for\s+([^\.\n]+)",
            r"waiting for\s+([^\.\n]+)",
            r"stuck on\s+([^\.\n]+)",
            r"blocker\s*[:\-]\s*([^\.\n]+)",
        ]
        for pattern in patterns:
            m = re.search(pattern, lower)
            if m:
                val = m.group(1).strip(" -.,")
                return val
        return ""

    def _cleanup_update_text(raw_text: str) -> str:
        text = (raw_text or "").strip()
        text = re.sub(r"^status\s+update\s+by\s+[A-Za-z\-\s]+[:\-]\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"^update\s+from\s+[A-Za-z\-\s]+[:\-]\s*", "", text, flags=re.IGNORECASE)
        return text or (raw_text or "").strip()

    pending_confirmation = _latest_pending_project_confirmation(history)
    confirm_words = {"yes", "y", "yep", "yeah", "correct", "confirmed", "that is right", "thats right"}
    is_yes_confirmation = q in confirm_words
    looks_like_project_correction = len(q.split()) <= 8 or "project" in q

    if pending_confirmation and (is_yes_confirmation or (query_type == "unknown" and looks_like_project_correction)):
        saved = pending_confirmation.get("saved_update") or {}
        saved_id = saved.get("id")
        engineer_ctx = pending_confirmation.get("engineer") or {}
        prior_project = pending_confirmation.get("project") or {}
        engineer_name = engineer_ctx.get("name") or "Engineer"

        if is_yes_confirmation:
            return {
                "query_type": "log_update_confirmation",
                "detection": detection,
                "answer": f"✅ Confirmed. Keeping project as {prior_project.get('name') or 'selected project'}.",
                "data": {
                    "saved_update": saved,
                    "engineer": engineer_ctx,
                    "project": prior_project,
                    "requires_confirmation": False,
                    "confirmation_received": True,
                },
            }

        resolved = _resolve_project_for_update(question, engineer_ctx, catalog.get("projects", []))
        if not resolved or not resolved.get("project"):
            return {
                "query_type": "log_update_confirmation",
                "detection": detection,
                "answer": "I could not match that project. Please reply with the exact project name.",
                "data": {
                    "saved_update": saved,
                    "engineer": engineer_ctx,
                    "project": prior_project,
                    "requires_confirmation": True,
                },
            }

        new_project = resolved["project"]
        if prior_project.get("id") == new_project.get("id"):
            return {
                "query_type": "log_update_confirmation",
                "detection": detection,
                "answer": f"✅ Confirmed. Keeping project as {new_project.get('name')}.",
                "data": {
                    "saved_update": saved,
                    "engineer": engineer_ctx,
                    "project": new_project,
                    "requires_confirmation": False,
                    "confirmation_received": True,
                },
            }

        if saved_id is not None:
            db.update_daily_update_project(int(saved_id), int(new_project.get("id")))

        return {
            "query_type": "log_update_confirmation",
            "detection": detection,
            "answer": f"✅ Updated. {engineer_name}'s last log is now linked to {new_project.get('name')}.",
            "data": {
                "saved_update": {**saved, "project": new_project},
                "engineer": engineer_ctx,
                "project": new_project,
                "requires_confirmation": False,
                "confirmation_received": True,
            },
        }

    if query_type in {"log_update", "log_blocker"}:
        engineer = _match_engineer_from_question(question, catalog.get("engineers", []))
        if not engineer:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "I could not identify the engineer in that update. Please include a name.",
                "data": {"engineers": catalog.get("engineers", [])},
            }

        resolved_project = _resolve_project_for_update(question, engineer, catalog.get("projects", []))
        project = (resolved_project or {}).get("project") if resolved_project else None

        if not project:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "I could not identify the project in that update. Please include the project name.",
                "data": {"projects": catalog.get("projects", [])},
            }

        blocker_text = _extract_blocker_text(question)
        update_text = _cleanup_update_text(question)
        if query_type == "log_blocker" and "blocked" not in update_text.lower() and blocker_text:
            update_text = f"Blocked: {blocker_text}. {update_text}".strip()

        saved = db.create_daily_update(
            engineer_id=int(engineer.get("id")),
            update_text=update_text,
            project_id=int(project.get("id")),
        )

        forms = db.get_compliance_forms_api_list() or []
        pending_count = 0
        for f in forms:
            if int(f.get("engineer_id") or 0) != int(engineer.get("id") or 0):
                continue
            if str(f.get("status") or "").strip().lower() == "pending":
                pending_count += 1

        engineer_name = (saved.get("engineer") or {}).get("name") or engineer.get("name")
        project_name = (saved.get("project") or {}).get("name") or project.get("name")
        auto_resolved = bool((resolved_project or {}).get("auto_resolved"))

        if auto_resolved:
            confirmation = f"✅ Update logged for {engineer_name}.\n📌 Matched project: {project_name}"
        else:
            confirmation = f"✅ Update logged for {engineer_name} on {project_name}."
        if blocker_text:
            confirmation += f" Blocker noted: {blocker_text}."
        if auto_resolved:
            confirmation += "\nWas this the right project? Reply 'yes' to confirm or tell me the correct project name."
        if pending_count > 0:
            confirmation += f"\nReminder: {engineer_name.split()[0] if engineer_name else 'Engineer'} has {pending_count} pending compliance forms."

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": confirmation,
            "data": {
                "saved_update": saved,
                "engineer": {"id": engineer.get("id"), "name": engineer_name},
                "project": {"id": project.get("id"), "name": project_name},
                "blocker": blocker_text,
                "pending_compliance_forms": pending_count,
                "requires_confirmation": auto_resolved,
            },
        }

    if query_type in {"standup_report", "standup_not_updated", "standup_blockers"}:
        try:
            standup = db.get_standup_data()
        except Exception as exc:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": f"Could not load standup data: {exc}",
                "data": {},
            }

        if query_type == "standup_report":
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": standup.get("report_text", "Standup report generated."),
                "data": standup,
            }

        if query_type == "standup_not_updated":
            not_updated = standup.get("not_updated", [])
            if not_updated:
                names = ", ".join(u["engineer_name"] for u in not_updated)
                answer = f"❌ {len(not_updated)} engineer{'s have' if len(not_updated) != 1 else ' has'} not logged an update today: {names}."
            else:
                answer = "✅ Everyone on the team has logged an update today!"
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": answer,
                "data": {"not_updated": not_updated, "date": standup.get("date")},
            }

        if query_type == "standup_blockers":
            blockers = standup.get("blockers", [])
            if blockers:
                lines = "\n".join(
                    f"  • {b['engineer_name']} [{b['project_name']}]: {b['update_text'][:120]}"
                    for b in blockers
                )
                answer = f"⚠️ {len(blockers)} active blocker{'s' if len(blockers) != 1 else ''} today:\n{lines}"
            else:
                answer = "✅ No blockers reported today."
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": answer,
                "data": {"blockers": blockers, "date": standup.get("date")},
            }

    if query_type == "unknown":
        return {
            "query_type": query_type,
            "detection": detection,
            "answer": "I didn't quite understand that. Try asking about a project, engineer, or type a status update like: Status update by [Name] - [what they worked on]",
            "data": {},
        }

    # Handle list_context (follow-up questions like "list them", "which ones?", "give me more detail")
    if query_type == "list_context":
        prev_type = detection.get("context_type")
        previous_question = context_data.get("previous_question", "")
        last_ai_with_data = None
        for msg in reversed(history):
            if msg.get("role") in {"ai", "assistant"} and msg.get("query_type") and msg.get("data"):
                last_ai_with_data = msg
                break

        if last_ai_with_data and not prev_type:
            prev_type = last_ai_with_data.get("query_type")

        if last_ai_with_data and prev_type in {
            "stale_projects",
            "overdue_reminders",
            "overdue_compliance",
            "engineer_projects",
            "engineer_status",
            "project_status",
            "project_engineers",
            "client_summary",
            "knowledge_base",
            "weekly_report",
            "stakeholder_report",
        }:
            prior_data = last_ai_with_data.get("data") or {}

            def _extract_items_for_prev_type():
                if prev_type == "stale_projects":
                    return prior_data.get("items") or []
                if prev_type == "client_summary":
                    return prior_data.get("all_projects") or []
                if prev_type in ("engineer_status", "engineer_projects"):
                    return prior_data.get("projects") or prior_data.get("items") or []
                if prev_type == "project_engineers":
                    return prior_data.get("engineers") or prior_data.get("items") or []
                if prev_type == "overdue_compliance":
                    return prior_data.get("forms") or []
                if prev_type == "overdue_reminders":
                    return prior_data.get("reminders") or []
                if prev_type == "project_status":
                    project = prior_data.get("project")
                    return [project] if project else []
                return (
                    prior_data.get("items")
                    or prior_data.get("projects")
                    or prior_data.get("all_projects")
                    or prior_data.get("forms")
                    or prior_data.get("engineers")
                    or []
                )

            def _item_name(item):
                if not isinstance(item, dict):
                    return None
                for key in ("name", "project_name", "form_name", "title"):
                    value = item.get(key)
                    if value:
                        return str(value)
                return None

            def _project_items_from_history():
                return prior_data.get("all_projects") or prior_data.get("projects") or prior_data.get("items") or []

            items = _extract_items_for_prev_type()
            names = [_item_name(i) for i in items]
            names = [n for n in names if n]

            if prev_type == "overdue_compliance" and not items:
                return {
                    "query_type": prev_type,
                    "detection": detection,
                    "answer": "There are currently no overdue compliance forms. All pending forms have future due dates.",
                    "data": prior_data,
                }

            if any(k in q for k in ["which ones are live", "show me the live ones", "live ones", "which ones are live?"]):
                project_items = [p for p in _project_items_from_history() if isinstance(p, dict)]
                live_projects = [p for p in project_items if "live" in _norm(p.get("stage") or "")]
                live_names = [_item_name(p) for p in live_projects]
                live_names = [n for n in live_names if n]
                if live_names:
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"Live projects: {', '.join(live_names)}",
                        "data": prior_data,
                    }
                if prev_type == "client_summary":
                    clients = prior_data.get("clients") or []
                    client_names = [c.get("name") for c in clients if isinstance(c, dict) and c.get("name")]
                    client_label = client_names[0] if len(client_names) == 1 else "selected client"
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"None of the {client_label} projects are currently in a Live stage",
                        "data": prior_data,
                    }
                return {
                    "query_type": prev_type,
                    "detection": detection,
                    "answer": "I could not find more specific data for that. Try asking the full question directly.",
                    "data": prior_data,
                }

            if any(k in q for k in ["which ones are in development", "in development", "development ones"]):
                project_items = [p for p in _project_items_from_history() if isinstance(p, dict)]
                dev_projects = [p for p in project_items if "development" in _norm(p.get("stage") or "")]
                dev_names = [_item_name(p) for p in dev_projects]
                dev_names = [n for n in dev_names if n]
                if dev_names:
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"Projects in development: {', '.join(dev_names)}",
                        "data": prior_data,
                    }
                return {
                    "query_type": prev_type,
                    "detection": detection,
                    "answer": "I could not find more specific data for that. Try asking the full question directly.",
                    "data": prior_data,
                }

            if any(k in q for k in ["how many", "how much", "count", "total", "what is the count"]):
                if prev_type == "stale_projects":
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"There are {len(items)} stale projects with no recent updates.",
                        "data": prior_data,
                    }
                if prev_type == "overdue_compliance":
                    if not items:
                        return {
                            "query_type": prev_type,
                            "detection": detection,
                            "answer": "There are currently no overdue compliance forms. All pending forms have future due dates.",
                            "data": prior_data,
                        }
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"There are {len(items)} overdue compliance forms requiring attention.",
                        "data": prior_data,
                    }
                if prev_type in ("engineer_status", "engineer_projects"):
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"There are {len(items)} assigned projects.",
                        "data": prior_data,
                    }
                if prev_type == "project_engineers":
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"There are {len(items)} engineers assigned to that project.",
                        "data": prior_data,
                    }
                if prev_type == "client_summary":
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"There are {len(items)} projects in that client summary.",
                        "data": prior_data,
                    }
                return {
                    "query_type": prev_type,
                    "detection": detection,
                    "answer": f"There are {len(items)} items.",
                    "data": prior_data,
                }

            if prev_type == "overdue_compliance" and any(k in q for k in ["assigned to", "who are they assigned to", "who is assigned"]):
                if not items:
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": "There are currently no overdue compliance forms. All pending forms have future due dates.",
                        "data": prior_data,
                    }
                lines = ["Overdue compliance assignments:"]
                for f in items:
                    lines.append(f"• {f.get('name')} -- Assigned to: {f.get('engineer') or 'Unassigned'}")
                return {
                    "query_type": prev_type,
                    "detection": detection,
                    "answer": "\n".join(lines),
                    "data": prior_data,
                }

            if prev_type in ("engineer_status", "engineer_projects") and any(k in q for k in ["give me more", "more detail", "give me more detail", "expand", "expand on that", "tell me more"]):
                if items:
                    lines = ["Detailed project breakdown:"]
                    for idx, p in enumerate(items, start=1):
                        name = p.get("project_name") or p.get("name") or "Unknown project"
                        client = p.get("client") or p.get("client_name") or "Unknown client"
                        stage = p.get("stage") or "Unknown stage"
                        lines.append(f"{idx}. {name} ({client} - {stage})")
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": "\n".join(lines),
                        "data": prior_data,
                    }
                return {
                    "query_type": prev_type,
                    "detection": detection,
                    "answer": "I could not find more specific data for that. Try asking the full question directly.",
                    "data": prior_data,
                }

            if any(k in q for k in ["give me names", "list the names", "list names", "name them", "which ones"]):
                if names:
                    return {
                        "query_type": prev_type,
                        "detection": detection,
                        "answer": f"Names: {', '.join(names)}",
                        "data": prior_data,
                    }
                return {
                    "query_type": prev_type,
                    "detection": detection,
                    "answer": "I could not find more specific data for that. Try asking the full question directly.",
                    "data": prior_data,
                }

            if names:
                return {
                    "query_type": prev_type,
                    "detection": detection,
                    "answer": f"Names: {', '.join(names)}",
                    "data": prior_data,
                }

            return {
                "query_type": prev_type,
                "detection": detection,
                "answer": "I could not find more specific data for that. Try asking the full question directly.",
                "data": prior_data,
            }

        if prev_type == "stale_projects":
            reminders = [r for r in db.get_proactive_reminders() if r.get("type") == "stale_project"]
            items = _build_stale_project_items(reminders)
            names = ", ".join([i.get("name") for i in items if i.get("name")])
            return {
                "query_type": "stale_projects",
                "detection": detection,
                "answer": f"Stale projects ({len(items)}): {names}" if items else "All active-stage projects have recent updates.",
                "data": {"items": items},
                "cards_type": "projects",
            }

        if prev_type in ("overdue_reminders", "overdue_compliance"):
            all_reminders = db.get_proactive_reminders()
            if prev_type == "overdue_compliance":
                all_forms = db.get_compliance_forms_api_list() or []
                overdue = [
                    f for f in all_forms
                    if f.get("status") == "Pending" and f.get("due_date") and (f.get("due_date") < date.today())
                ]
                items = [
                    {
                        "type": "compliance",
                        "id": f.get("id"),
                        "name": f.get("form_name"),
                        "engineer": f.get("assigned_engineer", "Unassigned"),
                        "due_date": str(f.get("due_date")) if f.get("due_date") else "N/A",
                        "status": f.get("status"),
                        "project": f.get("project_name", "N/A"),
                    }
                    for f in overdue
                ]
                owners = sorted({(i.get("engineer") or "Unassigned") for i in items})
                owners_text = ", ".join(owners) if owners else "no assigned owners"
                return {
                    "query_type": "overdue_compliance",
                    "detection": detection,
                    "answer": f"{len(overdue)} overdue compliance form(s). Responsible: {owners_text}.",
                    "data": {"forms": items},
                    "cards_type": "compliance",
                }
            else:
                reminders = all_reminders
                return {
                    "query_type": "overdue_reminders",
                    "detection": detection,
                    "answer": f"{len([r for r in reminders if r.get('type') == 'overdue_form'])} overdue and {len([r for r in reminders if r.get('type') == 'upcoming_form'])} upcoming form reminder(s)",
                    "data": {"reminders": reminders},
                }

        if prev_type in ("engineer_status", "engineer_projects", "project_status", "project_engineers", "client_summary", "knowledge_base") and previous_question:
            # For client_summary or project lists, check if asking for specific stage/status filter
            # Re-run the previous question with follow-up context
            # For engineer/project queries, re-run with previous question
            prev_detection = _detect_query_type_debug(previous_question)
            return _build_ai_query_response(
                previous_question,
                engineer_id=None,
                detection=prev_detection,
                context_data={},
                history=history,
            )

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": "I could not find more specific data for that. Try asking the full question directly.",
            "data": {},
        }

    # Engineer projects: Show all projects for a specific engineer
    if query_type == "engineer_projects":
        engineer = _match_engineer_from_question(question, catalog["engineers"])
        if not engineer:
            return {
                "query_type": query_type,
                "answer": "Please specify which engineer you're asking about.",
                "data": {"engineers": catalog["engineers"]},
            }

        details = db.get_engineer_by_id_full(int(engineer["id"]))
        projects = _get_projects_for_engineer(int(engineer["id"]))
        
        items = [
            {
                "type": "project",
                "id": p["id"],
                "name": p["project_name"],
                "client": p.get("client", "N/A"),
                "stage": p.get("stage", "unknown"),
            }
            for p in projects
        ]
        
        answer = f"{details['engineer']['name']} is assigned to {len(projects)} project(s)"
        if not projects:
            answer = f"{details['engineer']['name']} is not assigned to any projects."

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {"engineer": details["engineer"], "projects": items},
            "cards_type": "projects",
        }

    # Project engineers: "Who is working on X?" "Who is assigned to X?"
    if query_type == "project_engineers":
        project = _match_project_from_question(question, catalog["projects"])
        if not project:
            resolved = db.resolve_project_from_update_text(question)
            if resolved:
                project = {"id": resolved["project_id"], "name": resolved["project_name"]}

        if not project:
            return {
                "query_type": query_type,
                "answer": "Please specify which project you're asking about.",
                "data": {"projects": catalog["projects"]},
            }

        details = db.get_project_by_id_full(int(project["id"]))
        engineers = _get_engineers_for_project(int(project["id"]))
        
        items = [
            {
                "type": "engineer",
                "id": e["id"],
                "name": e["name"],
                "role": e.get("role", "Engineer"),
                "email": e.get("email", "N/A"),
            }
            for e in engineers
        ]
        
        p = details["project"]
        if engineers:
            assigned = ", ".join([
                f"{e.get('name')} ({e.get('role') or 'Engineer'})"
                for e in engineers
                if e.get("name")
            ])
            answer = f"The following engineers are assigned to {p['name']}: {assigned}"
        else:
            answer = f"No engineers are currently assigned to {p['name']}."

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {"project": p, "engineers": items},
            "cards_type": "engineers",
        }

    # Overdue compliance forms
    if query_type == "overdue_compliance":
        overdue, upcoming = _build_compliance_due_lists(window_days=14)
        overdue_names = ", ".join(item["form_name"] for item in overdue) or "none"
        upcoming_names = ", ".join(item["form_name"] for item in upcoming) or "none"
        answer = (
            f"There are {len(overdue)} overdue forms and {len(upcoming)} forms due in the next 14 days. "
            f"Overdue: {overdue_names}. Upcoming: {upcoming_names}."
        )

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {"overdue": overdue, "upcoming": upcoming},
            "cards_type": "compliance",
        }

    if query_type == "overdue_reminders" and any(k in q for k in ["compliance", "form", "forms"]):
        overdue, upcoming = _build_compliance_due_lists(window_days=14)
        overdue_names = ", ".join(item["form_name"] for item in overdue) or "none"
        upcoming_names = ", ".join(item["form_name"] for item in upcoming) or "none"
        answer = (
            f"There are {len(overdue)} overdue forms and {len(upcoming)} forms due in the next 14 days. "
            f"Overdue: {overdue_names}. Upcoming: {upcoming_names}."
        )

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {"overdue": overdue, "upcoming": upcoming},
            "cards_type": "compliance",
        }

    if query_type == "engineer_status":
        engineer = None
        if engineer_id is not None:
            details = db.get_engineer_by_id_full(int(engineer_id))
            if details:
                engineer = details["engineer"]

        if not engineer:
            engineer = _match_engineer_from_question(question, catalog["engineers"])

        if not engineer:
            if any(k in q for k in [
                "who is working on",
                "who are working on",
                "who works on",
                "who is assigned to",
                "who are assigned to",
                "which engineer is on",
                "which engineers are on",
                "who is on",
            ]):
                project_detection = _detect_query_type_debug(question)
                project_detection["query_type"] = "project_engineers"
                return _build_ai_query_response(
                    question,
                    engineer_id=None,
                    detection=project_detection,
                    context_data=context_data,
                    history=history,
                )
            return {
                "query_type": query_type,
                "answer": "I could not identify the engineer from your question. Please include the engineer name.",
                "data": {"engineers": catalog["engineers"]},
            }

        details = db.get_engineer_by_id_full(int(engineer["id"]))
        recent = db.get_updates_by_engineer(int(engineer["id"]), limit=5)
        projects = _get_projects_for_engineer(int(engineer["id"]))
        if projects:
            total = len(projects)
            preview = projects[:10]
            lines = []
            for idx, p in enumerate(preview, start=1):
                pname = p.get("project_name") or p.get("name") or "Unknown project"
                client = p.get("client") or p.get("client_name") or "Unknown client"
                stage = p.get("stage") or "Unknown stage"
                lines.append(f"{idx}. {pname} ({client} - {stage})")
            answer = f"{details['engineer']['name']} is assigned to {total} projects including:\n" + "\n".join(lines)
            if total > len(preview):
                answer += f"\n...and {total - len(preview)} more."
        else:
            answer = f"{details['engineer']['name']} is currently not assigned to any projects."

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {
                "engineer": details["engineer"],
                "projects": projects,
                "recent_updates": recent,
            },
        }

    if query_type == "project_status":
        project = None
        focus_phrase = _extract_focus_phrase(question)

        if focus_phrase:
            candidates = []
            for item in catalog["projects"]:
                name = _norm(item.get("name") or "")
                if focus_phrase in name:
                    candidates.append((len(name), item))
            if candidates:
                candidates.sort(key=lambda x: x[0])
                project = candidates[0][1]

        if not project:
            project = _match_entity(question, catalog["projects"])

        if not project:
            resolved = db.resolve_project_from_update_text(question)
            if resolved:
                project = {"id": resolved["project_id"], "name": resolved["project_name"]}

        if not project:
            return {
                "query_type": query_type,
                "answer": "I could not identify the project from your question. Please include the project name.",
                "data": {"projects": catalog["projects"]},
            }

        details = db.get_project_by_id_full(int(project["id"]))
        recent = db.get_project_updates_by_project(int(project["id"]), limit=3)
        p = details["project"]
        engineers = _get_engineers_for_project(int(project["id"]))
        lead_name = _truncate_engineering_lead(p.get("engineering_lead") or "unassigned")
        team = [f"{e.get('name')} ({e.get('role') or 'Engineer'})" for e in engineers if e.get("name")]
        team_text = ", ".join(team) if team else "No engineers assigned"
        updates = [_strip_test_suffix(u.get("update_text")) for u in recent if u.get("update_text")]
        updates_text = " | ".join(updates) if updates else "No recent updates logged"
        answer = (
            f"{p['name']} is currently in {p.get('stage') or 'unknown'} stage. "
            f"Lead: {lead_name}. "
            f"Team: {team_text}. "
            f"Recent activity: {updates_text}"
        )

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {
                "project": p,
                "engineers": details.get("engineers", []),
                "stakeholders": details.get("stakeholders", []),
                "recent_updates": recent,
            },
        }

    if query_type == "project_stakeholders":
        project = _match_project_from_question(question, catalog["projects"])
        if not project:
            resolved = db.resolve_project_from_update_text(question)
            if resolved:
                project = {"id": resolved["project_id"], "name": resolved["project_name"]}

        if not project:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "I could not identify the project from your question. Please include the project name.",
                "data": {"projects": catalog["projects"]},
            }

        details = db.get_project_by_id_full(int(project["id"]))
        p = details.get("project") or {}
        stakeholders = details.get("stakeholders", []) or []

        if stakeholders:
            names = []
            for s in stakeholders:
                names.append(
                    f"{s.get('name')} ({s.get('stakeholder_role') or s.get('role') or 'Stakeholder'})"
                )
            answer = f"The stakeholders on {p.get('name')} are: {', '.join(names)}"
        else:
            answer = f"No stakeholders are currently linked to {p.get('name')}."

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {
                "project": p,
                "stakeholders": stakeholders,
            },
        }

    if query_type == "project_risks":
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    p.id,
                    p.name,
                    c.name AS client_name,
                    p.stage,
                    p.risks
                FROM projects p
                LEFT JOIN clients c ON c.id = p.client_id
                WHERE p.risks IS NOT NULL
                  AND LTRIM(RTRIM(p.risks)) <> ''
                ORDER BY p.name
                """
            )
            rows = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

        if not rows:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "There are currently no documented risks or blockers across projects.",
                "data": {"items": []},
            }

        lines = ["Here are the current risks and dependencies across active projects:"]
        items = []
        for r in rows:
            risk_text = (r.get("risks") or "").strip()
            line = f"• {r.get('name')} ({r.get('client_name') or 'N/A'}) -- {risk_text}"
            lines.append(line)
            items.append(
                {
                    "type": "project_risk",
                    "project_id": r.get("id"),
                    "project_name": r.get("name"),
                    "client": r.get("client_name"),
                    "stage": r.get("stage"),
                    "risk": risk_text,
                }
            )

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": "\n".join(lines),
            "data": {"items": items},
        }

    if query_type == "team_summary":
        engineers = db.get_engineers_api_list() or []
        if not engineers:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "No engineers were found in the team directory.",
                "data": {"engineers": []},
            }

        if any(k in q for k in ["heaviest workload", "most workload", "most projects", "highest workload"]):
            top = max(engineers, key=lambda e: int(e.get("project_count") or 0))
            top_count = int(top.get("project_count") or 0)
            answer = f"{top.get('name')} currently has the heaviest workload with {top_count} projects."
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": answer,
                "data": {
                    "top_engineer": {
                        "id": top.get("id"),
                        "name": top.get("name"),
                        "role": top.get("role"),
                        "project_count": top_count,
                    },
                    "engineers": engineers,
                },
            }

        lines = [f"The Tech COE team has {len(engineers)} engineers:"]
        items = []
        for e in engineers:
            line = f"• {e.get('name')} -- {e.get('role') or 'Engineer'} -- {int(e.get('project_count') or 0)} project(s)"
            lines.append(line)
            items.append(
                {
                    "id": e.get("id"),
                    "name": e.get("name"),
                    "role": e.get("role"),
                    "project_count": int(e.get("project_count") or 0),
                }
            )

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": "\n".join(lines),
            "data": {"engineers": items},
        }

    if query_type == "project_links":
        project = _match_project_from_question(question, catalog["projects"])
        if not project:
            resolved = db.resolve_project_from_update_text(question)
            if resolved:
                project = {"id": resolved["project_id"], "name": resolved["project_name"]}

        if not project:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "I could not identify the project from your question. Please include the project name.",
                "data": {"projects": catalog["projects"]},
            }

        details = db.get_project_by_id_full(int(project["id"]))
        if not details:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "I could not load links for that project.",
                "data": {},
            }

        p = details.get("project") or {}
        repo_link = p.get("repo_links") or "not available"
        staging_link = p.get("staging_link") or "not available"
        prod_link = p.get("prod_link") or "not available"
        answer = (
            f"Links for {p.get('name')}: Repo: {repo_link} | "
            f"Staging: {staging_link} | Prod: {prod_link}"
        )
        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {
                "project": {
                    "id": p.get("id"),
                    "name": p.get("name"),
                    "repo_link": repo_link,
                    "staging_link": staging_link,
                    "prod_link": prod_link,
                }
            },
        }

    if query_type == "client_contacts":
        clients = catalog.get("clients", [])
        matched_clients = _find_matching_clients(question, clients)
        if not matched_clients:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "I could not identify the client from your question. Please include the client name.",
                "data": {"clients": clients},
            }

        client_ids = [int(c.get("id")) for c in matched_clients if c.get("id") is not None]
        placeholders = ",".join(["?" for _ in client_ids])
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"""
                SELECT DISTINCT
                    s.id,
                    s.name,
                    s.role,
                    s.organisation,
                    s.email,
                    c.name AS client_name
                FROM projects p
                JOIN clients c ON c.id = p.client_id
                JOIN project_stakeholders ps ON ps.project_id = p.id
                JOIN stakeholders s ON s.id = ps.stakeholder_id
                WHERE p.client_id IN ({placeholders})
                ORDER BY s.name
                """,
                *client_ids,
            )
            contacts = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

        client_label = ", ".join(c.get("name") for c in matched_clients if c.get("name"))
        if not contacts:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": f"No stakeholder contacts were found for {client_label}.",
                "data": {"client": {"name": client_label}, "contacts": []},
            }

        lines = [f"Here are the stakeholder contacts for {client_label}:"]
        for c in contacts:
            lines.append(
                f"• {c.get('name')} -- {c.get('role') or 'Stakeholder'} -- {c.get('organisation') or 'N/A'} -- {c.get('email') or 'N/A'}"
            )

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": "\n".join(lines),
            "data": {"client": {"name": client_label}, "contacts": contacts},
        }

    if query_type == "client_summary":
        # Extract client name from question
        q = _norm(question)
        q_tokens = set(t for t in q.split() if len(t) > 2)
        
        # Find all matching clients (e.g., "Absa Kenya", "Absa Botswana" when user says "Absa")
        matching_clients = []
        for client in catalog["clients"]:
            client_name = _norm(client.get("name") or "")
            client_tokens = set(t for t in client_name.split())
            
            # Match if all question tokens are in client name (or vice versa for partial matches)
            if any(t in client_name for t in q_tokens) or any(t in q for t in client_tokens):
                matching_clients.append(client)
        
        if not matching_clients:
            return {
                "query_type": query_type,
                "answer": "I could not identify the client from your question. Please include the client name.",
                "data": {"clients": catalog["clients"]},
            }

        # Return all matching clients with their projects
        all_projects = []
        client_summaries = []
        
        for client in matching_clients:
            details = db.get_client_by_id_full(int(client["id"]))
            projects = details.get("projects", [])
            
            for p in projects:
                all_projects.append({
                    "type": "project",
                    "id": p.get("id"),
                    "name": p.get("project_name"),
                    "client": client.get("name"),
                    "stage": p.get("stage", "unknown"),
                    "lead": p.get("engineering_lead", "unassigned"),
                })
            
            client_summaries.append({
                "name": client.get("name"),
                "project_count": len(projects),
            })

        answer = f"Found {len(matching_clients)} client(s) with {len(all_projects)} total project(s)"
        
        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {"clients": client_summaries, "all_projects": all_projects},
            "cards_type": "projects",
        }

    if query_type == "stale_projects":
        reminders = [r for r in db.get_proactive_reminders() if r.get("type") == "stale_project"]
        items = _build_stale_project_items(reminders)

        if items:
            lines = ["Projects with no recent updates:"]
            for p in items:
                last = _coerce_to_date(p.get("last_update"))
                if last:
                    days_ago = (date.today() - last).days
                    when_text = f"{days_ago} day(s) ago"
                else:
                    when_text = "never"
                lines.append(
                    f"• {p.get('name')} ({p.get('client') or 'N/A'}) — last updated: {when_text}"
                )
            answer = "\n".join(lines)
        else:
            answer = "All active-stage projects have recent updates."

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": answer,
            "data": {"items": items},
            "cards_type": "projects",
        }

    if query_type == "knowledge_base":
        # Compliance forms due soon (within 7 days)
        if query_type == "compliance_due_soon":
            all_forms = db.get_compliance_forms_api_list() or []
            today = date.today()
            due_soon_threshold = today + timedelta(days=7)
        
            # Get forms due within 7 days (but not past due)
            due_soon = [
                f for f in all_forms 
                if f.get("status") == "Pending" and f.get("due_date") and 
                today <= _coerce_to_date(f.get("due_date")) <= due_soon_threshold
            ]
        
            # Sort by due date (soonest first)
            due_soon.sort(key=lambda f: _coerce_to_date(f.get("due_date")) or date(2099, 12, 31))
        
            items = [
                {
                    "type": "compliance",
                    "id": f.get("id"),
                    "name": f.get("form_name"),
                    "engineer": f.get("assigned_engineer", "Unassigned"),
                    "due_date": str(f.get("due_date")) if f.get("due_date") else "N/A",
                    "status": f.get("status"),
                    "project": f.get("project_name", "N/A"),
                    "days_remaining": ((_coerce_to_date(f.get("due_date")) or today) - today).days,
                }
                for f in due_soon
            ]
        
            answer = f"{len(due_soon)} compliance form(s) due within 7 days."
            if not due_soon:
                answer = "No compliance forms due within the next 7 days."
            else:
                lines = [f"{len(due_soon)} compliance form(s) due within the next 7 days:"]
                for i in items:
                    days_text = f"{i.get('days_remaining')} day(s)" if i.get("days_remaining") else "today"
                    lines.append(
                        f"• {i.get('name')} — Assigned: {i.get('engineer')} — Due: {i.get('due_date')} ({days_text})"
                    )
                answer = "\n".join(lines)
        
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": answer,
                "data": {"forms": items},
                "cards_type": "compliance",
            }
        # Search documents for matching keywords
        docs = db.get_documents_api_list() or []
        
        # Extract key terms from the question
        q = _norm(question)
        q_tokens = set(t for t in q.split() if len(t) > 3)
        
        # Score documents based on matching tokens
        scored_docs = []
        for doc in docs:
            doc_name = _norm(doc.get("title") or "")
            doc_tokens = set(t for t in doc_name.split() if len(t) > 2)
            
            # Match on direct token overlap
            overlap = len(q_tokens & doc_tokens)
            if overlap > 0:
                scored_docs.append((overlap, doc))
        
        # Sort by score (highest first)
        scored_docs.sort(key=lambda x: x[0], reverse=True)
        
        if scored_docs:
            doc = scored_docs[0][1]
            doc_full = db.get_document_by_id(doc["id"])
            content = doc_full.get("content", "No content available") if doc_full else "No content available"
            answer = f"**{doc.get('title')}**\n\n{content}"
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": answer,
                "data": {"document": doc},
            }
        else:
            # Fallback: return first document with guideline/policy/etc keyword
            for doc in docs:
                doc_name = _norm(doc.get("title") or "")
                if any(k in doc_name for k in ["guideline", "policy", "security", "procedure"]):
                    doc_full = db.get_document_by_id(doc["id"])
                    content = doc_full.get("content", "No content available") if doc_full else "No content available"
                    answer = f"**{doc.get('title')}**\n\n{content}"
                    return {
                        "query_type": query_type,
                        "detection": detection,
                        "answer": answer,
                        "data": {"document": doc},
                    }
            
            answer = "I could not find a matching document. Available documents: " + ", ".join([d.get("title") for d in docs[:5]])
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": answer,
                "data": {"documents": docs},
            }

    if query_type == "weekly_report":
        clients = catalog.get("clients", [])
        matched_clients = _find_matching_clients(question, clients)

        if not matched_clients:
            sample = ", ".join(c.get("name") for c in clients[:5])
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": f"I could not identify the client from your question. Try: {sample}",
                "data": {},
            }

        client_reports = []
        for c in matched_clients:
            ctx = db.get_client_weekly_report(int(c.get("id")))
            if ctx:
                client_reports.append(ctx)

        if not client_reports:
            return {
                "query_type": query_type,
                "detection": detection,
                "answer": "Could not load weekly report data for the requested client.",
                "data": {},
            }

        report_text = _build_client_weekly_report_text(client_reports)
        project_count = sum(len(r.get("projects", [])) for r in client_reports)
        compliance_count = sum(len(r.get("compliance_reminders", [])) for r in client_reports)
        stakeholder_ids = set()
        stakeholder_list = []
        for r in client_reports:
            for s in r.get("stakeholders", []):
                sid = s.get("id")
                if sid in stakeholder_ids:
                    continue
                stakeholder_ids.add(sid)
                stakeholder_list.append(s)

        client_name = ", ".join(r.get("client", {}).get("name") for r in client_reports if r.get("client", {}).get("name"))

        return {
            "query_type": query_type,
            "detection": detection,
            "answer": report_text,
            "data": {
                "client": {"name": client_name},
                "report_text": report_text,
                "projects": [p for r in client_reports for p in r.get("projects", [])],
                "compliance_reminders": [f for r in client_reports for f in r.get("compliance_reminders", [])],
                "stakeholders": stakeholder_list,
                "summary": {
                    "projects_count": project_count,
                    "compliance_items": compliance_count,
                    "stakeholders_count": len(stakeholder_list),
                },
            },
        }

    if query_type in {"weekly_report_for_stakeholder", "stakeholder_report"}:
        all_stakeholders = db.get_all_stakeholders() or []
        matches = _find_matching_stakeholders(question, all_stakeholders)

        # Fall back to client weekly report flow when no stakeholder was matched.
        if not matches:
            fallback_detection = dict(detection)
            fallback_detection["query_type"] = "weekly_report"
            return _build_ai_query_response(
                question,
                engineer_id=engineer_id,
                detection=fallback_detection,
                context_data=context_data,
                history=history,
            )

        stakeholder = matches[0]
        stakeholder_id = stakeholder.get("id")
        report_data = db.get_stakeholder_generated_report(int(stakeholder_id)) if stakeholder_id is not None else None
        if not report_data:
            return {
                "query_type": "stakeholder_report",
                "detection": detection,
                "answer": "Could not generate report for that stakeholder.",
                "data": {},
            }

        answer = report_data.get("report_text") or "Stakeholder report generated."
        
        return {
            "query_type": "stakeholder_report",
            "detection": detection,
            "answer": answer,
            "data": report_data,
        }

    # Default to overdue/reminders.
    reminders = db.get_proactive_reminders()
    overdue = [r for r in reminders if r.get("type") == "overdue_form"]
    upcoming = [r for r in reminders if r.get("type") == "upcoming_form"]
    answer = f"You have {len(overdue)} overdue form reminder(s) and {len(upcoming)} upcoming deadline reminder(s)."

    return {
        "query_type": "overdue_reminders",
        "detection": detection,
        "answer": answer,
        "data": {"reminders": reminders},
    }


async def _fallback_chat(message: str) -> str:
    client = AsyncAzureOpenAI(
        azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        api_version="2024-08-01-preview",
    )
    response = await client.chat.completions.create(
        model=os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o"),
        messages=[
            {"role": "system", "content": FALLBACK_SYSTEM_PROMPT},
            {"role": "user", "content": message},
        ],
        temperature=0.2,
    )
    return (response.choices[0].message.content or "").strip() or "No response returned."


# ── Auth pages ─────────────────────────────────────────────────────────────────

@app.get("/login")
def login_page():
    if session.get("stakeholder_id"):
        return redirect(url_for("stakeholder_view_page"))
    if session.get("engineer_id"):
        return redirect(url_for("index"))
    return render_template("login.html", error=None, **_page_kwargs("login"))


@app.post("/login")
def login_submit():
    if db is None:
        return render_template("login.html", error="Database unavailable.", **_page_kwargs("login")), 503

    identifier = (request.form.get("email") or "").strip().lower()
    password = (request.form.get("password") or "").strip()

    if not identifier:
        return render_template("login.html", error="Username or email is required", **_page_kwargs("login")), 400

    try:
        engineer = db.get_engineer_by_email(identifier)
        stakeholder = db.get_stakeholder_by_login_username(identifier)
    except Exception:
        app.logger.exception("Login failed due to database connectivity/auth backend error")
        return render_template(
            "login.html",
            error="Database connection failed. Please try again in a few minutes.",
            **_page_kwargs("login"),
        ), 503

    pw_hash = (engineer or {}).get("password_hash") or ""
    stakeholder_pw_hash = (stakeholder or {}).get("password_hash") or ""

    if engineer and pw_hash and check_password_hash(pw_hash, password):
        session.clear()
        session["user_type"] = "engineer"
        session["engineer_id"] = engineer["id"]
        session["engineer_name"] = engineer["name"]
        session["engineer_email"] = engineer["email"]
        session["engineer_role"] = engineer.get("role") or ""
        session["user_name"] = engineer["name"]
        session["user_email"] = engineer["email"]
        session["user_role"] = engineer.get("role") or ""
        session.permanent = True

        next_url = request.args.get("next") or url_for("index")
        if not next_url.startswith("/") or next_url.startswith("//"):
            next_url = url_for("index")
        return redirect(next_url)

    if stakeholder and stakeholder_pw_hash and check_password_hash(stakeholder_pw_hash, password):
        assignment = db.get_stakeholder_assigned_view(stakeholder["id"])
        session.clear()
        session["user_type"] = "stakeholder"
        session["stakeholder_id"] = stakeholder["id"]
        session["stakeholder_name"] = stakeholder.get("name") or ""
        session["stakeholder_email"] = stakeholder.get("email") or ""
        session["stakeholder_role"] = stakeholder.get("role") or ""
        session["stakeholder_view_id"] = (assignment or {}).get("view_id")
        session["user_name"] = stakeholder.get("name") or ""
        session["user_email"] = stakeholder.get("email") or ""
        session["user_role"] = stakeholder.get("role") or ""
        session.permanent = True
        return redirect(url_for("stakeholder_view_page"))

    return render_template("login.html", error="Invalid username/email or password", **_page_kwargs("login")), 401


@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("login_page"))


@app.before_request
def _stakeholder_route_guard():
    if not session.get("stakeholder_id"):
        return None

    path = request.path or "/"
    allowed_prefixes = (
        "/stakeholder-view",
        "/stakeholder/view-data",
        "/stakeholder/view-summary/generate",
        "/logout",
        "/login",
        "/static/",
        "/me",
    )
    if any(path.startswith(prefix) for prefix in allowed_prefixes):
        return None

    wants_json = path.startswith("/api/") or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if wants_json:
        return jsonify({"error": "Stakeholder access is restricted to assigned view."}), 403
    return redirect(url_for("stakeholder_view_page"))


# ── Pages ──────────────────────────────────────────────────────────────────────

@app.get("/")
@login_required
def index():
    return render_template("dashboard.html", **_page_kwargs("dashboard"))


@app.get("/projects-page")
@login_required
def projects_page():
    return render_template("projects.html", **_page_kwargs("projects"))


@app.get("/clients-page")
@login_required
def clients_page():
    return render_template("clients.html", **_page_kwargs("clients"))


@app.get("/clients-page/<int:client_id>")
@login_required
def client_page_detail(client_id: int):
    return render_template("client_detail_page.html", client_id=client_id, **_page_kwargs("clients"))


@app.get("/projects-page/<int:project_id>")
@login_required
def project_page_detail(project_id: int):
    return render_template("project_detail_page.html", project_id=project_id, **_page_kwargs("projects"))


@app.get("/engineers-page")
@login_required
def engineers_page():
    return render_template("engineers.html", **_page_kwargs("engineers"))


@app.get("/engineers-page/<int:engineer_id>")
@login_required
def engineer_page_detail(engineer_id: int):
    return render_template("engineer_detail_page.html", engineer_id=engineer_id, **_page_kwargs("engineers"))


@app.get("/stakeholders-page")
@login_required
def stakeholders_page():
    return render_template("stakeholders.html", **_page_kwargs("stakeholders"))


@app.get("/stakeholders-page/<int:stakeholder_id>")
@login_required
def stakeholder_page_detail(stakeholder_id: int):
    return render_template(
        "stakeholder_detail_page.html",
        stakeholder_id=stakeholder_id,
        **_page_kwargs("stakeholders"),
    )


@app.get("/reports-page")
@login_required
def reports_page():
    return render_template("weekly_report.html", **_page_kwargs("reports"))


@app.get("/stakeholders-page/<int:stakeholder_id>/weekly-report-preview")
@login_required
def stakeholder_weekly_report_preview(stakeholder_id: int):
    if db is None:
        return "Database unavailable.", 503
    report = db.get_stakeholder_weekly_report(stakeholder_id)
    if report is None:
        return "Stakeholder not found.", 404
    return render_template(
        "weekly_report_preview.html",
        report=report,
        stakeholder_id=stakeholder_id,
        **_page_kwargs("reports"),
    ), 200


@app.get("/standup")
@login_required
def standup_page():
    return render_template("standup.html", **_page_kwargs("standup"))


@app.post("/standup/generate")
def generate_standup():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        data = db.get_standup_data()
        return jsonify(data), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/daily-updates-page")
@login_required
def daily_updates_page():
    return render_template("daily_updates.html", **_page_kwargs("daily-updates"))


@app.get("/compliance-page")
@login_required
def compliance_page():
    return render_template("compliance.html", **_page_kwargs("compliance"))


@app.get("/knowledge-page")
@login_required
def knowledge_page():
    return render_template("knowledge.html", **_page_kwargs("knowledge"))


@app.get("/emails-page")
@login_required
def emails_page():
    return render_template("emails.html", **_page_kwargs("emails"))


@app.get("/ai-page")
@login_required
def ai_page():
    ai_debug_panel = str(os.environ.get("AI_DEBUG_PANEL", "0")).strip().lower() in {"1", "true", "yes", "on"}
    return render_template(
        "ai_page.html",
        ai_debug_panel=ai_debug_panel,
        **_page_kwargs("ai"),
    )


@app.get("/github-page")
@login_required
def github_page():
    project_number = int(os.environ.get("GITHUB_PROJECT_NUMBER", "6"))
    return render_template(
        "github_issues.html",
        github_project_number=project_number,
        **_page_kwargs("github"),
    )


@app.get("/wrike-page")
@login_required
def wrike_page():
    return render_template(
        "wrike_projects.html",
        wrike_folder_name=DEFAULT_WRIKE_FOLDER_NAME,
        **_page_kwargs("wrike"),
    )


@app.get("/stakeholder-view")
@stakeholder_required
def stakeholder_view_page():
    return render_template("stakeholder_view.html", **_page_kwargs("stakeholder-view"))


@app.get("/stakeholder-views-page")
@admin_required
def stakeholder_views_admin_page():
    return render_template("stakeholder_views_admin.html", **_page_kwargs("stakeholder-views-admin"))


@app.get("/settings-page")
@admin_required
def settings_page():
    return render_template("settings.html", **_page_kwargs("settings"))


@app.get("/integrations-page")
@engineer_required
def integrations_page():
    integrations = []
    user = _current_user()
    can_manage_integrations = _is_admin_user(user)
    if db is not None:
        try:
            # Use the same data source as GET /admin/integrations for initial server render.
            integrations = _fetch_integrations_list_sql()
        except Exception:
            integrations = []

    integration_map = {}
    ai_agent_integrations = []
    for item in integrations:
        integration_type = str(item.get("integration_type") or "").strip().lower()
        if not integration_type:
            continue
        if integration_type == "ai_agent":
            ai_agent_integrations.append(item)
            continue
        if integration_type not in integration_map:
            integration_map[integration_type] = item

    card_types = [
        {"type": "github", "name": "GitHub", "icon": "🐙"},
        {"type": "wrike", "name": "Wrike", "icon": "🗂️"},
    ]

    cards = []
    for card in card_types:
        cards.append(
            {
                "type": card["type"],
                "name": card["name"],
                "icon": card["icon"],
                "integration": integration_map.get(card["type"]),
            }
        )

    # AI agents support multiple configured instances plus one blank card for new creation.
    for item in ai_agent_integrations:
        cards.append(
            {
                "type": "ai_agent",
                "name": item.get("display_name") or "AI Agent",
                "icon": "🤖",
                "integration": item,
            }
        )

    cards.append(
        {
            "type": "ai_agent",
            "name": "New AI Agent",
            "icon": "🤖",
            "integration": None,
        }
    )

    return render_template(
        "integrations.html",
        integrations=integrations,
        integration_cards=cards,
        can_manage_integrations=can_manage_integrations,
        **_page_kwargs("integrations"),
    )


# ── Auth API ──────────────────────────────────────────────────────────────────

@app.get("/me")
def me():
    try:
        user = _current_user()
        if not user:
            return jsonify({"authenticated": False}), 401
        return jsonify({"authenticated": True, **user}), 200
    except Exception:
        app.logger.exception("Failed to resolve current user")
        return jsonify({"authenticated": False, "error": "Unable to resolve session."}), 500


@app.get("/stakeholder/view-data")
@stakeholder_required
def stakeholder_view_data():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    stakeholder_id = session.get("stakeholder_id")
    if not stakeholder_id:
        return jsonify({"error": "Not authenticated."}), 401

    requested_view_id = request.args.get("view_id", type=int)

    try:
        assigned_views = db.get_stakeholder_assigned_views(int(stakeholder_id))
        if not assigned_views:
            return jsonify({"error": "No dashboard view assigned for this stakeholder."}), 404

        session_view_id = session.get("stakeholder_view_id")
        if requested_view_id is not None:
            selected_view_id = int(requested_view_id)
        elif session_view_id is not None:
            selected_view_id = int(session_view_id)
        else:
            selected_view_id = int(assigned_views[0].get("view_id"))

        selected_assignment = next((a for a in assigned_views if int(a.get("view_id")) == selected_view_id), None)
        if not selected_assignment:
            selected_assignment = assigned_views[0]
            selected_view_id = int(selected_assignment.get("view_id"))

        session["stakeholder_view_id"] = selected_view_id

        payload = db.get_stakeholder_view_snapshot_by_view_id(int(stakeholder_id), selected_view_id)
        if not payload:
            return jsonify({"error": "Selected view is not assigned to this stakeholder."}), 404

        assignment = payload.get("assignment") or selected_assignment
        latest_summary = db.get_latest_stakeholder_view_summary(
            stakeholder_id=int(stakeholder_id),
            view_id=selected_view_id,
        ) if assignment.get("view_id") is not None else None

        payload["assigned_views"] = [
            {
                "view_id": int(item.get("view_id")),
                "name": item.get("name"),
                "description": item.get("description"),
                "assigned_at": item.get("assigned_at"),
            }
            for item in assigned_views
        ]
        payload["selected_view_id"] = selected_view_id
        payload["latest_summary"] = latest_summary
        return jsonify(payload), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/admin/stakeholder-views")
@admin_required
def admin_list_stakeholder_views():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        stakeholder_id = request.args.get("stakeholder_id", type=int)
        if stakeholder_id is not None:
            items = db.list_stakeholder_dashboard_views_for_stakeholder(stakeholder_id)
        else:
            items = db.list_stakeholder_dashboard_views()
        return jsonify({"items": items}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/admin/stakeholder-view-assignments")
@admin_required
def admin_list_stakeholder_view_assignments():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.list_stakeholder_view_assignments()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/admin/stakeholder-views")
@admin_required
def admin_create_stakeholder_view():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    description = (payload.get("description") or "").strip() or None
    rules = payload.get("rules") or []

    if not name:
        return jsonify({"error": "name is required."}), 400

    allowed_keys = {"client_name", "project_name", "project_stage", "repo_name", "issue_status", "issue_label", "milestone"}
    for rule in rules:
        k = (rule.get("key") or "").strip().lower()
        if k and k not in allowed_keys:
            return jsonify({"error": f"Unsupported rule key: {k}"}), 400

    try:
        created = db.create_stakeholder_dashboard_view(
            name=name,
            description=description,
            created_by_engineer_id=session.get("engineer_id"),
            rules=rules,
        )
        return jsonify({"ok": True, "view": created}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/admin/stakeholder-views/<int:view_id>")
@admin_required
def admin_update_stakeholder_view(view_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    description = (payload.get("description") or "").strip() or None
    is_active = bool(payload.get("is_active", True))
    rules = payload.get("rules") or []

    if not name:
        return jsonify({"error": "name is required."}), 400

    allowed_keys = {"client_name", "project_name", "project_stage", "repo_name", "issue_status", "issue_label", "milestone"}
    for rule in rules:
        k = (rule.get("key") or rule.get("rule_key") or "").strip().lower()
        if k and k not in allowed_keys:
            return jsonify({"error": f"Unsupported rule key: {k}"}), 400

    try:
        updated = db.update_stakeholder_dashboard_view(
            view_id=view_id,
            name=name,
            description=description,
            is_active=is_active,
            rules=rules,
        )
        return jsonify({"ok": True, "view": updated}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/admin/stakeholder-views/<int:view_id>")
@admin_required
def admin_delete_stakeholder_view(view_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.delete_stakeholder_dashboard_view(view_id)
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/admin/stakeholder-views/<int:view_id>/assign")
@admin_required
def admin_assign_stakeholder_view(view_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    stakeholder_id = payload.get("stakeholder_id")
    if stakeholder_id is None:
        return jsonify({"error": "stakeholder_id is required."}), 400

    try:
        allowed_views = db.list_stakeholder_dashboard_views_for_stakeholder(int(stakeholder_id))
        allowed_view_ids = {int(item.get("id")) for item in (allowed_views or []) if item.get("id") is not None}
        if view_id not in allowed_view_ids:
            return jsonify({"error": "Selected view is outside this stakeholder's organization scope."}), 403

        assignments = db.assign_stakeholder_dashboard_view(
            stakeholder_id=int(stakeholder_id),
            view_id=view_id,
            assigned_by_engineer_id=session.get("engineer_id"),
        )
        return jsonify({"ok": True, "assignments": assignments}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/admin/stakeholder-views/<int:view_id>/preview")
@admin_required
def admin_preview_stakeholder_view(view_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    stakeholder_id = request.args.get("stakeholder_id", type=int)
    if stakeholder_id is None:
        return jsonify({"error": "stakeholder_id is required."}), 400

    try:
        payload = db.get_stakeholder_view_snapshot_preview(stakeholder_id=stakeholder_id, view_id=view_id)
        if not payload:
            return jsonify({"error": "Preview data not found."}), 404
        payload["latest_summary"] = db.get_latest_stakeholder_view_summary(stakeholder_id, view_id)
        return jsonify(payload), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/admin/stakeholders/<int:stakeholder_id>/credentials")
@admin_required
def admin_set_stakeholder_credentials(stakeholder_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    login_username = (payload.get("login_username") or "").strip().lower()
    phone_number = (payload.get("phone_number") or "").strip()

    if not login_username:
        return jsonify({"error": "login_username is required."}), 400
    if not re.fullmatch(r"07\d{8}", phone_number):
        return jsonify({"error": "phone_number must match 07******** format."}), 400

    try:
        password_hash = generate_password_hash(phone_number, method="pbkdf2:sha256")
        db.set_stakeholder_login_credentials(
            stakeholder_id=stakeholder_id,
            login_username=login_username,
            phone_number=phone_number,
            password_hash=password_hash,
        )
        return jsonify({"ok": True, "stakeholder_id": stakeholder_id, "login_username": login_username}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/admin/settings/theme")
@admin_required
def admin_set_theme():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    theme_name = (payload.get("theme") or "").strip().lower()
    if theme_name not in THEME_DEFINITIONS:
        return jsonify({"error": "Unsupported theme."}), 400

    try:
        db.set_active_theme(theme_name, updated_by_engineer_id=session.get("engineer_id"))
        return jsonify({"ok": True, "active_theme": theme_name}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


_INTEGRATION_SECRET_KEYS = {"access_token", "api_key", "webhook_secret", "token"}


def _parse_integration_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    token = str(value).strip().lower()
    return token in {"1", "true", "yes", "y", "on"}


def _to_int_or_none(value):
    if value is None or value == "":
        return None
    return int(value)


def _to_float_or_none(value):
    if value is None or value == "":
        return None
    return float(value)


def _serialize_config_json(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value)


def _extract_secret_payload_fields(payload: dict) -> dict:
    secrets = {}
    for key in _INTEGRATION_SECRET_KEYS:
        value = payload.get(key)
        if value is None:
            continue
        value_str = str(value).strip()
        if value_str:
            secrets[key] = value_str
    return secrets


def _integration_payload_to_db_fields(payload: dict) -> dict:
    return {
        "integration_type": (payload.get("integration_type") or payload.get("type") or "").strip().lower(),
        "display_name": (payload.get("display_name") or payload.get("agent_name") or "").strip(),
        "enabled": _parse_integration_bool(payload.get("enabled"), default=True),
        "org": payload.get("org") or payload.get("github_org"),
        "project_number": _to_int_or_none(payload.get("project_number") or payload.get("github_project_number")),
        "folder_id": payload.get("folder_id") or payload.get("wrike_folder_id"),
        "webhook_url": payload.get("webhook_url") or payload.get("wrike_webhook_url"),
        "provider": payload.get("provider") or payload.get("ai_provider"),
        "model": payload.get("model") or payload.get("ai_model"),
        "endpoint_url": payload.get("endpoint_url") or payload.get("ai_endpoint_url"),
        "timeout_seconds": _to_int_or_none(payload.get("timeout_seconds") or payload.get("ai_timeout_seconds")),
        "temperature": _to_float_or_none(payload.get("temperature") or payload.get("ai_temperature")),
        "config_json": _serialize_config_json(payload.get("config_json")),
    }


def _row_to_dict(cursor, row):
    return dict(zip([c[0] for c in cursor.description], row)) if row else None


def _fetch_wrike_integration_sql():
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT TOP 1
                id,
                display_name,
                enabled,
                wrike_folder_id
            FROM integrations
            WHERE integration_type = 'wrike' AND enabled = 1
            ORDER BY id DESC
            """
        )
        row = cursor.fetchone()
        if row:
            return _row_to_dict(cursor, row)

        cursor.execute(
            """
            SELECT TOP 1
                id,
                display_name,
                enabled,
                wrike_folder_id
            FROM integrations
            WHERE integration_type = 'wrike'
            ORDER BY id DESC
            """
        )
        return _row_to_dict(cursor, cursor.fetchone())


def _fetch_integration_by_id_sql(integration_id: int):
    _ensure_integration_status_columns()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                id,
                integration_type,
                display_name,
                status,
                enabled,
                github_org,
                github_project_number,
                wrike_folder_id,
                wrike_webhook_url,
                ai_provider,
                ai_model,
                ai_endpoint_url,
                ai_timeout_seconds,
                ai_temperature,
                last_tested_at,
                last_test_status,
                last_synced_at,
                last_sync_status,
                last_error_summary,
                sync_state,
                config_json,
                created_at,
                updated_at,
                created_by_engineer_id,
                updated_by_engineer_id
            FROM integrations
            WHERE id = ?
            """,
            integration_id,
        )
        item = _row_to_dict(cursor, cursor.fetchone())
    if not item:
        return None
    item["secrets"] = db.get_integration_secrets_masked(integration_id)
    return item


def _fetch_integrations_list_sql():
    _ensure_integration_status_columns()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                id,
                integration_type,
                display_name,
                status,
                enabled,
                github_org,
                github_project_number,
                wrike_folder_id,
                wrike_webhook_url,
                ai_provider,
                ai_model,
                ai_endpoint_url,
                ai_timeout_seconds,
                ai_temperature,
                last_tested_at,
                last_test_status,
                last_synced_at,
                last_sync_status,
                last_error_summary,
                sync_state,
                config_json,
                created_at,
                updated_at,
                created_by_engineer_id,
                updated_by_engineer_id
            FROM integrations
            ORDER BY integration_type, display_name
            """
        )
        rows = cursor.fetchall()
        items = [_row_to_dict(cursor, row) for row in rows]

    for item in items:
        item["secrets"] = db.get_integration_secrets_masked(int(item["id"]))
    return items


def _ensure_integration_status_columns():
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            IF COL_LENGTH('dbo.integrations', 'last_test_status') IS NULL
                ALTER TABLE dbo.integrations ADD last_test_status NVARCHAR(50) NULL;

            IF COL_LENGTH('dbo.integrations', 'last_sync_status') IS NULL
                ALTER TABLE dbo.integrations ADD last_sync_status NVARCHAR(50) NULL;
            """
        )


def _set_integration_test_status(integration_id: int, status: str, error_message=None):
    _ensure_integration_status_columns()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE integrations
            SET last_tested_at = SYSUTCDATETIME(),
                last_test_status = ?,
                last_error_summary = ?,
                updated_at = SYSUTCDATETIME()
            WHERE id = ?
            """,
            status,
            error_message,
            integration_id,
        )


def _set_integration_sync_status(integration_id: int, status: str, error_message=None):
    _ensure_integration_status_columns()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE integrations
            SET last_synced_at = SYSUTCDATETIME(),
                last_sync_status = ?,
                last_error_summary = ?,
                updated_at = SYSUTCDATETIME()
            WHERE id = ?
            """,
            status,
            error_message,
            integration_id,
        )


def _get_integration_secret_raw(integration_id: int, preferred_keys: list[str]):
    decrypt_fn = getattr(db, "_decrypt_secret", None)
    if not callable(decrypt_fn):
        return None

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT field_key, encrypted_value
            FROM integration_secret_values
            WHERE integration_id = ?
            """,
            integration_id,
        )
        rows = cursor.fetchall()

    encrypted_map = {str(r[0]).strip().lower(): r[1] for r in rows if r and r[0]}
    for key in preferred_keys:
        encrypted = encrypted_map.get(key.lower())
        if not encrypted:
            continue
        decrypted = decrypt_fn(str(encrypted))
        if decrypted:
            return decrypted
    return None


def _normalize_bearer_token(token: str) -> str:
    value = (token or "").strip()
    if value.lower().startswith("bearer "):
        return value[7:].strip()
    return value


def _resolve_wrike_token(integration_id: int) -> str:
    """Resolve Wrike token from integration secret, then env fallback."""
    token = _get_integration_secret_raw(integration_id, ["access_token", "token", "api_key"])
    if token:
        return _normalize_bearer_token(token)
    return _normalize_bearer_token((os.environ.get("WRIKE_ACCESS_TOKEN") or "").strip())


def _wrike_api_get(path: str, token: str, params=None, timeout: float = 20.0):
    response = httpx.get(
        f"https://www.wrike.com/api/v4{path}",
        headers={"Authorization": f"Bearer {token}"},
        params=params or {},
        timeout=timeout,
    )
    if response.status_code >= 400:
        raise RuntimeError(_wrike_error_message(response))
    return response.json() if response.content else {}


def _resolve_wrike_folder(token: str, preferred_folder_id: str, folder_name: str):
    preferred_folder_id = (preferred_folder_id or "").strip()
    if preferred_folder_id:
        try:
            payload = _wrike_api_get(f"/folders/{preferred_folder_id}", token)
            rows = payload.get("data") or []
            if rows:
                row = rows[0]
                return {
                    "id": row.get("id") or preferred_folder_id,
                    "title": row.get("title") or folder_name,
                }
        except Exception:
            pass

    tree = _wrike_api_get("/folders", token)
    rows = tree.get("data") or []
    folder_name_norm = (folder_name or "").strip().lower()

    exact = next((row for row in rows if str(row.get("title") or "").strip().lower() == folder_name_norm), None)
    if exact:
        return {"id": exact.get("id"), "title": exact.get("title")}

    contains = next((row for row in rows if folder_name_norm and folder_name_norm in str(row.get("title") or "").strip().lower()), None)
    if contains:
        return {"id": contains.get("id"), "title": contains.get("title")}

    raise ValueError(f"Wrike folder '{folder_name}' was not found for this token.")


def _list_wrike_projects_for_folder(token: str, folder_id: str):
    import json as _json
    payload = _wrike_api_get(
        f"/folders/{folder_id}/folders",
        token,
        params={"descendants": "false", "fields": _json.dumps(["childIds"])},
    )
    rows = payload.get("data") or []
    items = []
    for row in rows:
        project = row.get("project") or {}
        owner_ids = project.get("ownerIds") or []
        items.append(
            {
                "id": row.get("id"),
                "title": row.get("title"),
                "scope": row.get("scope"),
                "is_project": bool(project),
                "status": project.get("status") or "-",
                "author_id": project.get("authorId") or "-",
                "owner_ids": ", ".join([str(v) for v in owner_ids]) if owner_ids else "-",
                "child_count": len(row.get("childIds") or []),
                "permalink": row.get("permalink") or "",
            }
        )

    items.sort(key=lambda r: str(r.get("title") or "").lower())
    return items


def _list_wrike_tasks_for_folder(token: str, folder_id: str):
    payload = _wrike_api_get(
        f"/folders/{folder_id}/tasks",
        token,
        params={"descendants": "false"},
    )
    rows = payload.get("data") or []
    items = []
    for row in rows:
        assignee_ids = row.get("responsibleIds") or []
        dates = row.get("dates") or {}
        due = dates.get("due") or dates.get("end") or ""
        items.append(
            {
                "id": row.get("id"),
                "title": row.get("title") or "(untitled task)",
                "status": row.get("status") or "-",
                "assignee_ids": ", ".join([str(v) for v in assignee_ids]) if assignee_ids else "-",
                "due_date": due or "-",
                "importance": row.get("importance") or "-",
                "permalink": row.get("permalink") or "",
            }
        )

    items.sort(key=lambda r: str(r.get("title") or "").lower())
    return items


def _resolve_wrike_access_token():
    token = _normalize_bearer_token((os.environ.get("WRIKE_ACCESS_TOKEN") or "").strip())
    integration = None
    integration_id = None
    configured_folder_id = ""

    if not token and db is not None:
        try:
            integration = _fetch_wrike_integration_sql()
            if integration and integration.get("id"):
                integration_id = int(integration.get("id"))
                configured_folder_id = (integration.get("wrike_folder_id") or "").strip()
                token = _resolve_wrike_token(integration_id)
        except Exception:
            pass

    return {
        "token": token,
        "integration": integration,
        "integration_id": integration_id,
        "configured_folder_id": configured_folder_id,
    }


def _paginate_wrike_items(items, page: int, page_size: int):
    total = len(items)
    start = (page - 1) * page_size
    end = start + page_size
    paged = items[start:end]
    return {
        "items": paged,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": (total + page_size - 1) // page_size if total else 1,
            "has_prev": page > 1,
            "has_next": end < total,
        },
    }


def _wrike_error_message(response: httpx.Response) -> str:
    detail = ""
    try:
        payload = response.json() if response.content else {}
        if isinstance(payload, dict):
            detail = (
                payload.get("errorDescription")
                or payload.get("error")
                or payload.get("message")
                or ""
            )
    except Exception:
        detail = ""

    if response.status_code == 403:
        hint = " Check token scopes and Wrike user access to this account/folder."
    else:
        hint = ""

    if detail:
        return f"Wrike API returned {response.status_code}: {detail}.{hint}".strip()
    return f"Wrike API returned {response.status_code}.{hint}".strip()


def _ensure_wrike_work_items_table():
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            IF OBJECT_ID('dbo.wrike_work_items', 'U') IS NULL
            BEGIN
                CREATE TABLE dbo.wrike_work_items (
                    id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
                    integration_id INT NOT NULL,
                    remote_id NVARCHAR(255) NOT NULL,
                    title NVARCHAR(500) NULL,
                    project_name NVARCHAR(255) NULL,
                    status NVARCHAR(100) NULL,
                    assignee_name NVARCHAR(255) NULL,
                    description NVARCHAR(MAX) NULL,
                    updated_at_remote DATETIME2(0) NULL,
                    due_date DATE NULL,
                    priority NVARCHAR(100) NULL,
                    permalink_url NVARCHAR(1024) NULL,
                    raw_payload_json NVARCHAR(MAX) NULL,
                    synced_at DATETIME2(0) NOT NULL CONSTRAINT DF_wrike_work_items_synced_at DEFAULT SYSUTCDATETIME()
                );
            END;

            IF NOT EXISTS (
                SELECT 1 FROM sys.indexes
                WHERE name = 'UX_wrike_work_items_integration_remote'
                  AND object_id = OBJECT_ID('dbo.wrike_work_items')
            )
            BEGIN
                CREATE UNIQUE INDEX UX_wrike_work_items_integration_remote
                    ON dbo.wrike_work_items(integration_id, remote_id);
            END;
            """
        )


def _parse_iso_datetime(value: str):
    if not value:
        return None
    cleaned = str(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(cleaned)
    except Exception:
        return None


def _parse_iso_date(value: str):
    if not value:
        return None
    token = str(value).strip()
    if "T" in token:
        token = token.split("T", 1)[0]
    try:
        return date.fromisoformat(token)
    except Exception:
        return None


@app.get("/admin/integrations")
@admin_required
def admin_get_integrations():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": _fetch_integrations_list_sql()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/admin/integrations/<int:integration_id>")
@admin_required
def admin_get_integration(integration_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        item = _fetch_integration_by_id_sql(integration_id)
        if not item:
            return jsonify({"error": "Integration not found."}), 404
        return jsonify({"item": item}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/admin/integrations")
@admin_required
def admin_create_integration():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    fields = _integration_payload_to_db_fields(payload)
    secrets = _extract_secret_payload_fields(payload)

    if not fields["integration_type"]:
        return jsonify({"error": "integration_type (or type) is required."}), 400
    if not fields["display_name"]:
        return jsonify({"error": "display_name is required."}), 400

    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO integrations (
                    integration_type,
                    display_name,
                    enabled,
                    status,
                    github_org,
                    github_project_number,
                    wrike_folder_id,
                    wrike_webhook_url,
                    ai_provider,
                    ai_model,
                    ai_endpoint_url,
                    ai_timeout_seconds,
                    ai_temperature,
                    config_json,
                    created_by_engineer_id,
                    updated_by_engineer_id
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, ?, 'ready', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                fields["integration_type"],
                fields["display_name"],
                1 if fields["enabled"] else 0,
                fields["org"],
                fields["project_number"],
                fields["folder_id"],
                fields["webhook_url"],
                fields["provider"],
                fields["model"],
                fields["endpoint_url"],
                fields["timeout_seconds"],
                fields["temperature"],
                fields["config_json"],
                session.get("engineer_id"),
                session.get("engineer_id"),
            )
            created_id_row = cursor.fetchone()

        if not created_id_row:
            raise RuntimeError("Failed to create integration")
        created_id = int(created_id_row[0])

        for key, raw in secrets.items():
            value_type = "token" if key in {"token", "access_token", "webhook_secret"} else "api_key"
            db.upsert_integration_secret(created_id, key, raw, value_type)

        return jsonify({"ok": True, "item": _fetch_integration_by_id_sql(created_id)}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/admin/integrations/<int:integration_id>")
@admin_required
def admin_update_integration(integration_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    existing = _fetch_integration_by_id_sql(integration_id)
    if not existing:
        return jsonify({"error": "Integration not found."}), 404

    fields = _integration_payload_to_db_fields(payload)
    secrets = _extract_secret_payload_fields(payload)

    update_fields = {}
    if "display_name" in payload:
        update_fields["display_name"] = fields["display_name"]
    if "enabled" in payload:
        update_fields["enabled"] = fields["enabled"]
    if "org" in payload or "github_org" in payload:
        update_fields["github_org"] = fields["org"]
    if "project_number" in payload or "github_project_number" in payload:
        update_fields["github_project_number"] = fields["project_number"]
    if "folder_id" in payload or "wrike_folder_id" in payload:
        update_fields["wrike_folder_id"] = fields["folder_id"]
    if "webhook_url" in payload or "wrike_webhook_url" in payload:
        update_fields["wrike_webhook_url"] = fields["webhook_url"]
    if "provider" in payload or "ai_provider" in payload:
        update_fields["ai_provider"] = fields["provider"]
    if "model" in payload or "ai_model" in payload:
        update_fields["ai_model"] = fields["model"]
    if "endpoint_url" in payload or "ai_endpoint_url" in payload:
        update_fields["ai_endpoint_url"] = fields["endpoint_url"]
    if "timeout_seconds" in payload or "ai_timeout_seconds" in payload:
        update_fields["ai_timeout_seconds"] = fields["timeout_seconds"]
    if "temperature" in payload or "ai_temperature" in payload:
        update_fields["ai_temperature"] = fields["temperature"]
    if "config_json" in payload:
        update_fields["config_json"] = fields["config_json"]

    update_fields["updated_by_engineer_id"] = session.get("engineer_id")

    try:
        if update_fields:
            with db.get_connection() as conn:
                cursor = conn.cursor()
                set_parts = [f"{k} = ?" for k in update_fields.keys()]
                set_parts.append("updated_at = SYSUTCDATETIME()")
                sql = f"UPDATE integrations SET {', '.join(set_parts)} WHERE id = ?"
                params = list(update_fields.values()) + [integration_id]
                cursor.execute(sql, *params)
        for key, raw in secrets.items():
            value_type = "token" if key in {"token", "access_token", "webhook_secret"} else "api_key"
            db.upsert_integration_secret(integration_id, key, raw, value_type)
        return jsonify({"ok": True, "item": _fetch_integration_by_id_sql(integration_id)}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/admin/integrations/<int:integration_id>")
@admin_required
def admin_delete_integration(integration_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM integrations WHERE id = ?", integration_id)
            deleted = cursor.rowcount > 0
        if not deleted:
            return jsonify({"error": "Integration not found."}), 404
        return jsonify({"ok": True, "deleted": True, "integration_id": integration_id}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/admin/integrations/<int:integration_id>/test")
@admin_required
def admin_test_integration(integration_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    try:
        integration = _fetch_integration_by_id_sql(integration_id)
        if not integration:
            return jsonify({"error": "Integration not found."}), 404

        integration_type = str(integration.get("integration_type") or "").strip().lower()
        error_message = None

        if integration_type == "github":
            token = _get_integration_secret_raw(integration_id, ["token", "api_key", "access_token"])
            if not token:
                error_message = "GitHub token not configured for this integration."
                _set_integration_test_status(integration_id, "failed", error_message)
                return jsonify({"status": "failed", "message": error_message}), 200

            response = httpx.get(
                "https://api.github.com/user",
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {token}",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                timeout=10.0,
            )
            payload = response.json() if response.content else {}
            if response.status_code >= 400:
                error_message = payload.get("message") or f"GitHub API returned {response.status_code}."
                _set_integration_test_status(integration_id, "failed", error_message)
                return jsonify({"status": "failed", "message": error_message}), 200

            _set_integration_test_status(integration_id, "ok", None)
            return jsonify({"status": "ok", "message": "GitHub connection succeeded."}), 200

        if integration_type == "wrike":
            token = _resolve_wrike_token(integration_id)
            if not token:
                error_message = "Wrike access token not configured. Set Access Token on the integration card or WRIKE_ACCESS_TOKEN in environment."
                _set_integration_test_status(integration_id, "failed", error_message)
                return jsonify({"status": "failed", "message": error_message}), 200

            response = httpx.get(
                "https://www.wrike.com/api/v4/contacts",
                headers={"Authorization": f"Bearer {token}"},
                params={"me": "true"},
                timeout=15.0,
            )
            if response.status_code == 200:
                _set_integration_test_status(integration_id, "ok", None)
                return jsonify({"status": "ok", "message": "Wrike connection succeeded."}), 200

            error_message = _wrike_error_message(response)
            _set_integration_test_status(integration_id, "failed", error_message)
            return jsonify({"status": "failed", "message": error_message}), 200

        if integration_type == "ai_agent":
            _set_integration_test_status(integration_id, "ui_only", None)
            return jsonify({"status": "ui_only", "message": "AI Agent testing not yet wired"}), 200

        _set_integration_test_status(integration_id, "not_applicable", "Unsupported integration type.")
        return jsonify({"status": "not_applicable", "message": "Unsupported integration type."}), 200
    except Exception as exc:
        try:
            _set_integration_test_status(integration_id, "failed", str(exc))
        except Exception:
            pass
        return jsonify({"error": str(exc)}), 500


@app.post("/admin/integrations/<int:integration_id>/sync")
@admin_required
def admin_sync_integration(integration_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    try:
        integration = _fetch_integration_by_id_sql(integration_id)
        if not integration:
            return jsonify({"error": "Integration not found."}), 404

        integration_type = str(integration.get("integration_type") or "").strip().lower()
        if integration_type in {"github", "ai_agent"}:
            _set_integration_sync_status(integration_id, "not_applicable", None)
            return jsonify({"status": "not_applicable"}), 200

        if integration_type != "wrike":
            _set_integration_sync_status(integration_id, "not_applicable", "Unsupported integration type.")
            return jsonify({"status": "not_applicable"}), 200

        token = _resolve_wrike_token(integration_id)
        if not token:
            message = "Wrike access token not configured. Set Access Token on the integration card or WRIKE_ACCESS_TOKEN in environment."
            _set_integration_sync_status(integration_id, "failed", message)
            return jsonify({"status": "failed", "message": message}), 200

        _ensure_wrike_work_items_table()

        folder_id = str(integration.get("wrike_folder_id") or "").strip()
        if folder_id:
            wrike_tasks_url = f"https://www.wrike.com/api/v4/folders/{folder_id}/tasks"
            wrike_params = {"pageSize": 100}
        else:
            wrike_tasks_url = "https://www.wrike.com/api/v4/tasks"
            wrike_params = {"pageSize": 100}

        response = httpx.get(
            wrike_tasks_url,
            headers={"Authorization": f"Bearer {token}"},
            params=wrike_params,
            timeout=25.0,
        )
        if response.status_code >= 400:
            message = _wrike_error_message(response)
            _set_integration_sync_status(integration_id, "failed", message)
            return jsonify({"status": "failed", "message": message}), 200

        payload = response.json() if response.content else {}
        tasks = payload.get("data") or []

        with db.get_connection() as conn:
            cursor = conn.cursor()
            synced = 0
            for task in tasks:
                remote_id = str(task.get("id") or "").strip()
                if not remote_id:
                    continue

                dates = task.get("dates") or {}
                updated_at_remote = _parse_iso_datetime(dates.get("updatedDate"))
                due_date = _parse_iso_date(dates.get("due"))
                assignees = task.get("responsibles") or []
                assignee_name = ", ".join([str(a) for a in assignees]) if assignees else None
                parent_ids = task.get("parentIds") or []
                project_name = parent_ids[0] if parent_ids else None

                cursor.execute(
                    """
                    MERGE wrike_work_items AS target
                    USING (
                        SELECT ? AS integration_id, ? AS remote_id
                    ) AS source
                    ON target.integration_id = source.integration_id AND target.remote_id = source.remote_id
                    WHEN MATCHED THEN UPDATE SET
                        title = ?,
                        project_name = ?,
                        status = ?,
                        assignee_name = ?,
                        description = ?,
                        updated_at_remote = ?,
                        due_date = ?,
                        priority = ?,
                        permalink_url = ?,
                        raw_payload_json = ?,
                        synced_at = SYSUTCDATETIME()
                    WHEN NOT MATCHED THEN INSERT (
                        integration_id,
                        remote_id,
                        title,
                        project_name,
                        status,
                        assignee_name,
                        description,
                        updated_at_remote,
                        due_date,
                        priority,
                        permalink_url,
                        raw_payload_json
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    );
                    """,
                    integration_id,
                    remote_id,
                    task.get("title"),
                    project_name,
                    task.get("status"),
                    assignee_name,
                    task.get("description"),
                    updated_at_remote,
                    due_date,
                    task.get("importance"),
                    task.get("permalink"),
                    json.dumps(task),
                    integration_id,
                    remote_id,
                    task.get("title"),
                    project_name,
                    task.get("status"),
                    assignee_name,
                    task.get("description"),
                    updated_at_remote,
                    due_date,
                    task.get("importance"),
                    task.get("permalink"),
                    json.dumps(task),
                )
                synced += 1

        _set_integration_sync_status(integration_id, "ok", None)
        return jsonify({"status": "ok", "synced_count": synced}), 200
    except Exception as exc:
        try:
            _set_integration_sync_status(integration_id, "failed", str(exc))
        except Exception:
            pass
        return jsonify({"error": str(exc)}), 500


@app.post("/stakeholder/view-summary/generate")
@stakeholder_required
def stakeholder_generate_own_summary():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    stakeholder_id = session.get("stakeholder_id")
    if stakeholder_id is None:
        return jsonify({"error": "Not authenticated."}), 401

    assigned_views = db.get_stakeholder_assigned_views(int(stakeholder_id))
    if not assigned_views:
        return jsonify({"error": "No view assigned."}), 404

    payload = request.get_json(silent=True) or {}
    requested_view_id = payload.get("view_id")
    if requested_view_id is None:
        requested_view_id = session.get("stakeholder_view_id")

    selected_assignment = None
    if requested_view_id is not None:
        selected_assignment = next((a for a in assigned_views if int(a.get("view_id")) == int(requested_view_id)), None)
    if selected_assignment is None:
        selected_assignment = assigned_views[0]

    selected_view_id = int(selected_assignment.get("view_id"))
    session["stakeholder_view_id"] = selected_view_id

    try:
        result = _generate_and_save_stakeholder_view_summary(
            stakeholder_id=int(stakeholder_id),
            view_id=selected_view_id,
        )
        return jsonify({"ok": True, **result}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/admin/stakeholder-views/<int:view_id>/generate-summary")
@admin_required
def admin_generate_stakeholder_summary(view_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    stakeholder_id = payload.get("stakeholder_id")
    if stakeholder_id is None:
        return jsonify({"error": "stakeholder_id is required."}), 400

    try:
        result = _generate_and_save_stakeholder_view_summary(
            stakeholder_id=int(stakeholder_id),
            view_id=view_id,
        )
        return jsonify({"ok": True, **result}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/internal/stakeholder-view-summaries/run")
def run_scheduled_stakeholder_summaries():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    if not _scheduler_authorized():
        return jsonify({"error": "Unauthorized scheduler invocation."}), 401

    items = db.list_stakeholder_view_assignments()
    processed = 0
    failed = 0
    errors = []
    for item in items:
        try:
            _generate_and_save_stakeholder_view_summary(
                stakeholder_id=int(item.get("stakeholder_id")),
                view_id=int(item.get("view_id")),
            )
            processed += 1
        except Exception as exc:
            failed += 1
            errors.append(
                {
                    "stakeholder_id": item.get("stakeholder_id"),
                    "view_id": item.get("view_id"),
                    "error": str(exc),
                }
            )

    return jsonify({"ok": True, "processed": processed, "failed": failed, "errors": errors[:10]}), 200


# ── Health ─────────────────────────────────────────────────────────────────────

@app.get("/github/ping")
def github_ping():
    github_token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if not github_token:
        github_token = (os.environ.get("GITHUB_PAT") or "").strip()

    if not github_token:
        return jsonify({"connected": False, "error": "GITHUB_TOKEN is not configured."}), 200

    try:
        response = httpx.get(
            "https://api.github.com/user",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {github_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=10.0,
        )
        payload = response.json() if response.content else {}
        if response.status_code >= 400:
            return jsonify({
                "connected": False,
                "error": payload.get("message") or f"GitHub API returned {response.status_code}.",
            }), 200
        return jsonify({
            "connected": True,
            "github_user": payload.get("login") or payload.get("name") or "unknown",
        }), 200
    except Exception as exc:
        return jsonify({"connected": False, "error": str(exc)}), 200


def _github_token() -> str:
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if token:
        return token
    return (os.environ.get("GITHUB_PAT") or "").strip()


def _github_project_v2_items_query() -> str:
    return """
    query($org: String!, $number: Int!) {
      organization(login: $org) {
        projectV2(number: $number) {
          id
          title
          items(first: 100) {
            nodes {
              id
              fieldValues(first: 20) {
                nodes {
                  ... on ProjectV2ItemFieldSingleSelectValue {
                    name
                    field {
                      ... on ProjectV2FieldCommon { name }
                    }
                  }
                }
              }
              content {
                __typename
                ... on Issue {
                  id
                  number
                  title
                  body
                  state
                                    closedAt
                  url
                  createdAt
                  updatedAt
                                    milestone { title }
                                    comments { totalCount }
                                    closedByPullRequestsReferences(first: 1) { nodes { id } }
                  repository {
                    name
                    owner { login }
                  }
                  labels(first: 20) { nodes { name } }
                  assignees(first: 10) { nodes { login } }
                }
                ... on PullRequest {
                  id
                  number
                  title
                  body
                  state
                                    closedAt
                  url
                  createdAt
                  updatedAt
                                    milestone { title }
                                    comments { totalCount }
                  repository {
                    name
                    owner { login }
                  }
                  labels(first: 20) { nodes { name } }
                  assignees(first: 10) { nodes { login } }
                }
                ... on DraftIssue {
                  title
                  body
                }
              }
            }
          }
        }
      }
    }
    """


def _extract_status_value(item_node: dict) -> str:
    field_values = ((item_node or {}).get("fieldValues") or {}).get("nodes") or []
    for fv in field_values:
        field_name = ((fv or {}).get("field") or {}).get("name")
        if str(field_name or "").lower() == "status" and fv.get("name"):
            return fv.get("name")
    return ""


def _parse_assignees_from_request() -> list[str]:
    raw_values = request.args.getlist("assignees")
    if not raw_values:
        single = request.args.get("assignee")
        if single:
            raw_values = [single]

    values: list[str] = []
    for raw in raw_values:
        parts = str(raw or "").split(",")
        for part in parts:
            token = part.strip()
            if token:
                values.append(token)

    deduped: list[str] = []
    seen = set()
    for item in values:
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _split_csv_tokens(value: str) -> list[str]:
    return [part.strip().lower() for part in str(value or "").split(",") if part.strip()]


def _issue_normalized_status(item: dict) -> str:
    status = str(item.get("status") or "").strip().lower()
    state = str(item.get("state") or "").strip().lower()
    if "progress" in status or status in {"in progress", "doing", "active"}:
        return "in_progress"
    if any(x in status for x in ["todo", "to do", "backlog", "queued", "queue", "next", "upcoming"]):
        return "todo"
    if any(x in status for x in ["done", "complete", "closed", "resolved"]):
        return "done"
    if "block" in status:
        return "blocked"
    if state == "closed":
        return "done"
    return "todo"


def _issue_bucket(item: dict) -> str:
    labels = _split_csv_tokens(item.get("labels"))
    normalized_status = _issue_normalized_status(item)

    if any("block" in label for label in labels) or normalized_status == "blocked":
        return "blockers"
    if normalized_status == "done":
        return "recent_updates"
    if normalized_status == "in_progress":
        return "current_tasks"
    return "upcoming_tasks"


def _canonical_issue_id(item: dict) -> str:
    if item.get("github_project_item_id"):
        return f"item:{item['github_project_item_id']}"
    if item.get("html_url"):
        return f"url:{item['html_url']}"
    repo_name = str(item.get("repo_name") or "").strip().lower()
    issue_number = str(item.get("github_issue_number") or "").strip().lower()
    if repo_name and issue_number:
        return f"repo:{repo_name}#{issue_number}"
    return f"title:{str(item.get('title') or '').strip().lower()}:{str(item.get('updated_at') or '')}"


def _engineer_assignee_candidates(engineer: dict) -> list[str]:
    name = str((engineer or {}).get("name") or "").strip().lower()
    email = str((engineer or {}).get("email") or "").strip().lower()

    candidates = set()
    if email and "@" in email:
        local_part = email.split("@", 1)[0].strip()
        if local_part:
            candidates.add(local_part)

    if name:
        parts = [p for p in re.split(r"\s+", name) if p]
        if parts:
            candidates.add(parts[0])
        if len(parts) >= 2:
            candidates.add(f"{parts[0]}.{parts[-1]}")
            candidates.add(f"{parts[0]}_{parts[-1]}")
            candidates.add(f"{parts[0]}-{parts[-1]}")

    return sorted(candidates)


def _format_issue_for_story(item: dict) -> dict:
    return {
        "issue_id": _canonical_issue_id(item),
        "title": item.get("title") or "Untitled issue",
        "project_name": item.get("linked_project_name") or item.get("repo_name") or "Unlinked",
        "client_name": item.get("repo_name") or "GitHub",
        "update_text": item.get("title") or "Untitled issue",
        "update_date": item.get("updated_at") or item.get("synced_at"),
        "status": item.get("status") or item.get("state") or "",
        "labels": item.get("labels") or "",
        "assignee": item.get("assignee") or "",
        "html_url": item.get("html_url") or "",
        "repo_name": item.get("repo_name") or "",
        "linked_project_name": item.get("linked_project_name") or "",
    }


def _build_engineer_issue_digest(engineer_id: int) -> dict:
    engineer = db.get_engineer_identity(engineer_id)
    if not engineer:
        return {
            "engineer": None,
            "assignee_candidates": [],
            "counts": {"total": 0, "recent_updates": 0, "current_tasks": 0, "blockers": 0, "upcoming_tasks": 0},
            "recent_updates": [],
            "current_tasks": [],
            "blockers": [],
            "upcoming_tasks": [],
        }

    assignee_candidates = _engineer_assignee_candidates(engineer)
    if not assignee_candidates:
        return {
            "engineer": engineer,
            "assignee_candidates": [],
            "counts": {"total": 0, "recent_updates": 0, "current_tasks": 0, "blockers": 0, "upcoming_tasks": 0},
            "recent_updates": [],
            "current_tasks": [],
            "blockers": [],
            "upcoming_tasks": [],
        }

    items = db.get_all_github_items_view(assignees=assignee_candidates)
    seen_ids = set()
    grouped = {
        "recent_updates": [],
        "current_tasks": [],
        "blockers": [],
        "upcoming_tasks": [],
    }

    for item in items:
        issue_id = _canonical_issue_id(item)
        if issue_id in seen_ids:
            continue
        seen_ids.add(issue_id)
        bucket = _issue_bucket(item)
        grouped[bucket].append(_format_issue_for_story(item))

    for key in grouped:
        grouped[key] = grouped[key][:8]

    return {
        "engineer": engineer,
        "assignee_candidates": assignee_candidates,
        "counts": {
            "total": len(seen_ids),
            "recent_updates": len(grouped["recent_updates"]),
            "current_tasks": len(grouped["current_tasks"]),
            "blockers": len(grouped["blockers"]),
            "upcoming_tasks": len(grouped["upcoming_tasks"]),
        },
        **grouped,
    }


@app.post("/github/projects/<int:project_number>/sync")
def github_sync_project_items(project_number: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    token = _github_token()
    if not token:
        return jsonify({"error": "GITHUB_TOKEN is not configured."}), 400

    org = (os.environ.get("GITHUB_ORG") or "").strip()
    if not org:
        return jsonify({"error": "GITHUB_ORG is not configured."}), 400

    payload = request.get_json(silent=True) or {}
    linked_project_id = payload.get("linked_project_id")
    if linked_project_id is not None:
        try:
            linked_project_id = int(linked_project_id)
        except Exception:
            return jsonify({"error": "linked_project_id must be an integer."}), 400

    try:
        response = httpx.post(
            "https://api.github.com/graphql",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={
                "query": _github_project_v2_items_query(),
                "variables": {"org": org, "number": project_number},
            },
            timeout=20.0,
        )
        gh = response.json() if response.content else {}
        if response.status_code >= 400:
            return jsonify({"error": gh.get("message") or f"GitHub API returned {response.status_code}."}), 502
        if gh.get("errors"):
            return jsonify({"error": gh["errors"][0].get("message", "GitHub GraphQL error.")}), 502

        project = (((gh.get("data") or {}).get("organization") or {}).get("projectV2"))
        if not project:
            return jsonify({"error": f"GitHub Project {project_number} not found in org {org}."}), 404

        nodes = ((project.get("items") or {}).get("nodes")) or []
        synced_count = 0
        repos_touched = set()

        for item_node in nodes:
            content = (item_node or {}).get("content") or {}
            content_type = content.get("__typename") or "Unknown"
            repo_owner = ((content.get("repository") or {}).get("owner") or {}).get("login")
            repo_name = (content.get("repository") or {}).get("name")

            repo_id = None
            if repo_owner and repo_name:
                repo_row = db.upsert_github_repo(repo_owner, repo_name, linked_project_id)
                repo_id = (repo_row or {}).get("id")
                repos_touched.add(f"{repo_owner}/{repo_name}")

            labels = []
            if (content.get("labels") or {}).get("nodes"):
                labels = [n.get("name") for n in content["labels"]["nodes"] if n.get("name")]

            assignees = []
            if (content.get("assignees") or {}).get("nodes"):
                assignees = [n.get("login") for n in content["assignees"]["nodes"] if n.get("login")]

            linked_pr_count = len(((content.get("closedByPullRequestsReferences") or {}).get("nodes") or []))
            is_pr_item = (content_type == "PullRequest")
            pr_linked = is_pr_item or linked_pr_count > 0

            db.upsert_github_project_item({
                "github_project_number": project_number,
                "github_project_item_id": item_node.get("id"),
                "repo_id": repo_id,
                "repo_owner": repo_owner,
                "repo_name": repo_name,
                "linked_project_id": linked_project_id,
                "content_type": content_type,
                "github_issue_number": content.get("number"),
                "github_node_id": content.get("id"),
                "title": content.get("title"),
                "body": content.get("body"),
                "state": str(content.get("state") or "").lower() or None,
                "status": _extract_status_value(item_node) or None,
                "labels": ", ".join(labels) if labels else None,
                "milestone": ((content.get("milestone") or {}).get("title") or None),
                "comments_count": ((content.get("comments") or {}).get("totalCount") or 0),
                "closed_at": content.get("closedAt"),
                "pr_linked": pr_linked,
                "assignee": ", ".join(assignees) if assignees else None,
                "html_url": content.get("url"),
                "created_at": content.get("createdAt"),
                "updated_at": content.get("updatedAt"),
            })
            synced_count += 1

        return jsonify({
            "ok": True,
            "project_number": project_number,
            "project_title": project.get("title"),
            "items_synced": synced_count,
            "repos_touched": sorted(repos_touched),
            "linked_project_id": linked_project_id,
        }), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/github/projects/<int:project_number>/items")
def github_project_items(project_number: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    linked_project_id = request.args.get("linked_project_id")
    state = (request.args.get("state") or "").strip().lower() or None
    assignees = _parse_assignees_from_request()

    if linked_project_id is not None and linked_project_id != "":
        try:
            linked_project_id = int(linked_project_id)
        except Exception:
            return jsonify({"error": "linked_project_id must be an integer."}), 400
    else:
        linked_project_id = None

    try:
        items = db.list_github_project_items(
            project_number,
            linked_project_id=linked_project_id,
            state=state,
            assignees=assignees,
        )
        return jsonify({
            "project_number": project_number,
            "count": len(items),
            "assignees": assignees,
            "items": items,
        }), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/github/items")
def github_items_index():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        assignees = _parse_assignees_from_request()
        return jsonify({"items": db.get_all_github_items_view(assignees=assignees), "assignees": assignees}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/wrike/projects")
@login_required
def wrike_projects_index():
    page = max(1, request.args.get("page", default=1, type=int) or 1)
    page_size = request.args.get("page_size", default=10, type=int) or 10
    page_size = min(max(1, page_size), 100)
    folder_name = (request.args.get("folder_name") or DEFAULT_WRIKE_FOLDER_NAME).strip() or DEFAULT_WRIKE_FOLDER_NAME

    try:
        resolved = _resolve_wrike_access_token()
        token = resolved.get("token")
        integration = resolved.get("integration")
        integration_id = resolved.get("integration_id")
        configured_folder_id = resolved.get("configured_folder_id") or ""

        if not token:
            return jsonify({"error": "Wrike token is not configured."}), 400

        folder = _resolve_wrike_folder(token, configured_folder_id, folder_name)
        all_items = _list_wrike_projects_for_folder(token, str(folder.get("id") or ""))
        paged = _paginate_wrike_items(all_items, page, page_size)

        return jsonify(
            {
                "folder": folder,
                "integration": {
                    "id": integration_id,
                    "display_name": integration.get("display_name") if integration else None,
                    "configured_folder_id": configured_folder_id or None,
                },
                "pagination": paged.get("pagination"),
                "items": paged.get("items"),
            }
        ), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/wrike/folders/<string:folder_id>/children")
@login_required
def wrike_folder_children_index(folder_id: str):
    page = max(1, request.args.get("page", default=1, type=int) or 1)
    page_size = request.args.get("page_size", default=10, type=int) or 10
    page_size = min(max(1, page_size), 100)
    safe_folder_id = (folder_id or "").strip()
    if not safe_folder_id:
        return jsonify({"error": "folder_id is required."}), 400

    try:
        resolved = _resolve_wrike_access_token()
        token = resolved.get("token")

        if not token:
            return jsonify({"error": "Wrike token is not configured."}), 400

        all_items = _list_wrike_projects_for_folder(token, safe_folder_id)
        paged = _paginate_wrike_items(all_items, page, page_size)

        return jsonify(
            {
                "folder_id": safe_folder_id,
                "pagination": paged.get("pagination"),
                "items": paged.get("items"),
            }
        ), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/wrike/folders/<string:folder_id>/tasks")
@login_required
def wrike_folder_tasks_index(folder_id: str):
    page = max(1, request.args.get("page", default=1, type=int) or 1)
    page_size = request.args.get("page_size", default=10, type=int) or 10
    page_size = min(max(1, page_size), 100)
    safe_folder_id = (folder_id or "").strip()
    if not safe_folder_id:
        return jsonify({"error": "folder_id is required."}), 400

    try:
        resolved = _resolve_wrike_access_token()
        token = resolved.get("token")

        if not token:
            return jsonify({"error": "Wrike token is not configured."}), 400

        all_items = _list_wrike_tasks_for_folder(token, safe_folder_id)
        paged = _paginate_wrike_items(all_items, page, page_size)

        return jsonify(
            {
                "folder_id": safe_folder_id,
                "pagination": paged.get("pagination"),
                "items": paged.get("items"),
            }
        ), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

@app.get("/api/health")
def health():
    return jsonify({
        "ok": True,
        "db_available": db is not None,
        "assistant_mode": "full" if handle_admin_query else "fallback",
        "backend_error": backend_error,
    }), 200


# ── Projects (read) ───────────────────────────────────────────────────────────

@app.get("/projects")
def projects_index():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_projects_api_list()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/projects")
def create_project():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    client_id = payload.get("client_id")
    client_name = (payload.get("client_name") or "").strip() or None
    project_type = (payload.get("type") or "").strip() or None
    stage = (payload.get("stage") or "").strip() or None
    engineering_lead_id = payload.get("engineering_lead_id")
    engineering_lead_name = (payload.get("engineering_lead_name") or "").strip() or None
    commercial_status = (payload.get("commercial_status") or "").strip() or None
    brief_context = (payload.get("brief_context") or "").strip() or None
    risks = (payload.get("risks") or "").strip() or None
    priority_rank = payload.get("priority_rank")
    due_date = (payload.get("due_date") or "").strip() or None
    repo_links = (payload.get("repo_links") or "").strip() or None
    staging_link = (payload.get("staging_link") or "").strip() or None
    prod_link = (payload.get("prod_link") or "").strip() or None

    if not name:
        return jsonify({"error": "name is required."}), 400

    if client_id is None and not client_name:
        return jsonify({"error": "client_id or client_name is required."}), 400

    if priority_rank in ("", None):
        priority_rank = None
    else:
        try:
            priority_rank = int(priority_rank)
        except Exception:
            return jsonify({"error": "priority_rank must be an integer."}), 400

    if due_date:
        try:
            date.fromisoformat(due_date)
        except ValueError:
            return jsonify({"error": "due_date must be in YYYY-MM-DD format."}), 400

    try:
        created = db.create_project_from_ui(
            name=name,
            client_id=int(client_id) if client_id is not None else None,
            client_name=client_name,
            project_type=project_type,
            stage=stage,
            engineering_lead_id=int(engineering_lead_id) if engineering_lead_id is not None else None,
            engineering_lead_name=engineering_lead_name,
            commercial_status=commercial_status,
            brief_context=brief_context,
            risks=risks,
            priority_rank=priority_rank,
            due_date=due_date,
            repo_links=repo_links,
            staging_link=staging_link,
            prod_link=prod_link,
        )
        return jsonify({"ok": True, "project": created.get("project")}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/projects/<int:project_id>")
def project_by_id(project_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        payload = db.get_project_by_id_full(project_id)
        if not payload:
            return jsonify({"error": "Project not found."}), 404
        return jsonify(payload), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/projects/<int:project_id>")
def update_project(project_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    project_type = (payload.get("type") or "").strip() or None
    stage = (payload.get("stage") or "").strip() or None
    commercial_status = (payload.get("commercial_status") or "").strip() or None
    risks = (payload.get("risks") or "").strip() or None
    priority_rank = payload.get("priority_rank")
    due_date = (payload.get("due_date") or "").strip() or None
    brief_context = (payload.get("brief_context") or "").strip() or None
    repo_links = (payload.get("repo_links") or "").strip() or None
    staging_link = (payload.get("staging_link") or "").strip() or None
    prod_link = (payload.get("prod_link") or "").strip() or None

    if not name:
        return jsonify({"error": "name is required."}), 400

    if priority_rank in ("", None):
        priority_rank = None
    else:
        try:
            priority_rank = int(priority_rank)
        except Exception:
            return jsonify({"error": "priority_rank must be an integer."}), 400

    if due_date:
        try:
            date.fromisoformat(due_date)
        except ValueError:
            return jsonify({"error": "due_date must be in YYYY-MM-DD format."}), 400

    try:
        updated = db.update_project_by_id(
            project_id=project_id,
            name=name,
            project_type=project_type,
            stage=stage,
            commercial_status=commercial_status,
            risks=risks,
            priority_rank=priority_rank,
            due_date=due_date,
            brief_context=brief_context,
            repo_links=repo_links,
            staging_link=staging_link,
            prod_link=prod_link,
        )
        return jsonify({"ok": True, "project": updated.get("project")}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/projects/<int:project_id>")
def delete_project(project_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.delete_project_by_id(project_id)
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/engineers")
def engineers_index():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_engineers_api_list()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/engineer-projects")
def add_engineer_project_link():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    engineer_id = payload.get("engineer_id")
    project_id = payload.get("project_id")

    if engineer_id is None or project_id is None:
        return jsonify({"error": "engineer_id and project_id are required."}), 400

    try:
        result = db.link_engineer_to_project(int(engineer_id), int(project_id))
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/engineer-projects")
def remove_engineer_project_link():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    engineer_id = payload.get("engineer_id")
    project_id = payload.get("project_id")

    if engineer_id is None or project_id is None:
        return jsonify({"error": "engineer_id and project_id are required."}), 400

    try:
        result = db.unlink_engineer_from_project(int(engineer_id), int(project_id))
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/projects/<int:project_id>/engineers")
def assign_project_engineer(project_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    engineer_id = payload.get("engineer_id")
    if engineer_id is None:
        return jsonify({"error": "engineer_id is required."}), 400

    try:
        result = db.assign_engineer_to_project(project_id=int(project_id), engineer_id=int(engineer_id))
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/projects/<int:project_id>/engineers/<int:engineer_id>")
def remove_project_engineer(project_id: int, engineer_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.remove_engineer_from_project(project_id=int(project_id), engineer_id=int(engineer_id))
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/engineers/<int:engineer_id>")
def engineer_by_id(engineer_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        payload = db.get_engineer_by_id_full(engineer_id)
        if not payload:
            return jsonify({"error": "Engineer not found."}), 404
        return jsonify(payload), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/engineers/<int:engineer_id>/work-in-progress")
def engineer_work_in_progress(engineer_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        payload = db.get_engineer_work_in_progress(engineer_id)
        issue_digest = _build_engineer_issue_digest(engineer_id)

        if issue_digest.get("counts", {}).get("total", 0) > 0:
            payload["recent_updates"] = issue_digest.get("recent_updates") or payload.get("recent_updates")
            payload["current_tasks"] = issue_digest.get("current_tasks") or payload.get("current_tasks")
            payload["blockers"] = issue_digest.get("blockers") or payload.get("blockers")
            payload["upcoming"] = issue_digest.get("upcoming_tasks") or payload.get("upcoming")

        payload["issue_digest"] = issue_digest
        return jsonify(payload), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/engineers/<int:engineer_id>/issue-digest")
def engineer_issue_digest(engineer_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        digest = _build_engineer_issue_digest(engineer_id)
        if digest.get("engineer") is None:
            return jsonify({"error": "Engineer not found."}), 404
        return jsonify(digest), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/engineers/<int:engineer_id>")
def update_engineer(engineer_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    email = (payload.get("email") or "").strip()
    role = (payload.get("role") or "").strip() or None
    phone_number = (payload.get("phone_number") or "").strip() or None

    if not name:
        return jsonify({"error": "name is required."}), 400
    if not email:
        return jsonify({"error": "email is required."}), 400

    try:
        updated = db.update_engineer_by_id(
            engineer_id=engineer_id,
            name=name,
            email=email,
            role=role,
            phone_number=phone_number,
        )
        return jsonify({"ok": True, "engineer": updated.get("engineer")}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/engineers/<int:engineer_id>")
def delete_engineer(engineer_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    reassign_engineer_id = payload.get("reassign_engineer_id")

    try:
        result = db.delete_engineer_safe(
            engineer_id=engineer_id,
            reassign_engineer_id=int(reassign_engineer_id) if reassign_engineer_id is not None else None,
        )
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/clients")
def clients_index():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_clients_api_list()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/clients/<int:client_id>")
def client_by_id(client_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        payload = db.get_client_by_id_full(client_id)
        if not payload:
            return jsonify({"error": "Client not found."}), 404
        return jsonify(payload), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/clients")
def create_client():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    industry = (payload.get("industry") or "").strip() or None
    contact_person = (payload.get("contact_person") or "").strip() or None
    contact_email = (payload.get("contact_email") or "").strip() or None

    if not name:
        return jsonify({"error": "name is required."}), 400

    try:
        created = db.create_client(
            name=name,
            industry=industry,
            contact_person=contact_person,
            contact_email=contact_email,
        )
        return jsonify({"ok": True, "client": created.get("client")}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/clients/<int:client_id>")
def update_client(client_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    industry = (payload.get("industry") or "").strip() or None
    contact_person = (payload.get("contact_person") or "").strip() or None
    contact_email = (payload.get("contact_email") or "").strip() or None

    if not name:
        return jsonify({"error": "name is required."}), 400

    try:
        updated = db.update_client_by_id(
            client_id=client_id,
            name=name,
            industry=industry,
            contact_person=contact_person,
            contact_email=contact_email,
        )
        return jsonify({"ok": True, "client": updated.get("client")}), 200
    except ValueError as exc:
        if str(exc) == "client_id not found":
            return jsonify({"error": "Client not found."}), 404
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/clients/<int:client_id>")
def delete_client(client_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.delete_client_by_id(client_id)
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        if str(exc) == "client_id not found":
            return jsonify({"error": "Client not found."}), 404
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/updates")
def create_update():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    engineer_id = payload.get("engineer_id")
    update_text = (payload.get("update_text") or "").strip()
    project_id = payload.get("project_id")
    update_date_raw = (payload.get("date") or "").strip()

    if not engineer_id:
        return jsonify({"error": "engineer_id is required."}), 400
    if not update_text:
        return jsonify({"error": "update_text is required."}), 400

    try:
        update_date = date.fromisoformat(update_date_raw) if update_date_raw else None
    except ValueError:
        return jsonify({"error": "date must be in YYYY-MM-DD format."}), 400

    try:
        saved = db.create_daily_update(
            engineer_id=int(engineer_id),
            update_text=update_text,
            project_id=int(project_id) if project_id is not None else None,
            update_date=update_date,
        )
        message = "Update saved successfully."
        if saved.get("auto_match_failed"):
            message = "Update saved. No project was matched — you can link one later."
        elif saved.get("requires_confirmation") and saved.get("matched_project"):
            message = f"Update saved. Matched project: {saved['matched_project']}. Please confirm this is correct."

        return jsonify({
            "ok": True,
            "message": message,
            "requires_confirmation": bool(saved.get("requires_confirmation")),
            "update": saved,
        }), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/updates")
def list_updates():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_daily_updates_all()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/reminders")
def reminders():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        items = db.get_proactive_reminders()
        return jsonify({"items": items}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/ai/query")
def ai_query():
    """Proxy to AI service deterministic orchestrator."""
    import requests
    payload = request.get_json(silent=True) or {}
    try:
        resp = requests.post(
            "http://127.0.0.1:8090/orchestrate",
            json={
                "question": payload.get("question", ""),
                "context": payload.get("context") or {},
            },
            timeout=30
        )
        return jsonify(resp.json()), resp.status_code
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/compliance-forms")
def compliance_forms():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_compliance_forms_api_list()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/compliance-forms")
def create_compliance_form():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    form_name = (payload.get("form_name") or "").strip()
    assigned_to_engineer_id = payload.get("assigned_to_engineer_id")
    due_date_raw = (payload.get("due_date") or "").strip()
    status = (payload.get("status") or "Pending").strip() or "Pending"
    project_id = payload.get("project_id")

    if not form_name:
        return jsonify({"error": "form_name is required."}), 400
    if assigned_to_engineer_id is None:
        return jsonify({"error": "assigned_to_engineer_id is required."}), 400
    if not due_date_raw:
        return jsonify({"error": "due_date is required."}), 400

    valid_status = {"Pending", "Submitted", "Overdue"}
    if status not in valid_status:
        return jsonify({"error": "status must be Pending, Submitted, or Overdue."}), 400

    try:
        due_date = date.fromisoformat(due_date_raw)
    except ValueError:
        return jsonify({"error": "due_date must be in YYYY-MM-DD format."}), 400

    try:
        created = db.create_compliance_form(
            form_name=form_name,
            assigned_to_engineer_id=int(assigned_to_engineer_id),
            due_date=due_date,
            status=status,
            project_id=int(project_id) if project_id is not None else None,
        )
        return jsonify({"ok": True, "form": created}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/compliance-forms/<int:form_id>")
def update_compliance_form(form_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    form_name = (payload.get("form_name") or "").strip()
    assigned_to_engineer_id = payload.get("assigned_to_engineer_id")
    due_date_raw = (payload.get("due_date") or "").strip()
    status = (payload.get("status") or "Pending").strip() or "Pending"
    project_id = payload.get("project_id")

    if not form_name:
        return jsonify({"error": "form_name is required."}), 400
    if assigned_to_engineer_id is None:
        return jsonify({"error": "assigned_to_engineer_id is required."}), 400
    if not due_date_raw:
        return jsonify({"error": "due_date is required."}), 400

    valid_status = {"Pending", "Submitted", "Overdue"}
    if status not in valid_status:
        return jsonify({"error": "status must be Pending, Submitted, or Overdue."}), 400

    try:
        due_date = date.fromisoformat(due_date_raw)
    except ValueError:
        return jsonify({"error": "due_date must be in YYYY-MM-DD format."}), 400

    try:
        result = db.update_compliance_form(
            form_id=form_id,
            form_name=form_name,
            assigned_to_engineer_id=int(assigned_to_engineer_id),
            due_date=due_date,
            status=status,
            project_id=int(project_id) if project_id is not None else None,
        )
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/compliance-forms/<int:form_id>")
def delete_compliance_form(form_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.delete_compliance_form(form_id)
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/emails")
def create_email():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    sender = (payload.get("sender") or "").strip()
    date_sent_raw = (payload.get("date_sent") or "").strip()
    subject = (payload.get("subject") or "").strip() or None
    message_body = (payload.get("message_body") or "").strip()
    related_project_id = payload.get("related_project_id")

    if not sender:
        return jsonify({"error": "sender is required."}), 400
    if not date_sent_raw:
        return jsonify({"error": "date_sent is required."}), 400
    if not message_body:
        return jsonify({"error": "message_body is required."}), 400

    try:
        date_sent = datetime.fromisoformat(date_sent_raw)
    except ValueError:
        return jsonify({"error": "date_sent must be ISO datetime format, e.g. 2026-04-10T09:30:00."}), 400

    try:
        created = db.create_email_entry(
            sender=sender,
            date_sent=date_sent,
            subject=subject,
            message_body=message_body,
            related_project_id=int(related_project_id) if related_project_id is not None else None,
        )
        return jsonify({"ok": True, "email": created}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/emails")
def list_emails():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_emails_api_list()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/emails/<int:email_id>")
def update_email(email_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    sender = (payload.get("sender") or "").strip()
    date_sent_raw = (payload.get("date_sent") or "").strip()
    subject = (payload.get("subject") or "").strip() or None
    message_body = (payload.get("message_body") or "").strip()
    related_project_id = payload.get("related_project_id")

    if not sender:
        return jsonify({"error": "sender is required."}), 400
    if not date_sent_raw:
        return jsonify({"error": "date_sent is required."}), 400
    if not message_body:
        return jsonify({"error": "message_body is required."}), 400

    try:
        date_sent = datetime.fromisoformat(date_sent_raw)
    except ValueError:
        return jsonify({"error": "date_sent must be ISO datetime format, e.g. 2026-04-10T09:30:00."}), 400

    try:
        updated = db.update_email_entry(
            email_id=email_id,
            sender=sender,
            date_sent=date_sent,
            subject=subject,
            message_body=message_body,
            related_project_id=int(related_project_id) if related_project_id is not None else None,
        )
        return jsonify({"ok": True, "email": updated}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/emails/<int:email_id>")
def delete_email(email_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.delete_email_entry(email_id)
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/documents")
def create_document():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    title = (payload.get("title") or "").strip()
    content = (payload.get("content") or "").strip()
    category = (payload.get("category") or "").strip() or None

    if not title:
        return jsonify({"error": "title is required."}), 400
    if not content:
        return jsonify({"error": "content is required."}), 400

    try:
        created = db.create_document_entry(title=title, content=content, category=category)
        return jsonify({"ok": True, "document": created}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/documents")
def list_documents():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_documents_api_list()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/documents/search")
def search_documents():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    query = (request.args.get("q") or "").strip()
    limit_raw = (request.args.get("limit") or "10").strip()
    try:
        limit = int(limit_raw)
    except ValueError:
        return jsonify({"error": "limit must be an integer."}), 400

    if not query:
        return jsonify({"error": "q is required."}), 400

    if limit < 1 or limit > 50:
        return jsonify({"error": "limit must be between 1 and 50."}), 400

    try:
        items = db.search_documents_api_list(query=query, limit=limit)
        return jsonify({"items": items, "query": query, "count": len(items)}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/documents/<int:document_id>")
def get_document(document_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        doc = db.get_document_by_id(document_id)
        if not doc:
            return jsonify({"error": "Document not found."}), 404
        return jsonify(doc), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/documents/<int:document_id>")
def update_document(document_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    title = (payload.get("title") or "").strip()
    content = (payload.get("content") or "").strip()
    category = (payload.get("category") or "").strip() or None

    if not title:
        return jsonify({"error": "title is required."}), 400
    if not content:
        return jsonify({"error": "content is required."}), 400

    try:
        updated = db.update_document_by_id(document_id, title=title, content=content, category=category)
        return jsonify({"ok": True, "document": updated}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/documents/<int:document_id>")
def delete_document(document_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.delete_document_by_id(document_id)
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/stakeholders")
def list_stakeholders():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_stakeholders_api_list()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/stakeholders/<int:stakeholder_id>")
def get_stakeholder(stakeholder_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        payload = db.get_stakeholder_by_id_full(stakeholder_id)
        if not payload:
            return jsonify({"error": "Stakeholder not found."}), 404
        return jsonify(payload), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/stakeholders")
def create_stakeholder():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    email = (payload.get("email") or "").strip() or None
    role = (payload.get("role") or "").strip() or None
    stakeholder_type = (payload.get("type") or "").strip().lower() or None
    organisation = (payload.get("organisation") or "").strip() or None

    if not name:
        return jsonify({"error": "name is required."}), 400
    if stakeholder_type not in {"internal", "external"}:
        return jsonify({"error": "type must be internal or external."}), 400

    try:
        created = db.create_stakeholder_entry(
            name=name,
            email=email,
            role=role,
            stakeholder_type=stakeholder_type,
            organisation=organisation,
        )
        return jsonify({"ok": True, "stakeholder": created}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.put("/stakeholders/<int:stakeholder_id>")
def update_stakeholder(stakeholder_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    email = (payload.get("email") or "").strip() or None
    role = (payload.get("role") or "").strip() or None
    stakeholder_type = (payload.get("type") or "").strip().lower() or None
    organisation = (payload.get("organisation") or "").strip() or None

    if not name:
        return jsonify({"error": "name is required."}), 400
    if stakeholder_type not in {"internal", "external"}:
        return jsonify({"error": "type must be internal or external."}), 400

    try:
        updated = db.update_stakeholder_by_id(
            stakeholder_id=stakeholder_id,
            name=name,
            email=email,
            role=role,
            stakeholder_type=stakeholder_type,
            organisation=organisation,
        )
        return jsonify({"ok": True, "stakeholder": updated}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/stakeholders/<int:stakeholder_id>")
def delete_stakeholder(stakeholder_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.delete_stakeholder_by_id(stakeholder_id)
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/stakeholders/<int:stakeholder_id>/projects")
def link_stakeholder_project(stakeholder_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    project_id = payload.get("project_id")
    link_role = (payload.get("link_role") or "").strip() or None

    if project_id is None:
        return jsonify({"error": "project_id is required."}), 400

    try:
        result = db.link_stakeholder_to_project(
            stakeholder_id=stakeholder_id,
            project_id=int(project_id),
            link_role=link_role,
        )
        return jsonify({"ok": True, "project_link": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.delete("/stakeholders/<int:stakeholder_id>/projects/<int:project_id>")
def unlink_stakeholder_project(stakeholder_id: int, project_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        result = db.unlink_stakeholder_from_project(stakeholder_id=stakeholder_id, project_id=project_id)
        return jsonify({"ok": True, "result": result}), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

@app.get("/api/projects")
def projects():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_all_projects()}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.get("/api/project-details")
def project_details():
    project_name = (request.args.get("project") or "").strip()
    if not project_name:
        return jsonify({"error": "project is required."}), 400
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify(db.get_project_details(project_name)), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/api/project-details")
def save_project_details():
    payload = request.get_json(silent=True) or {}

    project = (payload.get("project") or "").strip()
    source = (payload.get("source") or "").strip()
    details = (payload.get("details") or "").strip()

    company = (payload.get("company") or "").strip()
    engineering_lead = (payload.get("engineering_lead") or "").strip()
    stakeholders = payload.get("stakeholders") or []
    engineers = payload.get("engineers") or []

    if not project or not source or not details:
        return jsonify({"error": "project, source, and details are required."}), 400

    if not isinstance(stakeholders, list) or not isinstance(engineers, list):
        return jsonify({"error": "stakeholders and engineers must be arrays."}), 400

    valid_sources = {"teams", "email", "call", "project_tracking", "admin_note"}
    if source not in valid_sources:
        return jsonify({"error": f"source must be one of: {', '.join(sorted(valid_sources))}"}), 400

    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    try:
        result = db.save_project_details(
            project_name=project,
            source=source,
            details=details,
            company=company or None,
            engineering_lead=engineering_lead or None,
            stakeholder_refs=stakeholders,
            engineer_refs=engineers,
        )
        return jsonify({"ok": True, "project": project, "result": result}), 201
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ── Updates (read) ────────────────────────────────────────────────────────────

@app.get("/api/updates")
def updates():
    days = max(1, min(request.args.get("days", default=7, type=int), 30))
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        return jsonify({"items": db.get_recent_updates(days), "days": days}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ── Content posts (write) ─────────────────────────────────────────────────────

@app.post("/api/content")
def post_content():
    """
    Save a titled, project-linked content entry (email, note, brief, etc.).

    Body (JSON):
        title       — required, short label for the entry
        project     — required, project name to link it to
        content     — required, the body text
        source      — optional: client_email | client_request | admin_note | internal_note
                      defaults to admin_note
    """
    payload = request.get_json(silent=True) or {}

    title = (payload.get("title") or "").strip()
    project = (payload.get("project") or "").strip()
    content = (payload.get("content") or "").strip()
    source = (payload.get("source") or "admin_note").strip()

    if not title or not project or not content:
        return jsonify({"error": "title, project, and content are all required."}), 400

    valid_sources = {"client_email", "client_request", "admin_note", "internal_note"}
    if source not in valid_sources:
        source = "admin_note"

    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    try:
        full_content = f"[{title}]\n{content}"
        db.save_admin_update(
            project_name=project,
            content=full_content,
            source=source,
        )
        return jsonify({"ok": True, "project": project, "title": title}), 201
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ── Chat ──────────────────────────────────────────────────────────────────────

@app.post("/api/chat")
def chat():
    """Proxy to AI service orchestrator with backwards-compatible reply field."""
    import requests
    payload = request.get_json(silent=True) or {}
    message = (payload.get("message") or "").strip()
    
    if not message:
        return jsonify({"error": "message is required"}), 400
    
    try:
        resp = requests.post(
            "http://127.0.0.1:8090/orchestrate",
            json={"question": message, "context": payload.get("context") or {}},
            timeout=30
        )
        response_payload = resp.json()
        if isinstance(response_payload, dict) and "reply" not in response_payload:
            response_payload["reply"] = response_payload.get("answer") or "No response."
        return jsonify(response_payload), resp.status_code
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500



# ── Weekly Report ─────────────────────────────────────────────────────────────

@app.get("/reports/weekly")
def get_weekly_report():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    client_name = (request.args.get("client") or "").strip() or None
    from_date_raw = (request.args.get("from_date") or "").strip()
    to_date_raw = (request.args.get("to_date") or "").strip()

    try:
        to_date_value = date.fromisoformat(to_date_raw) if to_date_raw else date.today()
    except ValueError:
        return jsonify({"error": "to_date must be in YYYY-MM-DD format."}), 400

    try:
        from_date_value = date.fromisoformat(from_date_raw) if from_date_raw else (to_date_value - timedelta(days=7))
    except ValueError:
        return jsonify({"error": "from_date must be in YYYY-MM-DD format."}), 400

    if from_date_value > to_date_value:
        return jsonify({"error": "from_date must be on or before to_date."}), 400

    try:
        report = db.get_weekly_report(
            from_date=from_date_value,
            to_date=to_date_value,
            client_name=client_name,
        )
        return jsonify(report), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

@app.post("/reports/weekly")
def generate_weekly_report():
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    stakeholder_id = payload.get("stakeholder_id")
    stakeholder_name = (payload.get("stakeholder_name") or "").strip()
    organisation = (payload.get("organisation") or "").strip()

    if stakeholder_id is None and not stakeholder_name and not organisation:
        return jsonify({"error": "Provide stakeholder_id or stakeholder_name/organisation."}), 400

    try:
        matches = _resolve_weekly_report_targets(
            stakeholder_id=stakeholder_id,
            stakeholder_name=stakeholder_name,
            organisation=organisation,
        )

        if not matches:
            return jsonify({"error": "Stakeholder not found."}), 404

        if len(matches) > 1:
            return jsonify({
                "error": "Multiple stakeholders matched. Please narrow by name or organisation.",
                "candidates": [
                    {
                        "id": s.get("id"),
                        "name": s.get("name"),
                        "organisation": s.get("organisation"),
                    }
                    for s in matches[:6]
                ],
            }), 409

        stakeholder = matches[0]
        context = _build_weekly_report_context(int(stakeholder.get("id")))
        if not context:
            return jsonify({"error": "Could not build report context for stakeholder."}), 404

        context["stakeholder_id"] = int(stakeholder.get("id"))

        report_text = _fallback_weekly_report_text(context)
        answer_source = "pattern_fallback"
        try:
            azure_text = asyncio.run(_generate_weekly_report_text(context))
            if azure_text:
                report_text = azure_text
                answer_source = "azure_openai"
        except Exception:
            pass

        return jsonify(
            {
                "report_text": report_text,
                "stakeholder": context.get("stakeholder", {}),
                "projects_covered": [p.get("project_name") for p in context.get("projects", [])],
                "summary": context.get("summary", {}),
                "generated_at": context.get("generated_at"),
                "answer_source": answer_source,
            }
        ), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

@app.get("/stakeholders/<int:stakeholder_id>/weekly-report")
def stakeholder_weekly_report(stakeholder_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        report = db.get_stakeholder_weekly_report(stakeholder_id)
        if report is None:
            return jsonify({"error": "Stakeholder not found."}), 404
        return jsonify(report), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/stakeholders/<int:stakeholder_id>/report")
def stakeholder_generated_report(stakeholder_id: int):
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503
    try:
        report = db.get_stakeholder_generated_report(stakeholder_id)
        if report is None:
            return jsonify({"error": "Stakeholder not found."}), 404
        return jsonify(report), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
