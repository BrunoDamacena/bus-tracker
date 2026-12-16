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


_FILTER = RedactAccessToken()


def install() -> None:
    """Attach the filter to Uvicorn's loggers (adding the same instance twice is a no-op)."""
    for name in ("uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).addFilter(_FILTER)
