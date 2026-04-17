import csv
import re
from pathlib import Path

from settings_loader import load_local_settings

load_local_settings()

from shared import db


SOURCE_CSV = Path("files/Tech COE Projects 2026(Eng-Assignments).csv")

# Default placeholder domain for seeded records without known email addresses.
SEED_EMAIL_DOMAIN = "seed.local"


def _slugify_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", ".", name.strip().lower())
    slug = re.sub(r"\.+", ".", slug).strip(".")
    return slug


def _placeholder_email(name: str) -> str:
    return f"{_slugify_name(name)}@{SEED_EMAIL_DOMAIN}"


def _clean_piece(value: str) -> str:
    if value is None:
        return ""
    value = value.replace("\u00a0", " ").strip()
    value = re.sub(r"\s+", " ", value)
    return value


def _is_non_person_token(token: str) -> bool:
    t = token.lower().strip()
    if not t:
        return True
    blocked_exact = {
        "n/a",
        "na",
        "none",
        "internal",
        "seo-led",
        "diageo platform team",
        "tech coe leadership",
    }
    if t in blocked_exact:
        return True
    blocked_contains = [
        "team",
        "platform team",
        "leadership",
        "seo-led",
        "(seo-led)",
    ]
    return any(piece in t for piece in blocked_contains)


def _split_people(text: str):
    raw = _clean_piece(text)
    if not raw:
        return []

    raw = raw.replace("/", ",")
    raw = raw.replace(" and ", ",")
    parts = [p.strip() for p in raw.split(",") if p.strip()]

    names = []
    for part in parts:
        # Remove role fragments from patterns like "Name - Backend Development"
        left = part.split(" - ", 1)[0].strip()
        # Drop trailing collaborative notes e.g. "Timothy Nyottah (with Kevin Kipkoech...)"
        left = re.sub(r"\(with.*$", "", left, flags=re.IGNORECASE).strip()
        # Remove parenthetical notes
        left = re.sub(r"\([^)]*\)", "", left).strip()
        if _is_non_person_token(left):
            continue
        if len(left) < 3:
            continue
        names.append(left)
    return names


def _extract_role_from_assignment_text(name: str, assignment_text: str):
    text = _clean_piece(assignment_text)
    if not text:
        return None

    # Example: "Lawrence Magerer - Backend Development"
    pattern = re.compile(rf"{re.escape(name)}\s*-\s*([^,]+)", re.IGNORECASE)
    m = pattern.search(text)
    if not m:
        return None
    role = m.group(1).strip()
    if not role:
        return None
    return role[:100]


def parse_engineers(path: Path):
    with path.open("r", encoding="cp1252", newline="") as f:
        rows = list(csv.reader(f))

    people = {}

    # The file has repeated sections; process every header block.
    for i, row in enumerate(rows):
        if len(row) < 9:
            continue
        if (row[0] or "").strip().lower() == "workstream" and (row[5] or "").strip().lower() == "engineering lead":
            header = row
            idx = {name: pos for pos, name in enumerate(header)}

            j = i + 1
            while j < len(rows):
                r = rows[j]
                j += 1
                if len(r) == 0 or all((c or "").strip() == "" for c in r):
                    continue

                # Stop on next header row.
                if len(r) > 5 and (r[0] or "").strip().lower() == "workstream" and (r[5] or "").strip().lower() == "engineering lead":
                    break

                client_product = (r[idx["Client/Product"]] if idx.get("Client/Product") is not None and len(r) > idx["Client/Product"] else "").strip()
                if not client_product:
                    continue

                eng_lead = r[idx["Engineering Lead"]] if idx.get("Engineering Lead") is not None and len(r) > idx["Engineering Lead"] else ""
                engineers = r[idx["Engineers"]] if idx.get("Engineers") is not None and len(r) > idx["Engineers"] else ""
                your_role = r[idx["Your Role"]] if idx.get("Your Role") is not None and len(r) > idx["Your Role"] else ""

                for name in _split_people(eng_lead) + _split_people(engineers):
                    if name not in people:
                        people[name] = {
                            "name": name,
                            "role": None,
                        }
                    if not people[name]["role"]:
                        people[name]["role"] = _extract_role_from_assignment_text(name, your_role)

    return people


def main():
    if not SOURCE_CSV.exists():
        raise FileNotFoundError(f"Source CSV not found: {SOURCE_CSV}")

    people = parse_engineers(SOURCE_CSV)
    if not people:
        print("No engineers parsed from source file.")
        return

    inserted = 0
    updated = 0
    print(f"Parsed {len(people)} unique engineer name(s)")

    existing = db.get_all_engineers()
    existing_by_name = {}
    for eng in existing:
        key = (eng.get("name") or "").strip().lower()
        if not key:
            continue
        existing_by_name.setdefault(key, []).append(eng)

    for name in sorted(people):
        role = people[name]["role"] or "Engineer"
        key = name.strip().lower()
        email = None

        if key in existing_by_name:
            preferred = sorted(
                existing_by_name[key],
                key=lambda e: (str(e.get("email") or "").endswith(f"@{SEED_EMAIL_DOMAIN}"), e.get("id") or 0),
            )[0]
            email = preferred.get("email")

        if not email:
            email = _placeholder_email(name)

        db.upsert_engineer(name=name, email=email, role=role, teams_id=None, department_id=None)

        # Best-effort detect whether row exists now.
        eng = db.get_engineer_by_email(email)
        if eng and (eng.get("name") == name):
            # Cannot reliably distinguish insert/update with current API, so report as upsert.
            pass

        print(f"UPSERTED: {name} | {email} | {role}")

    # Count seeded emails using placeholder domain.
    all_engineers = db.get_all_engineers()
    seeded_count = sum(1 for e in all_engineers if (e.get("email") or "").endswith(f"@{SEED_EMAIL_DOMAIN}"))

    print(f"Done. total_upserted={len(people)}")
    print(f"Engineers with placeholder emails ({SEED_EMAIL_DOMAIN}): {seeded_count}")


if __name__ == "__main__":
    main()
