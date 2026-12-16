"""Keep access tokens out of logs.

Browsers cannot set headers on a WebSocket, so the access token travels in the URL
(``?access_token=...``), and Uvicorn logs every WebSocket URL it accepts. This filter rewrites
those log records before any handler sees them.
"""
import logging
import re

_TOKEN = re.compile(r"(access_token=)[^&\s\"']+")


class RedactAccessToken(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if "access_token=" in message:
            record.msg = _TOKEN.sub(r"\1[redacted]", message)
            record.args = None
        return True


def install() -> None:
    """Attach the filter to Uvicorn's loggers once (safe to call again)."""
    for name in ("uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactAccessToken) for f in logger.filters):
            logger.addFilter(RedactAccessToken())
