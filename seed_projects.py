import csv
from pathlib import Path

from settings_loader import load_local_settings

load_local_settings()

from shared import db


SOURCE_CSV = Path("files/Tech COE Projects 2026(Eng-Assignments).csv")


def _clean(value: str):
    if value is None:
        return None
    value = value.strip()
    return value or None


def _dedupe_links(value: str):
    if not value:
        return None
    parts = [p.strip() for p in value.split(",") if p.strip()]
    if not parts:
        return None
    seen = []
    for p in parts:
        if p not in seen:
            seen.append(p)
    return ", ".join(seen)


def _resolve_client_name(client_product: str, workstream: str):
    raw = (client_product or "").strip()
    key = raw.lower()
    ws = (workstream or "").strip().lower()

    direct_map = {
        "absa kenya (optimus)": "Absa Kenya",
        "absa mauritius (optimus)": "Absa Mauritius",
        "absa botswana (optimus)": "Absa Botswana",
        "absa seychelles (optimus)": "Absa Seychelles",
        "absa uganda (optimus)": "Absa Uganda",
        "kcb (optimus)": "KCB",
        "aar insurance (optimus)": "AAR Insurance",
        "safaricom (obrio 3-month trial / pov)": "Safaricom",
        "stanbic bank kenya (obrio 3-month trial / pov)": "Stanbic Bank Kenya",
        "aar insurance (obrio 3-month trial / pov)": "AAR Insurance",
        "safaricom studio / safaricom innovation platform": "Safaricom",
        "safaricom corporate site": "Safaricom",
        "safaricom workspace sites (internal)": "Safaricom",
        "safaricom microsites": "Safaricom",
        "safaricom daily bulletin": "Safaricom",
        "safaricom newsroom": "Safaricom",
        "safaricom spirit": "Safaricom",
        "all safaricom websites": "Safaricom",
        "safaricom corporate new": "Safaricom",
        "capture the good website": "Safaricom Foundation",
        "wpp scangroup website": "WPP Scangroup",
        "ogilvy website": "Ogilvy",
        "crown paints website project": "Crown Paints",
        "diageo crm operations on optimus": "Diageo",
        "diageo seo (thebar and related brands)": "Diageo",
        "obrio v2 relaunch": "Obrio",
        "obrio market lens": "Obrio",
        "optimus v1 maintenance & bug-fix estate": "Optimus",
        "optimus v2 platform rebuild / microservices migration": "Optimus",
        "ogilvy dsp": "Ogilvy DSP",
        "feed": "FEED",
        "influenceo": "InfluenceO",
        "aiq": "AIQ",
        "scanmate": "Scanmate",
    }

    if key in direct_map:
        return direct_map[key]

    if key in {
        "tech coe program governance across onboardings, relaunches, and web projects",
        "wpp open integration",
        "regional expansion: uganda, tanzania, ghana",
        "paid pov / pilot commercialization for obrio",
        "seo for web clients portfolio",
    }:
        return "Internal"

    if "internal" in key or "governance" in key:
        return "Internal"

    if key.startswith("diageo"):
        return "Diageo"

    # Fallback: extract left side before platform hints.
    if "(" in raw and ")" in raw:
        return raw.split("(", 1)[0].strip()

    # If roadmap/governance workstream with no clear client, keep under Internal.
    if "roadmap" in ws or "governance" in ws:
        return "Internal"

    return raw


def _determine_register_type(stage: str, project_type: str):
    st = (stage or "").lower()
    pt = (project_type or "").lower()
    if "roadmap" in pt or "planned" in st or "pilot" in st:
        return "roadmap"
    return "in-flight"


def parse_rows(path: Path):
    with path.open("r", encoding="cp1252", newline="") as f:
        rows = list(csv.reader(f))

    header = None
    header_idx = None
    for i, row in enumerate(rows):
        if len(row) < 2:
            continue
        c0 = (row[0] or "").strip().lower()
        c1 = (row[1] or "").strip().lower()
        if c0 == "workstream" and c1 == "client/product":
            header = row
            header_idx = i
            break

    if header is None:
        raise RuntimeError("Could not find project header row in attachment CSV")

    col = {name: idx for idx, name in enumerate(header)}

    out = []
    for row in rows[header_idx + 1 :]:
        if len(row) < 2:
            continue
        if all((cell or "").strip() == "" for cell in row):
            continue

        workstream = (row[col["Workstream"]] if col.get("Workstream") is not None and len(row) > col["Workstream"] else "").strip()
        client_product = (row[col["Client/Product"]] if col.get("Client/Product") is not None and len(row) > col["Client/Product"] else "").strip()

        if not client_product:
            continue
        if client_product.lower() == "client/product":
            continue

        # Skip narrative lines that are not projects.
        if workstream.lower().startswith("these are part"):
            continue
        if client_product.lower().startswith("portfolio, in one line"):
            continue

        project_type = _clean(row[col["Type (platform / bespoke / managed service / roadmap)"]]) if col.get("Type (platform / bespoke / managed service / roadmap)") is not None and len(row) > col["Type (platform / bespoke / managed service / roadmap)"] else None
        stage = _clean(row[col["Stage"]]) if col.get("Stage") is not None and len(row) > col["Stage"] else None
        owner = _clean(row[col["Owner"]]) if col.get("Owner") is not None and len(row) > col["Owner"] else None
        eng_lead = _clean(row[col["Engineering Lead"]]) if col.get("Engineering Lead") is not None and len(row) > col["Engineering Lead"] else None
        commercial_status = _clean(row[col["Commercial status"]]) if col.get("Commercial status") is not None and len(row) > col["Commercial status"] else None
        risks = _clean(row[col["Risks / dependencies"]]) if col.get("Risks / dependencies") is not None and len(row) > col["Risks / dependencies"] else None
        your_role = _clean(row[col["Your Role"]]) if col.get("Your Role") is not None and len(row) > col["Your Role"] else None
        brief_context = _clean(row[col["Brief Context on project"]]) if col.get("Brief Context on project") is not None and len(row) > col["Brief Context on project"] else None
        repo_links = _clean(row[col["Link to repo"]]) if col.get("Link to repo") is not None and len(row) > col["Link to repo"] else None
        staging_link = _clean(row[col["Link to Staging"]]) if col.get("Link to Staging") is not None and len(row) > col["Link to Staging"] else None
        prod_link = _clean(row[col["Link to Prod"]]) if col.get("Link to Prod") is not None and len(row) > col["Link to Prod"] else None

        client_name = _resolve_client_name(client_product, workstream)

        out.append(
            {
                "name": client_product,
                "client_name": client_name,
                "status": "active",
                "project_type": project_type or "project",
                "workstream": _clean(workstream),
                "stage": stage,
                "commercial_status": commercial_status,
                "risks": risks,
                "business_owner": owner,
                "engineering_lead_raw": eng_lead,
                "your_role": your_role,
                "brief_context": brief_context,
                "repo_links": _dedupe_links(repo_links),
                "staging_link": staging_link,
                "prod_link": prod_link,
                "register_type": _determine_register_type(stage, project_type),
            }
        )

    return out


def main():
    if not SOURCE_CSV.exists():
        raise FileNotFoundError(f"Source CSV not found: {SOURCE_CSV}")

    rows = parse_rows(SOURCE_CSV)
    print(f"Parsed {len(rows)} project row(s) from attachment")

    inserted = 0
    updated = 0
    for item in rows:
        project_id, action = db.upsert_project_profile(**item)
        if action == "inserted":
            inserted += 1
        else:
            updated += 1
        print(f"{action.upper()}: id={project_id} project={item['name']} client={item['client_name']}")

    print(f"Done. inserted={inserted}, updated={updated}, total_processed={len(rows)}")


if __name__ == "__main__":
    main()
