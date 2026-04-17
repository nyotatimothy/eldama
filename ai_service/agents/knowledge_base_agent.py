import re
from typing import Dict, Optional

from shared import db


def _norm(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _confidence(found: bool, exact: bool = True) -> str:
    if found and exact:
        return "high"
    if found:
        return "medium"
    return "low"


def _extract_after_pattern(question: str, pattern: str) -> Optional[str]:
    match = re.search(pattern, question, flags=re.IGNORECASE)
    if not match:
        return None
    value = (match.group(1) or "").strip()
    value = re.sub(r"\?$", "", value).strip()
    return value or None


def _extract_search_term(question: str) -> str:
    for pattern in [
        r"(?:documents?|knowledge|policy|guideline|playbook)\s+(?:about|on|for)\s+(.+)$",
        r"(?:search|find|look up)\s+(?:documents?|knowledge|kb)?\s*(?:about|on|for)?\s+(.+)$",
        r"(?:what do we know about)\s+(.+)$",
    ]:
        extracted = _extract_after_pattern(question, pattern)
        if extracted:
            return extracted
    return question


def _handle_overview() -> Dict:
    docs = db.get_documents_api_list() or []
    categories = {}
    for doc in docs:
        category = (doc.get("category") or "uncategorized").strip() or "uncategorized"
        categories[category] = categories.get(category, 0) + 1

    category_items = [
        {"type": "kb_category_count", "category": name, "count": count}
        for name, count in sorted(categories.items(), key=lambda item: item[0].lower())
    ]
    answer = f"Knowledge base has {len(docs)} document(s) across {len(categories)} categor(ies)."
    return {
        "answer": answer,
        "data": category_items,
        "confidence": _confidence(True, exact=True),
    }


def _handle_document_search(question: str) -> Dict:
    term = _extract_search_term(question)
    docs = db.search_documents_api_list(term, limit=8) or []

    if docs:
        names = ", ".join(item.get("title") for item in docs[:5] if item.get("title"))
        return {
            "answer": f"I found {len(docs)} document(s) related to '{term}': {names}.",
            "data": [dict(item, type="kb_document_match", query=term) for item in docs],
            "confidence": _confidence(True, exact=True),
        }

    client_context = db.get_context(client_name=term, limit=5) or []
    project_context = db.get_context(project_name=term, limit=5) or []
    context_hits = client_context + project_context

    if context_hits:
        return {
            "answer": f"I found {len(context_hits)} context entr(y/ies) related to '{term}'.",
            "data": [dict(item, type="kb_context_match", query=term) for item in context_hits],
            "confidence": _confidence(True, exact=False),
        }

    return {
        "answer": f"I found no knowledge-base entries for '{term}'.",
        "data": [],
        "confidence": "low",
    }


def _handle_context_lookup(question: str) -> Dict:
    target = _extract_search_term(question)
    project_context = db.get_context(project_name=target, limit=10) or []
    if project_context:
        return {
            "answer": f"I found {len(project_context)} project context entr(y/ies) for '{target}'.",
            "data": [dict(item, type="project_context", target=target) for item in project_context],
            "confidence": _confidence(True, exact=True),
        }

    client_context = db.get_context(client_name=target, limit=10) or []
    if client_context:
        return {
            "answer": f"I found {len(client_context)} client context entr(y/ies) for '{target}'.",
            "data": [dict(item, type="client_context", target=target) for item in client_context],
            "confidence": _confidence(True, exact=False),
        }

    return {
        "answer": f"I found no project or client context entries for '{target}'.",
        "data": [],
        "confidence": "low",
    }


def knowledge_base_agent(question: str, context: Optional[Dict] = None) -> Dict:
    _ = context or {}
    qn = _norm(question)

    try:
        if (
            "knowledge base overview" in qn
            or "knowledge summary" in qn
            or "list documents" in qn
            or ("how many" in qn and "document" in qn)
        ):
            return _handle_overview()

        if "context" in qn and ("project" in qn or "client" in qn or "about" in qn or "for" in qn):
            return _handle_context_lookup(question)

        if _has_document_terms(qn):
            return _handle_document_search(question)

        return {
            "answer": (
                "I could not map this question to a knowledge-base intent. "
                "Try asking for documents about a topic, context for a project/client, or a knowledge base overview."
            ),
            "data": [],
            "confidence": "low",
        }
    except Exception as exc:
        return {
            "answer": f"Knowledge-base lookup failed: {str(exc)}",
            "data": [],
            "confidence": "low",
        }


def _has_document_terms(question_normalized: str) -> bool:
    return any(
        term in question_normalized
        for term in [
            "knowledge",
            "document",
            "documents",
            "kb",
            "policy",
            "guideline",
            "playbook",
            "what do we know",
            "find docs",
            "search docs",
        ]
    )