import json
import os
from pathlib import Path


def load_local_settings() -> None:
    """Load Azure Functions local.settings.json Values into env vars (local dev only)."""
    settings_path = Path(__file__).resolve().parent / "local.settings.json"
    if not settings_path.exists():
        return

    try:
        payload = json.loads(settings_path.read_text(encoding="utf-8"))
    except Exception:
        return

    values = payload.get("Values", {})
    if not isinstance(values, dict):
        return

    for key, value in values.items():
        if value is None:
            continue
        os.environ.setdefault(str(key), str(value))
