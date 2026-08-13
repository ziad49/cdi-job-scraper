import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler

_FORMAT = "[%(asctime)s] [%(levelname)s] [%(name)s:%(funcName)s:%(lineno)d] %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"


def _agent_suffix() -> str:
    # Nom de l'agent lu depuis APPLY_AGENT (même source de vérité que le reste).
    raw = (os.environ.get("APPLY_AGENT") or "").strip().lower()
    agent = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-")
    return f"-{agent}" if agent else ""


def _configure_root_once() -> None:
    root = logging.getLogger()
    if getattr(root, "_scraper_configured", False):
        return
    root.setLevel(logging.INFO)
    formatter = logging.Formatter(_FORMAT, datefmt=_DATEFMT)

    # Console
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    root.addHandler(stream)

    # Fichier : un par agent => deux agents ne renomment jamais le même fichier.
    log_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, f"scraper{_agent_suffix()}.log")

    file_handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=5,
        encoding="utf-8", delay=True,  # delay=True : ouvre le fichier au 1er log seulement
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    root._scraper_configured = True


def setup_logger(name: str = "job-scraper") -> logging.Logger:
    _configure_root_once()
    return logging.getLogger(name)


def get_logger(name: str) -> logging.Logger:
    """Get a logger instance for a specific module."""
    return setup_logger(name)


log = get_logger("job-scraper")
