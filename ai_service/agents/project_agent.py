import re
from datetime import date, datetime
from typing import Dict, List, Optional

from shared import db


SYSTEM_CONTEXT = (
    "You are a Tech COE project management assistant. "
    "Always use real project data and provide specific, data-backed answers. "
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
        n = _norm(name)
        if not n:
            continue
        if n in qn and len(n) > best_len:
            best = name
            best_len = len(n)
    return best


def _extract_after_phrase(question: str, pattern: str) -> Optional[str]:
    m = re.search(pattern, question, flags=re.IGNORECASE)
    if not m:
        return None
    raw = (m.group(1) or "").strip()
    raw = re.sub(r"\?$", "", raw).strip()
    return raw or None


def _find_project_name(question: str, catalog_projects: List[Dict]) -> Optional[str]:
    names = [p.get("name") for p in catalog_projects if p.get("name")]

    extracted = _extract_after_phrase(question, r"status\s+of\s+(.+?)\s*$")
    if extracted:
        exact = _longest_name_match(extracted, names)
        if exact:
            return exact
        return extracted

    extracted = _extract_after_phrase(question, r"lead\s+on\s+(.+?)\s*$")
    if extracted:
        exact = _longest_name_match(extracted, names)
        if exact:
            return exact
        return extracted

    return _longest_name_match(question, names)


def _resolve_project(question: str, catalog_projects: List[Dict]) -> Optional[Dict]:
    names_by_norm = {
        _norm(p.get("name") or ""): p
        for p in catalog_projects
        if p.get("name")
    }

    extracted = _find_project_name(question, catalog_projects)
    if extracted:
        extracted_norm = _norm(extracted)
        if extracted_norm in names_by_norm:
            return {"project": names_by_norm[extracted_norm], "exact": True}

        # Phrase-containment fallback: e.g., "Obrio V2" in "Obrio V2 relaunch".
        phrase_matches = []
        for p in catalog_projects:
            pname = p.get("name") or ""
            pname_norm = _norm(pname)
            if extracted_norm and (extracted_norm in pname_norm or pname_norm in extracted_norm):
                phrase_matches.append((abs(len(pname_norm) - len(extracted_norm)), p))
        if phrase_matches:
            phrase_matches.sort(key=lambda x: x[0])
            return {"project": phrase_matches[0][1], "exact": False}

    search_text = extracted or question

    # Partial-name fallback using token overlap (e.g., "Crown Paints" -> "Crown Paints website project").
    query_tokens = {t for t in _norm(search_text).split() if len(t) >= 2}
    best_project = None
    best_score = 0
    for p in catalog_projects:
        pname = p.get("name") or ""
        name_tokens = {t for t in _norm(pname).split() if len(t) >= 2}
        overlap = len(query_tokens & name_tokens)
        if overlap > best_score:
            best_score = overlap
            best_project = p

    if best_project and best_score >= 1:
        return {"project": best_project, "exact": False}

    longest = _longest_name_match(search_text, [p.get("name") for p in catalog_projects if p.get("name")])
    if not longest:
        return None

    resolved = names_by_norm.get(_norm(longest))
    if not resolved:
        return None

    exact = bool(extracted and _norm(extracted) == _norm(longest))
    return {"project": resolved, "exact": exact}


def _find_engineer(question: str, all_engineers: List[Dict]) -> Optional[Dict]:
    qn = _norm(question)

    extracted = _extract_after_phrase(question, r"projects\s+is\s+(.+?)\s+working\s+on")
    if extracted:
        candidate = _norm(extracted)
        for eng in all_engineers:
            name = _norm(eng.get("name") or "")
            if candidate == name or candidate in name or name in candidate:
                return eng

    best = None
    best_len = 0
    for eng in all_engineers:
        name = _norm(eng.get("name") or "")
        if name and name in qn and len(name) > best_len:
            best = eng
            best_len = len(name)
    return best


def _find_client_name(question: str, catalog_clients: List[Dict]) -> Optional[str]:
    names = [c.get("name") for c in catalog_clients if c.get("name")]

    extracted = _extract_after_phrase(question, r"summary\s+of\s+all\s+(.+?)\s+projects")
    if extracted:
        exact = _longest_name_match(extracted, names)
        if exact:
            return exact
        return extracted

    return _longest_name_match(question, names)


def _handle_project_status(question: str, catalog: Dict) -> Dict:
    resolved = _resolve_project(question, catalog.get("projects", []))
    if not resolved:
        return {
            "answer": "I could not identify the project name in your question.",
            "data": [],
            "confidence": "low",
        }

    project_lookup = resolved.get("project") or {}
    full = db.get_project_by_id_full(int(project_lookup.get("id")))
    if not full:
        return {
            "answer": f"I found '{project_lookup.get('name')}', but its detailed record is unavailable.",
            "data": [],
            "confidence": "medium",
        }

    project = full.get("project") or {}
    engineers = full.get("engineers") or []
    updates = db.get_project_updates_by_project(int(project.get("id")), limit=1)
    last_update = _serialize_dict(updates[0]) if updates else None
    engineer_names = [e.get("name") for e in engineers if e.get("name")]

    record = {
        "project_id": project.get("id"),
        "project_name": project.get("name"),
        "client": project.get("client_name"),
        "stage": project.get("stage"),
        "engineering_lead": project.get("engineering_lead") or "Unassigned",
        "assigned_engineers": engineer_names,
        "last_update": last_update,
    }

    last_update_text = "No updates logged"
    if last_update:
        last_update_text = (
            f"{last_update.get('update_date')}: {last_update.get('update_text')} "
            f"(by {last_update.get('engineer_name')})"
        )

    answer = (
        f"{record.get('project_name')} is in {record.get('stage') or 'unknown'} stage for "
        f"{record.get('client') or 'Unknown client'}. "
        f"Engineering lead: {record.get('engineering_lead')}. "
        f"Assigned engineers: {', '.join(engineer_names) if engineer_names else 'None'}. "
        f"Last update: {last_update_text}."
    )

    return {
        "answer": answer,
        "data": [_serialize_dict(record)],
        "confidence": _confidence(True, exact=bool(resolved.get("exact"))),
    }


def _handle_projects_by_engineer(question: str, all_engineers: List[Dict], projects_api: List[Dict]) -> Dict:
    engineer = _find_engineer(question, all_engineers)
    if not engineer:
        return {
            "answer": "I could not identify the engineer in your question.",
            "data": [],
            "confidence": "low",
        }

    engineer_email = engineer.get("email")
    if not engineer_email:
        return {
            "answer": f"I found {engineer.get('name')}, but there is no email attached to fetch assignments.",
            "data": [],
            "confidence": "medium",
        }

    assignments = db.get_projects_by_engineer(engineer_email)
    by_id = {int(p.get("id")): p for p in projects_api if p.get("id") is not None}

    data = []
    for p in assignments:
        pid = int(p.get("id")) if p.get("id") is not None else None
        meta = by_id.get(pid, {}) if pid is not None else {}
        data.append(
            {
                "project_id": p.get("id"),
                "project_name": p.get("name"),
                "client": p.get("client") or meta.get("client_name"),
                "status": p.get("status"),
                "stage": meta.get("stage"),
                "engineering_lead": meta.get("engineering_lead") or "Unassigned",
            }
        )

    if not data:
        return {
            "answer": f"{engineer.get('name')} is currently not assigned to any projects.",
            "data": [],
            "confidence": "medium",
        }

    names = ", ".join(d.get("project_name") for d in data if d.get("project_name"))
    answer = f"{engineer.get('name')} is working on {len(data)} project(s): {names}."

    return {
        "answer": answer,
        "data": [_serialize_dict(d) for d in data],
        "confidence": _confidence(True, exact=True),
    }


def _handle_project_lead(question: str, catalog: Dict) -> Dict:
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
            "answer": f"I found '{project_lookup.get('name')}', but its detailed record is unavailable.",
            "data": [],
            "confidence": "medium",
        }

    project = full.get("project") or {}
    engineers = full.get("engineers") or []
    names = [e.get("name") for e in engineers if e.get("name")]

    record = {
        "project_id": project.get("id"),
        "project_name": project.get("name"),
        "engineering_lead": project.get("engineering_lead") or "Unassigned",
        "assigned_engineers": names,
    }
    answer = (
        f"The engineering lead on {record.get('project_name')} is {record.get('engineering_lead')}. "
        f"Assigned engineers: {', '.join(names) if names else 'None'}."
    )

    return {
        "answer": answer,
        "data": [_serialize_dict(record)],
        "confidence": _confidence(True, exact=bool(resolved.get("exact"))),
    }


def _handle_live_projects(projects_api: List[Dict]) -> Dict:
    live = [
        p for p in projects_api
        if re.search(r"\blive\b", _norm(p.get("stage") or ""))
    ]

    data = [
        {
            "project_id": p.get("id"),
            "project_name": p.get("name"),
            "client": p.get("client_name"),
            "stage": p.get("stage"),
            "engineering_lead": p.get("engineering_lead") or "Unassigned",
        }
        for p in live
    ]

    if not data:
        return {
            "answer": "I found no projects with a stage containing 'live'.",
            "data": [],
            "confidence": "medium",
        }

    names = ", ".join(d.get("project_name") for d in data if d.get("project_name"))
    return {
        "answer": f"There are {len(data)} live project(s): {names}.",
        "data": [_serialize_dict(d) for d in data],
        "confidence": _confidence(True, exact=True),
    }


def _handle_stale_projects(projects_api: List[Dict]) -> Dict:
    reminders = db.get_proactive_reminders()
    stale = [r for r in reminders if (r.get("type") or "") == "stale_project"]
    by_id = {int(p.get("id")): p for p in projects_api if p.get("id") is not None}

    data = []
    for r in stale:
        pid = r.get("project_id")
        meta = by_id.get(int(pid), {}) if pid is not None else {}
        project_name = meta.get("name")
        client_name = meta.get("client_name")

        if not project_name or not client_name:
            msg = r.get("message") or ""
            m = re.match(r"^(.*?)\s*\((.*?)\)", msg)
            if m:
                project_name = project_name or m.group(1).strip()
                client_name = client_name or m.group(2).strip()

        data.append(
            {
                "project_id": pid,
                "project_name": project_name,
                "client": client_name,
                "last_update_date": r.get("last_update_date"),
                "severity": r.get("severity"),
                "message": r.get("message"),
            }
        )

    if not data:
        return {
            "answer": "No stale projects were found. All active-stage projects have recent updates.",
            "data": [],
            "confidence": "high",
        }

    names = ", ".join(d.get("project_name") for d in data if d.get("project_name"))
    return {
        "answer": f"I found {len(data)} project(s) with no recent updates in 7+ days: {names}.",
        "data": [_serialize_dict(d) for d in data],
        "confidence": _confidence(True, exact=True),
    }


def _handle_client_summary(question: str, catalog: Dict, projects_api: List[Dict]) -> Dict:
    client_name = _find_client_name(question, catalog.get("clients", []))
    if not client_name:
        return {
            "answer": "I could not identify the client in your question.",
            "data": [],
            "confidence": "low",
        }

    projects = db.get_projects_by_client(client_name)
    by_id = {int(p.get("id")): p for p in projects_api if p.get("id") is not None}

    data = []
    for p in projects:
        pid = int(p.get("id")) if p.get("id") is not None else None
        meta = by_id.get(pid, {}) if pid is not None else {}
        data.append(
            {
                "project_id": p.get("id"),
                "project_name": p.get("name"),
                "client": meta.get("client_name") or client_name,
                "status": p.get("status"),
                "stage": meta.get("stage"),
                "engineering_lead": meta.get("engineering_lead") or "Unassigned",
            }
        )

    if not data:
        return {
            "answer": f"I found no projects linked to {client_name}.",
            "data": [],
            "confidence": "medium",
        }

    names = ", ".join(d.get("project_name") for d in data if d.get("project_name"))
    return {
        "answer": f"I found {len(data)} project(s) for {client_name}: {names}.",
        "data": [_serialize_dict(d) for d in data],
        "confidence": _confidence(True, exact=True),
    }


def project_agent(question: str, context: Optional[Dict] = None) -> Dict:
    _ = context or {}

    catalog = db.get_lookup_catalog()
    all_engineers = db.get_all_engineers()
    projects_api = db.get_projects_api_list()

    qn = _norm(question)

    if "status of" in qn:
        return _handle_project_status(question, catalog)

    if "working on" in qn and "project" in qn:
        return _handle_projects_by_engineer(question, all_engineers, projects_api)

    if "lead on" in qn:
        return _handle_project_lead(question, catalog)

    if "live projects" in qn or ("list" in qn and "live" in qn and "project" in qn):
        return _handle_live_projects(projects_api)

    if "no recent updates" in qn or "stale" in qn:
        return _handle_stale_projects(projects_api)

    if "summary" in qn and "projects" in qn:
        return _handle_client_summary(question, catalog, projects_api)

    # Best-effort fallback: try project status resolution first.
    fallback = _handle_project_status(question, catalog)
    if fallback.get("confidence") != "low":
        return fallback

    return {
        "answer": (
            "I could not map this question to a project-agent intent. "
            "Try asking project status, engineer assignments, project leads, live projects, stale projects, or client project summaries."
        ),
        "data": [],
        "confidence": "low",
    }
