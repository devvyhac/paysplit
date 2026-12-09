"""Create or promote an admin account: `python -m paysplit.admin you@example.com`.

This is the only way to grant the admin role. It is not imported by the API.
Passwords are read from the terminal and are never taken as arguments or printed.
"""

from __future__ import annotations

import argparse
import getpass
import sys
import warnings
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from paysplit.common.config import get_settings
from paysplit.common.db import create_db_engine, create_session_factory
from paysplit.common.security import hash_password
from paysplit.modules.audit import service as audit_service
from paysplit.modules.auth.models import User
from paysplit.modules.auth.schemas import RegisterRequest


class AdminError(Exception):
    """A reason to stop, safe to show to the operator."""


def _new_account(email: str) -> RegisterRequest:
    """Prompt for a new account's details and apply the registration rules to them."""
    first_name = input("First name: ")
    last_name = input("Last name: ")
    with warnings.catch_warnings():
        # Without a terminal getpass would echo the password. Stop instead.
        warnings.simplefilter("error", getpass.GetPassWarning)
        password = getpass.getpass("Password: ")
        confirm_password = getpass.getpass("Confirm password: ")
    try:
        return RegisterRequest(
            email=email,
            first_name=first_name,
            last_name=last_name,
            password=password,
            confirm_password=confirm_password,
        )
    except ValidationError as exc:
        # str(exc) includes the submitted values, so print only the field and message.
        raise AdminError(
            "; ".join(
                " ".join([*map(str, error["loc"]), error["msg"]])
                for error in exc.errors(include_input=False)
            )
        ) from None


def create_or_promote(session: Session, email: str) -> str:
    """Make `email` an admin, creating the account if needed, and describe what happened."""
    email = email.strip().lower()
    user = session.scalars(
        select(User).where(func.lower(User.email) == email).with_for_update()
    ).first()

    if user is None:
        account = _new_account(email)
        user = User(
            email=str(account.email).lower(),
            password_hash=hash_password(account.password),
            first_name=account.first_name,
            last_name=account.last_name,
            role="admin",
            status="active",
            email_verified_at=datetime.now(UTC),
        )
        session.add(user)
        session.flush()
        action, message = "admin.created", f"Created admin {user.email}."
    elif user.status != "active":
        raise AdminError(f"{user.email} is {user.status}. It was not changed.")
    elif user.email_verified_at is None:
        # Whoever registered it has not proved they own the address.
        raise AdminError(
            f"{user.email} has not verified its email address. "
            "Verify it first, then run this again."
        )
    elif user.role == "admin":
        return f"{user.email} is already an admin. Nothing changed."
    else:
        user.role = "admin"
        action, message = "admin.promoted", f"Promoted {user.email} to admin. Password unchanged."

    audit_service.record(
        session,
        action=action,
        target_type="user",
        target_id=str(user.id),
        metadata={"via": "cli"},
    )
    session.commit()
    return message


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m paysplit.admin",
        description="Create a PaySplit admin, or promote an existing verified user.",
    )
    parser.add_argument("email")
    email = parser.parse_args(argv).email

    database_url = get_settings().DATABASE_URL
    url = make_url(database_url)
    print(f"Database: {url.database} on {url.host}")
    engine = create_db_engine(database_url)
    try:
        with create_session_factory(engine)() as session:
            print(create_or_promote(session, email))
    except AdminError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except getpass.GetPassWarning:
        print("Error: run this in a terminal so the password is not shown.", file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        # The full error can include the row being written, so name only its type.
        print(f"Error: database operation failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled. Nothing changed.", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
