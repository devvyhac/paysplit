"""Alembic environment configuration using DIRECT_DATABASE_URL fallback (AD-8)."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from paysplit import worker as _worker_models  # noqa: F401
from paysplit.common.config import Settings
from paysplit.common.db import Base
from paysplit.modules.audit import models as _audit_models  # noqa: F401
from paysplit.modules.auth import models as _auth_models  # noqa: F401
from paysplit.modules.beneficiaries import models as _beneficiaries_models  # noqa: F401
from paysplit.modules.collection_accounts import models as _collection_models  # noqa: F401
from paysplit.modules.kyc import models as _kyc_models  # noqa: F401
from paysplit.modules.ledger import models as _ledger_models  # noqa: F401
from paysplit.modules.notifications import models as _notification_models  # noqa: F401
from paysplit.modules.rules import models as _rules_models  # noqa: F401
from paysplit.modules.salary import models as _salary_models  # noqa: F401
from paysplit.modules.splits import models as _split_models  # noqa: F401
from paysplit.modules.users import models as _users_models  # noqa: F401
from paysplit.modules.wallets import models as _wallets_models  # noqa: F401
from paysplit.modules.webhooks import models as _webhooks_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_url() -> str:
    return Settings().alembic_database_url  # type: ignore[call-arg]


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = _get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _get_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
