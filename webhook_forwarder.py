"""Optional standalone Paystack webhook fan-out (not imported by PaySplit).

Paystack allows one test and one live webhook URL per business. Point that URL (via ngrok)
at this script when several local projects share one Paystack key. The script relays each
event, unchanged, to every target. Paystack signs the raw body, so the bytes and the
`x-paystack-signature` header are forwarded untouched and each project verifies the
signature itself. The forwarder never needs the secret key.

Run (from the repo root, with the project venv):
    .venv/bin/python webhook_forwarder.py                       # PaySplit only
    .venv/bin/python webhook_forwarder.py --target http://localhost:8001/api/v1/webhooks/payments

Targets come from, in order: --target flags, WEBHOOK_FORWARD_TARGETS (comma-separated,
read from the environment or .env), then the PaySplit default below.
Then run `ngrok http 9000` and set the Paystack webhook URL to
`https://<ngrok-host>/api/v1/webhooks/payments`.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request

DEFAULT_TARGETS = ["http://localhost:8000/api/v1/webhooks/payments"]
SIGNATURE_HEADER = "x-paystack-signature"
ATTEMPTS = 3
TIMEOUT_SECONDS = 10.0

logger = logging.getLogger("webhook_forwarder")


def _dotenv_value(name: str) -> str | None:
    path = Path(__file__).resolve().parent / ".env"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").replace("\r", "").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == name:
            return value.strip().strip("\"'")
    return None


def resolve_targets(cli_targets: list[str] | None) -> list[str]:
    if cli_targets:
        return cli_targets
    raw = os.environ.get("WEBHOOK_FORWARD_TARGETS") or _dotenv_value("WEBHOOK_FORWARD_TARGETS")
    targets = [t.strip() for t in (raw or "").split(",") if t.strip()]
    return targets or list(DEFAULT_TARGETS)


async def deliver(
    client: httpx.AsyncClient, url: str, body: bytes, headers: dict[str, str]
) -> None:
    """Relay one event. Retry connection errors and 5xx; a 2xx/4xx answer is final."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = await client.post(url, content=body, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("%s attempt %d failed: %s", url, attempt, type(exc).__name__)
        else:
            if response.status_code < 500:
                logger.info("%s -> HTTP %d", url, response.status_code)
                return
            logger.warning("%s attempt %d -> HTTP %d", url, attempt, response.status_code)
        if attempt < ATTEMPTS:
            await asyncio.sleep(2**attempt)
    logger.error("%s gave up after %d attempts", url, ATTEMPTS)


def create_app(targets: list[str]) -> FastAPI:
    app = FastAPI(title="Paystack webhook forwarder")
    background: set[asyncio.Task[None]] = set()

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "targets": targets}

    @app.post("/api/v1/webhooks/payments")
    async def fan_out(request: Request) -> dict[str, object]:
        body = await request.body()
        headers = {
            "content-type": request.headers.get("content-type", "application/json"),
            SIGNATURE_HEADER: request.headers.get(SIGNATURE_HEADER, ""),
        }
        client = httpx.AsyncClient(timeout=TIMEOUT_SECONDS)

        async def run() -> None:
            async with client:
                await asyncio.gather(*(deliver(client, url, body, headers) for url in targets))

        task = asyncio.create_task(run())
        background.add(task)
        task.add_done_callback(background.discard)
        return {"status": "ok", "forwarded_to": len(targets)}

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--target", action="append", help="webhook URL to forward to (repeatable)")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    targets = resolve_targets(args.target)
    logger.info("Forwarding POST /api/v1/webhooks/payments to: %s", ", ".join(targets))
    uvicorn.run(create_app(targets), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
