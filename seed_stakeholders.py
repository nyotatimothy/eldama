from settings_loader import load_local_settings

load_local_settings()

from shared.db import get_connection


EXTERNAL_STAKEHOLDERS = [
    {"name": "Emily Wanjiru", "role": "Digital Marketing Manager", "organisation": "Safaricom", "type": "external"},
    {"name": "James Kariuki", "role": "IT Director", "organisation": "Safaricom", "type": "external"},
    {"name": "Sarah Ochieng", "role": "Brand Manager", "organisation": "Diageo", "type": "external"},
    {"name": "Michael Absa", "role": "Head of Digital", "organisation": "Absa Kenya", "type": "external"},
    {"name": "Grace Muthoni", "role": "Project Sponsor", "organisation": "Crown Paints", "type": "external"},
    {"name": "Daniel Njoroge", "role": "CTO", "organisation": "KCB", "type": "external"},
    {"name": "Fatuma Hassan", "role": "Operations Lead", "organisation": "AAR Insurance", "type": "external"},
]

INTERNAL_STAKEHOLDERS = [
    {"name": "David Mwawasi", "role": "Product Director", "organisation": "Tech COE", "type": "internal"},
    {"name": "Ted Nyaoke", "role": "Product Manager", "organisation": "Tech COE", "type": "internal"},
    {"name": "Getrude Jagero", "role": "Program Manager", "organisation": "Tech COE", "type": "internal"},
    {"name": "Annie Msafiri", "role": "Project Manager / QA", "organisation": "Tech COE", "type": "internal"},
    {"name": "Zelda Kinyanjui", "role": "Quality Assurance", "organisation": "Tech COE", "type": "internal"},
]


def make_email(name: str, organisation: str) -> str:
    local = ".".join(name.lower().split())
    domain = "".join(ch.lower() for ch in organisation if ch.isalnum())
    return f"{local}@{domain}.example.com"


def get_columns(cursor, table_name: str):
    cursor.execute(
        """
        SELECT COLUMN_NAME
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_NAME = ?
        ORDER BY ORDINAL_POSITION
        """,
        table_name,
    )
    return [row[0] for row in cursor.fetchall()]


def upsert_stakeholder(cursor, record: dict, stakeholders_columns):
    name = record["name"].strip()
    role = record["role"].strip()
    organisation = record["organisation"].strip()
    stakeholder_type = record["type"].strip().lower()
    email = make_email(name, organisation)

    if "organisation" in stakeholders_columns:
        cursor.execute(
            """
            SELECT TOP 1 id
            FROM stakeholders
            WHERE LOWER(name) = LOWER(?)
              AND LOWER(COALESCE(organisation, '')) = LOWER(?)
            """,
            name,
            organisation,
        )
    else:
        cursor.execute(
            """
            SELECT TOP 1 id
            FROM stakeholders
            WHERE LOWER(name) = LOWER(?)
            """,
            name,
        )

    existing = cursor.fetchone()

    if existing:
        stakeholder_id = int(existing[0])
        updates = []
        values = []

        if "email" in stakeholders_columns:
            updates.append("email = ?")
            values.append(email)
        if "type" in stakeholders_columns:
            updates.append("type = ?")
            values.append(stakeholder_type)
        if "role" in stakeholders_columns:
            updates.append("role = ?")
            values.append(role)
        if "organisation" in stakeholders_columns:
            updates.append("organisation = ?")
            values.append(organisation)

        if updates:
            values.append(stakeholder_id)
            cursor.execute(
                f"UPDATE stakeholders SET {', '.join(updates)} WHERE id = ?",
                *values,
            )
        return stakeholder_id, False

    insert_cols = ["name"]
    insert_vals = [name]
    if "email" in stakeholders_columns:
        insert_cols.append("email")
        insert_vals.append(email)
    if "type" in stakeholders_columns:
        insert_cols.append("type")
        insert_vals.append(stakeholder_type)
    if "role" in stakeholders_columns:
        insert_cols.append("role")
        insert_vals.append(role)
    if "organisation" in stakeholders_columns:
        insert_cols.append("organisation")
        insert_vals.append(organisation)

    placeholders = ", ".join(["?"] * len(insert_cols))
    cursor.execute(
        f"INSERT INTO stakeholders ({', '.join(insert_cols)}) OUTPUT INSERTED.id VALUES ({placeholders})",
        insert_vals,
    )
    row = cursor.fetchone()
    return int(row[0]), True


def find_project_id_for_org(cursor, organisation: str):
    key_map = {
        "Safaricom": ["safaricom"],
        "Diageo": ["diageo"],
        "Absa Kenya": ["absa kenya", "absa"],
        "Crown Paints": ["crown", "paint"],
        "KCB": ["kcb"],
        "AAR Insurance": ["aar"],
    }

    keys = key_map.get(organisation, [organisation.lower()])
    for key in keys:
        like = f"%{key.lower()}%"
        cursor.execute(
            """
            SELECT TOP 1 p.id, p.name, c.name
            FROM projects p
            JOIN clients c ON c.id = p.client_id
            WHERE LOWER(c.name) LIKE ?
               OR LOWER(p.name) LIKE ?
            ORDER BY p.id DESC
            """,
            like,
            like,
        )
        row = cursor.fetchone()
        if row:
            return int(row[0]), str(row[1]), str(row[2])

    cursor.execute(
        """
        SELECT TOP 1 p.id, p.name, c.name
        FROM projects p
        JOIN clients c ON c.id = p.client_id
        ORDER BY p.id DESC
        """
    )
    fallback = cursor.fetchone()
    if not fallback:
        return None, None, None
    return int(fallback[0]), str(fallback[1]), str(fallback[2])


def upsert_project_stakeholder(cursor, project_id: int, stakeholder_id: int, link_role: str, ps_columns):
    cursor.execute(
        """
        SELECT TOP 1 project_id, stakeholder_id
        FROM project_stakeholders
        WHERE project_id = ? AND stakeholder_id = ?
        """,
        project_id,
        stakeholder_id,
    )
    existing = cursor.fetchone()

    if existing:
        if "link_role" in ps_columns:
            cursor.execute(
                """
                UPDATE project_stakeholders
                SET link_role = ?
                WHERE project_id = ? AND stakeholder_id = ?
                """,
                link_role,
                project_id,
                stakeholder_id,
            )
        return False

    if "link_role" in ps_columns:
        cursor.execute(
            """
            INSERT INTO project_stakeholders (project_id, stakeholder_id, link_role)
            VALUES (?, ?, ?)
            """,
            project_id,
            stakeholder_id,
            link_role,
        )
    else:
        cursor.execute(
            """
            INSERT INTO project_stakeholders (project_id, stakeholder_id)
            VALUES (?, ?)
            """,
            project_id,
            stakeholder_id,
        )
    return True


def confirm_stakeholders_view():
    try:
        from app import app

        rules = {r.rule for r in app.url_map.iter_rules()}
        if "/stakeholders" in rules:
            client = app.test_client()
            res = client.get("/stakeholders")
            print(f"GET /stakeholders -> {res.status_code}")
            data = res.get_json(silent=True) or {}
            items = data.get("items") if isinstance(data, dict) else None
            if isinstance(items, list):
                print(f"GET /stakeholders returned {len(items)} item(s)")
            return
    except Exception as exc:
        print(f"Could not verify via GET /stakeholders: {exc}")

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT TOP 10 id, name, role, organisation, type FROM stakeholders ORDER BY id DESC")
        rows = cur.fetchall()
        print("GET /stakeholders route not found. DB preview:")
        for row in rows:
            print(f" - id={row[0]} | name={row[1]} | role={row[2]} | org={row[3]} | type={row[4]}")


def main():
    all_records = EXTERNAL_STAKEHOLDERS + INTERNAL_STAKEHOLDERS

    with get_connection() as conn:
        cursor = conn.cursor()
        stakeholders_columns = get_columns(cursor, "stakeholders")
        ps_columns = get_columns(cursor, "project_stakeholders")

        print("stakeholders columns:", ", ".join(stakeholders_columns))
        print("project_stakeholders columns:", ", ".join(ps_columns))

        created = 0
        updated = 0
        links_created = 0

        stakeholder_ids = {}
        for rec in all_records:
            sid, was_created = upsert_stakeholder(cursor, rec, stakeholders_columns)
            stakeholder_ids[(rec["name"], rec["organisation"])] = sid
            if was_created:
                created += 1
            else:
                updated += 1

        for rec in EXTERNAL_STAKEHOLDERS:
            sid = stakeholder_ids[(rec["name"], rec["organisation"])]
            pid, pname, cname = find_project_id_for_org(cursor, rec["organisation"])
            if pid is None:
                print(f"No project found to link for {rec['name']} ({rec['organisation']})")
                continue
            if upsert_project_stakeholder(cursor, pid, sid, "Client Contact", ps_columns):
                links_created += 1
            print(f"Linked {rec['name']} -> project={pname} client={cname}")

        cursor.execute("SELECT COUNT(*) FROM stakeholders")
        total = int(cursor.fetchone()[0])

        cursor.execute("SELECT COUNT(*) FROM stakeholders WHERE LOWER(COALESCE(type, '')) = 'external'")
        external_count = int(cursor.fetchone()[0])

        cursor.execute("SELECT COUNT(*) FROM stakeholders WHERE LOWER(COALESCE(type, '')) = 'internal'")
        internal_count = int(cursor.fetchone()[0])

        print("Seeding complete.")
        print(f"Created: {created}, Updated: {updated}, Project links created: {links_created}")
        print(f"Final count -> total stakeholders: {total}, external: {external_count}, internal: {internal_count}")

    confirm_stakeholders_view()


if __name__ == "__main__":
    main()
