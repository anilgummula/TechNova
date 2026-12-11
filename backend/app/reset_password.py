"""Reset a TechNova account password from the server. Run inside the backend container:

    python -m app.reset_password

Keeps the same account (so your projects stay yours); only the password hash changes.
"""
import getpass
import sys
from datetime import datetime, timezone

import bcrypt
from pymongo import MongoClient

from .config import settings


def main() -> None:
    db = MongoClient(settings.mongo_url, serverSelectionTimeoutMS=5000)[settings.db_name]
    emails = [u["email"] for u in db.users.find({}, {"email": 1})]
    if not emails:
        print("No accounts exist yet. Just register on the login page.")
        return
    print("Accounts:", ", ".join(emails))
    email = (input(f"Email to reset [{emails[0]}]: ").strip().lower() or emails[0])
    p1 = getpass.getpass("New password (8-72 characters): ")
    p2 = getpass.getpass("Repeat it: ")
    if p1 != p2:
        sys.exit("Passwords do not match. Nothing changed.")
    if not 8 <= len(p1) <= 72:
        sys.exit("Password must be 8-72 characters. Nothing changed.")
    hashed = bcrypt.hashpw(p1.encode()[:72], bcrypt.gensalt()).decode()
    res = db.users.update_one({"email": email}, {"$set": {"password": hashed}})
    if not res.matched_count:
        sys.exit("No account with that email. Nothing changed.")
    db.audit_events.insert_one({"actor": "cli", "action": "password.reset", "target": email,
                                "detail": {}, "created_at": datetime.now(timezone.utc)})
    print(f"Password updated for {email}. You can log in now.")


if __name__ == "__main__":
    main()
