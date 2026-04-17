import csv
import re

import pyodbc

from settings_loader import load_local_settings

load_local_settings()

from shared.config import DB_CONNECTION_STRING


def clean(v: str) -> str:
    return re.sub(r"\s+", " ", (v or "").replace("\u00a0", " ")).strip()


def split_names(cell: str):
    text = clean(cell)
    text = re.sub(r"\bn\s*/\s*a\b", "", text, flags=re.IGNORECASE)
    text = text.replace("/", ",").replace(" and ", ",")
    out = []
    for p in [x.strip() for x in text.split(",") if x.strip()]:
        p = p.split(" - ", 1)[0].strip()
        p = re.sub(r"\([^)]*\)", "", p).strip()
        if not p:
            continue
        key = clean(p).lower()
        if key in {
            "n/a",
            "na",
            "none",
            "internal",
            "seo-led",
            "diageo platform team",
            "tech coe leadership",
            "owner",
            "engineering lead",
        }:
            continue
        out.append(clean(p))
    return out


def main():
    conn = pyodbc.connect(DB_CONNECTION_STRING)
    conn.autocommit = False
    cur = conn.cursor()

    try:
        cur.execute("SELECT OBJECT_ID('dbo.stakeholder_aliases', 'U')")
        if cur.fetchone()[0] is None:
            cur.execute(
                """
                CREATE TABLE stakeholder_aliases (
                    id INT IDENTITY(1,1) PRIMARY KEY,
                    alias NVARCHAR(255) NOT NULL,
                    resolved_name NVARCHAR(255) NOT NULL,
                    created_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME()
                )
                """
            )
            cur.execute("CREATE UNIQUE INDEX UX_stakeholder_aliases_alias ON stakeholder_aliases(alias)")

        cur.execute("SELECT TOP 1 id FROM stakeholders WHERE LOWER(name)=LOWER('Macklas Makathimo')")
        row = cur.fetchone()
        if row:
            macklas_id = row[0]
            cur.execute(
                "UPDATE stakeholders SET type='internal', role='Client Lead / Account Manager', organisation='Tech COE' WHERE id=?",
                macklas_id,
            )
        else:
            cur.execute(
                """
                INSERT INTO stakeholders (name, type, role, organisation)
                OUTPUT INSERTED.id
                VALUES ('Macklas Makathimo', 'internal', 'Client Lead / Account Manager', 'Tech COE')
                """
            )
            macklas_id = cur.fetchone()[0]

        cur.execute("SELECT COL_LENGTH('dbo.project_stakeholders', 'link_role')")
        if cur.fetchone()[0] is None:
            cur.execute("ALTER TABLE project_stakeholders ADD link_role NVARCHAR(100) NULL")

        projects = [
            "All Safaricom websites",
            "Capture the Good Website",
            "Safaricom Corporate New",
            "Safaricom Corporate Site",
            "Safaricom Daily Bulletin",
            "Safaricom Microsites",
            "Safaricom Newsroom",
            "Safaricom Spirit",
            "Safaricom Workspace Sites (Internal)",
        ]

        for pname in projects:
            cur.execute("SELECT TOP 1 id FROM projects WHERE LOWER(name)=LOWER(?)", pname)
            pr = cur.fetchone()
            if not pr:
                continue
            pid = pr[0]
            cur.execute(
                """
                IF NOT EXISTS (
                    SELECT 1 FROM project_stakeholders
                    WHERE project_id=? AND stakeholder_id=? AND ISNULL(link_role, '')='Owner'
                )
                INSERT INTO project_stakeholders (project_id, stakeholder_id, link_role)
                VALUES (?, ?, 'Owner')
                """,
                pid,
                macklas_id,
                pid,
                macklas_id,
            )

        alias_pairs = [
            ("Peter Waweru", "Peter Waweru Mwangi"),
            ("Tyson", "Benson Tyson Ngunu"),
            ("Willy Njoroge", "Will Njoroge"),
            ("Timothy Nyottah (with Kevin Kipkoech", "Timothy Nyottah"),
            ("Kipkoech Kevin", "Kevin Kipkoech"),
            ("Annie as dedicated team)", "Annie Msafiri"),
            ("Boniface Ndege", "Boniface Ndege"),
            ("David Mutua", "David Mutua"),
            ("Kesava Prasad Manne", "Kesavaprasad Manne"),
            ("Will Njoroge", "Will Njoroge"),
        ]

        for alias, resolved in alias_pairs:
            cur.execute(
                """
                MERGE stakeholder_aliases AS target
                USING (SELECT ? AS alias) AS source
                ON LOWER(target.alias) = LOWER(source.alias)
                WHEN MATCHED THEN UPDATE SET resolved_name = ?
                WHEN NOT MATCHED THEN INSERT (alias, resolved_name) VALUES (?, ?);
                """,
                alias,
                resolved,
                alias,
                resolved,
            )

        cur.execute("SELECT TOP 1 id FROM stakeholders WHERE LOWER(name)=LOWER('Timothy Nyottah')")
        tim = cur.fetchone()
        cur.execute("SELECT TOP 1 id FROM projects WHERE LOWER(name)=LOWER('Safaricom Studio / Safaricom innovation platform')")
        studio = cur.fetchone()
        if tim and studio:
            cur.execute(
                """
                IF NOT EXISTS (
                    SELECT 1 FROM project_stakeholders
                    WHERE project_id=? AND stakeholder_id=? AND ISNULL(link_role, '')='Engineering Lead'
                )
                INSERT INTO project_stakeholders (project_id, stakeholder_id, link_role)
                VALUES (?, ?, 'Engineering Lead')
                """,
                studio[0],
                tim[0],
                studio[0],
                tim[0],
            )

        conn.commit()

        cur.execute("SELECT COUNT(*) FROM stakeholders")
        stakeholders_count = cur.fetchone()[0]

        cur.execute(
            """
            SELECT p.name
            FROM project_stakeholders ps
            JOIN projects p ON p.id = ps.project_id
            WHERE ps.stakeholder_id = ? AND ISNULL(ps.link_role, '') = 'Owner'
            ORDER BY p.name
            """,
            macklas_id,
        )
        macklas_projects = [r[0] for r in cur.fetchall()]

        with open("files/Tech COE Projects 2026(Eng-Assignments).csv", "r", encoding="cp1252", newline="") as f:
            rows = list(csv.reader(f))

        header = None
        header_idx = None
        for i, row in enumerate(rows):
            if len(row) > 5 and clean(row[0]).lower() == "workstream" and clean(row[1]).lower() == "client/product" and clean(row[4]).lower() == "owner" and clean(row[5]).lower() == "engineering lead":
                header_idx = i
                header = row
                break

        idx = {h: k for k, h in enumerate(header)}
        owner_col = idx["Owner"]
        lead_col = idx["Engineering Lead"]

        cur.execute("SELECT name FROM stakeholders")
        stakeholder_names = {clean(r[0]).lower() for r in cur.fetchall()}

        cur.execute("SELECT alias, resolved_name FROM stakeholder_aliases")
        alias_map = {clean(a).lower(): clean(r).lower() for a, r in cur.fetchall()}

        unmatched = set()
        for row in rows[header_idx + 1 :]:
            if len(row) <= max(owner_col, lead_col):
                continue
            names = split_names(row[owner_col]) + split_names(row[lead_col])
            for raw in names:
                key = raw.lower()
                resolved = alias_map.get(key, key)
                if resolved not in stakeholder_names and key not in alias_map:
                    unmatched.add(raw)

        print(f"stakeholders_count={stakeholders_count}")
        print("macklas_owner_project_links=")
        for p in macklas_projects:
            print(f"- {p}")
        print(f"macklas_owner_project_count={len(macklas_projects)}")
        print(f"remaining_unmatched_count={len(unmatched)}")
        for n in sorted(unmatched):
            print(f"unmatched: {n}")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
