"""Loader for components supplied by the ML teammate (reconciliation model, duplicate
detector, document extractor).

A component is configured as "package.module:factory" in server settings only (never from a
request). The factory is called once per process and must return an object implementing the
documented protocol. Load failures are cached and reported honestly as "unavailable" with the
reason; callers then use the deterministic baseline and label the result as a fallback.
"""

import importlib
import logging
import threading
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)
_cache: dict[tuple[str, str | None], "LoadedComponent"] = {}
_lock = threading.Lock()


@dataclass(frozen=True)
class LoadedComponent:
    component: Any | None
    error: str | None

    @property
    def available(self) -> bool:
        return self.component is not None


def load(entrypoint: str | None, *, artifact_path: str | None = None) -> LoadedComponent:
    if not entrypoint:
        return LoadedComponent(None, "not_configured")
    key = (entrypoint, artifact_path)
    with _lock:
        if key in _cache:
            return _cache[key]
        module_name, _, attribute = entrypoint.partition(":")
        if not module_name or not attribute:
            result = LoadedComponent(None, "invalid_entrypoint")
        else:
            try:
                factory = getattr(importlib.import_module(module_name), attribute)
                component = factory(artifact_path) if artifact_path else factory()
                result = LoadedComponent(component, None)
            except ImportError as exc:  # missing teammate package or dependency (xgboost...)
                result = LoadedComponent(None, f"import_failed: {type(exc).__name__}: "
                                               f"{str(exc)[:150]}")
            except Exception as exc:  # noqa: BLE001 - artifact unreadable, version mismatch...
                result = LoadedComponent(None, f"load_failed: {type(exc).__name__}: "
                                               f"{str(exc)[:150]}")
        if result.error:
            logger.warning("Teammate component unavailable",
                           extra={"error_category": "ml_unavailable"})
        _cache[key] = result
        return result


def reset_cache() -> None:
    with _lock:
        _cache.clear()
