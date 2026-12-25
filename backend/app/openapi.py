"""Writes openapi.json for the web app. Run with: python -m app.openapi"""

import json
import os
from pathlib import Path


def main() -> None:
    # Nothing connects to these; the app only needs valid settings to be described.
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://none/none")
    os.environ.setdefault("REDIS_URL", "redis://none")
    os.environ.setdefault("JWT_SECRET", "local-only-describing-the-api-0123456789")
    os.environ.setdefault("DATA_KEY", "local-only-describing-the-api-0123456789")
    from app.main import create_app

    text = json.dumps(create_app().openapi(), indent=2) + "\n"
    Path("openapi.json").write_text(text, "utf-8", newline="\n")


if __name__ == "__main__":
    main()
