"""Consistent logging. Every run logs its seed and config so results are traceable."""

from __future__ import annotations

import logging
import sys

_FMT = "%(asctime)s | %(levelname)-7s | %(name)-28s | %(message)s"
_configured = False


def get_logger(name: str, level: int = logging.INFO) -> logging.Logger:
    global _configured
    if not _configured:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(_FMT, datefmt="%H:%M:%S"))
        root = logging.getLogger()
        root.handlers[:] = [handler]
        root.setLevel(level)
        # Third-party chatter we do not want in the run log.
        for noisy in ("matplotlib", "urllib3", "numexpr"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        _configured = True
    return logging.getLogger(name)


def banner(log: logging.Logger, title: str) -> None:
    log.info("=" * 72)
    log.info(title)
    log.info("=" * 72)
