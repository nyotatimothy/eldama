import csv
from pathlib import Path

from settings_loader import load_local_settings

load_local_settings()

from shared import db


def _normalize_optional(value: str):
    if value is None:
        return None
    value = value.strip()
    return value or None


def _save_client(name: str, industry: str, contact_person: str, contact_email: str):
    client_id, action = db.upsert_client_profile(
        name=name.strip(),
        industry=_normalize_optional(industry),
        contact_person=_normalize_optional(contact_person),
        contact_email=_normalize_optional(contact_email),
    )
    print(f"{action.upper()}: id={client_id} name={name.strip()}")


def interactive_mode():
    print("Client seed mode: interactive")
    print("Enter one client at a time. Leave optional fields blank.")
    print("Type 'done' for Client Name to finish.\n")

    while True:
        name = input("Client Name (required): ").strip()
        if name.lower() == "done":
            break
        if not name:
            print("Client Name is required.\n")
            continue

        industry = input("Industry (optional): ")
        contact_person = input("Contact Person (optional): ")
        contact_email = input("Contact Email (optional): ")

        _save_client(name, industry, contact_person, contact_email)
        print("")


def csv_mode(csv_path: str):
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    print(f"Client seed mode: csv ({csv_path})")
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        required = {"client_name"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                "CSV is missing required columns: " + ", ".join(sorted(missing))
            )

        count = 0
        for row in reader:
            name = (row.get("client_name") or "").strip()
            if not name:
                continue
            industry = row.get("industry") or ""
            contact_person = row.get("contact_person") or ""
            contact_email = row.get("contact_email") or ""
            _save_client(name, industry, contact_person, contact_email)
            count += 1

    print(f"Completed CSV import. Processed {count} row(s).")


def main():
    print("Choose input mode:")
    print("1) Interactive")
    print("2) CSV file")
    choice = input("Enter 1 or 2: ").strip()

    if choice == "1":
        interactive_mode()
        return

    if choice == "2":
        csv_path = input("Path to CSV file: ").strip()
        csv_mode(csv_path)
        return

    print("Invalid option. Exiting.")


if __name__ == "__main__":
    main()
