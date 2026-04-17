"""
AI layer — handles admin natural language queries using Azure OpenAI function calling.
The AI decides which pre-coded function to call based on the admin's message.
"""
import json
from openai import AsyncAzureOpenAI
from shared.config import (
    AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY, AZURE_OPENAI_DEPLOYMENT,
    ADMIN_DISPLAY_NAME, ORG_NAME, DEPARTMENT_NAME, BOT_NAME,
)
from shared import db
from shared.wrike import get_wrike_tasks_for_engineer, get_wrike_project_status
from shared.github_client import get_open_prs, get_failing_pipelines

client = AsyncAzureOpenAI(
    azure_endpoint=AZURE_OPENAI_ENDPOINT,
    api_key=AZURE_OPENAI_API_KEY,
    api_version="2024-08-01-preview",
)

# ── Tool definitions ───────────────────────────────────────────────────────────

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_all_engineers",
            "description": "List all engineers on the team with their roles and projects.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_recent_updates",
            "description": "Get the latest weekly updates submitted by all engineers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "How many days back to look. Default 7."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_blocked_engineers",
            "description": "List engineers who have flagged blockers in their recent updates.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_engineers_without_update",
            "description": "Find engineers who have not submitted a weekly update recently.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "How many days back to check. Default 7."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_projects_by_client",
            "description": "List all projects for a specific client.",
            "parameters": {
                "type": "object",
                "properties": {
                    "client_name": {"type": "string", "description": "The client name, e.g. Safaricom"}
                },
                "required": ["client_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_projects_by_engineer",
            "description": "List all projects assigned to a specific engineer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "email": {"type": "string", "description": "The engineer's email address"}
                },
                "required": ["email"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_all_projects",
            "description": "List all active projects across all clients.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_context",
            "description": "Retrieve admin-saved context notes, emails, or briefs for a client or project.",
            "parameters": {
                "type": "object",
                "properties": {
                    "client_name": {"type": "string"},
                    "project_name": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_wrike_tasks_for_engineer",
            "description": "Get active Wrike tasks assigned to a specific engineer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "email": {"type": "string", "description": "Engineer's email address"}
                },
                "required": ["email"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_wrike_project_status",
            "description": "Get the current task status for a project in Wrike.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_name": {"type": "string"}
                },
                "required": ["project_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_open_prs",
            "description": "List open pull requests in GitHub for a specific repository or across the org.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string", "description": "Repository name. Leave empty for all repos."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_failing_pipelines",
            "description": "List GitHub Actions workflows that are currently failing.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_all_stakeholders",
            "description": "List all stakeholders (internal or external) across all projects.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stakeholders_by_project",
            "description": "List stakeholders associated with a specific project.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_name": {"type": "string", "description": "The project name"}
                },
                "required": ["project_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_daily_digest",
            "description": (
                "Get a digest of all engineer updates from the last N days. "
                "Use this when admin asks for a team summary, digest, overview, "
                "or 'what has the team been up to'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Number of days to look back. Default 1 for today, 7 for weekly digest."}
                },
                "required": [],
            },
        },
    },
]

# ── Function dispatcher ────────────────────────────────────────────────────────

async def _dispatch(name: str, args: dict) -> str:
    if name == "get_all_engineers":
        return json.dumps(db.get_all_engineers(), default=str)
    if name == "get_recent_updates":
        return json.dumps(db.get_recent_updates(args.get("days", 7)), default=str)
    if name == "get_blocked_engineers":
        return json.dumps(db.get_blocked_engineers(), default=str)
    if name == "get_engineers_without_update":
        return json.dumps(db.get_engineers_without_update(args.get("days", 7)), default=str)
    if name == "get_projects_by_client":
        return json.dumps(db.get_projects_by_client(args["client_name"]), default=str)
    if name == "get_projects_by_engineer":
        return json.dumps(db.get_projects_by_engineer(args["email"]), default=str)
    if name == "get_all_projects":
        return json.dumps(db.get_all_projects(), default=str)
    if name == "get_context":
        return json.dumps(db.get_context(args.get("client_name"), args.get("project_name")), default=str)
    if name == "get_wrike_tasks_for_engineer":
        return json.dumps(await get_wrike_tasks_for_engineer(args["email"]), default=str)
    if name == "get_wrike_project_status":
        return json.dumps(await get_wrike_project_status(args["project_name"]), default=str)
    if name == "get_open_prs":
        return json.dumps(await get_open_prs(args.get("repo_name")), default=str)
    if name == "get_failing_pipelines":
        return json.dumps(await get_failing_pipelines(), default=str)
    if name == "get_all_stakeholders":
        return json.dumps(db.get_all_stakeholders(), default=str)
    if name == "get_stakeholders_by_project":
        return json.dumps(db.get_stakeholders_by_project(args["project_name"]), default=str)
    if name == "get_daily_digest":
        return json.dumps(db.get_daily_digest(args.get("days", 1)), default=str)
    return json.dumps({"error": f"Unknown function: {name}"})


# ── Intent classification + field extraction ──────────────────────────────────

_EXTRACT_SYSTEM = f"""
You are a data extraction assistant for a project management bot used by {ORG_NAME} {DEPARTMENT_NAME}.

Analyse the admin's message and classify it as one of six intents:

1. "new_project" — admin wants to CREATE a new project entry
2. "project_update" — admin is posting information ABOUT an existing project
   (engineer activity, client communication, email received, decision made, risk change, etc.)
3. "query" — admin is asking a question or requesting information

For "new_project", extract every field explicitly or clearly mentioned. Leave fields as null if not mentioned.
Return:
{{
  "intent": "new_project",
  "fields": {{
    "name": "<project name — required>",
    "client": "<client or organisation name>",
    "workstream": "<workstream category>",
    "stage": "<current stage>",
    "type": "<platform | bespoke | managed service | roadmap | project>",
    "engineering_lead_raw": "<engineer name(s)>",
    "business_owner": "<owner name>",
    "commercial_status": "<commercial notes>",
    "risks": "<risks or dependencies>",
    "register_type": "<in-flight | roadmap — default in-flight>",
    "repo_links": "<comma-separated URLs>"
  }}
}}

For "project_update", extract:
Return:
{{
  "intent": "project_update",
  "project_name": "<name of the project being updated — required>",
  "engineer_name": "<name of engineer mentioned, or null>",
  "event_date": "<date mentioned in natural language, e.g. '1 April 2026', or null>",
  "source": "<one of: admin_note | client_email | client_request | internal_note>",
  "content": "<the full update content, verbatim or lightly cleaned>"
}}

4. "close_project" — admin wants to mark a PROJECT as complete, archived, done, or on hold.
   ONLY use this intent when the subject being closed/archived/completed is clearly a project.
   Do NOT use this intent if the message refers to closing a document, file, ticket, or task.
   Examples: "Mark Crown Paints as complete", "Close the KCB Optimus project", "Archive Ogilvy DSP", "Put Obrio Market Lens on hold"
   Counter-example: "Close the KCB renewal doc" — this refers to a document, classify as query instead.
Return:
{{
  "intent": "close_project",
  "project_name": "<name of the project — required>",
  "status": "<one of: complete | archived | on_hold — infer from wording, default complete>",
  "note": "<any closing note or reason mentioned, or null>"
}}

5. "update_stage" — admin wants to change the stage of a project without closing it
   Examples: "Move KCB Optimus to renewal", "Safaricom Studio is now in QA", "Update Absa Kenya to Live"
Return:
{{
  "intent": "update_stage",
  "project_name": "<name of the project — required>",
  "stage": "<new stage value — required>"
}}

6. "update_repo_links" — admin is providing a GitHub or other repo URL for a project
   Examples: "The repo for Safaricom Studio is github.com/Specialist-Agencies/safaricom-studio",
             "Add repo link to KCB Optimus: https://github.com/org/kcb-optimus"
Return:
{{
  "intent": "update_repo_links",
  "project_name": "<name of the project — required>",
  "repo_links": "<comma-separated URLs — required>"
}}

Source guidance:
- "client_email" — admin is sharing an email from a client
- "client_request" — client asked for something (document, meeting, deliverable)
- "internal_note" — internal decision, meeting note, or status observation
- "admin_note" — default for anything that doesn't fit above

For "query":
Return:
{{"intent": "query"}}

Return ONLY the JSON object. No explanation, no markdown fences.
"""


async def classify_and_extract(text: str) -> dict:
    """
    Classifies admin message as 'new_project', 'project_update', or 'query'.
    Returns extracted fields for the first two intents.
    """
    try:
        response = await client.chat.completions.create(
            model=AZURE_OPENAI_DEPLOYMENT,
            messages=[
                {"role": "system", "content": _EXTRACT_SYSTEM},
                {"role": "user", "content": text},
            ],
            temperature=0,
            max_tokens=600,
        )
        raw = (response.choices[0].message.content or "{}").strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        return json.loads(raw)
    except Exception:
        return {"intent": "query"}


_REWRITE_SYSTEM = """
You are a project status summariser for {ORG_NAME} {DEPARTMENT_NAME}.

You will be given:
- The current project status summary (may be empty for new projects)
- A new update about the project

Rewrite the project's current state as a single concise paragraph (3-6 sentences max).
It should read as a present-tense status — what has been done, what is in progress,
what is next, and any active risks or blockers.
Incorporate the new update naturally. Do NOT start with "As of" or the date.
Do NOT include bullet points. Just plain prose.
"""


async def rewrite_current_state(project_name: str, existing_state: str, new_update: str) -> str:
    """
    Given the existing current_state for a project and a new update,
    returns a rewritten current_state paragraph.
    """
    user_content = (
        f"Project: {project_name}\n\n"
        f"Current state:\n{existing_state or '(no existing summary)'}\n\n"
        f"New update:\n{new_update}"
    )
    try:
        response = await client.chat.completions.create(
            model=AZURE_OPENAI_DEPLOYMENT,
            messages=[
                {"role": "system", "content": _REWRITE_SYSTEM},
                {"role": "user", "content": user_content},
            ],
            temperature=0.3,
            max_tokens=300,
        )
        return (response.choices[0].message.content or "").strip()
    except Exception:
        # If GPT fails, fall back to appending the new update plainly
        return f"{existing_state or ''}\n\n{new_update}".strip()


# ── Main entry point ───────────────────────────────────────────────────────────

SYSTEM_PROMPT = f"""
You are {BOT_NAME}, an AI engineering assistant for {ORG_NAME}.
You help the Head of Engineering ({ADMIN_DISPLAY_NAME}) manage their engineering team.
You have access to tools that query engineer updates, projects, clients, Wrike tasks, and GitHub.
Always be concise, professional, and helpful.
When presenting lists, use bullet points.
When a metric or name is unknown, say so clearly rather than guessing.
"""

async def handle_admin_query(user_message: str, history: list = None) -> str:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    # Include bounded prior conversation so follow-up questions resolve correctly.
    # Accept only user/assistant roles and content strings.
    safe_history = []
    for msg in (history or []):
        role = msg.get("role")
        content = (msg.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        safe_history.append({"role": role, "content": content})

    # Keep Azure prompt size bounded on backend as well.
    if len(safe_history) > 10:
        safe_history = safe_history[-10:]

    # Avoid duplicating the current user question if frontend already appended it.
    if safe_history and safe_history[-1]["role"] == "user" and safe_history[-1]["content"] == user_message:
        messages.extend(safe_history)
    else:
        messages.extend(safe_history)
        messages.append({"role": "user", "content": user_message})

    # First call — may trigger tool use
    response = await client.chat.completions.create(
        model=AZURE_OPENAI_DEPLOYMENT,
        messages=messages,
        tools=TOOLS,
        tool_choice="auto",
    )

    message = response.choices[0].message

    # Handle tool calls
    while message.tool_calls:
        messages.append(message)
        for tool_call in message.tool_calls:
            fn_name = tool_call.function.name
            fn_args = json.loads(tool_call.function.arguments or "{}")
            result = await _dispatch(fn_name, fn_args)
            messages.append({
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": result,
            })

        # Follow-up call with tool results
        response = await client.chat.completions.create(
            model=AZURE_OPENAI_DEPLOYMENT,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
        )
        message = response.choices[0].message

    return message.content or "I couldn't generate a response. Please try again."
