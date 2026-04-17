"""
Set default passwords for all engineers.
Default password = first name lowercase (e.g. "Timothy Nyottah" → "timothy")

Run once:
  python seed_passwords.py

Run after adding a new engineer:
  python seed_passwords.py --force   (re-sets even if already hashed)
"""

import argparse
import os
import platform
import sys

from settings_loader import load_local_settings

load_local_settings()

# Match the ODBC environment setup from app.py
if platform.system() == "Darwin":
    for odbc_dir in ("/opt/homebrew/etc", "/usr/local/etc"):
        if os.path.isdir(odbc_dir):
            os.environ.setdefault("ODBCSYSINI", odbc_dir)
            break
    os.environ.setdefault("ODBCINSTINI", "odbcinst.ini")

from werkzeug.security import generate_password_hash
from shared import db as _db


def seed(force: bool = False):
    _db.ensure_password_hash_column()

    engineers = _db.get_all_engineers()
    if not engineers:
        print("No engineers found.")
        return

    updated = 0
    for eng in engineers:
        eid = eng["id"]
        name = eng.get("name") or ""
        email = eng.get("email") or ""

        # Skip if already has a hash (unless --force)
        if not force:
            record = _db.get_engineer_by_email(email)
            if record and record.get("password_hash"):
                print(f"  skip  {name} (already set)")
                continue

        first_name = name.strip().split()[0].lower() if name.strip() else "password"
        pw_hash = generate_password_hash(first_name, method="pbkdf2:sha256")
        _db.set_engineer_password(eid, pw_hash)
        print(f"  set   {name} → default password: '{first_name}'")
        updated += 1

    print(f"\nDone. {updated} password(s) set.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed default engineer passwords.")
    parser.add_argument("--force", action="store_true", help="Re-set even if already hashed")
    args = parser.parse_args()
    seed(force=args.force)
