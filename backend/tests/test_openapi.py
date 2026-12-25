"""The web app's types are generated from this file, so it must match the real API."""

import json
from pathlib import Path

from app.main import create_app

FILE = Path(__file__).parent.parent / "openapi.json"


def test_openapi_file_is_current() -> None:
    assert json.loads(FILE.read_text("utf-8")) == create_app().openapi(), (
        "Run: uv run python -m app.openapi, then npm run types in frontend"
    )
