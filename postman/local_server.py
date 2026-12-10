"""Offline PaySplit server for the Postman collection: `uv run python postman/local_server.py`.

Local use only. It ignores `.env` and any exported app settings, uses the payment simulator,
answers Didit calls from a stub and keeps emails in memory instead of calling Brevo. The two
`/_local` routes expose that mail and promote an admin, so it listens on 127.0.0.1 only.
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import sys
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import httpx
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import Body, FastAPI
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from paysplit.adapters.email.port import EmailMessage, EmailSendResult
from paysplit.adapters.verification.didit import DiditVerificationAdapter
from paysplit.adapters.verification.router import VerificationRouter
from paysplit.admin import create_or_promote
from paysplit.common.config import Settings, get_settings
from paysplit.main import create_app
from paysplit.worker import build_transfer_provider, run_forever

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE_URL = "postgresql+psycopg://paysplit:paysplit@127.0.0.1:5432/paysplit_postman"


def configure(database_url: str) -> Settings:
    """Replace every app setting with local values, so no real key or database can be used."""
    url = make_url(database_url)
    if url.host not in {"127.0.0.1", "localhost", "::1"} or url.query:
        sys.exit("Refusing to start: the database URL must name a local host and no query options.")
    Settings.model_config["env_file"] = None
    for name in list(os.environ):
        if name.upper() in Settings.model_fields or name.upper() in {"PGHOSTADDR", "PGSERVICE"}:
            del os.environ[name]
    unlimited = {name: "100000" for name in Settings.model_fields if name.endswith("_MAX")}
    os.environ.update(
        unlimited,
        APP_ENV="development",
        DATABASE_URL=database_url,
        DIRECT_DATABASE_URL=database_url,
        JWT_SECRET=secrets.token_hex(32),
        # Fixed so a reused local database stays readable. It protects placeholder data only.
        PII_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"postman-local-only-not-a-secret!").decode(),
        PAYMENT_PROVIDER="simulator",
        PAYOUT_FUNDING_MODE="simulator",
        BREVO_API_KEY="unused-offline",
        RUN_EMBEDDED_WORKER="false",
    )
    get_settings.cache_clear()
    return get_settings()


def prepare_database(database_url: str) -> None:
    """Create the database if it is missing and migrate it."""
    url = make_url(database_url)
    server = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with server.connect() as conn:
        exists = conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
        )
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    server.dispose()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "head")


def stub_didit(request: httpx.Request) -> httpx.Response:
    """Approve every identity and liveness check."""
    if request.url.path == "/v3/passive-liveness/":
        return httpx.Response(200, json={"liveness": {"status": "Approved"}})
    if request.url.path == "/v3/database-validation/":
        return httpx.Response(
            200,
            json={
                "database_validation": {
                    "status": "Approved",
                    "match_type": "full_match",
                    "validations": {
                        "identification_number": "full_match",
                        "full_name": "full_match",
                    },
                }
            },
        )
    return httpx.Response(404)


class Outbox:
    """Email provider that keeps messages in memory."""

    provider_name = "local-outbox"

    def __init__(self) -> None:
        self.messages: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> EmailSendResult:
        self.messages.append(message)
        return EmailSendResult(self.provider_name, f"local-{len(self.messages)}")


def build_app(settings: Settings) -> FastAPI:
    app = create_app(settings)
    didit = DiditVerificationAdapter(
        api_key="offline-stub",
        webhook_secret="",
        base_url="http://didit.invalid",
        client=httpx.Client(transport=httpx.MockTransport(stub_didit)),
    )
    app.state.verification_router = VerificationRouter({"NG": didit})
    outbox = Outbox()

    @app.get("/_local/outbox")
    def read_outbox(to: str) -> list[dict[str, str]]:
        return [
            {"subject": message.subject, "text": message.text}
            for message in outbox.messages
            if message.to.lower() == to.lower()
        ]

    @app.post("/_local/promote")
    def promote(email: str = Body(embed=True)) -> dict[str, str]:
        with app.state.session_factory() as session:
            return {"message": create_or_promote(session, email)}

    lifespan = app.router.lifespan_context

    @contextmanager
    def worker() -> Iterator[None]:
        stop = threading.Event()
        thread = threading.Thread(
            target=run_forever,
            args=(app.state.session_factory, outbox),
            kwargs={
                "min_poll_seconds": 0.2,
                "max_poll_seconds": 0.5,
                "stop_event": stop,
                "simulator_enabled": True,
                "transfer_provider": build_transfer_provider(settings),
                "account_provider": app.state.payment_provider,
            },
            daemon=True,
        )
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=5.0)

    @asynccontextmanager
    async def lifespan_with_worker(application: FastAPI) -> AsyncIterator[None]:
        async with lifespan(application):
            with worker():
                yield

    app.router.lifespan_context = lifespan_with_worker
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--database-url", default=DEFAULT_DATABASE_URL, help="local PostgreSQL only"
    )
    args = parser.parse_args()
    settings = configure(args.database_url)
    prepare_database(args.database_url)
    uvicorn.run(build_app(settings), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
