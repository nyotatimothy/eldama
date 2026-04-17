import csv
import re
from collections import defaultdict
from pathlib import Path

from settings_loader import load_local_settings

load_local_settings()

from shared.db import get_connection


SOURCE_CSV = Path("files/Tech COE Projects 2026(Eng-Assignments).csv")

NAME_ALIASES = {
    "willy njoroge": "Will Njoroge",
    "will njoroge": "Will Njoroge",
    "kesava prasad manne": "Kesavaprasad Manne",
    "kesava prasad manane": "Kesavaprasad Manne",
    "kipkoech kevin": "Kevin Kipkoech",
    "timothy nyota": "Timothy Nyottah",
}

SKIP_TOKENS = {
    "n/a",
    "na",
    "none",
    "internal",
    "diageo platform team",
    "seo-led",
    "tech coe leadership",
}


def _clean(text: str) -> str:
    if text is None:
        return ""
    text = text.replace("\u00a0", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _normalize_name(raw: str):
    name = _clean(raw)
    if not name:
        return None

    name = name.split(" - ", 1)[0].strip()
    name = re.sub(r"\(with.*$", "", name, flags=re.IGNORECASE).strip()
    name = re.sub(r"\([^)]*\)", "", name).strip()
    if not name:
        return None

    lower = name.lower()
    if lower in SKIP_TOKENS:
        return None
    if "team" in lower and "timothy" not in lower:
        return None

    if lower in NAME_ALIASES:
        return NAME_ALIASES[lower]

    # Preserve title case for reliable matching against canonical DB names.
    return name


def _split_people(cell: str):
    text = _clean(cell)
    if not text:
        return []

    text = re.sub(r"\bn\s*/\s*a\b", "", text, flags=re.IGNORECASE)
    text = text.replace("/", ",")
    text = text.replace(" and ", ",")
    parts = [p.strip() for p in text.split(",") if p.strip()]

    out = []
    for part in parts:
        n = _normalize_name(part)
        if n:
            out.append(n)
    return out


def _find_header(rows):
    for i, row in enumerate(rows):
        if len(row) < 9:
            continue
        c0 = _clean(row[0]).lower()
        c1 = _clean(row[1]).lower()
        c5 = _clean(row[5]).lower() if len(row) > 5 else ""
        c8 = _clean(row[8]).lower() if len(row) > 8 else ""
        if c0 == "workstream" and c1 == "client/product" and c5 == "engineering lead" and c8 == "engineers":
            return i, row
    raise RuntimeError("Could not find portfolio header row")


def parse_project_assignments(path: Path):
    with path.open("r", encoding="cp1252", newline="") as f:
        rows = list(csv.reader(f))

    header_idx, header = _find_header(rows)
    idx = {name: pos for pos, name in enumerate(header)}

    project_col = idx["Client/Product"]
    lead_col = idx["Engineering Lead"]
    eng_col = idx["Engineers"]

    assignments = []
    for row in rows[header_idx + 1 :]:
        if len(row) <= project_col:
            continue

        project_name = _clean(row[project_col])
        if not project_name:
            continue
        if project_name.lower() == "client/product":
            continue

        # Skip narrative rows.
        if project_name.lower().startswith("portfolio, in one line"):
            continue

        lead_people = _split_people(row[lead_col] if len(row) > lead_col else "")
        listed_people = _split_people(row[eng_col] if len(row) > eng_col else "")

        people = []
        for p in listed_people + lead_people:
            if p not in people:
                people.append(p)

        if not people:
            continue

        assignments.append((project_name, people))

    return assignments


def main():
    if not SOURCE_CSV.exists():
        raise FileNotFoundError(f"Source CSV not found: {SOURCE_CSV}")

    parsed = parse_project_assignments(SOURCE_CSV)
    print(f"Parsed assignment rows: {len(parsed)}")

    with get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute("SELECT id, name FROM engineers")
        engineer_map = {str(r[1]).strip().lower(): int(r[0]) for r in cursor.fetchall()}

        cursor.execute("SELECT id, name FROM projects")
        project_map = {str(r[1]).strip().lower(): int(r[0]) for r in cursor.fetchall()}

        inserted = 0
        missing_projects = []
        unmatched = defaultdict(set)

        for project_name, people in parsed:
            pid = project_map.get(project_name.lower())
            if not pid:
                missing_projects.append(project_name)
                continue

            for person in people:
                eid = engineer_map.get(person.lower())
                if not eid:
                    unmatched[person].add(project_name)
                    continue

                cursor.execute(
                    """
                    IF NOT EXISTS (
                        SELECT 1 FROM engineer_projects WHERE engineer_id = ? AND project_id = ?
                    )
                    INSERT INTO engineer_projects (engineer_id, project_id) VALUES (?, ?)
                    """,
                    eid,
                    pid,
                    eid,
                    pid,
                )
                if cursor.rowcount and cursor.rowcount > 0:
                    inserted += 1

        print(f"Inserted new engineer-project links: {inserted}")

        print("\n=== UNMATCHED ENGINEER NAMES (NOT INSERTED) ===")
        if not unmatched:
            print("None")
        else:
            for name in sorted(unmatched):
                projects = sorted(unmatched[name])
                print(f"{name} -> {', '.join(projects)}")

        print("\n=== MISSING PROJECTS (NO MATCH IN DB) ===")
        if not missing_projects:
            print("None")
        else:
            for project in sorted(set(missing_projects)):
                print(project)

        print("\n=== ASSIGNMENTS GROUPED BY ENGINEER ===")
        cursor.execute(
            """
            SELECT e.name, p.name
            FROM engineer_projects ep
            JOIN engineers e ON e.id = ep.engineer_id
            JOIN projects p ON p.id = ep.project_id
            ORDER BY e.name, p.name
            """
        )
        grouped = defaultdict(list)
        for name, project in cursor.fetchall():
            grouped[name].append(project)

        for name in sorted(grouped):
            print(f"\n{name} ({len(grouped[name])})")
            for project in grouped[name]:
                print(f"- {project}")


if __name__ == "__main__":
    main()
