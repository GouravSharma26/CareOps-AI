"""Alembic migration environment supporting local Docker PostgreSQL and SSL connections."""

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import app.models  # noqa: F401 - register all ORM models on Base.metadata
from app.infrastructure.config import get_settings
from app.infrastructure.db import normalize_psycopg_url, requires_ssl
from app.models.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

_LANGGRAPH_CHECKPOINT_TABLES = frozenset(
    {
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
        "checkpoint_migrations",
    }
)


def _include_object(
    object_: object,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: object,
) -> bool:
    """Ignore external LangGraph PostgresSaver checkpoint tables during Alembic checks."""
    del object_, reflected, compare_to
    return not (type_ == "table" and name in _LANGGRAPH_CHECKPOINT_TABLES)


def _resolve_database_url() -> str:
    override = os.getenv("ALEMBIC_DATABASE_URL") or config.get_main_option("sqlalchemy.url")
    if override and override.strip():
        return normalize_psycopg_url(override)
    return normalize_psycopg_url(get_settings().database_url.get_secret_value())


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode without a live DB connection."""
    url = _resolve_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        include_object=_include_object,
        literal_binds=True,
        compare_type=True,
        compare_server_default=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode with conservative pooling and optional SSL."""
    url = _resolve_database_url()
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = url
    connect_args: dict[str, object] = {"connect_timeout": 10}
    if requires_ssl(url):
        connect_args["sslmode"] = "require"

    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=_include_object,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
