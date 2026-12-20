import importlib
import logging
import os
import pkgutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from migrations import migrate_database_on_startup
from services.async_tasks import fail_interrupted_async_tasks
from services.database import async_session_maker, create_db_and_tables, dispose_engines
from services.provider_settings import (
    CODEX_MANAGED_FIELDS,
    migrate_provider_settings_from_file,
)
from templates.default_templates import import_default_templates_on_startup
from utils.get_env import get_app_data_directory_env
from utils.user_config import update_env_with_user_config

from api.v1.auth.bootstrap import bootstrap_database_admin

logger = logging.getLogger(__name__)


def _register_present_r30_models() -> None:
    """Dynamically import any R30 SQLModel modules present on this branch."""
    models_dir = Path(__file__).resolve().parents[1] / "models" / "sql"
    if not models_dir.is_dir():
        return
    for mod_info in sorted(pkgutil.iter_modules([str(models_dir)]), key=lambda m: m.name):
        if mod_info.name.startswith("r30_f"):
            importlib.import_module(f"models.sql.{mod_info.name}")


_register_present_r30_models()


def _configure_application_logging() -> None:
    """Honor LOG_LEVEL (default INFO) so template/export diagnostics are visible."""
    raw = (os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    level = getattr(logging, raw, logging.INFO)
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    if root_logger.handlers:
        return

    logger_cursor: logging.Logger | None = logging.getLogger("uvicorn.error")
    visible_handlers: list[logging.Handler] = []
    while logger_cursor is not None:
        visible_handlers.extend(logger_cursor.handlers)
        if not logger_cursor.propagate:
            break
        logger_cursor = logger_cursor.parent

    for handler in visible_handlers:
        root_logger.addHandler(handler)

    if not root_logger.handlers:
        logging.basicConfig(level=level)


@asynccontextmanager
async def app_lifespan(_: FastAPI):
    _configure_application_logging()
    os.makedirs(get_app_data_directory_env(), exist_ok=True)
    await migrate_database_on_startup()
    await create_db_and_tables()
    await bootstrap_database_admin()
    codex_environment = {key: os.environ[key] for key in CODEX_MANAGED_FIELDS if key in os.environ}
    async with async_session_maker() as session:
        await fail_interrupted_async_tasks(session)
        await migrate_provider_settings_from_file(session, codex_environment=codex_environment)
    await import_default_templates_on_startup()
    update_env_with_user_config()
    yield
    await dispose_engines()
