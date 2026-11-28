"""공통 로깅 설정"""

import logging
import logging.config

from app.core.config import get_settings


def setup_logging() -> None:
    settings = get_settings()

    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "default": {
                    "format": "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
                    "datefmt": "%Y-%m-%d %H:%M:%S",
                },
            },
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "formatter": "default",
                },
            },
            "root": {
                "handlers": ["console"],
                "level": settings.log_level,
            },
            "loggers": {
                "uvicorn": {"handlers": [], "level": settings.log_level, "propagate": True},
                "uvicorn.error": {"handlers": [], "level": settings.log_level, "propagate": True},
                "uvicorn.access": {"handlers": [], "level": settings.log_level, "propagate": True},
            },
        }
    )


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
