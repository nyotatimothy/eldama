import re
from datetime import date, datetime
from typing import Dict, List, Optional

from shared import db


SYSTEM_CONTEXT = (
    "You are a Tech COE compliance assistant. "
    "Always use real compliance, form, blocker, and project update data and provide specific, data-backed answers. "
    "Never return generic responses."
)


def _norm(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _serialize_value(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _serialize_dict(item: Dict) -> Dict:
    return {k: _serialize_value(v) for k, v in (item or {}).items()}


def _confidence(found: bool, exact: bool = True) -> str:
    if found and exact:
        return "high"
    if found:
        return "medium"
    return "low"


def _parse_date_scope(question: str) -> str:
    """Extract date scope from question. Returns: 'today', 'this_week', 'next_3_days', or 'default'."""
    qn = _norm(question)
    if "today" in qn or "standup" in qn:
        return "today"
    if "this week" in qn or "this_week" in qn or "past week" in qn:
        return "this_week"
    if (
        "next 3 days" in qn
        or "next three days" in qn
        or "next3" in qn
        or ("upcoming" in qn and "deadline" in qn)
        or ("next" in qn and "deadline" in qn)
    ):
        return "next_3_days"
    return "default"


def _extract_routed_question(question: str) -> str:
    marker = "[ROUTED QUESTION - KEEP AS PRIMARY TASK]"
    idx = (question or "").find(marker)
    if idx != -1:
        return (question[idx + len(marker):] or "").strip()
    return question


def _shape_form_record(form: Dict, item_type: str) -> Dict:
    return {
        "type": item_type,
        "form_id": form.get("id"),
        "form_name": form.get("form_name"),
        "engineer_id": form.get("engineer_id"),
        "engineer_name": form.get("assigned_engineer"),
        "due_date": form.get("due_date"),
        "status": form.get("status"),
        "project_id": form.get("project_id"),
        "project_name": form.get("project_name"),
    }


def _shape_reminder_forms(reminders: List[Dict], forms_api: List[Dict], reminder_type: str, item_type: str) -> List[Dict]:
    forms_by_id = {form.get("id"): form for form in forms_api if form.get("id") is not None}
    data = []
    seen_form_ids = set()

    for reminder in reminders:
        if reminder.get("type") != reminder_type:
            continue
        form_id = reminder.get("form_id")
        form = forms_by_id.get(form_id)
        if form and form_id not in seen_form_ids:
            data.append(_shape_form_record(form, item_type))
            seen_form_ids.add(form_id)
            continue

        data.append(
            {
                "type": item_type,
                "form_id": form_id,
                "form_name": reminder.get("message"),
                "engineer_id": reminder.get("engineer_id"),
                "project_id": reminder.get("project_id"),
                "severity": reminder.get("severity"),
                "message": reminder.get("message"),
            }
        )

    return [_serialize_dict(item) for item in data]


def _handle_overdue_forms(reminders: List[Dict], forms_api: List[Dict]) -> Dict:
    data = _shape_reminder_forms(reminders, forms_api, "overdue_form", "overdue_form")
    if not data:
        overdue_forms = [
            _serialize_dict(_shape_form_record(form, "overdue_form"))
            for form in forms_api
            if (form.get("status") or "").lower() == "overdue"
        ]
        data = overdue_forms

    if not data:
        return {
            "answer": "I found no overdue compliance forms.",
            "data": [],
            "confidence": "medium",
        }

    names = ", ".join(item.get("form_name") for item in data[:5] if item.get("form_name"))
    return {
        "answer": f"I found {len(data)} overdue compliance form(s): {names}.",
        "data": data,
        "confidence": _confidence(True, exact=True),
    }


def _handle_upcoming_forms(question: str, reminders: List[Dict], forms_api: List[Dict]) -> Dict:
    scope = _parse_date_scope(question)

    if scope == "next_3_days":
        standup = db.get_standup_data()
        upcoming_deadlines = standup.get("upcoming_deadlines") or []
        data = [
            _serialize_dict(
                {
                    "type": "upcoming_form",
                    "form_id": item.get("form_id"),
                    "form_name": item.get("form_name"),
                    "due_date": item.get("due_date"),
                    "days_until_due": item.get("days_until_due"),
                    "engineer_id": item.get("engineer_id"),
                    "engineer_name": item.get("engineer_name"),
                    "project_name": item.get("project_name"),
                    "window": "next_3_days",
                }
            )
            for item in upcoming_deadlines
        ]
        if not data:
            return {
                "answer": "I found no compliance forms due in the next 3 days.",
                "data": [],
                "confidence": "medium",
            }
        names = ", ".join(item.get("form_name") for item in data if item.get("form_name"))
        return {
            "answer": f"I found {len(data)} compliance form(s) due in the next 3 days: {names}.",
            "data": data,
            "confidence": _confidence(True, exact=True),
        }

    data = _shape_reminder_forms(reminders, forms_api, "upcoming_form", "upcoming_form")

    if not data:
        pending_forms = [
            _serialize_dict(_shape_form_record(form, "upcoming_form"))
            for form in forms_api
            if (form.get("status") or "").lower() == "pending"
        ]
        data = pending_forms

    if not data:
        return {
            "answer": "I found no compliance forms due soon.",
            "data": [],
            "confidence": "medium",
        }

    names = ", ".join(item.get("form_name") for item in data[:5] if item.get("form_name"))
    return {
        "answer": f"I found {len(data)} compliance form(s) due soon: {names}.",
        "data": data,
        "confidence": _confidence(True, exact=True),
    }


def _handle_stale_projects(reminders: List[Dict]) -> Dict:
    data = []
    for reminder in reminders:
        if reminder.get("type") != "stale_project":
            continue
        data.append(
            {
                "type": "stale_project",
                "project_id": reminder.get("project_id"),
                "client_id": reminder.get("client_id"),
                "last_update_date": reminder.get("last_update_date"),
                "severity": reminder.get("severity"),
                "message": reminder.get("message"),
            }
        )

    if not data:
        return {
            "answer": "I found no stale projects. All tracked active-stage projects have recent updates.",
            "data": [],
            "confidence": "high",
        }

    messages = "; ".join(item.get("message") for item in data[:3] if item.get("message"))
    return {
        "answer": f"I found {len(data)} stale project(s) with missing recent updates. {messages}",
        "data": [_serialize_dict(item) for item in data],
        "confidence": _confidence(True, exact=True),
    }


def _handle_missing_updates(question: str) -> Dict:
    scope = _parse_date_scope(question)

    if scope == "today":
        standup = db.get_standup_data() or {}
        if not isinstance(standup, dict):
            standup = {}

        if "not_updated" not in standup:
            return {
                "answer": "I could not verify today's missing updates because standup data is unavailable right now.",
                "data": [],
                "confidence": "medium",
            }

        not_updated = standup.get("not_updated") or []
        data = [
            _serialize_dict(
                {
                    "type": "missing_update",
                    "engineer_id": item.get("engineer_id"),
                    "engineer_name": item.get("engineer_name"),
                    "window": "today",
                }
            )
            for item in not_updated
        ]
        if not data:
            return {
                "answer": "Everyone has submitted an update today.",
                "data": [],
                "confidence": "high",
            }
        names = ", ".join(item.get("engineer_name") for item in data if item.get("engineer_name"))
        return {
            "answer": f"I found {len(data)} engineer(s) who have not submitted an update today: {names}.",
            "data": data,
            "confidence": _confidence(True, exact=True),
        }

    days_window = 7 if scope == "this_week" else 7
    missing = db.get_engineers_without_update(days_window)
    window_label = "this week" if scope == "this_week" else "the last 7 days"
    data = [
        _serialize_dict(
            {
                "type": "missing_update",
                "engineer_name": item.get("name"),
                "email": item.get("email"),
                "window": scope,
            }
        )
        for item in missing
    ]

    if not data:
        return {
            "answer": f"I found no engineers missing updates {window_label}.",
            "data": [],
            "confidence": "high",
        }

    names = ", ".join(item.get("engineer_name") for item in data if item.get("engineer_name"))
    return {
        "answer": f"I found {len(data)} engineer(s) who have not submitted updates {window_label}: {names}.",
        "data": data,
        "confidence": _confidence(True, exact=True),
    }


def _handle_blockers(question: str) -> Dict:
    scope = _parse_date_scope(question)

    if scope == "today":
        standup = db.get_standup_data() or {}
        if not isinstance(standup, dict):
            standup = {}
        blockers = standup.get("blockers") or []
        data = [
            _serialize_dict(
                {
                    "type": "blocker",
                    "engineer_id": item.get("engineer_id"),
                    "engineer_name": item.get("engineer_name"),
                    "project_id": item.get("project_id"),
                    "project_name": item.get("project_name"),
                    "blocker_text": item.get("update_text"),
                    "window": "today",
                }
            )
            for item in blockers
        ]
        if not data:
            return {
                "answer": "I found no blockers in today's updates.",
                "data": [],
                "confidence": "high",
            }
        names = ", ".join(item.get("engineer_name") for item in data if item.get("engineer_name"))
        return {
            "answer": f"I found {len(data)} blocker item(s) in today's updates from: {names}.",
            "data": data,
            "confidence": _confidence(True, exact=True),
        }

    window_label = "this week" if scope == "this_week" else "the last 7 days"
    blockers = db.get_blocked_engineers()
    data = [
        _serialize_dict(
            {
                "type": "blocker",
                "engineer_name": item.get("name"),
                "email": item.get("email"),
                "blockers": item.get("blockers"),
                "window": scope,
            }
        )
        for item in blockers
    ]

    if not data:
        return {
            "answer": f"I found no engineers with blockers {window_label}.",
            "data": [],
            "confidence": "high",
        }

    names = ", ".join(item.get("engineer_name") for item in data if item.get("engineer_name"))
    return {
        "answer": f"I found {len(data)} engineer(s) with blockers {window_label}: {names}.",
        "data": data,
        "confidence": _confidence(True, exact=True),
    }


def _handle_compliance_summary(reminders: List[Dict], forms_api: List[Dict]) -> Dict:
    overdue_forms = [item for item in reminders if item.get("type") == "overdue_form"]
    upcoming_forms = [item for item in reminders if item.get("type") == "upcoming_form"]
    stale_projects = [item for item in reminders if item.get("type") == "stale_project"]
    missing_updates = db.get_engineers_without_update(7)
    blockers = db.get_blocked_engineers()

    submitted_count = sum(1 for form in forms_api if (form.get("status") or "").lower() == "submitted")
    overdue_count = sum(1 for form in forms_api if (form.get("status") or "").lower() == "overdue")
    pending_count = sum(1 for form in forms_api if (form.get("status") or "").lower() == "pending")

    summary = {
        "type": "compliance_summary",
        "total_forms": len(forms_api),
        "submitted_forms": submitted_count,
        "overdue_forms": max(len(overdue_forms), overdue_count),
        "pending_forms": pending_count,
        "due_soon_forms": len(upcoming_forms),
        "stale_projects": len(stale_projects),
        "engineers_missing_updates": len(missing_updates),
        "engineers_with_blockers": len(blockers),
        "top_overdue_forms": _shape_reminder_forms(reminders, forms_api, "overdue_form", "overdue_form")[:5],
        "top_upcoming_forms": _shape_reminder_forms(reminders, forms_api, "upcoming_form", "upcoming_form")[:5],
        "top_stale_projects": [
            _serialize_dict(
                {
                    "type": "stale_project",
                    "project_id": item.get("project_id"),
                    "last_update_date": item.get("last_update_date"),
                    "message": item.get("message"),
                }
            )
            for item in stale_projects[:5]
        ],
        "missing_update_engineers": [
            _serialize_dict({"engineer_name": item.get("name"), "email": item.get("email")})
            for item in missing_updates[:5]
        ],
        "blocker_engineers": [
            _serialize_dict({"engineer_name": item.get("name"), "email": item.get("email"), "blockers": item.get("blockers")})
            for item in blockers[:5]
        ],
    }

    answer = (
        f"Compliance summary: {summary['overdue_forms']} overdue form(s), {summary['due_soon_forms']} form(s) due soon, "
        f"{summary['stale_projects']} stale project(s), {summary['engineers_missing_updates']} engineer(s) missing updates, "
        f"and {summary['engineers_with_blockers']} engineer(s) with blockers."
    )

    return {
        "answer": answer,
        "data": [_serialize_dict(summary)],
        "confidence": _confidence(True, exact=True),
    }


def compliance_agent(question: str, context: Optional[Dict] = None) -> Dict:
    _ = context or {}

    try:
        raw_question = _extract_routed_question(question)
        qn = _norm(raw_question)
        reminders = db.get_proactive_reminders()
        forms_api = db.get_compliance_forms_api_list()

        if "overdue" in qn and ("form" in qn or "compliance" in qn):
            return _handle_overdue_forms(reminders, forms_api)

        if "due soon" in qn or "upcoming deadline" in qn or ("form" in qn and "due" in qn) or ("deadline" in qn and "soon" in qn):
            return _handle_upcoming_forms(raw_question, reminders, forms_api)

        if "no recent updates" in qn or "stale project" in qn or ("project" in qn and "recent updates" in qn):
            return _handle_stale_projects(reminders)

        if "not submitted updates" in qn or "who has not updated" in qn or "without update" in qn or "did not submit updates" in qn or "not submitted update" in qn:
            return _handle_missing_updates(raw_question)

        if "blocker" in qn or "blocked" in qn:
            return _handle_blockers(raw_question)

        if "next 3 days" in qn or ("deadline" in qn and "next" in qn):
            return _handle_upcoming_forms(raw_question, reminders, forms_api)

        if "compliance summary" in qn or "compliance overview" in qn or "audit summary" in qn or ("status" in qn and "compliance" in qn):
            return _handle_compliance_summary(reminders, forms_api)

        if "compliance" in qn:
            return _handle_compliance_summary(reminders, forms_api)

        return {
            "answer": (
                "I could not map this question to a compliance-agent intent. "
                "Try asking about overdue forms, forms due soon, stale projects, missing updates, blockers, or a compliance summary."
            ),
            "data": [],
            "confidence": "low",
        }
    except Exception as exc:
        return {
            "answer": f"Compliance lookup failed: {str(exc)}",
            "data": [],
            "confidence": "low",
        }
