import pyodbc
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import re
from typing import List, Optional, Dict, Any
import os
import logging
from cryptography.fernet import Fernet
from shared.config import DB_CONNECTION_STRING

logger = logging.getLogger(__name__)

# ─── Integrations Hub Encryption ─────────────────────────────────────────────

def _get_encryption_key() -> bytes:
    """Get or generate integration encryption key from environment."""
    key = os.environ.get("INTEGRATION_SECRET_KEY")
    if key:
        return key.encode() if isinstance(key, str) else key
    
    # Generate a key for development if not configured
    generated_key = Fernet.generate_key()
    logger.warning(
        "INTEGRATION_SECRET_KEY not set; generated temporary key for development. "
        "Set INTEGRATION_SECRET_KEY in environment for production."
    )
    return generated_key


_ENCRYPTION_KEY = _get_encryption_key()
_CIPHER = Fernet(_ENCRYPTION_KEY)


def _encrypt_secret(plaintext: str) -> str:
    """Encrypt a secret value using Fernet symmetric encryption."""
    if not plaintext:
        return ""
    encrypted = _CIPHER.encrypt(plaintext.encode())
    return encrypted.decode('utf-8')


def _decrypt_secret(encrypted_text: str) -> str:
    """Decrypt a secret value from Fernet ciphertext."""
    if not encrypted_text:
        return ""
    try:
        decrypted = _CIPHER.decrypt(encrypted_text.encode())
        return decrypted.decode('utf-8')
    except Exception as e:
        logger.error(f"Failed to decrypt secret: {e}")
        return ""


def _mask_secret(plaintext: str, value_type: str = "api_key") -> str:
    """Generate a masked display version of a secret (first 4 + last 4 chars with xxx in middle)."""
    if not plaintext or len(plaintext) < 8:
        return "***" if plaintext else None
    
    # Handle different secret types with appropriate masking
    if value_type in ("api_key", "token", "bearer_token", "password"):
        return f"{plaintext[:4]}...{plaintext[-4:]}"
    elif value_type == "url":
        return plaintext  # URLs are not masked (not secret)
    else:
        return f"{plaintext[:4]}...{plaintext[-4:]}"


def _current_week_of() -> date:
    """Return the Monday of the current week."""
    today = date.today()
    return today - timedelta(days=today.weekday())


@contextmanager
def get_connection():
    conn = pyodbc.connect(DB_CONNECTION_STRING)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Departments ───────────────────────────────────────────────────────────────

def add_department(name: str, admin_email: str, bot_name: str = "Bomet"):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            IF NOT EXISTS (SELECT 1 FROM departments WHERE LOWER(name)=?)
            INSERT INTO departments (name, admin_email, bot_name) VALUES (?, ?, ?)
        """, name.lower(), name, admin_email.lower(), bot_name)


def get_all_departments():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name, admin_email, bot_name FROM departments ORDER BY name")
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_department_by_admin_email(email: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, name, admin_email, bot_name FROM departments WHERE LOWER(admin_email) = ?",
            email.lower()
        )
        row = cursor.fetchone()
        return dict(zip([c[0] for c in cursor.description], row)) if row else None


# ── Engineers ──────────────────────────────────────────────────────────────────

def ensure_password_hash_column():
    """Idempotently add password_hash column to engineers if it doesn't exist."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            IF NOT EXISTS (
                SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = 'dbo'
                  AND TABLE_NAME = 'engineers'
                  AND COLUMN_NAME = 'password_hash'
            )
            ALTER TABLE dbo.engineers ADD password_hash NVARCHAR(255) NULL
            """
        )


def get_engineer_by_email(email: str):
    """Fetch engineer record including password_hash for authentication."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, name, email, role, phone_number, password_hash
            FROM engineers
            WHERE LOWER(email) = ?
            """,
            (email or "").strip().lower(),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([c[0] for c in cursor.description], row))


def set_engineer_password(engineer_id: int, password_hash: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE engineers SET password_hash = ? WHERE id = ?",
            password_hash,
            engineer_id,
        )


def get_stakeholder_by_login_username(username: str):
    """Fetch stakeholder by login username for stakeholder portal authentication."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, name, email, role, type, organisation, login_username, phone_number, password_hash
            FROM stakeholders
            WHERE LOWER(login_username) = ?
            """,
            (username or "").strip().lower(),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([c[0] for c in cursor.description], row))


def set_stakeholder_login_credentials(stakeholder_id: int, login_username: str, phone_number: str, password_hash: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE stakeholders
            SET login_username = ?, phone_number = ?, password_hash = ?
            WHERE id = ?
            """,
            (login_username or "").strip().lower(),
            phone_number,
            password_hash,
            stakeholder_id,
        )
        if cursor.rowcount == 0:
            raise ValueError("stakeholder_id not found")


def upsert_github_commits(commits: list[dict]):
    if not commits:
        return 0

    with get_connection() as conn:
        cursor = conn.cursor()
        synced = 0
        for item in commits:
            cursor.execute(
                """
                MERGE github_commits AS target
                USING (
                    SELECT
                        ? AS repo_id,
                        ? AS sha,
                        ? AS repo_owner,
                        ? AS repo_name,
                        ? AS message,
                        ? AS author_name,
                        ? AS author_email,
                        ? AS authored_at,
                        ? AS committed_at,
                        ? AS html_url
                ) AS source
                ON target.repo_id = source.repo_id AND target.sha = source.sha
                WHEN MATCHED THEN UPDATE SET
                    repo_owner = source.repo_owner,
                    repo_name = source.repo_name,
                    message = source.message,
                    author_name = source.author_name,
                    author_email = source.author_email,
                    authored_at = source.authored_at,
                    committed_at = source.committed_at,
                    html_url = source.html_url,
                    synced_at = SYSUTCDATETIME()
                WHEN NOT MATCHED THEN INSERT
                    (repo_id, repo_owner, repo_name, sha, message, author_name, author_email, authored_at, committed_at, html_url)
                VALUES
                    (source.repo_id, source.repo_owner, source.repo_name, source.sha, source.message, source.author_name, source.author_email, source.authored_at, source.committed_at, source.html_url);
                """,
                item.get("repo_id"),
                item.get("sha"),
                item.get("repo_owner"),
                item.get("repo_name"),
                item.get("message"),
                item.get("author_name"),
                item.get("author_email"),
                item.get("authored_at"),
                item.get("committed_at"),
                item.get("html_url"),
            )
            synced += 1
        return synced


def get_all_engineers():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name, email, role, teams_id FROM engineers ORDER BY name")
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_engineers_api_list():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                e.id,
                e.name,
                e.email,
                e.role,
                e.phone_number,
                COUNT(DISTINCT ep.project_id) AS project_count
            FROM engineers e
            LEFT JOIN engineer_projects ep ON ep.engineer_id = e.id
            GROUP BY e.id, e.name, e.email, e.role, e.phone_number
            ORDER BY e.name
            """
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_engineer_by_id_full(engineer_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, name, email, role, phone_number
            FROM engineers
            WHERE id = ?
            """,
            engineer_id,
        )
        row = cursor.fetchone()
        if not row:
            return None

        engineer = dict(zip([c[0] for c in cursor.description], row))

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
        projects = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        return {
            "engineer": engineer,
            "projects": projects,
        }


def get_updates_by_engineer(engineer_id: int, limit: int = 5):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT TOP (?)
                pu.id,
                pu.update_date,
                pu.update_text,
                pu.created_at,
                p.id AS project_id,
                p.name AS project_name,
                c.id AS client_id,
                c.name AS client_name
            FROM project_updates pu
            JOIN projects p ON p.id = pu.project_id
            JOIN clients c ON c.id = p.client_id
            WHERE pu.engineer_id = ?
            ORDER BY pu.update_date DESC, pu.created_at DESC
            """,
            limit,
            engineer_id,
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_engineer_work_in_progress(engineer_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute(
            """
            SELECT TOP (3)
                pu.update_text,
                pu.update_date,
                p.name AS project_name,
                c.name AS client_name
            FROM project_updates pu
            LEFT JOIN projects p ON p.id = pu.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE pu.engineer_id = ?
                            AND LOWER(COALESCE(p.name, '')) NOT LIKE '%feed%'
                            AND LOWER(COALESCE(c.name, '')) NOT LIKE '%feed%'
                            AND LOWER(COALESCE(pu.update_text, '')) NOT LIKE '%feed%'
            ORDER BY pu.update_date DESC, pu.created_at DESC
            """,
            engineer_id,
        )
        recent_updates = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]

        cursor.execute(
            """
            SELECT
                pu.update_text,
                pu.update_date,
                p.name AS project_name,
                c.name AS client_name
            FROM project_updates pu
            LEFT JOIN projects p ON p.id = pu.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE pu.engineer_id = ?
              AND pu.update_date >= DATEADD(day, -7, CAST(GETDATE() AS date))
                            AND LOWER(COALESCE(p.name, '')) NOT LIKE '%feed%'
                            AND LOWER(COALESCE(c.name, '')) NOT LIKE '%feed%'
                            AND LOWER(COALESCE(pu.update_text, '')) NOT LIKE '%feed%'
            ORDER BY pu.update_date DESC, pu.created_at DESC
            """,
            engineer_id,
        )
        current_tasks = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]

        cursor.execute(
            """
            SELECT
                pu.update_text,
                pu.update_date,
                p.name AS project_name,
                c.name AS client_name
            FROM project_updates pu
            LEFT JOIN projects p ON p.id = pu.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE pu.engineer_id = ?
                            AND LOWER(COALESCE(p.name, '')) NOT LIKE '%feed%'
                            AND LOWER(COALESCE(c.name, '')) NOT LIKE '%feed%'
                            AND LOWER(COALESCE(pu.update_text, '')) NOT LIKE '%feed%'
              AND (
                  LOWER(COALESCE(pu.update_text, '')) LIKE '%blocked%'
                  OR LOWER(COALESCE(pu.update_text, '')) LIKE '%blocker%'
                  OR LOWER(COALESCE(pu.update_text, '')) LIKE '%waiting%'
                  OR LOWER(COALESCE(pu.update_text, '')) LIKE '%pending%'
                  OR LOWER(COALESCE(pu.update_text, '')) LIKE '%stuck%'
              )
            ORDER BY pu.update_date DESC, pu.created_at DESC
            """,
            engineer_id,
        )
        blockers = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]

        upcoming = [
            {
                "update_text": "Prepare stakeholder review deck and circulate by EOD.",
                "update_date": date.today().isoformat(),
                "project_name": "AAR Insurance (Obrio 3-month trial / PoV)",
                "client_name": "AAR Insurance",
            },
            {
                "update_text": "Finalize QA sign-off checklist before go-live.",
                "update_date": date.today().isoformat(),
                "project_name": "KCB (Optimus)",
                "client_name": "KCB",
            },
        ]

        return {
            "recent_updates": recent_updates,
            "current_tasks": current_tasks,
            "blockers": blockers,
            "upcoming": upcoming,
        }


def upsert_engineer(name: str, email: str, role: str, teams_id: str, department_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            MERGE engineers AS target
            USING (SELECT ? AS email) AS source ON target.email = source.email
            WHEN MATCHED THEN UPDATE SET name=?, role=?, teams_id=?, department_id=?
            WHEN NOT MATCHED THEN INSERT (name, email, role, teams_id, department_id)
                             VALUES (?, ?, ?, ?, ?);
        """, email.lower(), name, role, teams_id, department_id,
             name, email.lower(), role, teams_id, department_id)


# ── Clients ────────────────────────────────────────────────────────────────────

def get_all_clients():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name FROM clients ORDER BY name")
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_clients_api_list():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                c.id,
                c.name,
                c.industry,
                c.contact_person,
                c.contact_email,
                COUNT(DISTINCT p.id) AS project_count
            FROM clients c
            LEFT JOIN projects p ON p.client_id = c.id
            GROUP BY c.id, c.name, c.industry, c.contact_person, c.contact_email
            ORDER BY c.name
            """
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_client_by_id_full(client_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, name, industry, contact_person, contact_email
            FROM clients
            WHERE id = ?
            """,
            client_id,
        )
        row = cursor.fetchone()
        if not row:
            return None

        client = dict(zip([c[0] for c in cursor.description], row))

        cursor.execute(
            """
            SELECT
                p.id,
                p.name AS project_name,
                p.type,
                p.stage,
                COALESCE(el.name, p.engineering_lead_raw, '') AS engineering_lead
            FROM projects p
            LEFT JOIN engineers el ON el.id = p.engineering_lead_id
            WHERE p.client_id = ?
            ORDER BY p.name
            """,
            client_id,
        )
        projects = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        return {
            "client": client,
            "projects": projects,
        }


def create_client(name: str, industry: str = None, contact_person: str = None, contact_email: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT TOP 1 id FROM clients WHERE LOWER(name) = ?",
            name.lower(),
        )
        if cursor.fetchone():
            raise ValueError("A client with this name already exists.")

        cursor.execute(
            """
            INSERT INTO clients (name, industry, contact_person, contact_email, created_at, updated_at)
            OUTPUT INSERTED.id
            VALUES (?, ?, ?, ?, SYSUTCDATETIME(), SYSUTCDATETIME())
            """,
            name,
            industry,
            contact_person,
            contact_email.lower() if contact_email else None,
        )
        client_id = cursor.fetchone()[0]
        cursor.execute(
            """
            SELECT id, name, industry, contact_person, contact_email
            FROM clients
            WHERE id = ?
            """,
            client_id,
        )
        row = cursor.fetchone()
        client = dict(zip([c[0] for c in cursor.description], row)) if row else None
        return {"client": client}


def update_client_by_id(
    client_id: int,
    name: str,
    industry: str = None,
    contact_person: str = None,
    contact_email: str = None,
):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM clients WHERE id = ?", client_id)
        if not cursor.fetchone():
            raise ValueError("client_id not found")

        cursor.execute(
            "SELECT id FROM clients WHERE LOWER(name) = ? AND id <> ?",
            name.lower(),
            client_id,
        )
        if cursor.fetchone():
            raise ValueError("A client with this name already exists.")

        cursor.execute(
            """
            UPDATE clients
            SET
                name = ?,
                industry = ?,
                contact_person = ?,
                contact_email = ?,
                updated_at = SYSUTCDATETIME()
            WHERE id = ?
            """,
            name,
            industry,
            contact_person,
            contact_email.lower() if contact_email else None,
            client_id,
        )
        cursor.execute(
            """
            SELECT id, name, industry, contact_person, contact_email
            FROM clients
            WHERE id = ?
            """,
            client_id,
        )
        row = cursor.fetchone()
        client = dict(zip([c[0] for c in cursor.description], row)) if row else None
        return {"client": client}


def delete_client_by_id(client_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name FROM clients WHERE id = ?", client_id)
        row = cursor.fetchone()
        if not row:
            raise ValueError("client_id not found")

        client_name = row[1]

        cursor.execute("SELECT COUNT(1) FROM projects WHERE client_id = ?", client_id)
        linked_projects = int(cursor.fetchone()[0] or 0)
        if linked_projects > 0:
            raise ValueError(
                f"Cannot delete {client_name}. This client has {linked_projects} linked project(s). Remove or reassign those projects first."
            )

        cursor.execute("DELETE FROM clients WHERE id = ?", client_id)
        return {
            "deleted": True,
            "client_id": client_id,
            "client_name": client_name,
        }


def get_project_updates_by_project(project_id: int, limit: int = 5):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT TOP (?)
                pu.id,
                pu.update_date,
                pu.update_text,
                pu.created_at,
                e.id AS engineer_id,
                e.name AS engineer_name
            FROM project_updates pu
            JOIN engineers e ON e.id = pu.engineer_id
            WHERE pu.project_id = ?
            ORDER BY pu.update_date DESC, pu.created_at DESC
            """,
            limit,
            project_id,
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_lookup_catalog():
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id, name FROM engineers ORDER BY name")
        engineers = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

        cursor.execute("SELECT id, name FROM clients ORDER BY name")
        clients = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

        cursor.execute("SELECT id, name FROM projects ORDER BY name")
        projects = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

        return {
            "engineers": engineers,
            "clients": clients,
            "projects": projects,
        }


def add_client(name: str, department_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            IF NOT EXISTS (SELECT 1 FROM clients WHERE name=? AND (department_id=? OR (department_id IS NULL AND ? IS NULL)))
            INSERT INTO clients (name, department_id) VALUES (?, ?)
        """, name, department_id, department_id, name, department_id)


def upsert_client_profile(
    name: str,
    industry: str = None,
    contact_person: str = None,
    contact_email: str = None,
    department_id: int = None,
):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT TOP 1 id FROM clients WHERE LOWER(name) = ?", name.lower())
        row = cursor.fetchone()

        if row:
            cursor.execute(
                """
                UPDATE clients
                SET industry = ?,
                    contact_person = ?,
                    contact_email = ?,
                    department_id = ?,
                    updated_at = SYSUTCDATETIME()
                WHERE id = ?
                """,
                industry,
                contact_person,
                contact_email.lower() if contact_email else None,
                department_id,
                row[0],
            )
            return row[0], "updated"

        cursor.execute(
            """
            INSERT INTO clients (name, industry, contact_person, contact_email, department_id, created_at, updated_at)
            OUTPUT INSERTED.id
            VALUES (?, ?, ?, ?, ?, SYSUTCDATETIME(), SYSUTCDATETIME())
            """,
            name,
            industry,
            contact_person,
            contact_email.lower() if contact_email else None,
            department_id,
        )
        return cursor.fetchone()[0], "inserted"


# ── Projects ───────────────────────────────────────────────────────────────────

def get_all_projects():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id, p.name, p.status, c.name AS client
            FROM projects p JOIN clients c ON p.client_id = c.id
            ORDER BY c.name, p.name
        """)
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_projects_api_list():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                p.id,
                p.name,
                c.name AS client_name,
                COALESCE(el.name, p.engineering_lead_raw, '') AS engineering_lead,
                p.stage,
                p.type
            FROM projects p
            JOIN clients c ON c.id = p.client_id
            LEFT JOIN engineers el ON el.id = p.engineering_lead_id
            ORDER BY c.name, p.name
            """
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_project_by_id_full(project_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'priority_rank')")
        has_priority_rank = cursor.fetchone()[0] is not None
        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'due_date')")
        has_due_date = cursor.fetchone()[0] is not None

        priority_select = "p.priority_rank" if has_priority_rank else "CAST(NULL AS INT) AS priority_rank"
        due_date_select = "p.due_date" if has_due_date else "CAST(NULL AS DATE) AS due_date"

        cursor.execute(
            f"""
            SELECT
                p.id,
                p.name,
                p.status,
                p.type,
                p.stage,
                {priority_select},
                {due_date_select},
                p.workstream,
                p.commercial_status,
                p.risks,
                p.business_owner,
                COALESCE(el.name, p.engineering_lead_raw, '') AS engineering_lead,
                p.your_role,
                p.brief_context,
                p.repo_links,
                p.staging_link,
                p.prod_link,
                c.id AS client_id,
                c.name AS client_name
            FROM projects p
            JOIN clients c ON c.id = p.client_id
            LEFT JOIN engineers el ON el.id = p.engineering_lead_id
            WHERE p.id = ?
            """,
            project_id,
        )
        row = cursor.fetchone()
        if not row:
            return None

        project = dict(zip([c[0] for c in cursor.description], row))

        cursor.execute(
            """
            SELECT e.id, e.name, e.email, e.role
            FROM engineer_projects ep
            JOIN engineers e ON e.id = ep.engineer_id
            WHERE ep.project_id = ?
            ORDER BY e.name
            """,
            project_id,
        )
        engineers = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        cursor.execute("SELECT COL_LENGTH('dbo.project_stakeholders', 'link_role')")
        has_link_role = cursor.fetchone()[0] is not None

        if has_link_role:
            cursor.execute(
                """
                SELECT s.id, s.name, s.email, s.type, s.role AS stakeholder_role, ps.link_role
                FROM project_stakeholders ps
                JOIN stakeholders s ON s.id = ps.stakeholder_id
                WHERE ps.project_id = ?
                ORDER BY s.name
                """,
                project_id,
            )
        else:
            cursor.execute(
                """
                SELECT s.id, s.name, s.email, s.type, s.role AS stakeholder_role,
                       CAST(NULL AS NVARCHAR(100)) AS link_role
                FROM project_stakeholders ps
                JOIN stakeholders s ON s.id = ps.stakeholder_id
                WHERE ps.project_id = ?
                ORDER BY s.name
                """,
                project_id,
            )

        stakeholders = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        return {
            "project": project,
            "engineers": engineers,
            "stakeholders": stakeholders,
        }


def create_project_from_ui(
    name: str,
    client_id: int = None,
    client_name: str = None,
    project_type: str = None,
    stage: str = None,
    engineering_lead_id: int = None,
    engineering_lead_name: str = None,
    commercial_status: str = None,
    brief_context: str = None,
    risks: str = None,
    priority_rank: int = None,
    due_date: str = None,
    repo_links: str = None,
    staging_link: str = None,
    prod_link: str = None,
):
    inserted_id = None
    with get_connection() as conn:
        cursor = conn.cursor()

        # Resolve client from id or name.
        resolved_client_id = None
        if client_id is not None:
            cursor.execute("SELECT id FROM clients WHERE id = ?", client_id)
            row = cursor.fetchone()
            if not row:
                raise ValueError("client_id not found")
            resolved_client_id = int(row[0])
        elif client_name:
            cursor.execute("SELECT TOP 1 id FROM clients WHERE LOWER(name) = ?", client_name.lower())
            row = cursor.fetchone()
            if not row:
                raise ValueError("client_name not found")
            resolved_client_id = int(row[0])
        else:
            raise ValueError("client_id or client_name is required")

        # Resolve engineering lead from id or provided name.
        resolved_lead_id = None
        resolved_lead_name = None
        if engineering_lead_id is not None:
            cursor.execute("SELECT id, name FROM engineers WHERE id = ?", engineering_lead_id)
            row = cursor.fetchone()
            if not row:
                raise ValueError("engineering_lead_id not found")
            resolved_lead_id = int(row[0])
            resolved_lead_name = row[1]
        elif engineering_lead_name:
            cursor.execute("SELECT TOP 1 id, name FROM engineers WHERE LOWER(name) = ?", engineering_lead_name.lower())
            row = cursor.fetchone()
            if row:
                resolved_lead_id = int(row[0])
                resolved_lead_name = row[1]

        cursor.execute("SELECT TOP 1 id FROM projects WHERE LOWER(name) = ? AND client_id = ?", name.lower(), resolved_client_id)
        if cursor.fetchone():
            raise ValueError("A project with this name already exists for the selected client.")

        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'register_type')")
        has_register_type = cursor.fetchone()[0] is not None
        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'priority_rank')")
        has_priority_rank = cursor.fetchone()[0] is not None
        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'due_date')")
        has_due_date = cursor.fetchone()[0] is not None

        priority_value = int(priority_rank) if priority_rank is not None else None
        due_date_value = due_date or None

        extra_columns = []
        extra_placeholders = []
        extra_values = []
        if has_priority_rank:
            extra_columns.append("priority_rank")
            extra_placeholders.append("?")
            extra_values.append(priority_value)
        if has_due_date:
            extra_columns.append("due_date")
            extra_placeholders.append("?")
            extra_values.append(due_date_value)

        extra_columns_sql = f", {', '.join(extra_columns)}" if extra_columns else ""
        extra_placeholders_sql = f", {', '.join(extra_placeholders)}" if extra_placeholders else ""

        if has_register_type:
            cursor.execute(
                f"""
                INSERT INTO projects
                (
                    name, client_id, status, type, stage,
                    commercial_status, risks, brief_context,
                    engineering_lead_id, engineering_lead_raw,
                    repo_links, staging_link, prod_link,
                    register_type{extra_columns_sql},
                    created_at, updated_at
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'in-flight'{extra_placeholders_sql}, SYSUTCDATETIME(), SYSUTCDATETIME())
                """,
                name,
                resolved_client_id,
                project_type,
                stage,
                commercial_status,
                risks,
                brief_context,
                resolved_lead_id,
                resolved_lead_name or engineering_lead_name,
                repo_links,
                staging_link,
                prod_link,
                *extra_values,
            )
        else:
            cursor.execute(
                f"""
                INSERT INTO projects
                (
                    name, client_id, status, type, stage,
                    commercial_status, risks, brief_context,
                    engineering_lead_id, engineering_lead_raw,
                    repo_links, staging_link, prod_link{extra_columns_sql},
                    created_at, updated_at
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?{extra_placeholders_sql}, SYSUTCDATETIME(), SYSUTCDATETIME())
                """,
                name,
                resolved_client_id,
                project_type,
                stage,
                commercial_status,
                risks,
                brief_context,
                resolved_lead_id,
                resolved_lead_name or engineering_lead_name,
                repo_links,
                staging_link,
                prod_link,
                *extra_values,
            )

        inserted_id = cursor.fetchone()[0]

    payload = get_project_by_id_full(int(inserted_id))
    return payload


def update_project_by_id(
    project_id: int,
    name: str,
    project_type: str = None,
    stage: str = None,
    commercial_status: str = None,
    risks: str = None,
    priority_rank: int = None,
    due_date: str = None,
    brief_context: str = None,
    repo_links: str = None,
    staging_link: str = None,
    prod_link: str = None,
):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM projects WHERE id = ?", project_id)
        if not cursor.fetchone():
            raise ValueError("project_id not found")

        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'priority_rank')")
        has_priority_rank = cursor.fetchone()[0] is not None
        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'due_date')")
        has_due_date = cursor.fetchone()[0] is not None

        assignments = [
            "name = ?",
            "type = ?",
            "stage = ?",
            "commercial_status = ?",
            "risks = ?",
            "brief_context = ?",
            "repo_links = ?",
            "staging_link = ?",
            "prod_link = ?",
        ]
        params = [
            name,
            project_type,
            stage,
            commercial_status,
            risks,
            brief_context,
            repo_links,
            staging_link,
            prod_link,
        ]

        if has_priority_rank:
            assignments.append("priority_rank = ?")
            params.append(int(priority_rank) if priority_rank is not None else None)

        if has_due_date:
            assignments.append("due_date = ?")
            params.append(due_date or None)

        assignments.append("updated_at = SYSUTCDATETIME()")
        params.append(project_id)

        cursor.execute(
            f"""
            UPDATE projects
            SET {', '.join(assignments)}
            WHERE id = ?
            """,
            *params,
        )

        return get_project_by_id_full(project_id)


def delete_project_by_id(project_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM projects WHERE id = ?", project_id)
        if not cursor.fetchone():
            raise ValueError("project_id not found")

        cursor.execute("UPDATE emails SET related_project_id = NULL WHERE related_project_id = ?", project_id)
        cursor.execute("UPDATE compliance_forms SET project_id = NULL WHERE project_id = ?", project_id)
        cursor.execute("DELETE FROM project_stakeholders WHERE project_id = ?", project_id)
        cursor.execute("DELETE FROM engineer_projects WHERE project_id = ?", project_id)
        cursor.execute("DELETE FROM project_updates WHERE project_id = ?", project_id)
        cursor.execute("DELETE FROM projects WHERE id = ?", project_id)

        return {"deleted": True, "project_id": project_id}


def link_engineer_to_project(engineer_id: int, project_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM engineers WHERE id = ?", engineer_id)
        if not cursor.fetchone():
            raise ValueError("engineer_id not found")

        cursor.execute("SELECT id FROM projects WHERE id = ?", project_id)
        if not cursor.fetchone():
            raise ValueError("project_id not found")

        cursor.execute(
            "SELECT TOP 1 engineer_id, project_id FROM engineer_projects WHERE engineer_id = ? AND project_id = ?",
            engineer_id,
            project_id,
        )
        if cursor.fetchone():
            return {"created": False, "engineer_id": engineer_id, "project_id": project_id}

        cursor.execute(
            "INSERT INTO engineer_projects (engineer_id, project_id) VALUES (?, ?)",
            engineer_id,
            project_id,
        )

        return {"created": True, "engineer_id": engineer_id, "project_id": project_id}


def unlink_engineer_from_project(engineer_id: int, project_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM engineer_projects WHERE engineer_id = ? AND project_id = ?",
            engineer_id,
            project_id,
        )
        if cursor.rowcount == 0:
            raise ValueError("engineer project link not found")
        return {"deleted": True, "engineer_id": engineer_id, "project_id": project_id}


def assign_engineer_to_project(project_id: int, engineer_id: int):
    """Assign an engineer to a project; no-op if already linked."""
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM projects WHERE id = ?", project_id)
        if not cursor.fetchone():
            raise ValueError("project_id not found")

        cursor.execute("SELECT id FROM engineers WHERE id = ?", engineer_id)
        if not cursor.fetchone():
            raise ValueError("engineer_id not found")

        cursor.execute(
            "SELECT TOP 1 engineer_id, project_id FROM engineer_projects WHERE engineer_id = ? AND project_id = ?",
            engineer_id,
            project_id,
        )
        if cursor.fetchone():
            return {"assigned": False, "engineer_id": engineer_id, "project_id": project_id}

        cursor.execute(
            "INSERT INTO engineer_projects (engineer_id, project_id) VALUES (?, ?)",
            engineer_id,
            project_id,
        )
        return {"assigned": True, "engineer_id": engineer_id, "project_id": project_id}


def remove_engineer_from_project(project_id: int, engineer_id: int):
    """Remove an engineer-project link; no-op if link does not exist."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM engineer_projects WHERE engineer_id = ? AND project_id = ?",
            engineer_id,
            project_id,
        )
        return {
            "removed": cursor.rowcount > 0,
            "engineer_id": engineer_id,
            "project_id": project_id,
        }


def update_engineer_by_id(engineer_id: int, name: str, email: str, role: str = None, phone_number: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM engineers WHERE id = ?", engineer_id)
        if not cursor.fetchone():
            raise ValueError("engineer_id not found")

        cursor.execute(
            """
            UPDATE engineers
            SET
                name = ?,
                email = ?,
                role = ?,
                phone_number = ?
            WHERE id = ?
            """,
            name,
            email.lower() if email else None,
            role,
            phone_number,
            engineer_id,
        )

        return get_engineer_by_id_full(engineer_id)


def delete_engineer_safe(engineer_id: int, reassign_engineer_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name, email FROM engineers WHERE id = ?", engineer_id)
        eng = cursor.fetchone()
        if not eng:
            raise ValueError("engineer_id not found")

        if reassign_engineer_id is not None:
            cursor.execute("SELECT id FROM engineers WHERE id = ?", reassign_engineer_id)
            if not cursor.fetchone():
                raise ValueError("reassign_engineer_id not found")

        # Remove direct assignments.
        cursor.execute("DELETE FROM engineer_projects WHERE engineer_id = ?", engineer_id)
        cursor.execute("DELETE FROM project_updates WHERE engineer_id = ?", engineer_id)

        if reassign_engineer_id is None:
            cursor.execute("DELETE FROM compliance_forms WHERE assigned_to_engineer_id = ?", engineer_id)
        else:
            cursor.execute(
                "UPDATE compliance_forms SET assigned_to_engineer_id = ? WHERE assigned_to_engineer_id = ?",
                reassign_engineer_id,
                engineer_id,
            )

        # Remove engineer from project stakeholders via stakeholder identity match.
        cursor.execute(
            """
            DELETE ps
            FROM project_stakeholders ps
            JOIN stakeholders s ON s.id = ps.stakeholder_id
            WHERE LOWER(ISNULL(s.email, '')) = LOWER(?)
               OR LOWER(ISNULL(s.name, '')) = LOWER(?)
            """,
            eng[2] or "",
            eng[1] or "",
        )

        # Reassign or nullify project leadership.
        if reassign_engineer_id is None:
            cursor.execute("UPDATE projects SET engineering_lead_id = NULL WHERE engineering_lead_id = ?", engineer_id)
        else:
            cursor.execute(
                "UPDATE projects SET engineering_lead_id = ? WHERE engineering_lead_id = ?",
                reassign_engineer_id,
                engineer_id,
            )

        cursor.execute("DELETE FROM engineers WHERE id = ?", engineer_id)

        return {
            "deleted": True,
            "engineer_id": engineer_id,
            "reassigned_to": reassign_engineer_id,
        }


def get_projects_by_client(client_name: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id, p.name, p.status
            FROM projects p JOIN clients c ON p.client_id = c.id
            WHERE LOWER(c.name) LIKE ?
        """, f"%{client_name.lower()}%")
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_projects_by_engineer(email: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id, p.name, p.status, c.name AS client
            FROM projects p
            JOIN clients c ON p.client_id = c.id
            JOIN engineer_projects ep ON ep.project_id = p.id
            JOIN engineers e ON e.id = ep.engineer_id
            WHERE LOWER(e.email) = ?
        """, email.lower())
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


# ── GitHub Project Items ─────────────────────────────────────────────────────

def upsert_github_repo(repo_owner: str, repo_name: str, linked_project_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            MERGE github_repos AS target
            USING (SELECT ? AS repo_owner, ? AS repo_name) AS source
            ON target.repo_owner = source.repo_owner AND target.repo_name = source.repo_name
            WHEN MATCHED THEN
                UPDATE SET linked_project_id = COALESCE(?, target.linked_project_id)
            WHEN NOT MATCHED THEN
                INSERT (repo_owner, repo_name, linked_project_id, created_at)
                VALUES (?, ?, ?, SYSUTCDATETIME());
            """,
            repo_owner,
            repo_name,
            linked_project_id,
            repo_owner,
            repo_name,
            linked_project_id,
        )

        cursor.execute(
            "SELECT id, repo_owner, repo_name, linked_project_id FROM github_repos WHERE repo_owner = ? AND repo_name = ?",
            repo_owner,
            repo_name,
        )
        row = cursor.fetchone()
        return dict(zip([c[0] for c in cursor.description], row)) if row else None


def upsert_github_project_item(item: dict):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            MERGE github_project_items AS target
            USING (
                SELECT
                    ? AS github_project_number,
                    ? AS github_project_item_id
            ) AS source
            ON target.github_project_number = source.github_project_number
               AND target.github_project_item_id = source.github_project_item_id
            WHEN MATCHED THEN
                UPDATE SET
                    repo_id = ?,
                    repo_owner = ?,
                    repo_name = ?,
                    linked_project_id = ?,
                    content_type = ?,
                    github_issue_number = ?,
                    github_node_id = ?,
                    title = ?,
                    body = ?,
                    state = ?,
                    status = ?,
                    labels = ?,
                    milestone = ?,
                    comments_count = ?,
                    closed_at = ?,
                    pr_linked = ?,
                    assignee = ?,
                    html_url = ?,
                    created_at = ?,
                    updated_at = ?,
                    synced_at = SYSUTCDATETIME()
            WHEN NOT MATCHED THEN
                INSERT (
                    github_project_number,
                    github_project_item_id,
                    repo_id,
                    repo_owner,
                    repo_name,
                    linked_project_id,
                    content_type,
                    github_issue_number,
                    github_node_id,
                    title,
                    body,
                    state,
                    status,
                    labels,
                    milestone,
                    comments_count,
                    closed_at,
                    pr_linked,
                    assignee,
                    html_url,
                    created_at,
                    updated_at,
                    synced_at
                )
                VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, SYSUTCDATETIME()
                );
            """,
            item.get("github_project_number"),
            item.get("github_project_item_id"),
            item.get("repo_id"),
            item.get("repo_owner"),
            item.get("repo_name"),
            item.get("linked_project_id"),
            item.get("content_type"),
            item.get("github_issue_number"),
            item.get("github_node_id"),
            item.get("title"),
            item.get("body"),
            item.get("state"),
            item.get("status"),
            item.get("labels"),
            item.get("milestone"),
            item.get("comments_count") or 0,
            item.get("closed_at"),
            1 if item.get("pr_linked") else 0,
            item.get("assignee"),
            item.get("html_url"),
            item.get("created_at"),
            item.get("updated_at"),
            item.get("github_project_number"),
            item.get("github_project_item_id"),
            item.get("repo_id"),
            item.get("repo_owner"),
            item.get("repo_name"),
            item.get("linked_project_id"),
            item.get("content_type"),
            item.get("github_issue_number"),
            item.get("github_node_id"),
            item.get("title"),
            item.get("body"),
            item.get("state"),
            item.get("status"),
            item.get("labels"),
            item.get("milestone"),
            item.get("comments_count") or 0,
            item.get("closed_at"),
            1 if item.get("pr_linked") else 0,
            item.get("assignee"),
            item.get("html_url"),
            item.get("created_at"),
            item.get("updated_at"),
        )


def _assignee_like_clause(assignees: Optional[List[str]]):
    values = [str(a or "").strip().lower() for a in (assignees or []) if str(a or "").strip()]
    if not values:
        return "", []
    clauses = ["LOWER(COALESCE(assignee, '')) LIKE ?" for _ in values]
    params = [f"%{value}%" for value in values]
    return f"({' OR '.join(clauses)})", params


def list_github_project_items(
    project_number: int,
    linked_project_id: int = None,
    state: str = None,
    assignees: Optional[List[str]] = None,
):
    with get_connection() as conn:
        cursor = conn.cursor()
        where = ["github_project_number = ?"]
        params = [project_number]

        if linked_project_id is not None:
            where.append("linked_project_id = ?")
            params.append(linked_project_id)

        if state:
            where.append("state = ?")
            params.append(state)

        assignee_clause, assignee_params = _assignee_like_clause(assignees)
        if assignee_clause:
            where.append(assignee_clause)
            params.extend(assignee_params)

        sql = f"""
            SELECT
                id,
                github_project_number,
                github_project_item_id,
                repo_id,
                repo_owner,
                repo_name,
                linked_project_id,
                content_type,
                github_issue_number,
                github_node_id,
                title,
                body,
                state,
                status,
                labels,
                milestone,
                comments_count,
                closed_at,
                pr_linked,
                assignee,
                html_url,
                created_at,
                updated_at,
                synced_at
            FROM github_project_items
            WHERE {' AND '.join(where)}
            ORDER BY updated_at DESC, id DESC
        """
        cursor.execute(sql, params)
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_all_github_items_view(assignees: Optional[List[str]] = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        where = []
        params = []
        assignee_clause, assignee_params = _assignee_like_clause(assignees)
        if assignee_clause:
            where.append(assignee_clause)
            params.extend(assignee_params)

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        cursor.execute(
            f"""
            SELECT
                i.id,
                i.github_project_number,
                i.github_project_item_id,
                i.github_issue_number,
                i.linked_project_id,
                i.title,
                i.status,
                i.state,
                i.assignee,
                i.html_url,
                i.repo_name,
                p.name AS linked_project_name,
                i.body,
                i.labels,
                i.milestone,
                i.comments_count,
                i.closed_at,
                i.pr_linked,
                i.updated_at,
                i.synced_at
            FROM github_project_items i
            LEFT JOIN projects p ON p.id = i.linked_project_id
            {where_sql}
            ORDER BY i.updated_at DESC, i.id DESC
            """
            ,
            params,
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_engineer_identity(engineer_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, name, email
            FROM engineers
            WHERE id = ?
            """,
            engineer_id,
        )
        row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([c[0] for c in cursor.description], row))


def add_project(name: str, client_name: str, status: str = "active",
                project_type: str = "project", department_id: int = None,
                workstream: str = None, stage: str = None,
                commercial_status: str = None, risks: str = None,
                register_type: str = "in-flight", business_owner: str = None,
                engineering_lead_raw: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM clients WHERE LOWER(name) = ?", client_name.lower())
        row = cursor.fetchone()
        if not row:
            cursor.execute(
                "INSERT INTO clients (name, department_id) OUTPUT INSERTED.id VALUES (?, ?)",
                client_name, department_id
            )
            client_id = cursor.fetchone()[0]
        else:
            client_id = row[0]
        cursor.execute("""
            IF NOT EXISTS (SELECT 1 FROM projects WHERE LOWER(name)=? AND client_id=?)
            INSERT INTO projects
                (name, client_id, status, type, department_id,
                 workstream, stage, commercial_status, risks,
                 register_type, business_owner, engineering_lead_raw)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, name.lower(), client_id,
             name, client_id, status, project_type, department_id,
             workstream, stage, commercial_status, risks,
             register_type, business_owner, engineering_lead_raw)


def upsert_project_profile(
    name: str,
    client_name: str,
    status: str = "active",
    project_type: str = "project",
    workstream: str = None,
    stage: str = None,
    commercial_status: str = None,
    risks: str = None,
    business_owner: str = None,
    engineering_lead_raw: str = None,
    your_role: str = None,
    brief_context: str = None,
    repo_links: str = None,
    staging_link: str = None,
    prod_link: str = None,
    register_type: str = "in-flight",
    department_id: int = None,
):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'register_type')")
        has_register_type = cursor.fetchone()[0] is not None

        cursor.execute("SELECT TOP 1 id FROM clients WHERE LOWER(name)=?", client_name.lower())
        c_row = cursor.fetchone()
        if c_row:
            client_id = c_row[0]
        else:
            cursor.execute(
                "INSERT INTO clients (name, department_id, created_at, updated_at) OUTPUT INSERTED.id VALUES (?, ?, SYSUTCDATETIME(), SYSUTCDATETIME())",
                client_name,
                department_id,
            )
            client_id = cursor.fetchone()[0]

        cursor.execute(
            "SELECT TOP 1 id FROM projects WHERE LOWER(name)=? AND client_id=?",
            name.lower(),
            client_id,
        )
        p_row = cursor.fetchone()

        if p_row:
            if has_register_type:
                cursor.execute(
                    """
                    UPDATE projects
                    SET status = ?,
                        type = ?,
                        workstream = ?,
                        stage = ?,
                        commercial_status = ?,
                        risks = ?,
                        business_owner = ?,
                        engineering_lead_raw = ?,
                        your_role = ?,
                        brief_context = ?,
                        repo_links = ?,
                        staging_link = ?,
                        prod_link = ?,
                        register_type = ?,
                        department_id = COALESCE(?, department_id),
                        updated_at = SYSUTCDATETIME()
                    WHERE id = ?
                    """,
                    status,
                    project_type,
                    workstream,
                    stage,
                    commercial_status,
                    risks,
                    business_owner,
                    engineering_lead_raw,
                    your_role,
                    brief_context,
                    repo_links,
                    staging_link,
                    prod_link,
                    register_type,
                    department_id,
                    p_row[0],
                )
            else:
                cursor.execute(
                    """
                    UPDATE projects
                    SET status = ?,
                        type = ?,
                        workstream = ?,
                        stage = ?,
                        commercial_status = ?,
                        risks = ?,
                        business_owner = ?,
                        engineering_lead_raw = ?,
                        your_role = ?,
                        brief_context = ?,
                        repo_links = ?,
                        staging_link = ?,
                        prod_link = ?,
                        department_id = COALESCE(?, department_id),
                        updated_at = SYSUTCDATETIME()
                    WHERE id = ?
                    """,
                    status,
                    project_type,
                    workstream,
                    stage,
                    commercial_status,
                    risks,
                    business_owner,
                    engineering_lead_raw,
                    your_role,
                    brief_context,
                    repo_links,
                    staging_link,
                    prod_link,
                    department_id,
                    p_row[0],
                )
            return p_row[0], "updated"

        if has_register_type:
            cursor.execute(
                """
                INSERT INTO projects
                (
                    name, client_id, status, type, department_id,
                    workstream, stage, commercial_status, risks,
                    register_type, business_owner, engineering_lead_raw,
                    your_role, brief_context, repo_links, staging_link, prod_link,
                    created_at, updated_at
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, SYSUTCDATETIME(), SYSUTCDATETIME())
                """,
                name,
                client_id,
                status,
                project_type,
                department_id,
                workstream,
                stage,
                commercial_status,
                risks,
                register_type,
                business_owner,
                engineering_lead_raw,
                your_role,
                brief_context,
                repo_links,
                staging_link,
                prod_link,
            )
        else:
            cursor.execute(
                """
                INSERT INTO projects
                (
                    name, client_id, status, type, department_id,
                    workstream, stage, commercial_status, risks,
                    business_owner, engineering_lead_raw,
                    your_role, brief_context, repo_links, staging_link, prod_link,
                    created_at, updated_at
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, SYSUTCDATETIME(), SYSUTCDATETIME())
                """,
                name,
                client_id,
                status,
                project_type,
                department_id,
                workstream,
                stage,
                commercial_status,
                risks,
                business_owner,
                engineering_lead_raw,
                your_role,
                brief_context,
                repo_links,
                staging_link,
                prod_link,
            )
        return cursor.fetchone()[0], "inserted"


def assign_engineer_to_project_legacy(email: str, project_name: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM engineers WHERE LOWER(email) = ?", email.lower())
        eng = cursor.fetchone()
        cursor.execute("SELECT id FROM projects WHERE LOWER(name) = ?", project_name.lower())
        proj = cursor.fetchone()
        if eng and proj:
            cursor.execute("""
                IF NOT EXISTS (SELECT 1 FROM engineer_projects WHERE engineer_id=? AND project_id=?)
                INSERT INTO engineer_projects (engineer_id, project_id) VALUES (?, ?)
            """, eng[0], proj[0], eng[0], proj[0])


def _ensure_project(project_name: str, company: str = None) -> int:
    """Return project id, creating a minimal project record when missing."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM projects WHERE LOWER(name) = ?", project_name.lower())
        row = cursor.fetchone()
        if row:
            return row[0]

        client_name = (company or "Unassigned Company").strip()
        cursor.execute("SELECT id FROM clients WHERE LOWER(name) = ?", client_name.lower())
        c_row = cursor.fetchone()
        if c_row:
            client_id = c_row[0]
        else:
            cursor.execute(
                "INSERT INTO clients (name) OUTPUT INSERTED.id VALUES (?)",
                client_name,
            )
            client_id = cursor.fetchone()[0]

        cursor.execute(
            "INSERT INTO projects (name, client_id, status, type) OUTPUT INSERTED.id VALUES (?, ?, 'active', 'project')",
            project_name,
            client_id,
        )
        return cursor.fetchone()[0]


def _get_or_create_client_id(name: str) -> int:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM clients WHERE LOWER(name) = ?", name.lower())
        row = cursor.fetchone()
        if row:
            return row[0]
        cursor.execute("INSERT INTO clients (name) OUTPUT INSERTED.id VALUES (?)", name)
        return cursor.fetchone()[0]


def _find_engineer_id(ref: str):
    lookup = ref.strip().lower()
    if not lookup:
        return None
    with get_connection() as conn:
        cursor = conn.cursor()
        if "@" in lookup:
            cursor.execute("SELECT TOP 1 id FROM engineers WHERE LOWER(email) = ?", lookup)
        else:
            cursor.execute("SELECT TOP 1 id FROM engineers WHERE LOWER(name) LIKE ?", f"%{lookup}%")
        row = cursor.fetchone()
        return row[0] if row else None


def _find_or_create_stakeholder_id(ref: str):
    lookup = ref.strip()
    if not lookup:
        return None

    with get_connection() as conn:
        cursor = conn.cursor()
        if "@" in lookup:
            email = lookup.lower()
            cursor.execute("SELECT TOP 1 id FROM stakeholders WHERE LOWER(email) = ?", email)
            row = cursor.fetchone()
            if row:
                return row[0]
            name = email.split("@")[0].replace(".", " ").title()
            cursor.execute(
                "INSERT INTO stakeholders (name, email, type) OUTPUT INSERTED.id VALUES (?, ?, 'external')",
                name,
                email,
            )
            return cursor.fetchone()[0]

        cursor.execute("SELECT TOP 1 id FROM stakeholders WHERE LOWER(name) LIKE ?", f"%{lookup.lower()}%")
        row = cursor.fetchone()
        if row:
            return row[0]
        cursor.execute(
            "INSERT INTO stakeholders (name, type) OUTPUT INSERTED.id VALUES (?, 'external')",
            lookup,
        )
        return cursor.fetchone()[0]


def get_project_details(project_name: str, limit: int = 10):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute(
            """
            SELECT TOP 1 p.id, p.name, p.status, c.name AS company,
                   p.engineering_lead_raw, p.business_owner
            FROM projects p
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE LOWER(p.name) LIKE ?
            ORDER BY p.name
            """,
            f"%{project_name.lower()}%",
        )
        row = cursor.fetchone()
        if not row:
            return {
                "project": None,
                "engineers": [],
                "stakeholders": [],
                "entries": [],
            }

        project_id = row[0]
        project = {
            "id": row[0],
            "name": row[1],
            "status": row[2],
            "company": row[3],
            "engineering_lead": row[4],
            "business_owner": row[5],
        }

        cursor.execute(
            """
            SELECT e.name, e.email, e.role
            FROM engineer_projects ep
            JOIN engineers e ON e.id = ep.engineer_id
            WHERE ep.project_id = ?
            ORDER BY e.name
            """,
            project_id,
        )
        engineers = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        cursor.execute(
            """
            SELECT s.name, s.email, s.role, s.organisation
            FROM project_stakeholders ps
            JOIN stakeholders s ON s.id = ps.stakeholder_id
            WHERE ps.project_id = ?
            ORDER BY s.name
            """,
            project_id,
        )
        stakeholders = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        cursor.execute(
            """
            SELECT TOP (?) tag, content, created_at
            FROM context_store
            WHERE LOWER(project_name) = ?
            ORDER BY created_at DESC
            """,
            limit,
            project["name"].lower(),
        )
        entries = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        return {
            "project": project,
            "engineers": engineers,
            "stakeholders": stakeholders,
            "entries": entries,
        }


def save_project_details(
    project_name: str,
    source: str,
    details: str,
    company: str = None,
    engineering_lead: str = None,
    stakeholder_refs: list = None,
    engineer_refs: list = None,
):
    stakeholder_refs = stakeholder_refs or []
    engineer_refs = engineer_refs or []

    project_id = _ensure_project(project_name, company)

    if company:
        client_id = _get_or_create_client_id(company)
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE projects SET client_id = ? WHERE id = ?", client_id, project_id)

    if engineering_lead:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE projects SET engineering_lead_raw = ? WHERE id = ?",
                engineering_lead,
                project_id,
            )

    assigned_engineers = []
    unresolved_engineers = []
    for ref in engineer_refs:
        engineer_id = _find_engineer_id(str(ref))
        if not engineer_id:
            unresolved_engineers.append(ref)
            continue
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                IF NOT EXISTS (SELECT 1 FROM engineer_projects WHERE engineer_id = ? AND project_id = ?)
                INSERT INTO engineer_projects (engineer_id, project_id) VALUES (?, ?)
                """,
                engineer_id,
                project_id,
                engineer_id,
                project_id,
            )
        assigned_engineers.append(ref)

    assigned_stakeholders = []
    unresolved_stakeholders = []
    for ref in stakeholder_refs:
        stakeholder_id = _find_or_create_stakeholder_id(str(ref))
        if not stakeholder_id:
            unresolved_stakeholders.append(ref)
            continue
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                IF NOT EXISTS (SELECT 1 FROM project_stakeholders WHERE project_id = ? AND stakeholder_id = ?)
                INSERT INTO project_stakeholders (project_id, stakeholder_id) VALUES (?, ?)
                """,
                project_id,
                stakeholder_id,
                project_id,
                stakeholder_id,
            )
        assigned_stakeholders.append(ref)

    save_context(
        tag=source,
        content=details,
        project_name=project_name,
    )

    return {
        "assigned_engineers": assigned_engineers,
        "assigned_stakeholders": assigned_stakeholders,
        "unresolved_engineers": unresolved_engineers,
        "unresolved_stakeholders": unresolved_stakeholders,
    }


def get_project_by_name(name: str) -> dict:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, name, status, current_state FROM projects WHERE LOWER(name) = ?",
            name.lower()
        )
        row = cursor.fetchone()
        if row:
            return {"id": row[0], "name": row[1], "status": row[2], "current_state": row[3]}
        return None


def get_project_fuzzy(name: str) -> dict:
    """Best-effort match: exact first, then LIKE, then first token."""
    with get_connection() as conn:
        cursor = conn.cursor()
        # Exact
        cursor.execute(
            "SELECT id, name, status, current_state FROM projects WHERE LOWER(name) = ?",
            name.lower()
        )
        row = cursor.fetchone()
        if row:
            return {"id": row[0], "name": row[1], "status": row[2], "current_state": row[3]}
        # Contains
        cursor.execute(
            "SELECT id, name, status, current_state FROM projects WHERE LOWER(name) LIKE ?",
            f"%{name.lower()}%"
        )
        rows = cursor.fetchall()
        if len(rows) == 1:
            return {"id": rows[0][0], "name": rows[0][1], "status": rows[0][2], "current_state": rows[0][3]}
        return None


def save_admin_update(project_name: str, content: str, source: str,
                      engineer_name: str = None, event_date: str = None):
    """
    Save an admin-posted update to context_store.
    source: 'admin_note' | 'client_email' | 'client_request' | 'internal_note'
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        meta = ""
        if engineer_name:
            meta += f"[engineer: {engineer_name}] "
        if event_date:
            meta += f"[date: {event_date}] "
        cursor.execute("""
            INSERT INTO context_store (tag, content, project_name, created_at)
            VALUES (?, ?, ?, GETUTCDATE())
        """, source, f"{meta}{content}", project_name)


def update_project_current_state(project_name: str, new_state: str):
    """Overwrite the current_state summary for a project."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE projects SET current_state = ? WHERE LOWER(name) = ?",
            new_state, project_name.lower()
        )


def close_project(project_name: str, final_state: str, new_status: str = "complete"):
    """Mark a project as complete/archived and write its final current_state."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE projects SET status = ?, current_state = ? WHERE LOWER(name) = ?",
            new_status, final_state, project_name.lower()
        )


def update_project_stage(project_name: str, new_stage: str):
    """Update the stage field for a project without changing its status."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE projects SET stage = ? WHERE LOWER(name) = ?",
            new_stage, project_name.lower()
        )


def update_project_repo_links(project_name: str, repo_links: str):
    """Set or append repo link(s) for a project."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT repo_links FROM projects WHERE LOWER(name) = ?",
            project_name.lower()
        )
        row = cursor.fetchone()
        if row and row[0]:
            # Append, avoiding duplicates
            existing = [r.strip() for r in row[0].split(",")]
            new = [r.strip() for r in repo_links.split(",")]
            merged = ", ".join(dict.fromkeys(existing + new))  # preserve order, dedupe
        else:
            merged = repo_links.strip()
        cursor.execute(
            "UPDATE projects SET repo_links = ? WHERE LOWER(name) = ?",
            merged, project_name.lower()
        )


# ── Updates ────────────────────────────────────────────────────────────────────

def save_update(engineer_email: str, done: str, next_steps: str, blockers: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM engineers WHERE LOWER(email) = ?", engineer_email.lower())
        eng = cursor.fetchone()
        if not eng:
            return
        week_of = _current_week_of()
        cursor.execute("""
            INSERT INTO updates (engineer_id, week_of, done, next_steps, blockers, submitted_at)
            VALUES (?, ?, ?, ?, ?, GETUTCDATE())
        """, eng[0], week_of, done, next_steps, blockers or "")


def get_recent_updates(days: int = 1):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT e.name, e.role, u.done, u.next_steps, u.blockers, u.submitted_at
            FROM updates u JOIN engineers e ON e.id = u.engineer_id
            WHERE u.submitted_at >= DATEADD(day, ?, GETUTCDATE())
            ORDER BY u.submitted_at DESC
        """, -days)
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def _normalize_free_text(value: str) -> str:
    value = (value or "").lower()
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def _score_project_match(normalized_text: str, project_name: str, client_name: str) -> int:
    if not normalized_text:
        return 0

    p_norm = _normalize_free_text(project_name)
    c_norm = _normalize_free_text(client_name)

    score = 0
    if p_norm and p_norm in normalized_text:
        score += 120
    if c_norm and c_norm in normalized_text:
        score += 40

    stop = {
        "the", "and", "for", "with", "from", "into", "live", "build", "client",
        "project", "platform", "service", "workstream", "trial", "pov", "website",
    }
    tokens = [t for t in p_norm.split() if len(t) > 2 and t not in stop]
    token_hits = sum(1 for t in set(tokens) if t in normalized_text)
    score += token_hits * 12
    return score


def resolve_project_from_update_text(update_text: str):
    normalized = _normalize_free_text(update_text)
    if not normalized:
        return None

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT p.id, p.name, p.client_id, c.name AS client_name
            FROM projects p
            JOIN clients c ON c.id = p.client_id
            """
        )
        rows = cursor.fetchall()

    best = None
    best_score = 0
    for r in rows:
        pid, pname, cid, cname = r
        score = _score_project_match(normalized, pname, cname)
        if score > best_score:
            best_score = score
            best = {
                "project_id": pid,
                "project_name": pname,
                "client_id": cid,
                "client_name": cname,
                "score": score,
            }

    if not best or best_score < 24:
        return None
    return best


def create_daily_update(engineer_id: int, update_text: str, project_id: int = None, update_date: date = None):
    if not update_text or not update_text.strip():
        raise ValueError("update_text is required")

    update_date = update_date or date.today()

    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id, name FROM engineers WHERE id = ?", engineer_id)
        eng = cursor.fetchone()
        if not eng:
            raise ValueError("engineer_id not found")

        matched_project = None
        requires_confirmation = False
        auto_match_failed = False

        if project_id is None:
            matched = resolve_project_from_update_text(update_text)
            if not matched:
                auto_match_failed = True
            if matched:
                project_id = matched["project_id"]
                matched_project = matched["project_name"]
                requires_confirmation = True

        if project_id is None and auto_match_failed:
            cursor.execute(
                """
                SELECT c.is_nullable
                FROM INFORMATION_SCHEMA.COLUMNS c
                WHERE c.TABLE_SCHEMA = 'dbo'
                  AND c.TABLE_NAME = 'project_updates'
                  AND c.COLUMN_NAME = 'project_id'
                """
            )
            col = cursor.fetchone()
            if col and str(col[0]).upper() == "NO":
                cursor.execute("ALTER TABLE dbo.project_updates ALTER COLUMN project_id INT NULL")

        p = None
        if project_id is not None:
            cursor.execute(
                """
                SELECT p.id, p.name, p.client_id, c.name
                FROM projects p
                JOIN clients c ON c.id = p.client_id
                WHERE p.id = ?
                """,
                project_id,
            )
            p = cursor.fetchone()
            if not p:
                raise ValueError("project_id not found")

        cursor.execute(
            """
            INSERT INTO project_updates
            (engineer_id, project_id, client_id, update_date, update_text, raw_input, created_at)
            OUTPUT INSERTED.id, INSERTED.update_date, INSERTED.update_text, INSERTED.created_at
            VALUES (?, ?, ?, ?, ?, ?, SYSUTCDATETIME())
            """,
            engineer_id,
            project_id,
            p[2] if p else None,
            update_date,
            update_text.strip(),
            update_text.strip(),
        )
        inserted = cursor.fetchone()

        return {
            "id": inserted[0],
            "date": str(inserted[1]),
            "update_text": inserted[2],
            "created_at": str(inserted[3]),
            "engineer": {"id": eng[0], "name": eng[1]},
            "project": {"id": p[0], "name": p[1]} if p else None,
            "client": {"id": p[2], "name": p[3]} if p else None,
            "matched_project": matched_project,
            "requires_confirmation": requires_confirmation,
            "auto_match_failed": auto_match_failed,
        }


def update_daily_update_project(update_id: int, project_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM project_updates WHERE id = ?", update_id)
        existing = cursor.fetchone()
        if not existing:
            raise ValueError("update_id not found")

        cursor.execute(
            """
            SELECT p.id, p.name, p.client_id, c.name
            FROM projects p
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE p.id = ?
            """,
            project_id,
        )
        p = cursor.fetchone()
        if not p:
            raise ValueError("project_id not found")

        cursor.execute(
            """
            UPDATE project_updates
            SET project_id = ?,
                client_id = ?
            WHERE id = ?
            """,
            project_id,
            p[2],
            update_id,
        )

        return {
            "id": update_id,
            "project": {"id": p[0], "name": p[1]},
            "client": {"id": p[2], "name": p[3]} if p[2] is not None else None,
        }


def get_daily_updates_all():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                pu.id,
                pu.update_date,
                pu.update_text,
                pu.created_at,
                e.id AS engineer_id,
                e.name AS engineer_name,
                p.id AS project_id,
                p.name AS project_name,
                c.id AS client_id,
                c.name AS client_name
            FROM project_updates pu
            JOIN engineers e ON e.id = pu.engineer_id
            LEFT JOIN projects p ON p.id = pu.project_id
            LEFT JOIN clients c ON c.id = pu.client_id
            ORDER BY pu.update_date DESC, pu.created_at DESC
            """
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_standup_data(standup_date: date = None):
    """Return structured standup data for a given date (defaults to today)."""
    target = standup_date or date.today()
    blocker_keywords = ["blocked", "blocker", "waiting for", "stuck", "pending approval"]

    with get_connection() as conn:
        cursor = conn.cursor()

        # All engineers
        cursor.execute("SELECT id, name FROM engineers ORDER BY name")
        all_engineers = {row[0]: row[1] for row in cursor.fetchall()}

        # Today's updates
        cursor.execute(
            """
            SELECT
                pu.id,
                pu.update_text,
                pu.created_at,
                e.id AS engineer_id,
                e.name AS engineer_name,
                p.id AS project_id,
                p.name AS project_name
            FROM project_updates pu
            JOIN engineers e ON e.id = pu.engineer_id
            LEFT JOIN projects p ON p.id = pu.project_id
            WHERE CAST(pu.update_date AS DATE) = ?
            ORDER BY pu.created_at DESC
            """,
            target,
        )
        today_rows = [
            dict(zip([c[0] for c in cursor.description], row))
            for row in cursor.fetchall()
        ]

        updated_engineer_ids = {r["engineer_id"] for r in today_rows}

        updated = []
        seen_engineer_update = set()
        for r in today_rows:
            eid = r["engineer_id"]
            if eid not in seen_engineer_update:
                updated.append({
                    "engineer_id": eid,
                    "engineer_name": r["engineer_name"],
                    "project_id": r["project_id"],
                    "project_name": r["project_name"] or "No project",
                    "update_text": r["update_text"],
                    "created_at": str(r["created_at"]) if r["created_at"] else None,
                })
                seen_engineer_update.add(eid)

        not_updated = [
            {"engineer_id": eid, "engineer_name": name}
            for eid, name in sorted(all_engineers.items(), key=lambda x: x[1])
            if eid not in updated_engineer_ids
        ]

        blockers = []
        for r in today_rows:
            text_lower = (r["update_text"] or "").lower()
            if any(kw in text_lower for kw in blocker_keywords):
                blockers.append({
                    "engineer_id": r["engineer_id"],
                    "engineer_name": r["engineer_name"],
                    "project_id": r["project_id"],
                    "project_name": r["project_name"] or "No project",
                    "update_text": r["update_text"],
                })

        # Compliance forms due in next 3 days
        deadline_cutoff = target + timedelta(days=3)
        cursor.execute(
            """
            SELECT
                cf.id,
                cf.form_name,
                cf.due_date,
                e.id AS engineer_id,
                e.name AS engineer_name,
                p.name AS project_name
            FROM compliance_forms cf
            JOIN engineers e ON e.id = cf.assigned_to_engineer_id
            LEFT JOIN projects p ON p.id = cf.project_id
            WHERE cf.due_date >= ?
              AND cf.due_date <= ?
              AND LOWER(cf.status) NOT IN ('submitted')
            ORDER BY cf.due_date ASC
            """,
            target,
            deadline_cutoff,
        )
        upcoming_deadlines = []
        for row in cursor.fetchall():
            form_due = row[2]
            days_until = (form_due - target).days if form_due else None
            upcoming_deadlines.append({
                "form_id": row[0],
                "form_name": row[1],
                "due_date": str(form_due) if form_due else None,
                "days_until_due": days_until,
                "engineer_id": row[3],
                "engineer_name": row[4],
                "project_name": row[5] or "No project",
            })

    # Build report_text
    lines = [f"📋 Daily Standup — {target.strftime('%A, %d %B %Y')}"]
    lines.append("")

    lines.append(f"✅ Updated today ({len(updated)}):")
    if updated:
        for u in updated:
            lines.append(f"  • {u['engineer_name']} [{u['project_name']}]: {u['update_text'][:120]}")
    else:
        lines.append("  No updates logged yet.")

    lines.append("")
    lines.append(f"❌ Not updated yet ({len(not_updated)}):")
    if not_updated:
        for u in not_updated:
            lines.append(f"  • {u['engineer_name']}")
    else:
        lines.append("  Everyone has logged an update!")

    lines.append("")
    lines.append(f"⚠️ Active blockers ({len(blockers)}):")
    if blockers:
        for b in blockers:
            lines.append(f"  • {b['engineer_name']} [{b['project_name']}]: {b['update_text'][:120]}")
    else:
        lines.append("  No blockers today.")

    lines.append("")
    lines.append(f"📅 Upcoming deadlines ({len(upcoming_deadlines)}):")
    if upcoming_deadlines:
        for d in upcoming_deadlines:
            due_label = f"due in {d['days_until_due']} day{'s' if d['days_until_due'] != 1 else ''}" if d["days_until_due"] is not None else "due soon"
            lines.append(f"  • {d['engineer_name']} — {d['form_name']} ({due_label})")
    else:
        lines.append("  No forms due in the next 3 days.")

    return {
        "date": str(target),
        "updated": updated,
        "not_updated": not_updated,
        "blockers": blockers,
        "upcoming_deadlines": upcoming_deadlines,
        "report_text": "\n".join(lines),
    }


def get_proactive_reminders():
    reminders = []

    with get_connection() as conn:
        cursor = conn.cursor()

        # 1) Overdue compliance forms: due date has passed and still pending.
        cursor.execute(
            """
            SELECT
                cf.id AS form_id,
                cf.form_name,
                cf.assigned_to_engineer_id AS engineer_id,
                e.name AS engineer_name,
                cf.project_id,
                p.name AS project_name,
                cf.due_date
            FROM compliance_forms cf
            JOIN engineers e ON e.id = cf.assigned_to_engineer_id
            LEFT JOIN projects p ON p.id = cf.project_id
            WHERE cf.due_date < CAST(SYSUTCDATETIME() AS DATE)
              AND LOWER(cf.status) = 'pending'
            ORDER BY cf.due_date ASC
            """
        )
        for row in cursor.fetchall():
            form_id, form_name, engineer_id, engineer_name, project_id, project_name, due_date = row
            msg = f"{form_name} assigned to {engineer_name} is overdue"
            if project_name:
                msg += f" on {project_name}"
            msg += f" (due {due_date})"
            reminders.append({
                "type": "overdue_form",
                "message": msg,
                "severity": "high",
                "engineer_id": engineer_id,
                "project_id": project_id,
                "form_id": form_id,
            })

        # 2) Upcoming compliance forms due within next 7 days and not yet submitted.
        cursor.execute(
            """
            SELECT
                cf.id AS form_id,
                cf.form_name,
                cf.assigned_to_engineer_id AS engineer_id,
                e.name AS engineer_name,
                cf.project_id,
                p.name AS project_name,
                cf.due_date
            FROM compliance_forms cf
            JOIN engineers e ON e.id = cf.assigned_to_engineer_id
            LEFT JOIN projects p ON p.id = cf.project_id
            WHERE cf.due_date >= CAST(SYSUTCDATETIME() AS DATE)
              AND cf.due_date <= CAST(DATEADD(day, 7, SYSUTCDATETIME()) AS DATE)
              AND (cf.submitted_date IS NULL)
              AND LOWER(cf.status) <> 'submitted'
            ORDER BY cf.due_date ASC
            """
        )
        for row in cursor.fetchall():
            form_id, form_name, engineer_id, engineer_name, project_id, project_name, due_date = row
            msg = f"{form_name} assigned to {engineer_name} is due soon"
            if project_name:
                msg += f" for {project_name}"
            msg += f" (due {due_date})"
            reminders.append({
                "type": "upcoming_form",
                "message": msg,
                "severity": "medium",
                "engineer_id": engineer_id,
                "project_id": project_id,
                "form_id": form_id,
            })

        # 3) Active-stage projects with no updates in last 7 days.
        cursor.execute(
            """
            SELECT
                p.id AS project_id,
                p.name AS project_name,
                c.id AS client_id,
                c.name AS client_name,
                MAX(pu.update_date) AS last_update_date
            FROM projects p
            JOIN clients c ON c.id = p.client_id
            LEFT JOIN project_updates pu ON pu.project_id = p.id
            WHERE p.stage IS NOT NULL
              AND (
                    LOWER(p.stage) LIKE '%live%'
                 OR LOWER(p.stage) LIKE '%in development%'
                 OR LOWER(p.stage) LIKE '%staging%'
              )
            GROUP BY p.id, p.name, c.id, c.name
            HAVING MAX(pu.update_date) IS NULL
               OR MAX(pu.update_date) < CAST(DATEADD(day, -7, SYSUTCDATETIME()) AS DATE)
            ORDER BY p.name
            """
        )
        for row in cursor.fetchall():
            project_id, project_name, client_id, client_name, last_update_date = row
            if last_update_date:
                msg = f"{project_name} ({client_name}) has no recent update in the last 7 days (last update: {last_update_date})"
            else:
                msg = f"{project_name} ({client_name}) has no daily updates logged yet"
            reminders.append({
                "type": "stale_project",
                "message": msg,
                "severity": "medium",
                "engineer_id": None,
                "project_id": project_id,
                "form_id": None,
                "client_id": client_id,
                "last_update_date": str(last_update_date) if last_update_date else None,
            })

    return reminders


def get_compliance_forms_api_list():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                cf.id,
                cf.form_name,
                cf.assigned_to_engineer_id AS engineer_id,
                e.name AS assigned_engineer,
                cf.due_date,
                CASE
                    WHEN LOWER(cf.status) = 'submitted' THEN 'Submitted'
                    WHEN LOWER(cf.status) = 'overdue' THEN 'Overdue'
                    WHEN cf.due_date < CAST(SYSUTCDATETIME() AS DATE) THEN 'Overdue'
                    ELSE 'Pending'
                END AS status,
                cf.project_id,
                p.name AS project_name
            FROM compliance_forms cf
            JOIN engineers e ON e.id = cf.assigned_to_engineer_id
            LEFT JOIN projects p ON p.id = cf.project_id
            ORDER BY cf.due_date ASC, cf.id DESC
            """
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def create_compliance_form(form_name: str, assigned_to_engineer_id: int, due_date: date, status: str, project_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM engineers WHERE id = ?", assigned_to_engineer_id)
        if not cursor.fetchone():
            raise ValueError("assigned_to_engineer_id not found")

        if project_id is not None:
            cursor.execute("SELECT id FROM projects WHERE id = ?", project_id)
            if not cursor.fetchone():
                raise ValueError("project_id not found")

        cursor.execute(
            """
            INSERT INTO compliance_forms
                (form_name, assigned_to_engineer_id, due_date, status, project_id, created_at)
            OUTPUT INSERTED.id
            VALUES (?, ?, ?, ?, ?, SYSUTCDATETIME())
            """,
            form_name,
            assigned_to_engineer_id,
            due_date,
            status,
            project_id,
        )
        inserted_id = cursor.fetchone()[0]

        cursor.execute(
            """
            SELECT
                cf.id,
                cf.form_name,
                cf.assigned_to_engineer_id AS engineer_id,
                e.name AS assigned_engineer,
                cf.due_date,
                cf.status,
                cf.project_id,
                p.name AS project_name
            FROM compliance_forms cf
            JOIN engineers e ON e.id = cf.assigned_to_engineer_id
            LEFT JOIN projects p ON p.id = cf.project_id
            WHERE cf.id = ?
            """,
            inserted_id,
        )
        row = cursor.fetchone()
        return dict(zip([c[0] for c in cursor.description], row))


def update_compliance_form(form_id: int, form_name: str, assigned_to_engineer_id: int, due_date: date, status: str, project_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM compliance_forms WHERE id = ?", form_id)
        if not cursor.fetchone():
            raise ValueError("form_id not found")

        cursor.execute("SELECT id FROM engineers WHERE id = ?", assigned_to_engineer_id)
        if not cursor.fetchone():
            raise ValueError("assigned_to_engineer_id not found")

        if project_id is not None:
            cursor.execute("SELECT id FROM projects WHERE id = ?", project_id)
            if not cursor.fetchone():
                raise ValueError("project_id not found")

        cursor.execute(
            """
            UPDATE compliance_forms
            SET
                form_name = ?,
                assigned_to_engineer_id = ?,
                due_date = ?,
                status = ?,
                project_id = ?
            WHERE id = ?
            """,
            form_name,
            assigned_to_engineer_id,
            due_date,
            status,
            project_id,
            form_id,
        )

        return {"updated": True, "id": form_id}


def delete_compliance_form(form_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM compliance_forms WHERE id = ?", form_id)
        if cursor.rowcount == 0:
            raise ValueError("form_id not found")
        return {"deleted": True, "id": form_id}


def create_email_entry(sender: str, date_sent, subject: str, message_body: str, related_project_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()

        related_client_id = None
        project_name = None
        if related_project_id is not None:
            cursor.execute(
                """
                SELECT p.id, p.name, p.client_id
                FROM projects p
                WHERE p.id = ?
                """,
                related_project_id,
            )
            prow = cursor.fetchone()
            if not prow:
                raise ValueError("related_project_id not found")
            project_name = prow[1]
            related_client_id = prow[2]

        cursor.execute(
            """
            INSERT INTO emails
                (sender, date_sent, subject, message_body, related_project_id, related_client_id, created_at)
            OUTPUT INSERTED.id, INSERTED.sender, INSERTED.date_sent, INSERTED.subject,
                   INSERTED.message_body, INSERTED.related_project_id, INSERTED.related_client_id,
                   INSERTED.created_at
            VALUES (?, ?, ?, ?, ?, ?, SYSUTCDATETIME())
            """,
            sender,
            date_sent,
            subject,
            message_body,
            related_project_id,
            related_client_id,
        )
        row = cursor.fetchone()
        result = dict(zip([c[0] for c in cursor.description], row))
        result["project_name"] = project_name
        return result


def get_emails_api_list():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                em.id,
                em.sender,
                em.date_sent,
                em.subject,
                em.message_body,
                em.related_project_id,
                p.name AS related_project_name,
                em.created_at
            FROM emails em
            LEFT JOIN projects p ON p.id = em.related_project_id
            ORDER BY em.date_sent DESC, em.created_at DESC
            """
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def update_email_entry(email_id: int, sender: str, date_sent, subject: str, message_body: str, related_project_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM emails WHERE id = ?", email_id)
        if not cursor.fetchone():
            raise ValueError("email_id not found")

        related_client_id = None
        if related_project_id is not None:
            cursor.execute(
                """
                SELECT client_id
                FROM projects
                WHERE id = ?
                """,
                related_project_id,
            )
            prow = cursor.fetchone()
            if not prow:
                raise ValueError("related_project_id not found")
            related_client_id = prow[0]

        cursor.execute(
            """
            UPDATE emails
            SET
                sender = ?,
                date_sent = ?,
                subject = ?,
                message_body = ?,
                related_project_id = ?,
                related_client_id = ?
            WHERE id = ?
            """,
            sender,
            date_sent,
            subject,
            message_body,
            related_project_id,
            related_client_id,
            email_id,
        )

        cursor.execute(
            """
            SELECT
                em.id,
                em.sender,
                em.date_sent,
                em.subject,
                em.message_body,
                em.related_project_id,
                p.name AS related_project_name,
                em.created_at
            FROM emails em
            LEFT JOIN projects p ON p.id = em.related_project_id
            WHERE em.id = ?
            """,
            email_id,
        )
        row = cursor.fetchone()
        return dict(zip([c[0] for c in cursor.description], row))


def delete_email_entry(email_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM emails WHERE id = ?", email_id)
        if cursor.rowcount == 0:
            raise ValueError("email_id not found")
        return {"deleted": True, "id": email_id}


def get_stakeholders_api_list():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                s.id,
                s.name,
                s.email,
                s.role,
                s.type,
                s.organisation,
                COUNT(DISTINCT ps.project_id) AS project_count
            FROM stakeholders s
            LEFT JOIN project_stakeholders ps ON ps.stakeholder_id = s.id
            GROUP BY s.id, s.name, s.email, s.role, s.type, s.organisation
            ORDER BY s.name
            """
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_stakeholder_by_id_full(stakeholder_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                id,
                name,
                email,
                role,
                type,
                organisation,
                department_id
            FROM stakeholders
            WHERE id = ?
            """,
            stakeholder_id,
        )
        row = cursor.fetchone()
        if not row:
            return None

        stakeholder = dict(zip([c[0] for c in cursor.description], row))

        cursor.execute(
            """
            SELECT
                p.id AS project_id,
                p.name AS project_name,
                c.name AS client,
                p.stage,
                ps.link_role
            FROM project_stakeholders ps
            JOIN projects p ON p.id = ps.project_id
            JOIN clients c ON c.id = p.client_id
            WHERE ps.stakeholder_id = ?
            ORDER BY p.name
            """,
            stakeholder_id,
        )
        projects = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        return {
            "stakeholder": stakeholder,
            "projects": projects,
        }


def create_stakeholder_entry(name: str, email: str = None, role: str = None, stakeholder_type: str = None, organisation: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO stakeholders (name, email, role, type, organisation)
            OUTPUT INSERTED.id, INSERTED.name, INSERTED.email, INSERTED.role, INSERTED.type, INSERTED.organisation, INSERTED.department_id
            VALUES (?, ?, ?, ?, ?)
            """,
            name,
            email,
            role,
            stakeholder_type,
            organisation,
        )
        row = cursor.fetchone()
        return dict(zip([c[0] for c in cursor.description], row))


def update_stakeholder_by_id(stakeholder_id: int, name: str, email: str = None, role: str = None, stakeholder_type: str = None, organisation: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM stakeholders WHERE id = ?", stakeholder_id)
        if not cursor.fetchone():
            raise ValueError("stakeholder_id not found")

        cursor.execute(
            """
            UPDATE stakeholders
            SET
                name = ?,
                email = ?,
                role = ?,
                type = ?,
                organisation = ?
            WHERE id = ?
            """,
            name,
            email,
            role,
            stakeholder_type,
            organisation,
            stakeholder_id,
        )

        cursor.execute(
            """
            SELECT
                id,
                name,
                email,
                role,
                type,
                organisation,
                department_id
            FROM stakeholders
            WHERE id = ?
            """,
            stakeholder_id,
        )
        row = cursor.fetchone()
        return dict(zip([c[0] for c in cursor.description], row))


def delete_stakeholder_by_id(stakeholder_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM stakeholders WHERE id = ?", stakeholder_id)
        if not cursor.fetchone():
            raise ValueError("stakeholder_id not found")

        cursor.execute("DELETE FROM project_stakeholders WHERE stakeholder_id = ?", stakeholder_id)
        removed_links = cursor.rowcount
        cursor.execute("DELETE FROM stakeholders WHERE id = ?", stakeholder_id)

        return {"deleted": True, "id": stakeholder_id, "project_links_removed": removed_links}


def link_stakeholder_to_project(stakeholder_id: int, project_id: int, link_role: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM stakeholders WHERE id = ?", stakeholder_id)
        if not cursor.fetchone():
            raise ValueError("stakeholder_id not found")

        cursor.execute(
            """
            SELECT p.id, p.name, c.name AS client, p.stage
            FROM projects p
            JOIN clients c ON c.id = p.client_id
            WHERE p.id = ?
            """,
            project_id,
        )
        project = cursor.fetchone()
        if not project:
            raise ValueError("project_id not found")

        cursor.execute(
            "SELECT TOP 1 project_id, stakeholder_id FROM project_stakeholders WHERE stakeholder_id = ? AND project_id = ?",
            stakeholder_id,
            project_id,
        )
        existing = cursor.fetchone()

        if existing:
            cursor.execute(
                "UPDATE project_stakeholders SET link_role = ? WHERE stakeholder_id = ? AND project_id = ?",
                link_role,
                stakeholder_id,
                project_id,
            )
        else:
            cursor.execute(
                "INSERT INTO project_stakeholders (project_id, stakeholder_id, link_role) VALUES (?, ?, ?)",
                project_id,
                stakeholder_id,
                link_role,
            )

        return {
            "project_id": project[0],
            "project_name": project[1],
            "client": project[2],
            "stage": project[3],
            "link_role": link_role,
        }


def unlink_stakeholder_from_project(stakeholder_id: int, project_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM project_stakeholders WHERE stakeholder_id = ? AND project_id = ?",
            stakeholder_id,
            project_id,
        )
        if cursor.rowcount == 0:
            raise ValueError("stakeholder project link not found")
        return {"deleted": True, "stakeholder_id": stakeholder_id, "project_id": project_id}


def list_stakeholder_dashboard_views():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                v.id,
                v.name,
                v.description,
                v.is_active,
                v.created_at,
                v.updated_at,
                e.name AS created_by,
                COUNT(a.stakeholder_id) AS stakeholder_count
            FROM stakeholder_dashboard_views v
            LEFT JOIN engineers e ON e.id = v.created_by_engineer_id
            LEFT JOIN stakeholder_dashboard_assignments a ON a.view_id = v.id
            GROUP BY v.id, v.name, v.description, v.is_active, v.created_at, v.updated_at, e.name
            ORDER BY v.name
            """
        )
        views = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

        for view in views:
            cursor.execute(
                """
                SELECT rule_key, rule_value
                FROM stakeholder_dashboard_view_rules
                WHERE view_id = ?
                ORDER BY id
                """,
                view["id"],
            )
            view["rules"] = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

        return views


def list_stakeholder_dashboard_views_for_stakeholder(stakeholder_id: int):
    allowed_companies = set()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT organisation FROM stakeholders WHERE id = ?", stakeholder_id)
        row = cursor.fetchone()
        if not row:
            raise ValueError("stakeholder_id not found")
        stakeholder_org = (row[0] or "").strip().lower()
        if stakeholder_org:
            allowed_companies.add(stakeholder_org)

        cursor.execute(
            """
            SELECT DISTINCT c.name
            FROM project_stakeholders ps
            JOIN projects p ON p.id = ps.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE ps.stakeholder_id = ?
            """,
            stakeholder_id,
        )
        for company_row in cursor.fetchall():
            company_name = str(company_row[0] or "").strip().lower()
            if company_name:
                allowed_companies.add(company_name)

    views = list_stakeholder_dashboard_views()
    if not allowed_companies:
        return views

    project_client_by_name = {}
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT p.name, c.name AS client_name
            FROM projects p
            LEFT JOIN clients c ON c.id = p.client_id
            """
        )
        for project_name, client_name in cursor.fetchall():
            key = str(project_name or "").strip().lower()
            val = str(client_name or "").strip().lower()
            if key:
                project_client_by_name[key] = val

    filtered = []
    for view in views:
        rules = view.get("rules") or []
        client_rules = [
            str(r.get("rule_value") or "").strip().lower()
            for r in rules
            if str(r.get("rule_key") or "").strip().lower() == "client_name"
        ]
        project_rules = [
            str(r.get("rule_value") or "").strip().lower()
            for r in rules
            if str(r.get("rule_key") or "").strip().lower() == "project_name"
        ]

        client_match = any(value in allowed_companies for value in client_rules if value)

        project_match = False
        for project_name in project_rules:
            client_name = project_client_by_name.get(project_name)
            if client_name and client_name in allowed_companies:
                project_match = True
                break

        if client_match or project_match:
            filtered.append(view)

    return filtered


def create_stakeholder_dashboard_view(name: str, description: str = None, created_by_engineer_id: int = None, rules=None):
    rules = rules or []
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO stakeholder_dashboard_views (name, description, is_active, created_by_engineer_id, created_at, updated_at)
            OUTPUT INSERTED.id
            VALUES (?, ?, 1, ?, SYSUTCDATETIME(), SYSUTCDATETIME())
            """,
            name,
            description,
            created_by_engineer_id,
        )
        view_id = int(cursor.fetchone()[0])

        for rule in rules:
            rule_key = (rule.get("key") or "").strip().lower()
            rule_value = (rule.get("value") or "").strip()
            if not rule_key or not rule_value:
                continue
            cursor.execute(
                """
                INSERT INTO stakeholder_dashboard_view_rules (view_id, rule_key, rule_value)
                VALUES (?, ?, ?)
                """,
                view_id,
                rule_key,
                rule_value,
            )

        cursor.execute(
            """
            SELECT id, name, description, is_active, created_at, updated_at
            FROM stakeholder_dashboard_views
            WHERE id = ?
            """,
            view_id,
        )
        row = cursor.fetchone()
        view = dict(zip([c[0] for c in cursor.description], row))
        view["rules"] = [
            {"rule_key": (rule.get("key") or "").strip().lower(), "rule_value": (rule.get("value") or "").strip()}
            for rule in rules
            if (rule.get("key") or "").strip() and (rule.get("value") or "").strip()
        ]
        return view


def update_stakeholder_dashboard_view(view_id: int, name: str, description: str = None, is_active: bool = True, rules=None):
    rules = rules or []
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM stakeholder_dashboard_views WHERE id = ?", view_id)
        if not cursor.fetchone():
            raise ValueError("view_id not found")

        cursor.execute(
            """
            UPDATE stakeholder_dashboard_views
            SET name = ?, description = ?, is_active = ?, updated_at = SYSUTCDATETIME()
            WHERE id = ?
            """,
            name,
            description,
            1 if is_active else 0,
            view_id,
        )

        cursor.execute("DELETE FROM stakeholder_dashboard_view_rules WHERE view_id = ?", view_id)

        for rule in rules:
            rule_key = (rule.get("key") or rule.get("rule_key") or "").strip().lower()
            rule_value = (rule.get("value") or rule.get("rule_value") or "").strip()
            if not rule_key or not rule_value:
                continue
            cursor.execute(
                """
                INSERT INTO stakeholder_dashboard_view_rules (view_id, rule_key, rule_value)
                VALUES (?, ?, ?)
                """,
                view_id,
                rule_key,
                rule_value,
            )

        return get_stakeholder_dashboard_view(view_id)


def delete_stakeholder_dashboard_view(view_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM stakeholder_dashboard_views WHERE id = ?", view_id)
        if not cursor.fetchone():
            raise ValueError("view_id not found")

        cursor.execute("DELETE FROM stakeholder_dashboard_assignments WHERE view_id = ?", view_id)
        cursor.execute("DELETE FROM stakeholder_dashboard_view_rules WHERE view_id = ?", view_id)
        cursor.execute(
            """
            IF OBJECT_ID('dbo.stakeholder_view_summaries', 'U') IS NOT NULL
                DELETE FROM stakeholder_view_summaries WHERE view_id = ?
            """,
            view_id,
        )
        cursor.execute("DELETE FROM stakeholder_dashboard_views WHERE id = ?", view_id)
        return {"deleted": True, "view_id": view_id}


def get_stakeholder_dashboard_view(view_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, name, description, is_active, created_at, updated_at
            FROM stakeholder_dashboard_views
            WHERE id = ?
            """,
            view_id,
        )
        row = cursor.fetchone()
        if not row:
            return None

        view = dict(zip([c[0] for c in cursor.description], row))
        cursor.execute(
            """
            SELECT rule_key, rule_value
            FROM stakeholder_dashboard_view_rules
            WHERE view_id = ?
            ORDER BY id
            """,
            view_id,
        )
        view["rules"] = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]
        return view


def assign_stakeholder_dashboard_view(stakeholder_id: int, view_id: int, assigned_by_engineer_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM stakeholders WHERE id = ?", stakeholder_id)
        if not cursor.fetchone():
            raise ValueError("stakeholder_id not found")

        cursor.execute("SELECT id FROM stakeholder_dashboard_views WHERE id = ?", view_id)
        if not cursor.fetchone():
            raise ValueError("view_id not found")

        cursor.execute(
            """
            MERGE stakeholder_dashboard_assignments AS target
            USING (SELECT ? AS stakeholder_id, ? AS view_id, ? AS assigned_by_engineer_id) AS source
            ON target.stakeholder_id = source.stakeholder_id AND target.view_id = source.view_id
            WHEN MATCHED THEN UPDATE SET
                assigned_by_engineer_id = source.assigned_by_engineer_id,
                assigned_at = SYSUTCDATETIME()
            WHEN NOT MATCHED THEN
                INSERT (stakeholder_id, view_id, assigned_by_engineer_id)
                VALUES (source.stakeholder_id, source.view_id, source.assigned_by_engineer_id);
            """,
            stakeholder_id,
            view_id,
            assigned_by_engineer_id,
        )

        return get_stakeholder_assigned_views(stakeholder_id)


def get_stakeholder_assigned_views(stakeholder_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                a.stakeholder_id,
                a.view_id,
                a.assigned_at,
                v.name,
                v.description,
                v.is_active
            FROM stakeholder_dashboard_assignments a
            JOIN stakeholder_dashboard_views v ON v.id = a.view_id
            WHERE a.stakeholder_id = ?
            ORDER BY a.assigned_at DESC, a.view_id DESC
            """,
            stakeholder_id,
        )
        rows = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]
        if not rows:
            return []

        for assignment in rows:
            cursor.execute(
                """
                SELECT rule_key, rule_value
                FROM stakeholder_dashboard_view_rules
                WHERE view_id = ?
                ORDER BY id
                """,
                assignment["view_id"],
            )
            assignment["rules"] = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]
        return rows


def get_stakeholder_assigned_view(stakeholder_id: int):
    assigned = get_stakeholder_assigned_views(stakeholder_id)
    return assigned[0] if assigned else None


def list_stakeholder_view_assignments():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                a.stakeholder_id,
                s.name AS stakeholder_name,
                s.email AS stakeholder_email,
                s.organisation AS stakeholder_organisation,
                a.view_id,
                v.name AS view_name,
                a.assigned_at
            FROM stakeholder_dashboard_assignments a
            JOIN stakeholders s ON s.id = a.stakeholder_id
            JOIN stakeholder_dashboard_views v ON v.id = a.view_id
            ORDER BY s.name
            """
        )
        return [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]


def _rule_map(rules: list[dict]) -> dict[str, list[str]]:
    mapped: dict[str, list[str]] = {}
    for rule in rules:
        key = (rule.get("rule_key") or "").strip().lower()
        value = (rule.get("rule_value") or "").strip()
        if not key or not value:
            continue
        mapped.setdefault(key, []).append(value.lower())
    return mapped


def _build_stakeholder_view_snapshot(stakeholder_id: int, assignment: dict):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'priority_rank')")
        has_priority_rank = cursor.fetchone()[0] is not None
        cursor.execute("SELECT COL_LENGTH('dbo.projects', 'due_date')")
        has_due_date = cursor.fetchone()[0] is not None

        priority_select = "p.priority_rank" if has_priority_rank else "CAST(NULL AS INT) AS priority_rank"
        due_date_select = "p.due_date" if has_due_date else "CAST(NULL AS DATE) AS due_date"

        cursor.execute(
            """
            SELECT
                s.id,
                s.name,
                s.email,
                s.role,
                s.organisation
            FROM stakeholders s
            WHERE s.id = ?
            """,
            stakeholder_id,
        )
        stakeholder_row = cursor.fetchone()
        if not stakeholder_row:
            return None
        stakeholder = dict(zip([c[0] for c in cursor.description], stakeholder_row))

        cursor.execute(
            f"""
            SELECT
                p.id,
                p.name,
                p.stage,
                p.status,
                {priority_select},
                {due_date_select},
                c.name AS client_name,
                p.updated_at
            FROM project_stakeholders ps
            JOIN projects p ON p.id = ps.project_id
            JOIN clients c ON c.id = p.client_id
            WHERE ps.stakeholder_id = ?
            ORDER BY p.name
            """,
            stakeholder_id,
        )
        projects = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

        rule_values = _rule_map(assignment.get("rules") or [])

        if rule_values.get("client_name"):
            allowed = set(rule_values["client_name"])
            projects = [p for p in projects if (p.get("client_name") or "").lower() in allowed]

        if rule_values.get("project_name"):
            allowed = set(rule_values["project_name"])
            projects = [p for p in projects if (p.get("name") or "").lower() in allowed]

        if rule_values.get("project_stage"):
            allowed = set(rule_values["project_stage"])
            projects = [p for p in projects if (p.get("stage") or "").lower() in allowed]

        project_ids = [p["id"] for p in projects]
        github_items = []
        project_changes = []

        if project_ids:
            cursor.execute("SELECT OBJECT_ID('dbo.project_change_log', 'U')")
            has_change_log = cursor.fetchone()[0] is not None
            if has_change_log:
                placeholders = ",".join(["?"] * len(project_ids))
                cursor.execute(
                    f"""
                    SELECT TOP (200)
                        pcl.project_id,
                        p.name AS project_name,
                        pcl.field_name,
                        pcl.old_value,
                        pcl.new_value,
                        pcl.changed_at
                    FROM project_change_log pcl
                    JOIN projects p ON p.id = pcl.project_id
                    WHERE pcl.project_id IN ({placeholders})
                    ORDER BY pcl.changed_at DESC, pcl.id DESC
                    """,
                    project_ids,
                )
                project_changes = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

                latest_priority_change = {}
                for row in project_changes:
                    if row.get("field_name") != "priority_rank":
                        continue
                    project_id = row.get("project_id")
                    if project_id not in latest_priority_change:
                        latest_priority_change[project_id] = row

                for project in projects:
                    movement = "Stable"
                    movement_reason = "No recent priority change logged"
                    change = latest_priority_change.get(project.get("id"))
                    if change:
                        old_raw = change.get("old_value")
                        new_raw = change.get("new_value")
                        try:
                            old_rank = int(old_raw) if old_raw not in (None, "") else None
                            new_rank = int(new_raw) if new_raw not in (None, "") else None
                        except Exception:
                            old_rank = None
                            new_rank = None

                        if old_rank is not None and new_rank is not None:
                            if new_rank < old_rank:
                                movement = "Moved Up"
                            elif new_rank > old_rank:
                                movement = "Moved Down"
                        movement_reason = f"Priority {old_raw or '-'} -> {new_raw or '-'}"

                    project["movement_label"] = movement
                    project["movement_reason"] = movement_reason

                for project in projects:
                    project.setdefault("movement_label", "Stable")
                    project.setdefault("movement_reason", "No recent priority change logged")

        if project_ids:
            placeholders = ",".join(["?"] * len(project_ids))
            cursor.execute(
                f"""
                SELECT
                    id,
                    title,
                    status,
                    state,
                    labels,
                    milestone,
                    comments_count,
                    closed_at,
                    pr_linked,
                    assignee,
                    html_url,
                    repo_name,
                    updated_at
                FROM github_project_items
                WHERE linked_project_id IN ({placeholders})
                ORDER BY updated_at DESC, id DESC
                """,
                project_ids,
            )
            github_items = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

        if rule_values.get("repo_name"):
            allowed_repos = set(rule_values["repo_name"])
            github_items = [item for item in github_items if (item.get("repo_name") or "").lower() in allowed_repos]

        if rule_values.get("issue_status"):
            allowed_status = set(rule_values["issue_status"])
            github_items = [item for item in github_items if (item.get("status") or "").lower() in allowed_status]

        if rule_values.get("issue_label"):
            labels_allowed = set(rule_values["issue_label"])
            filtered = []
            for item in github_items:
                labels = (item.get("labels") or "").lower()
                if any(lbl in labels for lbl in labels_allowed):
                    filtered.append(item)
            github_items = filtered

        if rule_values.get("milestone"):
            allowed_milestones = set(rule_values["milestone"])
            github_items = [item for item in github_items if (item.get("milestone") or "").lower() in allowed_milestones]

        summary = {
            "projects_total": len(projects),
            "issues_total": len(github_items),
            "issues_open": len([i for i in github_items if (i.get("state") or "").lower() == "open"]),
            "issues_closed": len([i for i in github_items if (i.get("state") or "").lower() == "closed"]),
            "blocked_items": len([i for i in github_items if "block" in (i.get("labels") or "").lower()]),
            "priority_up_last_7_days": len([
                c for c in project_changes
                if (c.get("field_name") == "priority_rank")
                and (c.get("old_value") not in (None, ""))
                and (c.get("new_value") not in (None, ""))
                and str(c.get("new_value")).isdigit()
                and str(c.get("old_value")).isdigit()
                and isinstance(c.get("changed_at"), datetime)
                and c.get("changed_at") >= (datetime.utcnow() - timedelta(days=7))
                and int(c.get("new_value")) < int(c.get("old_value"))
            ]),
            "priority_down_last_7_days": len([
                c for c in project_changes
                if (c.get("field_name") == "priority_rank")
                and (c.get("old_value") not in (None, ""))
                and (c.get("new_value") not in (None, ""))
                and str(c.get("new_value")).isdigit()
                and str(c.get("old_value")).isdigit()
                and isinstance(c.get("changed_at"), datetime)
                and c.get("changed_at") >= (datetime.utcnow() - timedelta(days=7))
                and int(c.get("new_value")) > int(c.get("old_value"))
            ]),
            "changes_last_7_days": len([
                c for c in project_changes
                if isinstance(c.get("changed_at"), datetime)
                and c.get("changed_at") >= (datetime.utcnow() - timedelta(days=7))
            ]),
        }

        def _project_sort_key(item: dict):
            priority = item.get("priority_rank")
            due_date = item.get("due_date")
            no_priority = 1 if priority is None else 0
            no_due_date = 1 if due_date is None else 0
            return (no_priority, priority if priority is not None else 9999, no_due_date, due_date or "9999-12-31", (item.get("name") or "").lower())

        projects = sorted(projects, key=_project_sort_key)

        return {
            "stakeholder": stakeholder,
            "assignment": assignment,
            "summary": summary,
            "projects": projects,
            "github_items": github_items,
            "project_changes": project_changes,
        }


def get_stakeholder_view_snapshot(stakeholder_id: int):
    assignment = get_stakeholder_assigned_view(stakeholder_id)
    if not assignment:
        return None
    return _build_stakeholder_view_snapshot(stakeholder_id, assignment)


def get_stakeholder_view_snapshot_by_view_id(stakeholder_id: int, view_id: int):
    assigned = get_stakeholder_assigned_views(stakeholder_id)
    assignment = next((a for a in assigned if int(a.get("view_id")) == int(view_id)), None)
    if not assignment:
        return None
    return _build_stakeholder_view_snapshot(stakeholder_id, assignment)


def get_stakeholder_view_snapshot_preview(stakeholder_id: int, view_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, name, description, is_active
            FROM stakeholder_dashboard_views
            WHERE id = ?
            """,
            view_id,
        )
        row = cursor.fetchone()
        if not row:
            return None
        view = dict(zip([c[0] for c in cursor.description], row))

        cursor.execute(
            """
            SELECT rule_key, rule_value
            FROM stakeholder_dashboard_view_rules
            WHERE view_id = ?
            ORDER BY id
            """,
            view_id,
        )
        rules = [dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()]

    assignment = {
        "stakeholder_id": stakeholder_id,
        "view_id": view_id,
        "name": view.get("name"),
        "description": view.get("description"),
        "is_active": view.get("is_active"),
        "rules": rules,
    }
    return _build_stakeholder_view_snapshot(stakeholder_id, assignment)


def save_stakeholder_view_summary(stakeholder_id: int, view_id: int, summary_text: str, summary_source: str, context_json: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT OBJECT_ID('dbo.stakeholder_view_summaries', 'U')")
        if cursor.fetchone()[0] is None:
            raise ValueError("stakeholder_view_summaries table not found. Apply migration 006_stakeholder_view_summaries.sql")
        cursor.execute(
            """
            INSERT INTO stakeholder_view_summaries
                (stakeholder_id, view_id, summary_text, summary_source, context_json, generated_at)
            VALUES
                (?, ?, ?, ?, ?, SYSUTCDATETIME())
            """,
            stakeholder_id,
            view_id,
            summary_text,
            summary_source,
            context_json,
        )


def get_latest_stakeholder_view_summary(stakeholder_id: int, view_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT OBJECT_ID('dbo.stakeholder_view_summaries', 'U')")
        if cursor.fetchone()[0] is None:
            return None
        cursor.execute(
            """
            SELECT TOP (1)
                stakeholder_id,
                view_id,
                summary_text,
                summary_source,
                generated_at
            FROM stakeholder_view_summaries
            WHERE stakeholder_id = ? AND view_id = ?
            ORDER BY generated_at DESC, id DESC
            """,
            stakeholder_id,
            view_id,
        )
        row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([c[0] for c in cursor.description], row))


def ensure_app_settings_table():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            IF OBJECT_ID('dbo.app_settings', 'U') IS NULL
            BEGIN
                CREATE TABLE dbo.app_settings (
                    setting_key NVARCHAR(100) NOT NULL CONSTRAINT PK_app_settings PRIMARY KEY,
                    setting_value NVARCHAR(4000) NULL,
                    updated_at DATETIME2(0) NOT NULL CONSTRAINT DF_app_settings_updated_at DEFAULT SYSUTCDATETIME(),
                    updated_by_engineer_id INT NULL
                );
            END
            """
        )

        cursor.execute(
            """
            IF NOT EXISTS (SELECT 1 FROM dbo.app_settings WHERE setting_key = 'active_theme')
            BEGIN
                INSERT INTO dbo.app_settings (setting_key, setting_value)
                VALUES ('active_theme', 'classic');
            END
            """
        )


def get_app_setting(setting_key: str, default_value: str = None):
    ensure_app_settings_table()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT setting_value
            FROM dbo.app_settings
            WHERE setting_key = ?
            """,
            setting_key,
        )
        row = cursor.fetchone()
        if not row:
            return default_value
        return row[0] if row[0] is not None else default_value


def set_app_setting(setting_key: str, setting_value: str, updated_by_engineer_id: int = None):
    ensure_app_settings_table()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            MERGE dbo.app_settings AS target
            USING (SELECT ? AS setting_key, ? AS setting_value, ? AS updated_by_engineer_id) AS source
            ON target.setting_key = source.setting_key
            WHEN MATCHED THEN
                UPDATE SET
                    setting_value = source.setting_value,
                    updated_by_engineer_id = source.updated_by_engineer_id,
                    updated_at = SYSUTCDATETIME()
            WHEN NOT MATCHED THEN
                INSERT (setting_key, setting_value, updated_by_engineer_id)
                VALUES (source.setting_key, source.setting_value, source.updated_by_engineer_id);
            """,
            setting_key,
            setting_value,
            updated_by_engineer_id,
        )
    return {"setting_key": setting_key, "setting_value": setting_value}


def get_active_theme():
    theme_name = (get_app_setting("active_theme", "classic") or "classic").strip().lower()
    if theme_name not in {"classic", "azure"}:
        return "classic"
    return theme_name


def set_active_theme(theme_name: str, updated_by_engineer_id: int = None):
    normalized = (theme_name or "").strip().lower()
    if normalized not in {"classic", "azure"}:
        raise ValueError("Unsupported theme.")
    return set_app_setting("active_theme", normalized, updated_by_engineer_id=updated_by_engineer_id)


def create_document_entry(title: str, content: str, category: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO documents (title, content, date_added, category)
            OUTPUT INSERTED.id, INSERTED.title, INSERTED.content, INSERTED.date_added, INSERTED.category
            VALUES (?, ?, SYSUTCDATETIME(), ?)
            """,
            title,
            content,
            category,
        )
        row = cursor.fetchone()
        return dict(zip([c[0] for c in cursor.description], row))


def get_documents_api_list():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, title, category, date_added
            FROM documents
            ORDER BY date_added DESC, id DESC
            """
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def search_documents_api_list(query: str, limit: int = 10):
    search_term = (query or "").strip()
    if not search_term:
        return []

    with get_connection() as conn:
        cursor = conn.cursor()
        like_term = f"%{search_term.lower()}%"
        cursor.execute(
            """
            SELECT TOP (?)
                id,
                title,
                category,
                date_added,
                LEFT(content, 280) AS snippet
            FROM documents
            WHERE LOWER(title) LIKE ?
               OR LOWER(content) LIKE ?
               OR LOWER(COALESCE(category, '')) LIKE ?
            ORDER BY
                CASE WHEN LOWER(title) LIKE ? THEN 0 ELSE 1 END,
                date_added DESC,
                id DESC
            """,
            int(limit),
            like_term,
            like_term,
            like_term,
            like_term,
        )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_document_by_id(document_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, title, content, category, date_added
            FROM documents
            WHERE id = ?
            """,
            document_id,
        )
        row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([c[0] for c in cursor.description], row))


def update_document_by_id(document_id: int, title: str, content: str, category: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM documents WHERE id = ?", document_id)
        if not cursor.fetchone():
            raise ValueError("document_id not found")

        cursor.execute(
            """
            UPDATE documents
            SET title = ?, content = ?, category = ?
            WHERE id = ?
            """,
            title,
            content,
            category,
            document_id,
        )
        return get_document_by_id(document_id)


def delete_document_by_id(document_id: int):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM documents WHERE id = ?", document_id)
        if cursor.rowcount == 0:
            raise ValueError("document_id not found")
        return {"deleted": True, "id": document_id}


def get_daily_digest(days: int = 1):
    """Returns all engineer updates from the last N days, grouped by engineer name."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT e.name, e.role,
                   u.done, u.next_steps, u.blockers, u.submitted_at
            FROM updates u
            JOIN engineers e ON e.id = u.engineer_id
            WHERE u.submitted_at >= DATEADD(day, ?, GETUTCDATE())
            ORDER BY e.name, u.submitted_at DESC
        """, -days)
        rows = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

    # Group by engineer
    grouped = {}
    for row in rows:
        name = row["name"]
        if name not in grouped:
            grouped[name] = []
        grouped[name].append(row)
    return grouped


def get_blocked_engineers():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DISTINCT e.name, e.email, u.blockers
            FROM updates u JOIN engineers e ON e.id = u.engineer_id
            WHERE u.blockers != ''
              AND u.submitted_at >= DATEADD(day, -7, GETUTCDATE())
        """)
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def get_engineers_without_update(days: int = 7):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT e.name, e.email FROM engineers e
            WHERE e.id NOT IN (
                SELECT DISTINCT engineer_id FROM updates
                WHERE submitted_at >= DATEADD(day, ?, GETUTCDATE())
            )
        """, -days)
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


# ── Stakeholders ──────────────────────────────────────────────────────────────

def get_all_stakeholders(department_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        if department_id:
            cursor.execute("""
                SELECT id, name, email, type, role, organisation
                FROM stakeholders WHERE department_id=? ORDER BY name
            """, department_id)
        else:
            cursor.execute(
                "SELECT id, name, email, type, role, organisation FROM stakeholders ORDER BY name"
            )
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def upsert_stakeholder(name: str, email: str, stakeholder_type: str = "external",
                       role: str = None, organisation: str = None, department_id: int = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        if email:
            cursor.execute("""
                MERGE stakeholders AS target
                USING (SELECT ? AS email) AS source ON LOWER(target.email) = LOWER(source.email)
                WHEN MATCHED THEN UPDATE SET name=?, type=?, role=?, organisation=?, department_id=?
                WHEN NOT MATCHED THEN INSERT (name, email, type, role, organisation, department_id)
                                 VALUES (?, ?, ?, ?, ?, ?);
            """, email, name, stakeholder_type, role, organisation, department_id,
                 name, email, stakeholder_type, role, organisation, department_id)
        else:
            cursor.execute("""
                INSERT INTO stakeholders (name, type, role, organisation, department_id)
                VALUES (?, ?, ?, ?, ?)
            """, name, stakeholder_type, role, organisation, department_id)


def get_stakeholders_by_project(project_name: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT s.name, s.email, s.type, s.role, s.organisation
            FROM stakeholders s
            JOIN project_stakeholders ps ON ps.stakeholder_id = s.id
            JOIN projects p ON p.id = ps.project_id
            WHERE LOWER(p.name) LIKE ?
            ORDER BY s.name
        """, f"%{project_name.lower()}%")
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def assign_stakeholder_to_project(stakeholder_email: str, project_name: str):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM stakeholders WHERE LOWER(email) = ?", stakeholder_email.lower())
        sh = cursor.fetchone()
        cursor.execute("SELECT id FROM projects WHERE LOWER(name) LIKE ?", f"%{project_name.lower()}%")
        proj = cursor.fetchone()
        if sh and proj:
            cursor.execute("""
                IF NOT EXISTS (SELECT 1 FROM project_stakeholders WHERE project_id=? AND stakeholder_id=?)
                INSERT INTO project_stakeholders (project_id, stakeholder_id) VALUES (?, ?)
            """, proj[0], sh[0], proj[0], sh[0])


# ── Context (admin-fed free text) ─────────────────────────────────────────────

def save_context(tag: str, content: str, client_name: str = None, project_name: str = None):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO context_store (tag, content, client_name, project_name, created_at)
            VALUES (?, ?, ?, ?, GETUTCDATE())
        """, tag, content, client_name, project_name)


def get_context(client_name: str = None, project_name: str = None, limit: int = 10):
    with get_connection() as conn:
        cursor = conn.cursor()
        if client_name:
            cursor.execute("""
                SELECT TOP (?) tag, content, created_at FROM context_store
                WHERE LOWER(client_name) LIKE ? ORDER BY created_at DESC
            """, limit, f"%{client_name.lower()}%")
        elif project_name:
            cursor.execute("""
                SELECT TOP (?) tag, content, created_at FROM context_store
                WHERE LOWER(project_name) LIKE ? ORDER BY created_at DESC
            """, limit, f"%{project_name.lower()}%")
        else:
            cursor.execute("""
                SELECT TOP (?) tag, content, created_at FROM context_store ORDER BY created_at DESC
            """, limit)
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


# ── Weekly Report ─────────────────────────────────────────────────────────────

def get_stakeholder_weekly_report(stakeholder_id: int):
    """Return a structured weekly report for all projects linked to a stakeholder."""
    today = date.today()
    week_start = today - timedelta(days=today.weekday())

    with get_connection() as conn:
        cursor = conn.cursor()

        # Fetch stakeholder core fields
        cursor.execute(
            """
            SELECT id, name, email, organisation, role
            FROM stakeholders
            WHERE id = ?
            """,
            stakeholder_id,
        )
        row = cursor.fetchone()
        if not row:
            return None

        stakeholder = {
            "name": row[1],
            "email": row[2],
            "organisation": row[3],
            "role": row[4],
        }

        # Fetch projects linked to this stakeholder
        cursor.execute(
            """
            SELECT
                p.id,
                p.name,
                c.name AS client,
                p.stage,
                p.engineering_lead_raw AS engineering_lead
            FROM project_stakeholders ps
            JOIN projects p ON p.id = ps.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE ps.stakeholder_id = ?
            ORDER BY p.name
            """,
            stakeholder_id,
        )
        project_rows = cursor.fetchall()

        projects = []
        projects_with_updates = 0
        total_overdue = 0
        total_pending = 0

        for proj_row in project_rows:
            project_id = proj_row[0]

            # Updates for the current week (Monday to today)
            cursor.execute(
                """
                SELECT
                    e.name AS engineer_name,
                    pu.update_text,
                    CONVERT(VARCHAR(10), pu.update_date, 120) AS update_date
                FROM project_updates pu
                JOIN engineers e ON e.id = pu.engineer_id
                WHERE pu.project_id = ?
                  AND pu.update_date >= ?
                  AND pu.update_date <= ?
                ORDER BY pu.update_date DESC, pu.created_at DESC
                """,
                project_id,
                week_start,
                today,
            )
            updates_this_week = [
                {
                    "engineer_name": r[0],
                    "update_text": r[1],
                    "update_date": r[2],
                }
                for r in cursor.fetchall()
            ]

            if updates_this_week:
                projects_with_updates += 1

            # Compliance forms linked to this project with Pending or Overdue status
            cursor.execute(
                """
                SELECT
                    form_name,
                    CASE
                        WHEN LOWER(status) = 'overdue' THEN 'Overdue'
                        WHEN LOWER(status) = 'pending' THEN 'Pending'
                        WHEN LOWER(status) = 'submitted' AND due_date < CAST(SYSUTCDATETIME() AS DATE) THEN 'Overdue'
                        ELSE 'Pending'
                    END AS effective_status,
                    CONVERT(VARCHAR(10), due_date, 120) AS due_date
                FROM compliance_forms
                WHERE project_id = ?
                  AND LOWER(status) IN ('pending', 'overdue')
                ORDER BY due_date ASC
                """,
                project_id,
            )
            compliance_forms = [
                {
                    "form_name": r[0],
                    "status": r[1],
                    "due_date": r[2],
                }
                for r in cursor.fetchall()
            ]

            overdue_in_project = sum(1 for f in compliance_forms if (f.get("status") or "").lower() == "overdue")
            pending_in_project = sum(1 for f in compliance_forms if (f.get("status") or "").lower() == "pending")
            total_overdue += overdue_in_project
            total_pending += pending_in_project

            projects.append(
                {
                    "project_name": proj_row[1],
                    "client_name": proj_row[2],
                    "stage": proj_row[3],
                    "engineering_lead": proj_row[4],
                    "updates_this_week": updates_this_week,
                    "compliance_forms": compliance_forms,
                }
            )

        total_projects = len(projects)

        return {
            "stakeholder": stakeholder,
            "period": {
                "from": week_start.isoformat(),
                "to": today.isoformat(),
            },
            "projects": projects,
            "summary": {
                "total_projects": total_projects,
                "projects_with_updates": projects_with_updates,
                "overdue_forms": total_overdue,
                "pending_forms": total_pending,
            },
        }


def get_stakeholder_generated_report(stakeholder_id: int, days: int = 14):
    """Generate a stakeholder-focused weekly report with updates, compliance, and recent emails."""
    today = date.today()
    period_start = today - timedelta(days=days)

    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute(
            """
            SELECT id, name, organisation, role
            FROM stakeholders
            WHERE id = ?
            """,
            stakeholder_id,
        )
        row = cursor.fetchone()
        if not row:
            return None

        stakeholder = {
            "id": int(row[0]),
            "name": row[1],
            "organisation": row[2],
            "role": row[3],
        }

        cursor.execute(
            """
            SELECT
                p.id,
                p.name,
                p.stage,
                COALESCE(el.name, p.engineering_lead_raw, '') AS engineering_lead,
                c.name AS client_name
            FROM project_stakeholders ps
            JOIN projects p ON p.id = ps.project_id
            LEFT JOIN engineers el ON el.id = p.engineering_lead_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE ps.stakeholder_id = ?
            ORDER BY p.name
            """,
            stakeholder_id,
        )
        project_rows = cursor.fetchall()

        projects = []
        total_updates = 0
        total_forms = 0
        total_emails = 0

        for pr in project_rows:
            project_id = int(pr[0])

            cursor.execute(
                """
                SELECT TOP (2)
                    e.name AS engineer_name,
                    pu.update_text,
                    CONVERT(VARCHAR(10), pu.update_date, 120) AS update_date
                FROM project_updates pu
                JOIN engineers e ON e.id = pu.engineer_id
                WHERE pu.project_id = ?
                ORDER BY pu.update_date DESC, pu.created_at DESC
                """,
                project_id,
            )
            latest_updates = [
                {
                    "engineer_name": r[0],
                    "update_text": r[1],
                    "update_date": r[2],
                }
                for r in cursor.fetchall()
            ]
            total_updates += len(latest_updates)

            cursor.execute(
                """
                SELECT
                    cf.form_name,
                    CASE
                        WHEN LOWER(cf.status) = 'overdue' THEN 'Overdue'
                        WHEN LOWER(cf.status) = 'submitted' THEN 'Submitted'
                        WHEN cf.due_date < CAST(SYSUTCDATETIME() AS DATE) THEN 'Overdue'
                        WHEN cf.due_date <= CAST(DATEADD(day, 14, SYSUTCDATETIME()) AS DATE) THEN 'Upcoming'
                        ELSE 'Pending'
                    END AS effective_status,
                    CONVERT(VARCHAR(10), cf.due_date, 120) AS due_date
                FROM compliance_forms cf
                WHERE cf.project_id = ?
                ORDER BY cf.due_date ASC
                """,
                project_id,
            )
            compliance_forms = []
            for form_row in cursor.fetchall():
                form_status = form_row[1]
                if form_status not in {"Overdue", "Upcoming"}:
                    continue
                compliance_forms.append(
                    {
                        "form_name": form_row[0],
                        "status": form_status,
                        "due_date": form_row[2],
                    }
                )
            total_forms += len(compliance_forms)

            cursor.execute(
                """
                SELECT
                    em.sender,
                    CONVERT(VARCHAR(10), em.date_sent, 120) AS date_sent,
                    em.subject
                FROM emails em
                WHERE em.related_project_id = ?
                  AND em.date_sent >= ?
                ORDER BY em.date_sent DESC, em.created_at DESC
                """,
                project_id,
                period_start,
            )
            recent_emails = [
                {
                    "sender": er[0],
                    "date_sent": er[1],
                    "subject": er[2],
                }
                for er in cursor.fetchall()
            ]
            total_emails += len(recent_emails)

            projects.append(
                {
                    "project_id": project_id,
                    "project_name": pr[1],
                    "client_name": pr[4],
                    "stage": pr[2],
                    "engineering_lead": pr[3],
                    "latest_updates": latest_updates,
                    "compliance_forms": compliance_forms,
                    "recent_emails": recent_emails,
                }
            )

        summary_sentence = (
            f"{stakeholder.get('name') or 'Stakeholder'} at {stakeholder.get('organisation') or 'their organisation'} "
            f"is linked to {len(projects)} project(s). "
            f"Across these projects there are {total_updates} recent update(s), {total_forms} overdue/upcoming compliance item(s), "
            f"and {total_emails} email(s) in the last {days} days."
        )

        lines = [
            f"Weekly Report for {stakeholder.get('name') or 'Stakeholder'} ({stakeholder.get('organisation') or 'Unknown Organisation'})",
            f"Generated: {today.isoformat()}",
            "",
            summary_sentence,
            "",
        ]

        if not projects:
            lines.append("No linked projects found for this stakeholder.")
        else:
            for p in projects:
                lines.append(f"Project: {p.get('project_name') or 'Project'}")
                lines.append(f"Stage: {p.get('stage') or 'Unknown'}")
                lines.append(f"Engineering Lead: {p.get('engineering_lead') or 'Unassigned'}")

                updates = p.get("latest_updates") or []
                if updates:
                    lines.append("Latest Updates:")
                    for u in updates:
                        lines.append(
                            f"- {u.get('engineer_name') or 'Engineer'} ({u.get('update_date') or '-'}) {u.get('update_text') or ''}"
                        )
                else:
                    lines.append("Latest Updates: none")

                forms = p.get("compliance_forms") or []
                if forms:
                    lines.append("Compliance (Overdue/Upcoming):")
                    for f in forms:
                        lines.append(f"- {f.get('form_name') or 'Form'} | {f.get('status') or '-'} | Due {f.get('due_date') or '-'}")
                else:
                    lines.append("Compliance (Overdue/Upcoming): none")

                emails = p.get("recent_emails") or []
                if emails:
                    lines.append(f"Recent Emails (last {days} days):")
                    for em in emails:
                        lines.append(
                            f"- {em.get('date_sent') or '-'} | {em.get('sender') or 'Unknown'} | {em.get('subject') or '(no subject)'}"
                        )
                else:
                    lines.append(f"Recent Emails (last {days} days): none")

                lines.append("")

        return {
            "stakeholder": {
                "name": stakeholder.get("name"),
                "organisation": stakeholder.get("organisation"),
                "role": stakeholder.get("role"),
            },
            "generated_at": today.isoformat(),
            "summary_text": summary_sentence,
            "report_text": "\n".join(lines).strip(),
            "projects": projects,
            "summary": {
                "total_projects": len(projects),
                "recent_updates": total_updates,
                "compliance_items": total_forms,
                "recent_emails": total_emails,
            },
        }


def get_client_weekly_report(client_id: int, days: int = 7):
    """Return a structured weekly report context for one client."""
    week_ago = date.today() - timedelta(days=days)

    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute(
            """
            SELECT id, name
            FROM clients
            WHERE id = ?
            """,
            client_id,
        )
        client_row = cursor.fetchone()
        if not client_row:
            return None

        client = {
            "id": client_row[0],
            "name": client_row[1],
        }

        cursor.execute(
            """
            SELECT
                p.id,
                p.name,
                p.stage,
                p.type,
                COALESCE(el.name, p.engineering_lead_raw, '') AS engineering_lead
            FROM projects p
            LEFT JOIN engineers el ON el.id = p.engineering_lead_id
            WHERE p.client_id = ?
            ORDER BY p.name
            """,
            client_id,
        )
        project_rows = cursor.fetchall()

        projects = []
        project_ids = []
        for row in project_rows:
            project_id = row[0]
            project_ids.append(project_id)

            cursor.execute(
                """
                SELECT TOP (3)
                    pu.update_text,
                    e.name AS engineer_name,
                    pu.update_date
                FROM project_updates pu
                JOIN engineers e ON e.id = pu.engineer_id
                WHERE pu.project_id = ?
                  AND pu.update_date >= ?
                ORDER BY pu.update_date DESC, pu.created_at DESC
                """,
                project_id,
                week_ago,
            )
            updates = [
                {
                    "update_text": u[0],
                    "engineer_name": u[1],
                    "update_date": str(u[2]) if u[2] else None,
                }
                for u in cursor.fetchall()
            ]

            projects.append(
                {
                    "project_id": project_id,
                    "project_name": row[1],
                    "stage": row[2],
                    "type": row[3],
                    "engineering_lead": row[4],
                    "recent_updates": updates,
                    "latest_update": updates[0]["update_text"] if updates else None,
                }
            )

        compliance_reminders = []
        stakeholders = []
        seen_stakeholders = set()
        seen_compliance_ids = set()

        if project_ids:
            placeholders = ",".join(["?" for _ in project_ids])

            cursor.execute(
                f"""
                SELECT
                    cf.id,
                    cf.form_name,
                    cf.project_id,
                    p.name AS project_name,
                    cf.due_date,
                    CASE
                        WHEN LOWER(cf.status) = 'submitted' THEN 'Submitted'
                        WHEN LOWER(cf.status) = 'overdue' THEN 'Overdue'
                        WHEN cf.due_date < CAST(SYSUTCDATETIME() AS DATE) THEN 'Overdue'
                        WHEN cf.due_date <= CAST(DATEADD(day, 7, SYSUTCDATETIME()) AS DATE) THEN 'Upcoming'
                        ELSE 'Pending'
                    END AS status
                FROM compliance_forms cf
                JOIN projects p ON p.id = cf.project_id
                WHERE cf.project_id IN ({placeholders})
                ORDER BY cf.due_date ASC
                """,
                *project_ids,
            )

            for row in cursor.fetchall():
                status = row[5]
                if status not in {"Overdue", "Upcoming"}:
                    continue
                form_id = row[0]
                if form_id in seen_compliance_ids:
                    continue
                seen_compliance_ids.add(form_id)
                compliance_reminders.append(
                    {
                        "form_id": form_id,
                        "form_name": row[1],
                        "project_id": row[2],
                        "project_name": row[3],
                        "due_date": str(row[4]) if row[4] else None,
                        "status": status,
                    }
                )

            cursor.execute(
                f"""
                SELECT DISTINCT
                    s.id,
                    s.name,
                    s.role,
                    s.organisation
                FROM project_stakeholders ps
                JOIN stakeholders s ON s.id = ps.stakeholder_id
                WHERE ps.project_id IN ({placeholders})
                ORDER BY s.name
                """,
                *project_ids,
            )

            for row in cursor.fetchall():
                sid = row[0]
                if sid in seen_stakeholders:
                    continue
                seen_stakeholders.add(sid)
                stakeholders.append(
                    {
                        "id": sid,
                        "name": row[1],
                        "role": row[2],
                        "organisation": row[3],
                    }
                )

        return {
            "client": client,
            "report_date": str(date.today()),
            "projects": projects,
            "compliance_reminders": compliance_reminders,
            "stakeholders": stakeholders,
        }


def get_weekly_report(from_date: date, to_date: date, client_name: str = None):
    """Return portfolio weekly report data for a date range and optional client filter."""
    if from_date > to_date:
        raise ValueError("from_date must be on or before to_date")

    client_filter = (client_name or "").strip()
    client_like = f"%{client_filter.lower()}%" if client_filter else None
    upcoming_to = to_date + timedelta(days=7)

    def _date_str(value):
        if value is None:
            return None
        if isinstance(value, date):
            return value.isoformat()
        return str(value)[:10]

    with get_connection() as conn:
        cursor = conn.cursor()

        # Total projects in scope.
        total_sql = """
            SELECT COUNT(DISTINCT p.id)
            FROM projects p
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE 1 = 1
        """
        total_params = []
        if client_like:
            total_sql += " AND LOWER(COALESCE(c.name, '')) LIKE ?"
            total_params.append(client_like)
        cursor.execute(total_sql, *total_params)
        total_projects = int((cursor.fetchone() or [0])[0] or 0)

        # Active projects in scope.
        active_sql = """
            SELECT COUNT(DISTINCT p.id)
            FROM projects p
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE p.stage IS NOT NULL
              AND (
                    LOWER(p.stage) LIKE '%live%'
                 OR LOWER(p.stage) LIKE '%in development%'
                 OR LOWER(p.stage) LIKE '%staging%'
              )
        """
        active_params = []
        if client_like:
            active_sql += " AND LOWER(COALESCE(c.name, '')) LIKE ?"
            active_params.append(client_like)
        cursor.execute(active_sql, *active_params)
        active_projects = int((cursor.fetchone() or [0])[0] or 0)

        # Updates in requested period, grouped by project.
        updates_sql = """
            SELECT
                p.id AS project_id,
                p.name AS project_name,
                c.name AS client_name,
                p.stage,
                pu.id AS update_id,
                pu.update_date,
                pu.update_text,
                e.name AS engineer_name
            FROM project_updates pu
            JOIN projects p ON p.id = pu.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            LEFT JOIN engineers e ON e.id = pu.engineer_id
            WHERE pu.update_date >= ?
              AND pu.update_date <= ?
        """
        updates_params = [from_date, to_date]
        if client_like:
            updates_sql += " AND LOWER(COALESCE(c.name, '')) LIKE ?"
            updates_params.append(client_like)
        updates_sql += " ORDER BY p.name, pu.update_date DESC, pu.created_at DESC"

        cursor.execute(updates_sql, *updates_params)
        update_rows = cursor.fetchall()
        updates_this_week = len(update_rows)

        grouped_updates = {}
        for row in update_rows:
            project_id = int(row[0])
            if project_id not in grouped_updates:
                grouped_updates[project_id] = {
                    "project_id": project_id,
                    "project_name": row[1],
                    "client": row[2],
                    "stage": row[3],
                    "updates": [],
                }

            grouped_updates[project_id]["updates"].append(
                {
                    "id": int(row[4]),
                    "date": _date_str(row[5]),
                    "text": row[6],
                    "engineer": row[7],
                }
            )

        project_updates = list(grouped_updates.values())

        # Overdue forms in scope.
        overdue_sql = """
            SELECT
                cf.id,
                cf.form_name,
                cf.project_id,
                p.name AS project_name,
                c.name AS client_name,
                e.name AS assigned_engineer,
                cf.due_date,
                cf.status
            FROM compliance_forms cf
            JOIN projects p ON p.id = cf.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            LEFT JOIN engineers e ON e.id = cf.assigned_to_engineer_id
            WHERE cf.due_date < CAST(SYSUTCDATETIME() AS DATE)
              AND LOWER(COALESCE(cf.status, 'pending')) <> 'submitted'
        """
        overdue_params = []
        if client_like:
            overdue_sql += " AND LOWER(COALESCE(c.name, '')) LIKE ?"
            overdue_params.append(client_like)
        overdue_sql += " ORDER BY cf.due_date ASC"

        cursor.execute(overdue_sql, *overdue_params)
        overdue_forms = [
            {
                "id": int(r[0]),
                "form_name": r[1],
                "project_id": int(r[2]) if r[2] is not None else None,
                "project_name": r[3],
                "client": r[4],
                "assigned_engineer": r[5],
                "due_date": _date_str(r[6]),
                "status": (r[7] or "").strip(),
            }
            for r in cursor.fetchall()
        ]

        # Upcoming deadlines in next 7 days from report end date.
        upcoming_sql = """
            SELECT
                cf.id,
                cf.form_name,
                cf.project_id,
                p.name AS project_name,
                c.name AS client_name,
                e.name AS assigned_engineer,
                cf.due_date,
                cf.status
            FROM compliance_forms cf
            JOIN projects p ON p.id = cf.project_id
            LEFT JOIN clients c ON c.id = p.client_id
            LEFT JOIN engineers e ON e.id = cf.assigned_to_engineer_id
            WHERE cf.due_date >= ?
              AND cf.due_date <= ?
              AND LOWER(COALESCE(cf.status, 'pending')) <> 'submitted'
        """
        upcoming_params = [to_date, upcoming_to]
        if client_like:
            upcoming_sql += " AND LOWER(COALESCE(c.name, '')) LIKE ?"
            upcoming_params.append(client_like)
        upcoming_sql += " ORDER BY cf.due_date ASC"

        cursor.execute(upcoming_sql, *upcoming_params)
        upcoming_deadlines = [
            {
                "id": int(r[0]),
                "form_name": r[1],
                "project_id": int(r[2]) if r[2] is not None else None,
                "project_name": r[3],
                "client": r[4],
                "assigned_engineer": r[5],
                "due_date": _date_str(r[6]),
                "status": (r[7] or "").strip(),
            }
            for r in cursor.fetchall()
        ]

        # Active projects with no updates in the selected period.
        stale_sql = """
            SELECT
                p.id,
                p.name,
                c.name AS client_name,
                p.stage,
                MAX(pu_all.update_date) AS latest_update_date
            FROM projects p
            LEFT JOIN clients c ON c.id = p.client_id
            LEFT JOIN project_updates pu_range ON pu_range.project_id = p.id
                AND pu_range.update_date >= ?
                AND pu_range.update_date <= ?
            LEFT JOIN project_updates pu_all ON pu_all.project_id = p.id
            WHERE p.stage IS NOT NULL
              AND (
                    LOWER(p.stage) LIKE '%live%'
                 OR LOWER(p.stage) LIKE '%in development%'
                 OR LOWER(p.stage) LIKE '%staging%'
              )
        """
        stale_params = [from_date, to_date]
        if client_like:
            stale_sql += " AND LOWER(COALESCE(c.name, '')) LIKE ?"
            stale_params.append(client_like)
        stale_sql += """
            GROUP BY p.id, p.name, c.name, p.stage
            HAVING COUNT(pu_range.id) = 0
            ORDER BY p.name
        """

        cursor.execute(stale_sql, *stale_params)
        stale_projects = [
            {
                "project_id": int(r[0]),
                "project_name": r[1],
                "client": r[2],
                "stage": r[3],
                "latest_update": _date_str(r[4]),
            }
            for r in cursor.fetchall()
        ]

        # Emails received in the selected period.
        emails_sql = """
            SELECT
                em.id,
                em.sender,
                em.date_sent,
                em.subject,
                em.related_project_id,
                p.name AS project_name,
                c.name AS client_name
            FROM emails em
            LEFT JOIN projects p ON p.id = em.related_project_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE CAST(em.date_sent AS DATE) >= ?
              AND CAST(em.date_sent AS DATE) <= ?
        """
        emails_params = [from_date, to_date]
        if client_like:
            emails_sql += " AND LOWER(COALESCE(c.name, '')) LIKE ?"
            emails_params.append(client_like)
        emails_sql += " ORDER BY em.date_sent DESC, em.created_at DESC"

        cursor.execute(emails_sql, *emails_params)
        new_emails = [
            {
                "id": int(r[0]),
                "sender": r[1],
                "date_sent": str(r[2]) if r[2] is not None else None,
                "subject": r[3],
                "related_project_id": int(r[4]) if r[4] is not None else None,
                "project_name": r[5],
                "client": r[6],
            }
            for r in cursor.fetchall()
        ]

    return {
        "period": {
            "from": from_date.isoformat(),
            "to": to_date.isoformat(),
        },
        "client_filter": client_filter or "All",
        "summary": {
            "total_projects": total_projects,
            "active_projects": active_projects,
            "updates_this_week": updates_this_week,
            "overdue_forms": len(overdue_forms),
            "stale_projects": len(stale_projects),
        },
        "project_updates": project_updates,
        "overdue_forms": overdue_forms,
        "upcoming_deadlines": upcoming_deadlines,
        "stale_projects": stale_projects,
        "new_emails": new_emails,
    }


# ── Integrations Hub ──────────────────────────────────────────────────────────

def get_integrations_list() -> List[Dict[str, Any]]:
    """Return all integrations with masked secrets included, ordered by type then display_name."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 
                i.id,
                i.integration_type,
                i.display_name,
                i.status,
                i.enabled,
                i.github_org,
                i.github_project_number,
                i.wrike_folder_id,
                i.wrike_webhook_url,
                i.ai_provider,
                i.ai_model,
                i.ai_endpoint_url,
                i.ai_timeout_seconds,
                i.ai_temperature,
                i.last_tested_at,
                i.last_synced_at,
                i.last_error_summary,
                i.sync_state,
                i.config_json,
                i.created_at,
                i.updated_at,
                i.created_by_engineer_id,
                i.updated_by_engineer_id
            FROM integrations i
            ORDER BY i.integration_type, i.display_name
        """)
        
        integrations = []
        for row in cursor.fetchall():
            integration = dict(zip([c[0] for c in cursor.description], row))
            
            # Get masked secrets for this integration
            cursor.execute("""
                SELECT field_key, masked_value, value_type
                FROM integration_secret_values
                WHERE integration_id = ?
                ORDER BY field_key
            """, integration['id'])
            
            integration['secrets'] = [
                {
                    'field_key': secret_row[0],
                    'masked_value': secret_row[1],
                    'value_type': secret_row[2]
                }
                for secret_row in cursor.fetchall()
            ]
            integrations.append(integration)
        
        return integrations


def get_integration_by_id(integration_id: int) -> Optional[Dict[str, Any]]:
    """Return one integration with its masked secret values as a list."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 
                id, integration_type, display_name, status, enabled,
                github_org, github_project_number,
                wrike_folder_id, wrike_webhook_url,
                ai_provider, ai_model, ai_endpoint_url, ai_timeout_seconds, ai_temperature,
                last_tested_at, last_synced_at, last_error_summary, sync_state,
                config_json, created_at, updated_at,
                created_by_engineer_id, updated_by_engineer_id
            FROM integrations
            WHERE id = ?
        """, integration_id)
        
        row = cursor.fetchone()
        if not row:
            return None
        
        integration = dict(zip([c[0] for c in cursor.description], row))
        
        # Get masked secrets
        cursor.execute("""
            SELECT field_key, masked_value, value_type
            FROM integration_secret_values
            WHERE integration_id = ?
            ORDER BY field_key
        """, integration_id)
        
        integration['secrets'] = [
            {
                'field_key': secret_row[0],
                'masked_value': secret_row[1],
                'value_type': secret_row[2]
            }
            for secret_row in cursor.fetchall()
        ]
        
        return integration


def create_integration(
    integration_type: str,
    display_name: str,
    enabled: bool = True,
    org: Optional[str] = None,
    project_number: Optional[int] = None,
    folder_id: Optional[str] = None,
    webhook_url: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    endpoint_url: Optional[str] = None,
    timeout_seconds: Optional[int] = None,
    temperature: Optional[float] = None,
    config_json: Optional[str] = None,
    created_by_engineer_id: Optional[int] = None
) -> Dict[str, Any]:
    """Insert a new integration instance and return the created row."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO integrations (
                integration_type, display_name, enabled, status,
                github_org, github_project_number,
                wrike_folder_id, wrike_webhook_url,
                ai_provider, ai_model, ai_endpoint_url, ai_timeout_seconds, ai_temperature,
                config_json, created_by_engineer_id
            )
            VALUES (?, ?, ?, 'ready', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, 
        integration_type, display_name, enabled,
        org, project_number,
        folder_id, webhook_url,
        provider, model, endpoint_url, timeout_seconds, temperature,
        config_json, created_by_engineer_id)
        
        # Fetch back the created record
        cursor.execute("""
            SELECT 
                id, integration_type, display_name, status, enabled,
                github_org, github_project_number,
                wrike_folder_id, wrike_webhook_url,
                ai_provider, ai_model, ai_endpoint_url, ai_timeout_seconds, ai_temperature,
                last_tested_at, last_synced_at, last_error_summary, sync_state,
                config_json, created_at, updated_at,
                created_by_engineer_id, updated_by_engineer_id
            FROM integrations
            WHERE id = SCOPE_IDENTITY()
        """)
        
        row = cursor.fetchone()
        if not row:
            raise RuntimeError("Failed to create integration")
        
        integration = dict(zip([c[0] for c in cursor.description], row))
        integration['secrets'] = []
        
        return integration


def update_integration(integration_id: int, **fields) -> Dict[str, Any]:
    """Update any provided fields on an integration and set updated_at."""
    allowed_fields = {
        'display_name', 'status', 'enabled', 'sync_state',
        'github_org', 'github_project_number',
        'wrike_folder_id', 'wrike_webhook_url',
        'ai_provider', 'ai_model', 'ai_endpoint_url', 'ai_timeout_seconds', 'ai_temperature',
        'last_tested_at', 'last_synced_at', 'last_error_summary',
        'config_json', 'updated_by_engineer_id'
    }
    
    # Filter to allowed fields
    update_fields = {k: v for k, v in fields.items() if k in allowed_fields and v is not None}
    
    if not update_fields:
        # No updates requested, just return current state
        return get_integration_by_id(integration_id) or {}
    
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # Build dynamic UPDATE statement
        set_clauses = [f"{field} = ?" for field in update_fields.keys()]
        set_clauses.append("updated_at = SYSUTCDATETIME()")
        
        sql = f"""
            UPDATE integrations
            SET {', '.join(set_clauses)}
            WHERE id = ?
        """
        
        params = list(update_fields.values()) + [integration_id]
        cursor.execute(sql, *params)
        
        # Fetch updated record
        return get_integration_by_id(integration_id) or {}


def delete_integration(integration_id: int) -> bool:
    """Delete an integration and cascade-delete its secrets."""
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # Cascade delete secrets (should happen automatically via FK, but explicit for clarity)
        cursor.execute("DELETE FROM integration_secret_values WHERE integration_id = ?", integration_id)
        
        # Delete integration
        cursor.execute("DELETE FROM integrations WHERE id = ?", integration_id)
        
        return cursor.rowcount > 0


def upsert_integration_secret(
    integration_id: int,
    field_key: str,
    raw_value: str,
    value_type: str = "api_key"
) -> Dict[str, str]:
    """
    Encrypt and store a secret value. Never return the raw value.
    Returns dict with field_key, masked_value, and value_type.
    """
    if not raw_value:
        return {'field_key': field_key, 'masked_value': None, 'value_type': value_type}
    
    encrypted_value = _encrypt_secret(raw_value)
    masked_value = _mask_secret(raw_value, value_type)
    
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # MERGE pattern: update if exists, insert if not
        cursor.execute("""
            MERGE integration_secret_values AS target
            USING (
                SELECT ? AS integration_id, ? AS field_key
            ) AS source
            ON target.integration_id = source.integration_id 
               AND target.field_key = source.field_key
            WHEN MATCHED THEN UPDATE SET
                encrypted_value = ?,
                masked_value = ?,
                value_type = ?,
                updated_at = SYSUTCDATETIME()
            WHEN NOT MATCHED THEN INSERT 
                (integration_id, field_key, encrypted_value, masked_value, value_type, is_secret)
            VALUES
                (?, ?, ?, ?, ?, 1);
        """,
        integration_id, field_key,
        encrypted_value, masked_value, value_type,
        integration_id, field_key, encrypted_value, masked_value, value_type)
    
    return {
        'field_key': field_key,
        'masked_value': masked_value,
        'value_type': value_type
    }


def get_integration_secrets_masked(integration_id: int) -> List[Dict[str, str]]:
    """Return only masked values for secrets, never encrypted or raw values."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT field_key, masked_value, value_type
            FROM integration_secret_values
            WHERE integration_id = ?
            ORDER BY field_key
        """, integration_id)
        
        return [
            {
                'field_key': row[0],
                'masked_value': row[1],
                'value_type': row[2]
            }
            for row in cursor.fetchall()
        ]


def delete_integration_secret(integration_id: int, field_key: str) -> bool:
    """Delete one secret field from an integration."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM integration_secret_values WHERE integration_id = ? AND field_key = ?",
            integration_id, field_key
        )
        return cursor.rowcount > 0


def test_integrations_hub_setup():
    """Test that integrations hub schema and encryption work correctly."""
    print("\n=== Testing Integrations Hub Setup ===\n")
    
    try:
        # Test 1: Create a test integration
        print("Test 1: Creating test integration...")
        test_integration = create_integration(
            integration_type='test',
            display_name='Test Integration',
            enabled=True,
            config_json='{"test_key": "test_value"}'
        )
        test_id = test_integration['id']
        print(f"  ✓ Created integration id={test_id}")
        
        # Test 2: Add a secret
        print("\nTest 2: Adding secret...")
        secret_result = upsert_integration_secret(
            test_id,
            'api_key',
            'ghp_VerySecretTokenValue12345',
            'api_key'
        )
        print(f"  ✓ Added secret: field_key={secret_result['field_key']}")
        print(f"    Masked value: {secret_result['masked_value']}")
        
        # Verify the masked value is not the raw value
        if secret_result['masked_value'] == 'ghp_VerySecretTokenValue12345':
            print("  ✗ ERROR: Masked value contains raw secret!")
            return False
        
        # Test 3: Retrieve masked secrets
        print("\nTest 3: Retrieving masked secrets...")
        masked_secrets = get_integration_secrets_masked(test_id)
        print(f"  ✓ Retrieved {len(masked_secrets)} secret(s)")
        for secret in masked_secrets:
            print(f"    - {secret['field_key']}: {secret['masked_value']}")
        
        # Verify no raw values are returned
        for secret in masked_secrets:
            if 'VerySecretTokenValue' in str(secret.get('masked_value', '')):
                print("  ✗ ERROR: Raw secret value exposed!")
                return False
        
        # Test 4: Get integration with secrets
        print("\nTest 4: Getting integration with secrets...")
        integration = get_integration_by_id(test_id)
        print(f"  ✓ Retrieved integration: {integration['display_name']}")
        print(f"    Secrets count: {len(integration['secrets'])}")
        
        # Test 5: Update integration
        print("\nTest 5: Updating integration...")
        updated = update_integration(
            test_id,
            status='disabled',
            last_error_summary='Test error message'
        )
        print(f"  ✓ Updated integration")
        print(f"    Status: {updated['status']}")
        print(f"    Error: {updated['last_error_summary']}")
        
        # Test 6: Add another secret
        print("\nTest 6: Adding second secret...")
        webhook_result = upsert_integration_secret(
            test_id,
            'webhook_secret',
            'whsec_test1234567890abcdef',
            'token'
        )
        print(f"  ✓ Added webhook_secret: {webhook_result['masked_value']}")
        
        # Test 7: Get all integrations
        print("\nTest 7: Getting all integrations list...")
        all_integrations = get_integrations_list()
        test_integration_in_list = any(i['id'] == test_id for i in all_integrations)
        if test_integration_in_list:
            print(f"  ✓ Test integration appears in list")
        else:
            print(f"  ✗ Test integration NOT in list!")
            return False
        
        # Test 8: Delete a secret
        print("\nTest 8: Deleting a secret...")
        deleted = delete_integration_secret(test_id, 'webhook_secret')
        if deleted:
            print(f"  ✓ Deleted webhook_secret")
        else:
            print(f"  ✗ Failed to delete secret!")
        
        # Test 9: Delete integration (cascade deletes secrets)
        print("\nTest 9: Deleting integration...")
        deleted = delete_integration(test_id)
        if deleted:
            print(f"  ✓ Deleted integration (and cascade-deleted secrets)")
        else:
            print(f"  ✗ Failed to delete integration!")
            return False
        
        # Verify deletion
        check = get_integration_by_id(test_id)
        if check is None:
            print(f"  ✓ Verified integration is deleted")
        else:
            print(f"  ✗ Integration still exists!")
            return False
        
        print("\n=== All Tests Passed ===\n")
        return True
        
    except Exception as e:
        print(f"\n✗ Test failed with error: {e}")
        import traceback
        traceback.print_exc()
        return False
