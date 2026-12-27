"""
Secure idempotent administrator bootstrap script.

Reads credentials from environment variables (ADMIN_EMAIL, ADMIN_PASSWORD, ADMIN_NAME)
or interactive prompts (using getpass for password) so no hardcoded admin password
exists in source code and no password is ever printed to stdout.
"""

import asyncio
import getpass
import os
import sys
from pathlib import Path

from sqlalchemy import select

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.security import hash_password  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.user import User, UserRole  # noqa: E402


async def _bootstrap(email: str, password: str, full_name: str) -> int:
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(User).where(User.email == email))
        existing = res.scalar_one_or_none()
        if existing is not None:
            if existing.role != UserRole.ADMIN:
                print(
                    f"ERROR: User '{email}' already exists with non-admin role "
                    f"'{existing.role.value}'."
                )
                return 1
            print(f"Admin user '{email}' already exists (id={existing.id}); no changes made.")
            return 0

        admin = User(
            email=email,
            password_hash=hash_password(password),
            full_name=full_name,
            role=UserRole.ADMIN,
        )
        db.add(admin)
        await db.commit()
        await db.refresh(admin)
        print(f"Created admin user '{email}' (id={admin.id}).")
        return 0


def main() -> int:
    email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    if not email:
        email = input("Admin email: ").strip().lower()
    if not email or "@" not in email:
        print("ERROR: A valid admin email is required.")
        return 1

    password = os.environ.get("ADMIN_PASSWORD", "")
    if not password:
        password = getpass.getpass("Admin password (min 8 chars): ")
    if len(password) < 8:
        print("ERROR: Admin password must be at least 8 characters.")
        return 1

    full_name = os.environ.get("ADMIN_NAME", "").strip() or "Tomato Admin"
    return asyncio.run(_bootstrap(email, password, full_name))


if __name__ == "__main__":
    raise SystemExit(main())
