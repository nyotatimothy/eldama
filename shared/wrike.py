"""
Wrike API integration — reads tasks, projects and blockers.
"""
import httpx
from shared.config import get_wrike_config

BASE_URL = "https://www.wrike.com/api/v4"


def _wrike_access_token() -> str:
    cfg = get_wrike_config()
    return cfg.get("access_token") or ""


def _wrike_folder_id() -> str:
    cfg = get_wrike_config()
    return cfg.get("folder_id") or ""


async def _get(path: str, params: dict = None) -> dict:
    async with httpx.AsyncClient() as client:
        headers = {"Authorization": f"Bearer {_wrike_access_token()}"}
        r = await client.get(f"{BASE_URL}{path}", headers=headers, params=params or {})
        r.raise_for_status()
        return r.json()


async def get_wrike_tasks_for_engineer(email: str) -> list:
    """Return active Wrike tasks assigned to an engineer by their email."""
    try:
        # Get all contacts and find the one matching the email
        contacts = await _get("/contacts", {"me": "false"})
        contact_id = None
        for c in contacts.get("data", []):
            profiles = c.get("profiles", [])
            for p in profiles:
                if p.get("email", "").lower() == email.lower():
                    contact_id = c["id"]
                    break
            if contact_id:
                break

        if not contact_id:
            return []

        tasks = await _get("/tasks", {
            "assignees": contact_id,
            "status": "Active",
            "fields": '["description","assignees","status","dates","parentIds"]',
        })
        return [
            {
                "title": t.get("title"),
                "status": t.get("status"),
                "due": t.get("dates", {}).get("due"),
                "id": t.get("id"),
            }
            for t in tasks.get("data", [])
        ]
    except Exception as e:
        return [{"error": str(e)}]


async def get_wrike_project_status(project_name: str) -> list:
    """Return tasks in a Wrike folder/project matching the project name."""
    try:
        folder_root = _wrike_folder_id()
        folders = await _get(f"/accounts/{folder_root}/folders", {
            "fields": '["title","project","childIds"]'
        })
        folder_id = None
        for f in folders.get("data", []):
            if project_name.lower() in f.get("title", "").lower():
                folder_id = f["id"]
                break

        if not folder_id:
            return [{"message": f"No Wrike project found matching '{project_name}'"}]

        tasks = await _get(f"/folders/{folder_id}/tasks", {
            "fields": '["assignees","status","dates"]'
        })
        summary = {}
        for t in tasks.get("data", []):
            s = t.get("status", "Unknown")
            summary[s] = summary.get(s, 0) + 1

        return [{"project": project_name, "task_counts_by_status": summary}]
    except Exception as e:
        return [{"error": str(e)}]
