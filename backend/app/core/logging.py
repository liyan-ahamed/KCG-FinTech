import json
import logging
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str = "cashbridge-api") -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        # Library messages may contain URLs, exception text, task arguments or secrets.
        message = record.getMessage() if record.name.startswith("app.") else "Library log event"
        payload = {"timestamp": datetime.now(UTC).isoformat(), "level": record.levelname,
                   "service": self.service, "message": message}
        for key in ("request_id", "correlation_id", "duration_ms", "error_category"):
            payload[key] = getattr(record, key, None)
        return json.dumps(payload)


def configure_logging(level: str, service: str = "cashbridge-api") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
