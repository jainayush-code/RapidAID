"""One JSON object per log line, each carrying the trace ID of its request."""

import json
import logging
import sys
from datetime import UTC, datetime

from app.core.telemetry import current_trace_id, errors


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": current_trace_id(),
        }
        # passed as: log.info("...", extra={"fields": {...}})
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


class CountErrors(logging.Handler):
    """Lets a dashboard show errors per minute without reading the logs."""

    def emit(self, record: logging.LogRecord) -> None:
        errors.add(1, {"logger": record.name})


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler, CountErrors(logging.ERROR)], force=True)
    # Uvicorn installs its own text handlers; send its messages through ours instead.
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # RequestContextMiddleware writes a better access log.
    logging.getLogger("uvicorn.access").disabled = True
