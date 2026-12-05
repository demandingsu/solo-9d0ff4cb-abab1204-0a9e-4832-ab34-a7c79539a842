"""Flask 路由：网页页面 + JSON API。"""

from __future__ import annotations

import os

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    render_template,
    request,
)

from .service import (
    NotFoundError,
    ValidationError,
    create_rehearsal,
    detail_payload,
    register_progress,
    solve_preview,
)
from .storage import Store

bp = Blueprint("web", __name__)


def _store() -> Store:
    return current_app.extensions["dance_store"]


def _json_body() -> dict:
    data = request.get_json(silent=True)
    if data is None:
        # 兼容 application/x-www-form-urlencoded 的简单提交
        data = request.form.to_dict()
    if not isinstance(data, dict):
        raise ValidationError(["请求体必须是 JSON 对象"])
    return data


# --------------------------------------------------------------------------- pages

@bp.get("/")
def page_index():
    sessions = _store().list_sessions()
    return render_template("index.html", sessions=sessions)


@bp.get("/sessions/<int:session_id>")
def page_session(session_id: int):
    detail = detail_payload(_store(), session_id)
    if detail is None:
        abort(404)
    return render_template(
        "session.html",
        session=detail["session"],
        detail=detail,
    )


# --------------------------------------------------------------------------- API

@bp.get("/api/health")
def api_health():
    return jsonify({"ok": True, "service": "dance-duet-beat-planner"})


@bp.get("/api/sessions")
def api_list_sessions():
    return jsonify({"sessions": _store().list_sessions()})


@bp.post("/api/solve")
def api_solve():
    try:
        return jsonify(solve_preview(_json_body()))
    except ValidationError as exc:
        return jsonify({"error": "输入校验失败", "details": exc.errors}), exc.status_code


@bp.post("/api/sessions")
def api_create_session():
    try:
        detail = create_rehearsal(_store(), _json_body())
    except ValidationError as exc:
        return jsonify({"error": "输入校验失败", "details": exc.errors}), exc.status_code
    return jsonify(detail), 201


@bp.get("/api/sessions/<int:session_id>")
def api_get_session(session_id: int):
    detail = detail_payload(_store(), session_id)
    if detail is None:
        raise NotFoundError(f"排练 {session_id} 不存在")
    return jsonify(detail)


@bp.post("/api/sessions/<int:session_id>/register")
def api_register(session_id: int):
    body = _json_body()
    try:
        detail = register_progress(
            _store(),
            session_id,
            body.get("a_step", body.get("step_a")),
            body.get("b_step", body.get("step_b")),
            note=str(body.get("note", "")),
        )
    except ValidationError as exc:
        return jsonify({"error": "登记校验失败", "details": exc.errors}), exc.status_code
    except NotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify(detail)


@bp.delete("/api/sessions/<int:session_id>")
def api_delete_session(session_id: int):
    if not _store().delete_session(session_id):
        return jsonify({"error": f"排练 {session_id} 不存在"}), 404
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- errors

@bp.app_errorhandler(NotFoundError)
def handle_not_found(exc: NotFoundError):
    if request.path.startswith("/api/"):
        return jsonify({"error": str(exc)}), 404
    abort(404)


@bp.app_errorhandler(404)
def handle_404(exc):
    if request.path.startswith("/api/"):
        return jsonify({"error": "资源不存在"}), 404
    return render_template("404.html"), 404


@bp.app_errorhandler(500)
def handle_500(exc):
    current_app.logger.exception("服务器错误")
    if request.path.startswith("/api/"):
        return jsonify({"error": "服务器内部错误"}), 500
    return render_template("500.html"), 500


def db_path_from_env() -> str:
    return os.environ.get(
        "DANCE_DB",
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
            "dance.db",
        ),
    )
