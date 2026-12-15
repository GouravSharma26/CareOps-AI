"""Persistent PostgreSQL (and unit-test in-memory) LangGraph checkpointer factories."""

import hashlib
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver

from app.infrastructure.db import normalize_psycopg_url, requires_ssl
from app.schemas.workflow import CheckpointMetadataRead

logger = logging.getLogger(__name__)

_SETUP_LOCK = threading.Lock()
_SETUP_COMPLETED_DSN_HASHES: set[str] = set()


def to_libpq_dsn(database_url: str) -> str:
    """Convert SQLAlchemy PostgreSQL URL into a libpq/psycopg3 DSN cleanly."""
    normalized = normalize_psycopg_url(database_url)
    parsed = urlparse(normalized)
    scheme = "postgresql"
    query_pairs = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if requires_ssl(normalized) and "sslmode" not in query_pairs:
        query_pairs["sslmode"] = "require"
    rebuilt = parsed._replace(scheme=scheme, query=urlencode(query_pairs))
    return urlunparse(rebuilt)


def _is_neon_or_remote_managed(dsn: str) -> bool:
    host = (urlparse(dsn).hostname or "").lower()
    return "neon.tech" in host or requires_ssl(dsn)


def reset_checkpointer_setup_cache() -> None:
    """Clear per-process checkpointer setup cache (intended for tests recreating DBs)."""
    _SETUP_COMPLETED_DSN_HASHES.clear()


@contextmanager
def open_postgres_checkpointer(
    *,
    database_url: str,
    setup: bool = True,
) -> Iterator[PostgresSaver]:
    """Yield a ready `PostgresSaver` backed by PostgreSQL using `psycopg`."""
    dsn = to_libpq_dsn(database_url)
    dsn_hash = hashlib.sha256(dsn.encode("utf-8")).hexdigest()
    with PostgresSaver.from_conn_string(dsn) as saver:
        if setup:
            with _SETUP_LOCK:
                if dsn_hash not in _SETUP_COMPLETED_DSN_HASHES:
                    if _is_neon_or_remote_managed(dsn):
                        logger.info(
                            "Skipping automatic PostgresSaver.setup() DDL on SSL/Neon database"
                        )
                    else:
                        saver.setup()
                    _SETUP_COMPLETED_DSN_HASHES.add(dsn_hash)
        yield saver


def inspect_thread_checkpoint_with_saver(
    *,
    saver: BaseCheckpointSaver[str],
    backend: str,
    thread_id: str,
) -> CheckpointMetadataRead:
    """Read safe checkpoint metadata (counts & latest IDs) for a LangGraph thread."""
    config: dict[str, object] = {"configurable": {"thread_id": thread_id}}
    latest = saver.get_tuple(config)  # type: ignore[arg-type]
    history = list(saver.list(config, limit=100))  # type: ignore[arg-type]

    latest_id: str | None = None
    parent_id: str | None = None
    if latest is not None:
        cp = latest.checkpoint
        if isinstance(cp, dict) and cp.get("id") is not None:
            latest_id = str(cp["id"])
        parent_cfg = latest.parent_config
        if isinstance(parent_cfg, dict):
            parent_conf = parent_cfg.get("configurable")
            if isinstance(parent_conf, dict) and parent_conf.get("checkpoint_id") is not None:
                parent_id = str(parent_conf["checkpoint_id"])

    resolved_backend = "memory" if backend == "memory" else "postgres"
    return CheckpointMetadataRead(
        backend=resolved_backend,
        thread_id=thread_id,
        checkpoint_count=len(history),
        latest_checkpoint_id=latest_id,
        parent_checkpoint_id=parent_id,
        next_nodes=[],
        persisted=len(history) > 0,
    )
