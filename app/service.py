"""业务编排：把网页/API 入参、求解器与 SQLite 存储串起来。

网页路由与 ``scripts/selftest.py`` 都调用这里的函数，保证自测覆盖的就是线上流程。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .solver import (
    RouteParseError,
    StayParseError,
    parse_route_text,
    parse_stay_steps,
    solve_plan,
    validate_route_adjacency,
)
from .storage import Store


class ValidationError(Exception):
    def __init__(self, errors: list[str], status_code: int = 400):
        super().__init__("; ".join(errors))
        self.errors = errors
        self.status_code = status_code


class NotFoundError(Exception):
    pass


def _as_int(value: Any, field: str) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, float) and not value.is_integer():
            raise ValueError
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError([f"{field} 必须是整数步号，收到 {value!r}"])


def build_config(payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """解析并校验新建排练的表单/JSON 入参，返回 (cfg, errors)。"""
    errors: list[str] = []

    name = str(payload.get("name") or "").strip()
    if not name:
        name = f"排练 {datetime.now().strftime('%m-%d %H:%M')}"

    try:
        coords_a = parse_route_text(payload.get("route_a"))
    except RouteParseError as exc:
        coords_a = []
        errors.append(f"A 路线坐标解析失败：{exc}")

    try:
        coords_b = parse_route_text(payload.get("route_b"))
    except RouteParseError as exc:
        coords_b = []
        errors.append(f"B 路线坐标解析失败：{exc}")

    if coords_a:
        errors.extend(validate_route_adjacency(coords_a, "A 路线"))
    if coords_b:
        errors.extend(validate_route_adjacency(coords_b, "B 路线"))

    try:
        stays_a_idx = parse_stay_steps(payload.get("stays_a"), len(coords_a)) if coords_a else []
    except StayParseError as exc:
        stays_a_idx = []
        errors.append(str(exc))

    try:
        stays_b_idx = parse_stay_steps(payload.get("stays_b"), len(coords_b)) if coords_b else []
    except StayParseError as exc:
        stays_b_idx = []
        errors.append(str(exc))

    cfg = {
        "name": name,
        "raw_a": str(payload.get("route_a") or ""),
        "raw_b": str(payload.get("route_b") or ""),
        "coords_a": [list(c) for c in coords_a],
        "coords_b": [list(c) for c in coords_b],
        "stays_a_idx": stays_a_idx,
        "stays_b_idx": stays_b_idx,
        "stays_a_1based": [i + 1 for i in stays_a_idx],
        "stays_b_1based": [i + 1 for i in stays_b_idx],
    }
    return cfg, errors


def detail_payload(store: Store, session_id: int) -> dict[str, Any] | None:
    session = store.get_session(session_id)
    if session is None:
        return None
    plans = store.list_plans(session_id)
    registrations = store.list_registrations(session_id)
    active_plan_id = next((p["id"] for p in plans if p["status"] == "active"), None)
    return {
        "session": session,
        "plans": plans,
        "registrations": registrations,
        "active_plan_id": active_plan_id,
    }


def create_rehearsal(store: Store, payload: dict[str, Any]) -> dict[str, Any]:
    cfg, errors = build_config(payload)
    if errors:
        raise ValidationError(errors)

    session_id = store.create_session(cfg)
    result = solve_plan(
        cfg["coords_a"],
        cfg["coords_b"],
        cfg["stays_a_idx"],
        cfg["stays_b_idx"],
        start=(0, 0),
    )
    store.add_plan(
        session_id,
        kind="original",
        base_a_step=None,
        base_b_step=None,
        result=result,
        status="active" if result["feasible"] else "failed",
    )
    if not result["feasible"]:
        store.update_session_status(session_id, "infeasible")

    detail = detail_payload(store, session_id)
    assert detail is not None
    return detail


def solve_preview(payload: dict[str, Any]) -> dict[str, Any]:
    """不落库的试算（POST /api/solve）。"""
    cfg, errors = build_config(payload)
    if errors:
        raise ValidationError(errors)
    start = (0, 0)
    reg_a = payload.get("reg_a_step")
    reg_b = payload.get("reg_b_step")
    if reg_a is not None and reg_b is not None:
        a_step = _as_int(reg_a, "reg_a_step")
        b_step = _as_int(reg_b, "reg_b_step")
        if not 1 <= a_step <= len(cfg["coords_a"]):
            raise ValidationError([f"reg_a_step 超出 1..{len(cfg['coords_a'])}"])
        if not 1 <= b_step <= len(cfg["coords_b"]):
            raise ValidationError([f"reg_b_step 超出 1..{len(cfg['coords_b'])}"])
        start = (a_step - 1, b_step - 1)
    result = solve_plan(
        cfg["coords_a"],
        cfg["coords_b"],
        cfg["stays_a_idx"],
        cfg["stays_b_idx"],
        start=start,
    )
    return {"config": cfg, "result": result}


def register_progress(
    store: Store,
    session_id: int,
    a_step: Any,
    b_step: Any,
    note: str = "",
) -> dict[str, Any]:
    """登记两人实际走到的步号，并据此续排；无解则撤下当前排法、保留登记。"""
    session = store.get_session(session_id)
    if session is None:
        raise NotFoundError(f"排练 {session_id} 不存在")

    a = _as_int(a_step, "A 实际步号")
    b = _as_int(b_step, "B 实际步号")
    na = len(session["coords_a"])
    nb = len(session["coords_b"])
    if not 1 <= a <= na:
        raise ValidationError([f"A 登记步号 {a} 超出路线范围 1..{na}"])
    if not 1 <= b <= nb:
        raise ValidationError([f"B 登记步号 {b} 超出路线范围 1..{nb}"])
    note = str(note or "").strip()[:200]

    # 1) 实走登记先持久化（只追加），任何后续结果都不会删掉它。
    store.add_registration(session_id, a, b, note)

    # 2) 按登记步数续排。
    result = solve_plan(
        session["coords_a"],
        session["coords_b"],
        session["stays_a"],
        session["stays_b"],
        start=(a - 1, b - 1),
    )

    # 3) 按结果落排法记录并切换状态。
    if result["feasible"]:
        plan_id = store.add_plan(
            session_id,
            kind="continuation",
            base_a_step=a,
            base_b_step=b,
            result=result,
            status="active",
        )
        store.supersede_others(session_id, plan_id)
        store.update_session_status(session_id, "active")
    else:
        store.add_plan(
            session_id,
            kind="continuation",
            base_a_step=a,
            base_b_step=b,
            result=result,
            status="failed",
        )
        withdrawn = store.withdraw_active(session_id)
        store.update_session_status(session_id, "withdrawn")
        result["withdrawn_plan_count"] = withdrawn

    detail = detail_payload(store, session_id)
    assert detail is not None
    detail["last_registration_result"] = result
    return detail
