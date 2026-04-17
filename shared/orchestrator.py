import re
from datetime import datetime


CONFIDENCE_ORDER = {"low": 1, "medium": 2, "high": 3}
KNOWN_AGENTS = {
    "project_agent",
    "engineer_agent",
    "compliance_agent",
    "github_agent",
    "knowledge_base_agent",
    "general",
}


QUERY_TEMPLATES = {
    "project": {
        "project_agent": (
            "Return a synthesis-optimized project response. Prefer structured facts over prose. "
            "When available, include fields such as: type, project_id, project_name, status, owner, "
            "engineering_lead, client, last_updated, due_date, priority, and gaps. "
            "Keep answer concise and data-backed."
        ),
        "engineer_agent": (
            "Return project-supporting engineer insights only. Include fields like: type, engineer_id, "
            "engineer_name, assigned_projects, workload, blockers, last_updated, and gaps."
        ),
        "compliance_agent": (
            "Return project-compliance context for synthesis. Include type, project_id, project_name, "
            "stale_status, overdue_forms, missing_updates, blockers, last_updated, and gaps."
        ),
        "github_agent": (
            "Return delivery-signal context for projects. Include type, repo, open_pr_count, failing_workflows, "
            "last_activity, owner, and gaps."
        ),
        "knowledge_base_agent": (
            "Return project documentation context. Include type, title, category, project_name, source, "
            "last_updated, and gaps."
        ),
        "default": (
            "Return project-oriented structured output that can map into summary cards, table groups, and highlights. "
            "Use fields: status, owner, last_updated, gaps where possible."
        ),
    },
    "engineer": {
        "engineer_agent": (
            "Return a synthesis-optimized engineering response. Include fields: type, engineer_id, engineer_name, "
            "role, workload, active_projects, blockers, updates_count, last_updated, and gaps."
        ),
        "project_agent": (
            "Return project assignment context for engineers. Include type, engineer_name, project_name, status, "
            "owner, last_updated, and gaps."
        ),
        "compliance_agent": (
            "Return engineer compliance context. Include type, engineer_name, missing_updates, overdue_forms, "
            "blockers, window, last_updated, and gaps."
        ),
        "github_agent": (
            "Return engineer delivery signals where available. Include type, author, repo, pr_number, "
            "workflow_status, last_updated, and gaps."
        ),
        "knowledge_base_agent": (
            "Return engineer process/policy references. Include type, title, category, snippet, last_updated, and gaps."
        ),
        "default": (
            "Return engineer-focused structured output compatible with synthesis display blocks. "
            "Use fields: status, owner, last_updated, gaps when possible."
        ),
    },
    "compliance": {
        "compliance_agent": (
            "Return a synthesis-optimized compliance response. Include fields: type, status, severity, owner, "
            "engineer_name, project_name, form_name, due_date, window, last_updated, and gaps."
        ),
        "project_agent": (
            "Return compliance-relevant project risk context. Include type, project_name, stale_status, "
            "last_updated, owner, and gaps."
        ),
        "engineer_agent": (
            "Return compliance-relevant engineer context. Include type, engineer_name, blockers, updates_count, "
            "last_updated, and gaps."
        ),
        "github_agent": (
            "Return operational risk context related to compliance posture. Include type, repo, failing_workflows, "
            "last_activity, owner, and gaps."
        ),
        "knowledge_base_agent": (
            "Return policy references relevant to compliance. Include type, title, category, snippet, source, "
            "last_updated, and gaps."
        ),
        "default": (
            "Return compliance-focused structured output compatible with summary_cards, table_groups, and highlights. "
            "Use fields: status, owner, last_updated, gaps where possible."
        ),
    },
    "github": {
        "github_agent": (
            "Return synthesis-optimized delivery telemetry. Include fields: type, repo, pr_number, title, author, "
            "workflow, status, branch, last_updated, owner, and gaps."
        ),
        "project_agent": (
            "Return project mapping to delivery signals. Include type, project_name, repo_links, owner, status, "
            "last_updated, and gaps."
        ),
        "engineer_agent": (
            "Return engineer delivery ownership context. Include type, engineer_name, role, project_name, "
            "last_updated, and gaps."
        ),
        "compliance_agent": (
            "Return governance context for delivery issues. Include type, severity, owner, due_date, status, "
            "last_updated, and gaps."
        ),
        "knowledge_base_agent": (
            "Return operational playbook references. Include type, title, category, snippet, source, last_updated, and gaps."
        ),
        "default": (
            "Return github/delivery structured output that maps cleanly to synthesis display sections. "
            "Use fields: status, owner, last_updated, gaps where possible."
        ),
    },
    "kb": {
        "knowledge_base_agent": (
            "Return synthesis-optimized knowledge results. Include fields: type, id, title, category, snippet, "
            "source, owner, last_updated, relevance, and gaps."
        ),
        "project_agent": (
            "Return project context references from knowledge. Include type, project_name, owner, status, "
            "last_updated, and gaps."
        ),
        "engineer_agent": (
            "Return engineer-related guidance references. Include type, engineer_name, role, source, "
            "last_updated, and gaps."
        ),
        "compliance_agent": (
            "Return policy/compliance references from knowledge context. Include type, status, source, "
            "last_updated, and gaps."
        ),
        "github_agent": (
            "Return operational references tied to github workflows. Include type, repo, workflow, source, "
            "last_updated, and gaps."
        ),
        "default": (
            "Return knowledge-base structured output compatible with summary_cards, table_groups, and highlights. "
            "Use fields: status, owner, last_updated, gaps where possible."
        ),
    },
    "portal_overview": {
        "project_agent": (
            "This is a portal overview synthesis request. Return project snapshot rows with fields: type, project_name, "
            "status, owner, last_updated, risk, and gaps."
        ),
        "engineer_agent": (
            "This is a portal overview synthesis request. Return engineer snapshot rows with fields: type, engineer_name, "
            "workload, blockers, last_updated, and gaps."
        ),
        "compliance_agent": (
            "This is a portal overview synthesis request. Return compliance snapshot rows with fields: type, status, "
            "severity, owner, last_updated, and gaps."
        ),
        "github_agent": (
            "This is a portal overview synthesis request. Return delivery snapshot rows with fields: type, repo, status, "
            "last_updated, owner, and gaps."
        ),
        "knowledge_base_agent": (
            "This is a portal overview synthesis request. Return knowledge snapshot rows with fields: type, title, category, "
            "last_updated, and gaps."
        ),
        "default": (
            "Return overview-ready structured output with fields: status, owner, last_updated, gaps."
        ),
    },
    "fallback": {
        "default": (
            "Return synthesis-optimized structured output. Keep answer concise and data-backed. "
            "When possible include fields: type, status, owner, last_updated, and gaps so results map to "
            "summary_cards, table_groups, and highlights."
        )
    },
}


def _norm(text):
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _has_any(text, phrases):
    for phrase in phrases:
        if phrase in text:
            return True
    return False


def _normalize_template_query_type(query_type):
    if query_type == "knowledge_base":
        return "kb"
    if query_type in QUERY_TEMPLATES:
        return query_type
    return "fallback"


def _get_query_template(query_type, agent_key):
    normalized_qt = _normalize_template_query_type(query_type)
    type_templates = QUERY_TEMPLATES.get(normalized_qt, QUERY_TEMPLATES["fallback"])

    template = type_templates.get(agent_key)
    if template:
        return template

    default_template = type_templates.get("default")
    if default_template:
        return default_template

    fallback_templates = QUERY_TEMPLATES.get("fallback", {})
    return fallback_templates.get("default", "Return structured synthesis-ready output.")


def _inject_template(question, query_type, agent_key):
    """
    Prefix template instructions and keep the routed question at the end so
    anchored matcher patterns in specialist agents remain intact.
    """
    template = _get_query_template(query_type, agent_key)
    return (
        "[ORCHESTRATOR TEMPLATE]\n"
        + template
        + "\n\n"
        + "[ROUTED QUESTION - KEEP AS PRIMARY TASK]\n"
        + (question or "")
    )


def _route_agents(question):
    qn = _norm(question)

    is_named_engineer_blocker_query = (
        ("blocker" in qn or "blocked" in qn)
        and (
            ("does " in qn and " have " in qn)
            or ("what is" in qn and "working on" in qn)
            or ("has " in qn and " blocker" in qn)
        )
    )

    if _has_any(
        qn,
        [
            "dashboard",
            "overall",
            "portal status",
            "system status",
            "everything",
            "full summary",
        ],
    ):
        overview_agents = ["project_agent", "engineer_agent", "compliance_agent"]
        if _has_any(qn, ["github", "pull request", "pipeline", "workflow", "ci cd", "ci/cd"]):
            overview_agents.append("github_agent")
        return {
            "query_type": "portal_overview",
            "agents": overview_agents,
            "agent_questions": {
                "project_agent": "Give me a project summary including status and stale projects.",
                "engineer_agent": "Give me an engineering team summary including workloads and blockers.",
                "compliance_agent": "Give me a compliance summary.",
                "github_agent": "Show open pull requests and failing pipelines.",
            },
        }

    if _has_any(qn, ["commit", "commits", "pr activity", "pull request", "pipeline", " prs", "workflow", "ci cd", "ci/cd"]):
        return {"query_type": "github", "agents": ["github_agent"]}

    if _has_any(qn, ["knowledge", "document", "documents", "policy", "guideline", "playbook", "context"]):
        return {"query_type": "knowledge_base", "agents": ["knowledge_base_agent"]}

    if _has_any(qn, ["engineer", "working on", "who is working", "engineering lead", "updates this week"]) or is_named_engineer_blocker_query:
        return {"query_type": "engineer", "agents": ["engineer_agent"]}

    if _has_any(
        qn,
        [
            "compliance",
            "overdue",
            "due soon",
            "stale project",
            "blocker",
            "not submitted updates",
            "not submitted update",
            "who has not submitted",
            "without update",
            "standup",
        ],
    ):
        return {"query_type": "compliance", "agents": ["compliance_agent"]}

    if _has_any(qn, ["project", "client", "timeline", "milestone", "status of"]):
        return {"query_type": "project", "agents": ["project_agent"]}

    return {"query_type": "general", "agents": ["general"]}


def _merge_confidence(items):
    if not items:
        return "low"

    min_score = 3
    max_score = 1
    for item in items:
        score = CONFIDENCE_ORDER.get((item.get("confidence") or "medium").lower(), 2)
        min_score = min(min_score, score)
        max_score = max(max_score, score)

    if min_score == 3:
        return "high"
    if max_score == 1:
        return "low"
    return "medium"


def _safe_text(value):
    if value is None:
        return ""
    return str(value).strip()


def _build_row_signature(row):
    if not isinstance(row, dict):
        return _safe_text(row)

    for key in [
        "id",
        "form_id",
        "project_id",
        "engineer_id",
        "repo",
        "workflow",
        "title",
        "name",
        "message",
    ]:
        if row.get(key) not in (None, ""):
            row_type = _safe_text(row.get("type") or row.get("source_agent") or "item")
            return "%s:%s:%s" % (row_type, key, _safe_text(row.get(key)).lower())

    return _safe_text(sorted(row.items()))


def _dedupe_rows(rows):
    deduped = []
    seen = set()
    for row in rows:
        signature = _build_row_signature(row)
        if signature in seen:
            continue
        seen.add(signature)
        deduped.append(row)
    return deduped


def _build_summary_cards(query_type, rows, agent_results):
    cards = []
    cards.append(
        {
            "id": "total_items",
            "label": "Total Items",
            "value": len(rows),
            "kind": "count",
        }
    )

    high_conf = sum(1 for item in agent_results if (item.get("confidence") or "") == "high")
    cards.append(
        {
            "id": "high_conf_sources",
            "label": "High Confidence Sources",
            "value": high_conf,
            "kind": "count",
        }
    )

    if query_type == "portal_overview":
        by_source = {}
        for row in rows:
            source = row.get("source_agent") or "unknown"
            by_source[source] = by_source.get(source, 0) + 1
        for source, count in sorted(by_source.items(), key=lambda item: item[0]):
            cards.append(
                {
                    "id": "source_%s" % source,
                    "label": source.replace("_", " ").title(),
                    "value": count,
                    "kind": "count",
                }
            )

    return cards


def _build_table_groups(rows):
    groups = {}
    for row in rows:
        row_type = _safe_text(row.get("type") or row.get("source_agent") or "items")
        groups.setdefault(row_type, []).append(row)

    tables = []
    for group_name, items in sorted(groups.items(), key=lambda item: item[0]):
        tables.append(
            {
                "group": group_name,
                "count": len(items),
                "items": items[:25],
            }
        )
    return tables


def _build_highlights(agent_results, failed_agents, empty_agents):
    highlights = []
    for result in agent_results:
        answer = _safe_text(result.get("answer"))
        if not answer:
            continue
        highlights.append(
            {
                "source": result.get("agent"),
                "confidence": result.get("confidence"),
                "text": answer,
            }
        )

    if failed_agents:
        highlights.append(
            {
                "source": "orchestrator",
                "confidence": "low",
                "text": "Some agents failed: %s" % ", ".join(failed_agents),
            }
        )

    return highlights[:8]


def _build_display_contract(query_type, rows, agent_results, failed_agents, empty_agents):
    return {
        "query_type": query_type,
        "summary_cards": _build_summary_cards(query_type, rows, agent_results),
        "table_groups": _build_table_groups(rows),
        "highlights": _build_highlights(agent_results, failed_agents, empty_agents),
    }


def _needs_general_fallback(query_type, agent_results, merged_rows):
    if query_type == "general":
        return False

    has_data = bool(merged_rows)
    has_medium_or_high = any(
        CONFIDENCE_ORDER.get((item.get("confidence") or "").lower(), 1) >= 2
        for item in agent_results
    )
    return not has_data and not has_medium_or_high


def _build_answer(route, agent_results):
    if not agent_results:
        return "I could not generate a response."

    if len(agent_results) == 1:
        return (agent_results[0].get("answer") or "").strip() or "No answer available."

    if (route.get("query_type") or "") != "portal_overview":
        for item in agent_results:
            if item.get("agent") == "general":
                continue
            answer = (item.get("answer") or "").strip()
            if answer:
                return answer

        for item in agent_results:
            answer = (item.get("answer") or "").strip()
            if answer:
                return answer

        return "I collected results from multiple agents, but no summary text was returned."

    lines = []
    for item in agent_results:
        agent_name = item.get("agent") or "agent"
        answer = (item.get("answer") or "").strip()
        if answer:
            lines.append("%s: %s" % (agent_name.replace("_", " ").title(), answer))

    if not lines:
        return "I collected results from multiple agents, but no summary text was returned."

    return "\n".join(lines)


def orchestrate_query(question, context, dispatch_fn):
    """
    Deterministically route a question to one or more specialist agents and
    synthesize a portal-friendly response envelope.

    dispatch_fn signature: (agent_key, question, context) -> dict
    where dict contains answer, data, confidence, and optionally error.
    """
    route = _route_agents(question)
    selected_agents = route.get("agents") or ["general"]
    selected_agents = [agent for agent in selected_agents if agent in KNOWN_AGENTS] or ["general"]

    agent_results = []
    merged_data = []
    failed_agents = []
    empty_agents = []

    for agent_key in selected_agents:
        sub_question = (route.get("agent_questions") or {}).get(agent_key, question)
        templated_question = _inject_template(
            question=sub_question,
            query_type=route.get("query_type") or "fallback",
            agent_key=agent_key,
        )
        result = dispatch_fn(agent_key, templated_question, context) or {}
        answer = (result.get("answer") or "").strip()
        confidence = (result.get("confidence") or "medium").strip().lower()
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"

        data = result.get("data") or []
        if not isinstance(data, list):
            data = [data]

        normalized = {
            "agent": agent_key,
            "answer": answer,
            "confidence": confidence,
            "data": data,
        }
        if result.get("error"):
            normalized["error"] = str(result.get("error"))
            failed_agents.append(agent_key)

        if not data:
            empty_agents.append(agent_key)

        for item in data:
            if isinstance(item, dict):
                row = dict(item)
                row.setdefault("source_agent", agent_key)
                merged_data.append(row)
            else:
                merged_data.append({"value": item, "source_agent": agent_key})

        agent_results.append(normalized)

    merged_data = _dedupe_rows(merged_data)

    if _needs_general_fallback(route.get("query_type"), agent_results, merged_data):
        fallback = dispatch_fn("general", question, context) or {}
        fallback_answer = _safe_text(fallback.get("answer"))
        fallback_conf = _safe_text(fallback.get("confidence") or "medium").lower()
        if fallback_conf not in {"high", "medium", "low"}:
            fallback_conf = "medium"
        fallback_data = fallback.get("data") or []
        if not isinstance(fallback_data, list):
            fallback_data = [fallback_data]

        for item in fallback_data:
            if isinstance(item, dict):
                row = dict(item)
                row.setdefault("source_agent", "general")
                merged_data.append(row)
            else:
                merged_data.append({"value": item, "source_agent": "general"})

        agent_results.append(
            {
                "agent": "general",
                "answer": fallback_answer,
                "confidence": fallback_conf,
                "data": fallback_data,
            }
        )
        selected_agents.append("general")

    merged_data = _dedupe_rows(merged_data)
    answer = _build_answer(route, agent_results)
    confidence = _merge_confidence(agent_results)
    query_type = route.get("query_type") or "general"

    display = _build_display_contract(
        query_type=query_type,
        rows=merged_data,
        agent_results=agent_results,
        failed_agents=failed_agents,
        empty_agents=empty_agents,
    )

    coverage = {
        "selected_agents": len(selected_agents),
        "successful_agents": len([item for item in agent_results if not item.get("error")]),
        "failed_agents": len(failed_agents),
        "agents_with_data": len([item for item in agent_results if item.get("data")]),
    }

    return {
        "query_type": query_type,
        "answer": answer,
        "reply": answer,
        "confidence": confidence,
        "data": merged_data,
        "agent_sources": selected_agents,
        "agent_results": agent_results,
        "display": display,
        "coverage": coverage,
        "gaps": {
            "failed_agents": failed_agents,
            "agents_with_no_data": empty_agents,
        },
        "meta": {
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "routing": "deterministic",
            "agent_count": len(selected_agents),
        },
    }