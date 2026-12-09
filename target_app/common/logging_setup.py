from __future__ import annotations

import contextvars
import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from .config import LOG_DIR

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service,
            "request_id": request_id_var.get(),
            "msg": record.getMessage(),
        }
        data.update(getattr(record, "fields", {}))
        return json.dumps(data, default=str)


def get_logger(service: str) -> logging.Logger:
    logger = logging.getLogger(f"svc.{service}")
    if not logger.handlers:
        handler = RotatingFileHandler(
            LOG_DIR / f"{service}.log", maxBytes=20_000_000, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(JsonFormatter(service))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def log_event(logger: logging.Logger, level: str, msg: str, **fields) -> None:
    logger.log(getattr(logging, level.upper()), msg, extra={"fields": fields})
