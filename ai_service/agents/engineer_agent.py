import re
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from shared import db


SYSTEM_CONTEXT = (
    "You are a Tech COE engineering operations assistant. "
    "Always use real engineer and project data and provide specific, data-backed answers. "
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


def _longest_name_match(question: str, names: List[str]) -> Optional[str]:
    qn = _norm(question)
    best = None
    best_len = 0
    for name in names:
        normalized = _norm(name)
        if not normalized:
            continue
        if normalized in qn and len(normalized) > best_len:
            best = name
            best_len = len(normalized)
    return best


def _extract_after_phrase(question: str, pattern: str) -> Optional[str]:
    match = re.search(pattern, question, flags=re.IGNORECASE)
    if not match:
        return None
    raw = (match.group(1) or "").strip()
    raw = re.sub(r"\?$", "", raw).strip()
    return raw or None


def _find_engineer(question: str, all_engineers: List[Dict]) -> Optional[Dict]:
    names = [e.get("name") for e in all_engineers if e.get("name")]

    for pattern in [
        r"what\s+is\s+(.+?)\s+working\s+on",
        r"what\s+has\s+(.+?)\s+done\s+this\s+week",
        r"does\s+(.+?)\s+have\s+any\s+blockers",
    ]:
        extracted = _extract_after_phrase(question, pattern)
        if extracted:
            exact = _longest_name_match(extracted, names)
            if exact:
                target = _norm(exact)
                for engineer in all_engineers:
                    if _norm(engineer.get("name") or "") == target:
                        return engineer
            candidate = _norm(extracted)
            for engineer in all_engineers:
                engineer_name = _norm(engineer.get("name") or "")
                if candidate and (candidate == engineer_name or candidate in engineer_name or engineer_name in candidate):
                    return engineer

    best = None
    best_len = 0
    qn = _norm(question)
    for engineer in all_engineers:
        engineer_name = _norm(engineer.get("name") or "")
        if engineer_name and engineer_name in qn and len(engineer_name) > best_len:
            best = engineer
            best_len = len(engineer_name)
    return best


def _find_project_name(question: str, catalog_projects: List[Dict]) -> Optional[str]:
    names = [p.get("name") for p in catalog_projects if p.get("name")]

    for pattern in [
        r"who\s+is\s+working\s+on\s+(.+?)\s*$",
        r"engineering\s+lead\s+on\s+(.+?)\s*$",
        r"engineering\s+lead\s+for\s+(.+?)\s*$",
    ]:
        extracted = _extract_after_phrase(question, pattern)
        if extracted:
            exact = _longest_name_match(extracted, names)
            if exact:
                return exact
            return extracted

    return _longest_name_match(question, names)


def _resolve_project(question: str, catalog_projects: List[Dict]) -> Optional[Dict]:
    names_by_norm = {
        _norm(project.get("name") or ""): project
        for project in catalog_projects
        if project.get("name")
    }

    extracted = _find_project_name(question, catalog_projects)
    if extracted:
        extracted_norm = _norm(extracted)
        if extracted_norm in names_by_norm:
            return {"project": names_by_norm[extracted_norm], "exact": True}

        phrase_matches = []
        for project in catalog_projects:
            project_name = project.get("name") or ""
            project_name_norm = _norm(project_name)
            if extracted_norm and (extracted_norm in project_name_norm or project_name_norm in extracted_norm):
                phrase_matches.append((abs(len(project_name_norm) - len(extracted_norm)), project))
        if phrase_matches:
            phrase_matches.sort(key=lambda item: item[0])
            return {"project": phrase_matches[0][1], "exact": False}

    search_text = extracted or question
    query_tokens = {token for token in _norm(search_text).split() if len(token) >= 2}
    best_project = None
    best_score = 0
    for project in catalog_projects:
        project_name = project.get("name") or ""
        name_tokens = {token for token in _norm(project_name).split() if len(token) >= 2}
        overlap = len(query_tokens & name_tokens)
        if overlap > best_score:
            best_score = overlap
            best_project = project

    if best_project and best_score >= 1:
        return {"project": best_project, "exact": False}

    return None


def _parse_timestamp(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _filter_recent_updates(updates: List[Dict], days: int) -> List[Dict]:
    cutoff = datetime.utcnow() - timedelta(days=days)
    recent = []
    for update in updates:
        update_dt = _parse_timestamp(update.get("update_date") or update.get("created_at"))
        if update_dt and update_dt >= cutoff:
            recent.append(update)
    return recent


def _dedupe_updates(updates: List[Dict]) -> List[Dict]:
    seen = set()
    deduped = []
    for update in updates:
        key = (
            update.get("project_id") or update.get("project_name"),
            _serialize_value(update.get("update_date") or update.get("created_at")),
            (update.get("update_text") or "").strip(),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(update)
    return deduped


def _resolve_lead_contact(lead_name: str, engineers_api: List[Dict]) -> Dict:
    if not lead_name:
        return {}

    lead_norm = _norm(lead_name)
    for engineer in engineers_api:
        engineer_name = _norm(engineer.get("name") or "")
        if engineer_name == lead_norm:
            return engineer

    for engineer in engineers_api:
        engineer_name = _norm(engineer.get("name") or "")
        if lead_norm and (lead_norm in engineer_name or engineer_name in lead_norm):
            return engineer

    return {}


def _split_lead_names(lead_name: str) -> List[str]:
    parts = [part.strip() for part in re.split(r"[/:]", lead_name or "")]
    return [part for part in parts if part]


def _project_name_list(projects: List[Dict]) -> List[str]:
    return [project.get("project_name") for project in projects if project.get("project_name")]


def _handle_engineer_profile(question: str, all_engineers: List[Dict]) -> Dict:
    engineer = _find_engineer(question, all_engineers)
    if not engineer:
        return {
            "answer": "I could not identify the engineer in your question.",
            "data": [],
            "confidence": "low",
        }

    full = db.get_engineer_by_id_full(int(engineer.get("id")))
    work = db.get_engineer_work_in_progress(int(engineer.get("id")))

    if not full:
        return {
            "answer": f"I found {engineer.get('name')}, but I could not load the detailed engineer record.",
            "data": [],
            "confidence": "medium",
        }

    engineer_record = full.get("engineer") or {}
    projects = full.get("projects") or []
    recent_updates = _dedupe_updates(work.get("recent_updates") or [])
    blockers = work.get("blockers") or []
    project_names = _project_name_list(projects)

    update_lines = [
        f"{update.get('project_name') or 'Internal / unlinked task'}: {update.get('update_text')}"
        for update in recent_updates[:3]
        if update.get("update_text")
    ]
    blocker_lines = [
        f"{blocker.get('project_name') or 'Unknown project'}: {blocker.get('update_text') or 'Blocker reported'}"
        for blocker in blockers[:5]
    ]

    data = [
        {
            "type": "engineer_profile",
            "engineer_id": engineer_record.get("id") or engineer.get("id"),
            "engineer_name": engineer_record.get("name") or engineer.get("name"),
            "email": engineer_record.get("email") or engineer.get("email"),
            "role": engineer_record.get("role") or engineer.get("role"),
            "project_count": len(project_names),
            "projects": project_names,
            "recent_updates": update_lines,
            "blockers": blocker_lines,
        }
    ]

    update_summary = "; ".join(update_lines) or "No recent updates logged."

    answer = (
        f"{engineer_record.get('name')} is currently assigned to {len(projects)} project(s): "
        f"{', '.join(project_names) if project_names else 'None'}. "
        f"Latest work: {update_summary}"
    )

    return {
        "answer": answer,
        "data": data,
        "confidence": _confidence(True, exact=True),
    }


def _handle_engineers_on_project(question: str, catalog: Dict) -> Dict:
    resolved = _resolve_project(question, catalog.get("projects", []))
    if not resolved:
        return {
            "answer": "I could not identify the project in your question.",
            "data": [],
            "confidence": "low",
        }

    project_lookup = resolved.get("project") or {}
    full = db.get_project_by_id_full(int(project_lookup.get("id")))
    if not full:
        return {
            "answer": f"I found '{project_lookup.get('name')}', but its detailed project record is unavailable.",
            "data": [],
            "confidence": "medium",
        }

    project = full.get("project") or {}
    engineers = full.get("engineers") or []
    data = [
        {
            "project_id": project.get("id"),
            "project_name": project.get("name"),
            "engineer_id": engineer.get("id"),
            "engineer_name": engineer.get("name"),
            "email": engineer.get("email"),
            "role": engineer.get("role"),
        }
        for engineer in engineers
    ]

    if not data:
        return {
            "answer": f"{project.get('name')} has no assigned engineers in the current record.",
            "data": [],
            "confidence": "medium",
        }

    names = ", ".join(item.get("engineer_name") for item in data if item.get("engineer_name"))
    answer = f"{project.get('name')} currently has {len(data)} assigned engineer(s): {names}."

    return {
        "answer": answer,
        "data": [_serialize_dict(item) for item in data],
        "confidence": _confidence(True, exact=bool(resolved.get("exact"))),
    }


def _handle_engineer_updates(question: str, all_engineers: List[Dict]) -> Dict:
    engineer = _find_engineer(question, all_engineers)
    if not engineer:
        return {
            "answer": "I could not identify the engineer in your question.",
            "data": [],
            "confidence": "low",
        }

    updates = db.get_updates_by_engineer(int(engineer.get("id")), limit=20)
    recent_updates = _dedupe_updates(_filter_recent_updates(updates, days=7))

    if not recent_updates:
        return {
            "answer": f"I found no project updates from {engineer.get('name')} in the last 7 days.",
            "data": [],
            "confidence": "medium",
        }

    data = []
    for update in recent_updates:
        data.append(
            {
                "engineer_id": engineer.get("id"),
                "engineer_name": engineer.get("name"),
                "project_id": update.get("project_id"),
                "project_name": update.get("project_name"),
                "client_name": update.get("client_name"),
                "update_date": update.get("update_date"),
                "update_text": update.get("update_text"),
            }
        )

    summary = "; ".join(
        f"{item.get('project_name')}: {item.get('update_text')}"
        for item in data[:3]
        if item.get("update_text")
    )
    answer = f"{engineer.get('name')} logged {len(data)} update(s) in the last 7 days. {summary}"

    return {
        "answer": answer,
        "data": [_serialize_dict(item) for item in data],
        "confidence": _confidence(True, exact=True),
    }


def _handle_engineering_lead_details(question: str, catalog: Dict, engineers_api: List[Dict]) -> Dict:
    resolved = _resolve_project(question, catalog.get("projects", []))
    if not resolved:
        return {
            "answer": "I could not identify the project in your question.",
            "data": [],
            "confidence": "low",
        }

    project_lookup = resolved.get("project") or {}
    full = db.get_project_by_id_full(int(project_lookup.get("id")))
    if not full:
        return {
            "answer": f"I found '{project_lookup.get('name')}', but its detailed project record is unavailable.",
            "data": [],
            "confidence": "medium",
        }

    project = full.get("project") or {}
    lead_name = project.get("engineering_lead") or "Unassigned"
    lead_names = _split_lead_names(lead_name) or [lead_name]
    lead_contacts = []
    for name in lead_names:
        contact = _resolve_lead_contact(name, engineers_api)
        lead_contacts.append(
            {
                "name": name,
                "email": contact.get("email"),
                "phone_number": contact.get("phone_number"),
                "role": contact.get("role"),
            }
        )

    record = {
        "project_id": project.get("id"),
        "project_name": project.get("name"),
        "engineering_leads": [_serialize_dict(contact) for contact in lead_contacts],
    }

    contact_summary = "; ".join(
        f"{contact.get('name')} (email {contact.get('email') or 'not available'}, phone {contact.get('phone_number') or 'not available'}, role {contact.get('role') or 'not available'})"
        for contact in lead_contacts
    )
    answer = f"The engineering lead on {project.get('name')} is {', '.join(lead_names)}. Contact details: {contact_summary}."

    return {
        "answer": answer,
        "data": [_serialize_dict(record)],
        "confidence": _confidence(True, exact=bool(resolved.get("exact"))),
    }


def _handle_all_engineers_with_projects(all_engineers: List[Dict]) -> Dict:
    data = []
    for engineer in all_engineers:
        full = db.get_engineer_by_id_full(int(engineer.get("id")))
        projects = (full or {}).get("projects") or []
        project_names = _project_name_list(projects)
        data.append(
            {
                "type": "engineer_workload",
                "engineer_id": engineer.get("id"),
                "engineer_name": engineer.get("name"),
                "email": engineer.get("email"),
                "role": engineer.get("role"),
                "project_count": len(project_names),
                "projects": project_names,
            }
        )

    if not data:
        return {
            "answer": "I found no engineers in the current record.",
            "data": [],
            "confidence": "low",
        }

    sorted_data = sorted(data, key=lambda item: (item.get("engineer_name") or ""))
    bullets = []
    for item in sorted_data:
        projects = item.get("projects") or []
        projects_preview = ", ".join(projects[:2])
        if len(projects) > 2:
            projects_preview += f", +{len(projects) - 2} more"
        bullets.append(
            f"- {item.get('engineer_name')} ({item.get('role') or 'Role not set'}): {projects_preview or 'No active projects'}"
        )

    answer = (
        f"Here's a summary of the current workload for each engineer on the team ({len(sorted_data)} total):\n"
        + "\n".join(bullets)
    )

    return {
        "answer": answer,
        "data": [_serialize_dict(item) for item in sorted_data],
        "confidence": _confidence(True, exact=True),
    }


def _handle_engineer_workload_summary(all_engineers: List[Dict]) -> Dict:
    return _handle_all_engineers_with_projects(all_engineers)


def _handle_blocker_detection(question: str, all_engineers: List[Dict]) -> Dict:
    engineer = _find_engineer(question, all_engineers)
    if engineer:
        work = db.get_engineer_work_in_progress(int(engineer.get("id")))
        blockers = work.get("blockers") or []
        if not blockers:
            return {
                "answer": f"I found no blocker updates for {engineer.get('name')}.",
                "data": [],
                "confidence": "medium",
            }

        data = []
        for blocker in blockers:
            data.append(
                {
                    "engineer_id": engineer.get("id"),
                    "engineer_name": engineer.get("name"),
                    "project_name": blocker.get("project_name"),
                    "client_name": blocker.get("client_name"),
                    "update_date": blocker.get("update_date"),
                    "blocker_text": blocker.get("update_text"),
                }
            )

        summary = "; ".join(
            f"{item.get('project_name')}: {item.get('blocker_text')}"
            for item in data[:3]
            if item.get("blocker_text")
        )
        return {
            "answer": f"Yes. {engineer.get('name')} has {len(data)} blocker-related update(s): {summary}",
            "data": [_serialize_dict(item) for item in data],
            "confidence": _confidence(True, exact=True),
        }

    blocked = db.get_blocked_engineers()
    if not blocked:
        return {
            "answer": "I found no engineers with blockers in the last 7 days.",
            "data": [],
            "confidence": "high",
        }

    return {
        "answer": f"I found {len(blocked)} engineer(s) with blockers in the last 7 days.",
        "data": [_serialize_dict(item) for item in blocked],
        "confidence": _confidence(True, exact=True),
    }


def _extract_routed_question(question: str) -> str:
    """Strip orchestrator template prefix so intent detection uses only the actual question."""
    marker = "[ROUTED QUESTION - KEEP AS PRIMARY TASK]"
    idx = question.find(marker)
    if idx != -1:
        return question[idx + len(marker):].strip()
    return question


def engineer_agent(question: str, context: Optional[Dict] = None) -> Dict:
    _ = context or {}

    catalog = db.get_lookup_catalog()
    all_engineers = db.get_all_engineers()
    engineers_api = db.get_engineers_api_list()

    # Strip orchestrator template prefix before intent detection to avoid
    # keyword collisions (e.g. "blockers" in template triggering wrong handler)
    raw_question = _extract_routed_question(question)
    qn = _norm(raw_question)

    if (
        ("workload" in qn and "summary" in qn)
        or ("engineer workload" in qn)
        or ("team workload" in qn)
    ):
        return _handle_engineer_workload_summary(all_engineers)

    # Count / list all engineers
    if (
        ("how many" in qn and "engineer" in qn)
        or ("how many" in qn and "team" in qn)
        or ("team size" in qn)
        or ("team count" in qn)
        or ("list all engineers" in qn)
        or ("list engineers" in qn)
        or ("all engineers" in qn and "project" not in qn)
        or ("who are the engineers" in qn)
        or ("show engineers" in qn)
        or ("engineer roster" in qn)
        or ("engineer count" in qn)
    ):
        return _handle_all_engineers_with_projects(all_engineers)

    if "working on" in qn and ("what is" in qn or "what s" in qn):
        return _handle_engineer_profile(raw_question, all_engineers)

    if "who is working on" in qn:
        return _handle_engineers_on_project(raw_question, catalog)

    if "done this week" in qn or ("updates" in qn and "week" in qn):
        return _handle_engineer_updates(raw_question, all_engineers)

    if "engineering lead" in qn:
        return _handle_engineering_lead_details(raw_question, catalog, engineers_api)

    if "list all engineers" in qn and "current projects" in qn:
        return _handle_all_engineers_with_projects(all_engineers)

    if "blocker" in qn or "blocked" in qn:
        return _handle_blocker_detection(raw_question, all_engineers)

    fallback_engineer = _handle_engineer_profile(raw_question, all_engineers)
    if fallback_engineer.get("confidence") != "low":
        return fallback_engineer

    fallback_project = _handle_engineers_on_project(raw_question, catalog)
    if fallback_project.get("confidence") != "low":
        return fallback_project

    return {
        "answer": (
            "I could not map this question to an engineer-agent intent. "
            "Try asking about what an engineer is working on, engineers on a project, weekly updates, engineering lead details, engineer project assignments, or blockers."
        ),
        "data": [],
        "confidence": "low",
    }