import csv
import re
from collections import defaultdict
from pathlib import Path

from settings_loader import load_local_settings

load_local_settings()

from shared.db import get_connection


SOURCE_CSV = Path("files/Tech COE Projects 2026(Eng-Assignments).csv")

NAME_ALIASES = {
    "timothy nyota": "Timothy Nyottah",
    "kipkoech kevin": "Kevin Kipkoech",
    "kevin kipkoech": "Kevin Kipkoech",
    "will njoroge": "Will Njoroge",
    "willy njoroge": "Will Njoroge",
    "kesava prasad manne": "Kesavaprasad Manne",
}

SKIP_TOKENS = {
    "n/a",
    "na",
    "none",
    "internal",
    "seo-led",
    "diageo platform team",
    "tech coe leadership",
}


def _clean(value: str) -> str:
    if value is None:
        return ""
    value = value.replace("\u00a0", " ")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def _normalize_name(raw: str):
    name = _clean(raw)
    if not name:
        return None

    name = name.split(" - ", 1)[0].strip()
    name = re.sub(r"\([^)]*\)", "", name).strip()
    if not name:
        return None

    lower = name.lower()
    if lower in SKIP_TOKENS:
        return None
    if "team" in lower and "timothy" not in lower:
        return None

    return NAME_ALIASES.get(lower, name)


def _split_people(cell: str):
    text = _clean(cell)
    if not text:
        return []

    text = re.sub(r"\bn\s*/\s*a\b", "", text, flags=re.IGNORECASE)
    text = text.replace("/", ",")
    text = text.replace(" and ", ",")
    parts = [p.strip() for p in text.split(",") if p.strip()]

    out = []
    for p in parts:
        n = _normalize_name(p)
        if n and n not in out:
            out.append(n)
    return out


def _find_header(rows):
    for i, row in enumerate(rows):
        if len(row) < 6:
            continue
        c0 = _clean(row[0]).lower()
        c1 = _clean(row[1]).lower()
        c4 = _clean(row[4]).lower() if len(row) > 4 else ""
        c5 = _clean(row[5]).lower() if len(row) > 5 else ""
        if c0 == "workstream" and c1 == "client/product" and c4 == "owner" and c5 == "engineering lead":
            return i, row
    raise RuntimeError("Could not find header row for stakeholder seeding")


def parse_rows(path: Path):
    with path.open("r", encoding="cp1252", newline="") as f:
        rows = list(csv.reader(f))

    h_idx, header = _find_header(rows)
    idx = {name: pos for pos, name in enumerate(header)}

    project_col = idx["Client/Product"]
    owner_col = idx["Owner"]
    lead_col = idx["Engineering Lead"]

    out = []
    for row in rows[h_idx + 1 :]:
        if len(row) <= project_col:
            continue

        project_name = _clean(row[project_col])
        if not project_name:
            continue
        if project_name.lower() == "client/product":
            continue

        owner_names = _split_people(row[owner_col] if len(row) > owner_col else "")
        lead_names = _split_people(row[lead_col] if len(row) > lead_col else "")

        if not owner_names and not lead_names:
            continue

        out.append(
            {
                "project_name": project_name,
                "owners": owner_names,
                "engineering_leads": lead_names,
            }
        )

    return out


def main():
    if not SOURCE_CSV.exists():
        raise FileNotFoundError(f"Source CSV not found: {SOURCE_CSV}")

    parsed = parse_rows(SOURCE_CSV)
    print(f"Parsed stakeholder rows: {len(parsed)}")

    with get_connection() as conn:
        cursor = conn.cursor()

        # Preserve relationship role per project link.
        cursor.execute("SELECT COL_LENGTH('dbo.project_stakeholders', 'link_role')")
        has_link_role = cursor.fetchone()[0] is not None
        if not has_link_role:
            cursor.execute("ALTER TABLE project_stakeholders ADD link_role NVARCHAR(100) NULL")
            print("Added project_stakeholders.link_role column")

        cursor.execute("SELECT id, name FROM stakeholders")
        stakeholder_map = {str(r[1]).strip().lower(): int(r[0]) for r in cursor.fetchall()}

        cursor.execute("SELECT id, name FROM projects")
        project_map = {str(r[1]).strip().lower(): int(r[0]) for r in cursor.fetchall()}

        inserted = 0
        missing_projects = set()
        unmatched = defaultdict(set)

        for item in parsed:
            pname = item["project_name"]
            pid = project_map.get(pname.lower())
            if not pid:
                missing_projects.add(pname)
                continue

            role_people = []
            for n in item["owners"]:
                role_people.append((n, "Owner"))
            for n in item["engineering_leads"]:
                role_people.append((n, "Engineering Lead"))

            # De-duplicate same person-role within a project.
            dedup = []
            for n, role in role_people:
                key = (n.lower(), role)
                if key not in [(x[0].lower(), x[1]) for x in dedup]:
                    dedup.append((n, role))

            for name, role in dedup:
                sid = stakeholder_map.get(name.lower())
                if not sid:
                    unmatched[name].add(f"{pname} [{role}]")
                    continue

                cursor.execute(
                    """
                    IF NOT EXISTS (
                        SELECT 1 FROM project_stakeholders
                        WHERE project_id = ? AND stakeholder_id = ? AND ISNULL(link_role, '') = ?
                    )
                    INSERT INTO project_stakeholders (project_id, stakeholder_id, link_role)
                    VALUES (?, ?, ?)
                    """,
                    pid,
                    sid,
                    role,
                    pid,
                    sid,
                    role,
                )
                if cursor.rowcount and cursor.rowcount > 0:
                    inserted += 1

        print(f"Inserted new project-stakeholder links: {inserted}")

        print("\n=== UNMATCHED NAMES (NOT LINKED) ===")
        if unmatched:
            for name in sorted(unmatched):
                refs = sorted(unmatched[name])
                print(f"{name} -> {', '.join(refs)}")
        else:
            print("None")

        print("\n=== MISSING PROJECTS ===")
        if missing_projects:
            for p in sorted(missing_projects):
                print(p)
        else:
            print("None")

        print("\n=== STAKEHOLDER SUMMARY (GROUPED) ===")
        cursor.execute(
            """
            SELECT s.name, ps.link_role, p.name
            FROM project_stakeholders ps
            JOIN stakeholders s ON s.id = ps.stakeholder_id
            JOIN projects p ON p.id = ps.project_id
            ORDER BY s.name, p.name, ps.link_role
            """
        )
        grouped = defaultdict(list)
        for sname, role, pname in cursor.fetchall():
            grouped[sname].append((pname, role or ""))

        for sname in sorted(grouped):
            print(f"\n{sname} ({len(grouped[sname])})")
            for pname, role in grouped[sname]:
                if role:
                    print(f"- {pname} [{role}]")
                else:
                    print(f"- {pname}")


if __name__ == "__main__":
    main()
