from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.config import LOG_DIR

_SECRET = re.compile(r"(gsk_[A-Za-z0-9]+|sk-[A-Za-z0-9]+|AIza[A-Za-z0-9_\-]+)")
_CONFIGURED = False
LOGGER_NAME = "bidiq"


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _SECRET.sub("[redacted]", str(record.msg))
        if record.args:
            record.args = tuple(
                _SECRET.sub("[redacted]", str(arg)) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


def setup_logging() -> logging.Logger:
    global _CONFIGURED
    logger = logging.getLogger(LOGGER_NAME)
    if _CONFIGURED:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        LOG_DIR / "bidiq.log",
        maxBytes=2_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    redact = _RedactFilter()
    file_handler.addFilter(redact)
    stream_handler.addFilter(redact)
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    _CONFIGURED = True
    return logger


def get_logger() -> logging.Logger:
    if not _CONFIGURED:
        return setup_logging()
    return logging.getLogger(LOGGER_NAME)


def tail_log(lines: int = 40) -> str:
    path = LOG_DIR / "bidiq.log"
    if not path.exists():
        return "(no log file yet)"
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(text[-lines:])


def log_path() -> Path:
    return LOG_DIR / "bidiq.log"
