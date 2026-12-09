"""`python -m paysplit.worker` can process the jobs that import other modules."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid

from tests.conftest import TEST_FERNET_KEY, make_test_settings

from paysplit.worker import JOB_TYPE_DISPATCH_TRANSFER, Job, enqueue_job

# Run the module as __main__ and stop at the first idle sleep.
_RUN_WORKER = """
import runpy, sys, time
def stop(_seconds): sys.exit(0)
time.sleep = stop
runpy.run_module("paysplit.worker", run_name="__main__", alter_sys=True)
"""


def test_standalone_worker_processes_a_transfer_job(pg_session_factory, tmp_path):
    with pg_session_factory() as session:
        job = enqueue_job(
            session,
            job_type=JOB_TYPE_DISPATCH_TRANSFER,
            payload={"transfer_id": str(uuid.uuid4())},
            idempotency_key="standalone-worker",
        )
        session.commit()
        job_id = job.id

    settings = make_test_settings()
    env = os.environ | {
        "APP_ENV": "test",
        "DATABASE_URL": settings.DATABASE_URL,
        "JWT_SECRET": settings.JWT_SECRET,
        "PII_ENCRYPTION_KEY": TEST_FERNET_KEY,
        "BREVO_API_KEY": settings.BREVO_API_KEY,
        "PAYMENT_PROVIDER": "simulator",
        "PAYOUT_FUNDING_MODE": "simulator",
        "PAYSTACK_MOCK_TRANSFERS": "false",
    }
    # tmp_path keeps the developer's .env out of the subprocess.
    subprocess.run(  # noqa: S603 - fixed command, this interpreter
        [sys.executable, "-c", _RUN_WORKER], env=env, cwd=tmp_path, timeout=60, check=True
    )

    with pg_session_factory() as session:
        job = session.get(Job, job_id)
        assert (job.status, job.last_error) == ("dead_letter", "Transfer not found")
