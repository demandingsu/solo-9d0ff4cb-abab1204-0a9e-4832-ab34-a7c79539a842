"""双人舞对拍排练台 Flask 应用包。"""

from __future__ import annotations

import os

from flask import Flask

from .storage import Store
from .web import bp, db_path_from_env


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.json.ensure_ascii = False

    db_path = (config or {}).get("DANCE_DB") or os.environ.get("DANCE_DB") or db_path_from_env()
    app.extensions["dance_store"] = Store(db_path)

    app.register_blueprint(bp)
    return app


__all__ = ["create_app"]
