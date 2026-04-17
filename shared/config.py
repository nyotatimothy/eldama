import os
import json
import logging

import pyodbc
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

# Azure OpenAI
AZURE_OPENAI_ENDPOINT = os.environ["AZURE_OPENAI_ENDPOINT"]
AZURE_OPENAI_API_KEY = os.environ["AZURE_OPENAI_API_KEY"]
AZURE_OPENAI_DEPLOYMENT = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")

# Database
DB_SERVER = os.environ["DB_SERVER"]
DB_NAME = os.environ["DB_NAME"]
DB_USER = os.environ["DB_USER"]
DB_PASSWORD = os.environ["DB_PASSWORD"]
DB_CONNECTION_STRING = (
    f"DRIVER={{ODBC Driver 18 for SQL Server}};"
    f"SERVER={DB_SERVER};"
    f"DATABASE={DB_NAME};"
    f"UID={DB_USER};"
    f"PWD={DB_PASSWORD};"
    f"Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;"
)

# Wrike
WRIKE_ACCESS_TOKEN = os.environ["WRIKE_ACCESS_TOKEN"]
WRIKE_ACCOUNT_ID = os.environ["WRIKE_ACCOUNT_ID"]

# GitHub
GITHUB_PAT = os.environ.get("GITHUB_PAT", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", GITHUB_PAT)
GITHUB_ORG = os.environ["GITHUB_ORG"]
GITHUB_PROJECT_NUMBER = os.environ.get("GITHUB_PROJECT_NUMBER", "6")

# Admin & display
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "timothy.nyottah@ogilvy.africa")
ADMIN_DISPLAY_NAME = os.environ.get("ADMIN_DISPLAY_NAME", "Timothy Nyottah")
BOT_NAME = os.environ.get("BOT_NAME", "Bomet")
ORG_NAME = os.environ.get("ORG_NAME", "Ogilvy Africa")
DEPARTMENT_NAME = os.environ.get("DEPARTMENT_NAME", "Engineering")


def _env_github_config() -> dict:
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        token = (os.environ.get("GITHUB_PAT") or "").strip()

    org = (os.environ.get("GITHUB_ORG") or "").strip()
    project_raw = (os.environ.get("GITHUB_PROJECT_NUMBER") or "").strip()
    try:
        project_number = int(project_raw) if project_raw else None
    except Exception:
        project_number = None

    return {
        "token": token,
        "org": org,
        "project_number": project_number,
    }


def _env_wrike_config() -> dict:
    access_token = (os.environ.get("WRIKE_ACCESS_TOKEN") or "").strip()
    folder_id = (os.environ.get("WRIKE_FOLDER_ID") or "").strip()
    if not folder_id:
        # Keep legacy behavior compatible where account id was previously used.
        folder_id = (os.environ.get("WRIKE_ACCOUNT_ID") or "").strip()
    webhook_url = (os.environ.get("WRIKE_WEBHOOK_URL") or "").strip()

    return {
        "access_token": access_token,
        "folder_id": folder_id,
        "webhook_url": webhook_url,
    }


def _env_ai_agent_configs() -> list:
    api_key = (os.environ.get("AZURE_OPENAI_API_KEY") or "").strip()
    endpoint = (os.environ.get("AZURE_OPENAI_ENDPOINT") or "").strip()
    model = (os.environ.get("AZURE_OPENAI_DEPLOYMENT") or "").strip()

    if not api_key and not endpoint and not model:
        return []

    return [
        {
            "id": None,
            "name": "Default AI Agent",
            "provider": "azure_openai",
            "api_key": api_key,
            "model": model,
            "endpoint_url": endpoint,
            "enabled": True,
            "timeout_seconds": None,
            "temperature": None,
            "notes": "",
        }
    ]


def _safe_db_connection():
    try:
        return pyodbc.connect(DB_CONNECTION_STRING)
    except Exception:
        return None


def _decrypt_secret_value(encrypted_value: str) -> str:
    # Use shared.db decryptor to ensure same key/cipher behavior is used.
    try:
        from shared import db as shared_db  # local import to avoid circular import on module load

        decrypt_fn = getattr(shared_db, "_decrypt_secret", None)
        if callable(decrypt_fn):
            return decrypt_fn(encrypted_value)
    except Exception:
        pass
    return ""


def get_github_config() -> dict:
    """DB-first, env-fallback GitHub config resolver.

    Returns:
        {"token": str, "org": str, "project_number": Optional[int]}
    """
    env_cfg = _env_github_config()

    conn = _safe_db_connection()
    if conn is None:
        return env_cfg

    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT TOP (1)
                i.id,
                i.github_org,
                i.github_project_number,
                s.encrypted_value
            FROM integrations i
            LEFT JOIN integration_secret_values s
                ON s.integration_id = i.id
               AND LOWER(s.field_key) IN ('access_token', 'token', 'api_key')
            WHERE LOWER(i.integration_type) = 'github'
              AND i.enabled = 1
            ORDER BY i.id ASC
            """
        )
        row = cursor.fetchone()
        if not row:
            return env_cfg

        db_org = (row[1] or "").strip() if row[1] is not None else ""
        db_project_number = row[2]
        encrypted_token = row[3] if len(row) > 3 else None
        db_token = _decrypt_secret_value(str(encrypted_token)) if encrypted_token else ""

        token = db_token or env_cfg["token"]
        org = db_org or env_cfg["org"]
        project_number = db_project_number if db_project_number is not None else env_cfg["project_number"]

        return {
            "token": token,
            "org": org,
            "project_number": project_number,
        }
    except Exception:
        return env_cfg
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_wrike_config() -> dict:
    """DB-first, env-fallback Wrike config resolver.

    Returns:
        {"access_token": str, "folder_id": str, "webhook_url": str}
    """
    env_cfg = _env_wrike_config()

    conn = _safe_db_connection()
    if conn is None:
        return env_cfg

    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT TOP (1)
                i.id,
                i.wrike_folder_id,
                i.wrike_webhook_url,
                s.encrypted_value
            FROM integrations i
            LEFT JOIN integration_secret_values s
                ON s.integration_id = i.id
               AND LOWER(s.field_key) IN ('access_token', 'token', 'api_key')
            WHERE LOWER(i.integration_type) = 'wrike'
              AND i.enabled = 1
            ORDER BY i.id ASC
            """
        )
        row = cursor.fetchone()
        if not row:
            return env_cfg

        db_folder_id = (row[1] or "").strip() if row[1] is not None else ""
        db_webhook_url = (row[2] or "").strip() if row[2] is not None else ""
        encrypted_token = row[3] if len(row) > 3 else None
        db_access_token = _decrypt_secret_value(str(encrypted_token)) if encrypted_token else ""

        return {
            "access_token": db_access_token or env_cfg["access_token"],
            "folder_id": db_folder_id or env_cfg["folder_id"],
            "webhook_url": db_webhook_url or env_cfg["webhook_url"],
        }
    except Exception:
        return env_cfg
    finally:
        try:
            conn.close()
        except Exception:
            pass


def get_ai_agent_configs() -> list:
    """DB-first, env-fallback AI agent config resolver.

    Returns:
        [
            {
                "id": Optional[int],
                "name": str,
                "provider": str,
                "api_key": str,
                "model": str,
                "endpoint_url": str,
                "enabled": bool,
                "timeout_seconds": Optional[int],
                "temperature": Optional[float],
                "notes": str,
            }
        ]
    """
    env_cfg = _env_ai_agent_configs()

    conn = _safe_db_connection()
    if conn is None:
        return env_cfg

    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                i.id,
                i.display_name,
                i.ai_provider,
                i.ai_model,
                i.ai_endpoint_url,
                i.enabled,
                i.ai_timeout_seconds,
                i.ai_temperature,
                i.config_json,
                (
                    SELECT TOP (1) s.encrypted_value
                    FROM integration_secret_values s
                    WHERE s.integration_id = i.id
                      AND LOWER(s.field_key) IN ('api_key', 'access_token', 'token')
                    ORDER BY CASE LOWER(s.field_key)
                        WHEN 'api_key' THEN 0
                        WHEN 'access_token' THEN 1
                        ELSE 2
                    END ASC
                ) AS encrypted_secret
            FROM integrations i
            WHERE LOWER(i.integration_type) = 'ai_agent'
              AND i.enabled = 1
            ORDER BY i.id ASC
            """
        )
        rows = cursor.fetchall() or []
        if not rows:
            return env_cfg

        items = []
        for row in rows:
            config_json = row[8]
            notes = ""
            if config_json:
                try:
                    parsed = json.loads(config_json)
                    if isinstance(parsed, dict):
                        notes = str(parsed.get("notes") or parsed.get("description") or "")
                except Exception:
                    notes = ""

            encrypted_secret = row[9] if len(row) > 9 else None
            api_key = _decrypt_secret_value(str(encrypted_secret)) if encrypted_secret else ""

            items.append(
                {
                    "id": row[0],
                    "name": (row[1] or "").strip() if row[1] is not None else "",
                    "provider": (row[2] or "").strip() if row[2] is not None else "",
                    "api_key": api_key,
                    "model": (row[3] or "").strip() if row[3] is not None else "",
                    "endpoint_url": (row[4] or "").strip() if row[4] is not None else "",
                    "enabled": bool(row[5]),
                    "timeout_seconds": row[6],
                    "temperature": row[7],
                    "notes": notes,
                }
            )

        return items
    except Exception:
        return env_cfg
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _integration_exists(integration_type: str) -> bool:
    conn = _safe_db_connection()
    if conn is None:
        return False

    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT TOP (1) 1
            FROM integrations
            WHERE LOWER(integration_type) = ?
            """,
            integration_type.lower(),
        )
        return cursor.fetchone() is not None
    except Exception:
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def seed_integrations_from_env() -> None:
    """Seed GitHub/Wrike integration rows from env once if absent.

    Silent no-op when DB is unavailable.
    """
    try:
        from shared import db as shared_db  # local import avoids circular at module import time
    except Exception:
        logger.info("Integrations seed skipped: DB module unavailable.")
        return

    try:
        github_exists = _integration_exists("github")
        github_cfg = _env_github_config()
        if github_exists:
            logger.info("Integrations seed skipped: github integration already exists.")
        elif github_cfg["token"]:
            created = shared_db.create_integration(
                integration_type="github",
                display_name="GitHub",
                enabled=True,
                org=github_cfg["org"] or None,
                project_number=github_cfg["project_number"],
                folder_id=None,
                webhook_url=None,
                provider=None,
                model=None,
                endpoint_url=None,
                timeout_seconds=None,
                temperature=None,
                config_json=None,
                created_by_engineer_id=None,
            )
            integration_id = (created or {}).get("id")
            if integration_id:
                shared_db.upsert_integration_secret(int(integration_id), "access_token", github_cfg["token"], "token")
                logger.info("Integrations seed completed: github seeded from env.")
        else:
            logger.info("Integrations seed skipped: github token env not set.")

        wrike_exists = _integration_exists("wrike")
        wrike_cfg = _env_wrike_config()
        if wrike_exists:
            logger.info("Integrations seed skipped: wrike integration already exists.")
        elif wrike_cfg["access_token"]:
            created = shared_db.create_integration(
                integration_type="wrike",
                display_name="Wrike",
                enabled=True,
                org=None,
                project_number=None,
                folder_id=wrike_cfg["folder_id"] or None,
                webhook_url=wrike_cfg["webhook_url"] or None,
                provider=None,
                model=None,
                endpoint_url=None,
                timeout_seconds=None,
                temperature=None,
                config_json=None,
                created_by_engineer_id=None,
            )
            integration_id = (created or {}).get("id")
            if integration_id:
                shared_db.upsert_integration_secret(int(integration_id), "access_token", wrike_cfg["access_token"], "token")
                logger.info("Integrations seed completed: wrike seeded from env.")
        else:
            logger.info("Integrations seed skipped: wrike access token env not set.")
    except Exception:
        # Silent failure by design to preserve runtime behavior.
        logger.info("Integrations seed skipped due to DB unavailability or migration state.")
