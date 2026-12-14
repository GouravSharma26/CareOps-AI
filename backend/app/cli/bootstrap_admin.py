"""Explicit bootstrap-admin CLI reading credentials solely from environment variables."""

import json
import os
import sys

from app.infrastructure.config import get_settings
from app.infrastructure.db import build_engine, build_session_factory, session_scope
from app.infrastructure.security import hash_password
from app.repositories.agency_repository import AgencyRepository
from app.repositories.user_repository import UserRepository
from app.schemas.agency import AgencyCreate


def bootstrap_admin_from_env(*, database_url: str | None = None) -> dict[str, str]:
    """Create or verify an agency administrator from environment variables (never defaults)."""
    email = (os.getenv("BOOTSTRAP_ADMIN_EMAIL") or "").strip().lower()
    password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD") or ""
    display_name = (os.getenv("BOOTSTRAP_ADMIN_NAME") or "Agency Administrator").strip()
    agency_slug = (os.getenv("BOOTSTRAP_ADMIN_AGENCY_SLUG") or "").strip()
    agency_name = (os.getenv("BOOTSTRAP_ADMIN_AGENCY_NAME") or "").strip()

    if not email or "@" not in email:
        raise ValueError("BOOTSTRAP_ADMIN_EMAIL must be set to a valid email address")
    if len(password) < 12:
        raise ValueError("BOOTSTRAP_ADMIN_PASSWORD must be set and at least 12 characters")
    if not agency_slug:
        raise ValueError("BOOTSTRAP_ADMIN_AGENCY_SLUG must be set")

    target_url = database_url or get_settings().database_url.get_secret_value()
    engine = build_engine(target_url)
    try:
        factory = build_session_factory(engine)
        with session_scope(factory) as session:
            agencies = AgencyRepository(session)
            users = UserRepository(session)

            agency = agencies.get_by_slug(agency_slug)
            if agency is None:
                if not agency_name:
                    raise ValueError(
                        f"Agency '{agency_slug}' not found and BOOTSTRAP_ADMIN_AGENCY_NAME not set"
                    )
                agency = agencies.create(
                    AgencyCreate(slug=agency_slug, name=agency_name, status="active")
                )

            existing_user = users.get_by_email(email)
            if existing_user is not None:
                if existing_user.agency_id != agency.id:
                    raise ValueError("BOOTSTRAP_ADMIN_EMAIL already belongs to a different agency")
                return {
                    "status": "already_exists",
                    "user_id": str(existing_user.id),
                    "agency_id": str(agency.id),
                    "agency_slug": agency.slug,
                    "role": existing_user.role,
                }

            user = users.create_user(
                agency_id=agency.id,
                email=email,
                display_name=display_name,
                role="admin",
                password_hash=hash_password(password),
                status="active",
            )
            return {
                "status": "created",
                "user_id": str(user.id),
                "agency_id": str(agency.id),
                "agency_slug": agency.slug,
                "role": user.role,
            }
    finally:
        engine.dispose()


def main() -> int:
    """CLI entrypoint printing safe non-secret bootstrap status."""
    result = bootstrap_admin_from_env()
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
