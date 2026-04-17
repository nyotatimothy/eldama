import asyncio
import os
import platform
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Flask, jsonify, request

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# Configure ODBC environment before importing db
def _configure_odbc_environment() -> None:
    """Set safe ODBC defaults for local macOS runs."""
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

from settings_loader import load_local_settings

load_local_settings()

from shared import db as _db
from shared.ai import handle_admin_query as _handle_admin_query
from shared.orchestrator import orchestrate_query as _orchestrate_query
from ai_service.agents import compliance_agent as _compliance_agent
from ai_service.agents import engineer_agent as _engineer_agent
from ai_service.agents import github_agent as _github_agent
from ai_service.agents import knowledge_base_agent as _knowledge_base_agent
from ai_service.agents import project_agent as _project_agent

db = _db
handle_admin_query = _handle_admin_query
compliance_agent = _compliance_agent
engineer_agent = _engineer_agent
github_agent = _github_agent
knowledge_base_agent = _knowledge_base_agent
project_agent = _project_agent

NAIROBI_TZ = ZoneInfo("Africa/Nairobi")

app = Flask(__name__)


# ── Utility functions (moved from main app) ────────────────────────────────────

def _norm(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _format_nairobi_datetime(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(NAIROBI_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")
    return value


def _serialize_nairobi_datetimes(obj):
    if isinstance(obj, dict):
        return {k: _serialize_nairobi_datetimes(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_serialize_nairobi_datetimes(v) for v in obj]
    return _format_nairobi_datetime(obj)


def _run_agent(agent_key: str, question: str, context: dict) -> dict:
    """Execute a specialist agent and normalize the response shape."""
    answer = "Feature under development."
    data = []
    confidence = "medium"

    try:
        if agent_key == "project_agent" and project_agent is not None:
            result = project_agent(question, context)
            answer = (result.get("answer") or "").strip() or "No answer available."
            data = result.get("data") or []
            confidence = (result.get("confidence") or "medium").strip().lower()
        elif agent_key == "engineer_agent" and engineer_agent is not None:
            result = engineer_agent(question, context)
            answer = (result.get("answer") or "").strip() or "No answer available."
            data = result.get("data") or []
            confidence = (result.get("confidence") or "medium").strip().lower()
        elif agent_key == "compliance_agent" and compliance_agent is not None:
            result = compliance_agent(question, context)
            answer = (result.get("answer") or "").strip() or "No answer available."
            data = result.get("data") or []
            confidence = (result.get("confidence") or "medium").strip().lower()
        elif agent_key == "github_agent" and github_agent is not None:
            result = github_agent(question, context)
            answer = (result.get("answer") or "").strip() or "No answer available."
            data = result.get("data") or []
            confidence = (result.get("confidence") or "medium").strip().lower()
        elif agent_key == "knowledge_base_agent" and knowledge_base_agent is not None:
            result = knowledge_base_agent(question, context)
            answer = (result.get("answer") or "").strip() or "No answer available."
            data = result.get("data") or []
            confidence = (result.get("confidence") or "medium").strip().lower()
        elif handle_admin_query is not None:
            answer = asyncio.run(handle_admin_query(question))
    except Exception as exc:
        return {
            "agent": agent_key,
            "answer": "Agent execution failed.",
            "data": [],
            "confidence": "low",
            "error": str(exc),
        }

    if confidence not in {"high", "medium", "low"}:
        confidence = "medium"

    return {
        "agent": agent_key,
        "answer": answer,
        "data": data,
        "confidence": confidence,
    }


# ── Health endpoint ────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return jsonify({
        "status": "ok",
        "agents": ["project_agent", "engineer_agent", "compliance_agent", "github_agent", "knowledge_base_agent"]
    }), 200


# ── AI Agent Query endpoint ────────────────────────────────────────────────────

@app.post("/agent/query")
def agent_query():
    """
    Unified AI agent query endpoint.
    
    Request body:
    {
      "agent": "project_agent|engineer_agent|compliance_agent|general",
      "question": "What is the status of Project X?",
      "context": {}
    }
    
    Response:
    {
      "agent": "project_agent",
      "answer": "...",
      "data": [...],
      "confidence": "high"
    }
    """
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    agent_key = (payload.get("agent") or "general").strip().lower()
    question = (payload.get("question") or "").strip()
    context = payload.get("context") or {}

    if not question:
        return jsonify({"error": "question is required."}), 400

    try:
        result = _run_agent(agent_key, question, context)

        response = {
            "agent": agent_key,
            "answer": result.get("answer"),
            "data": _serialize_nairobi_datetimes(result.get("data") or []),
            "confidence": result.get("confidence"),
        }
        return jsonify(response), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.post("/orchestrate")
def orchestrate():
    """Deterministic multi-agent orchestration endpoint."""
    if db is None:
        return jsonify({"error": "Database unavailable."}), 503

    payload = request.get_json(silent=True) or {}
    question = (payload.get("question") or payload.get("message") or "").strip()
    context = payload.get("context") or {}

    if not question:
        return jsonify({"error": "question is required."}), 400

    try:
        orchestrated = _orchestrate_query(
            question=question,
            context=context,
            dispatch_fn=lambda agent_key, q, ctx: _run_agent(agent_key, q, ctx),
        )
        return jsonify(_serialize_nairobi_datetimes(orchestrated)), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ── Simple chat endpoint (legacy) ──────────────────────────────────────────────

@app.post("/chat")
def chat():
    """Simple message-based chat for fallback."""
    payload = request.get_json(silent=True) or {}
    message = (payload.get("message") or "").strip()

    if not message:
        return jsonify({"error": "message is required"}), 400

    try:
        if handle_admin_query is not None:
            answer = asyncio.run(handle_admin_query(message))
        else:
            answer = "AI service unavailable."
        return jsonify({"reply": answer}), 200
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8090, debug=True)
