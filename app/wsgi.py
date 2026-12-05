"""Gunicorn / 本地开发入口：``gunicorn app.wsgi:app`` 或 ``python -m app.wsgi``。"""

from . import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(__import__("os").environ.get("PORT", "8000")))
