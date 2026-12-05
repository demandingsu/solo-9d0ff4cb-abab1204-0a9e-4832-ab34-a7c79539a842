"""SQLite 持久化：排练会话、排法（原排法/续排）、实走登记。

设计要点
--------
- 实走登记（``registrations``）只追加、不删除；即使续排无解导致原排法被撤下，
  登记记录与会话上的“当前步号”依然保留。
- ``plans.status``：
  * ``active``     当前生效排法（每次成功续排后，旧 active 转为 ``superseded``）；
  * ``superseded`` 被更新的续排取代（保留可查看）；
  * ``withdrawn``  续排接不下去时被撤下的原排法；
  * ``failed``     一次无解的求解记录（原排法无解或续排无解尝试）。
- 每个请求开一个短连接；SQLite 开启外键与超时等待，兼容 gunicorn 多 worker。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    route_a_raw     TEXT NOT NULL,
    route_b_raw     TEXT NOT NULL,
    coords_a_json   TEXT NOT NULL,
    coords_b_json   TEXT NOT NULL,
    stays_a_json    TEXT NOT NULL DEFAULT '[]',
    stays_b_json    TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'active',  -- active | withdrawn | infeasible
    current_a_step  INTEGER,
    current_b_step  INTEGER,
    note            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,                    -- original | continuation
    base_a_step     INTEGER,                          -- 续排依据的登记步号（1-based）
    base_b_step     INTEGER,
    feasible        INTEGER NOT NULL,
    total_beats     INTEGER,
    reason          TEXT,
    beats_json      TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'active',   -- active | superseded | withdrawn | failed
    explored        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS registrations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    a_step          INTEGER NOT NULL,                -- 老师登记的 A 实际走到第几步（1-based）
    b_step          INTEGER NOT NULL,
    note            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS plans_session_idx ON plans(session_id, id);
CREATE INDEX IF NOT EXISTS regs_session_idx ON registrations(session_id, id);
"""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Store:
    def __init__(self, db_path: str):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent, exist_ok=True)
        self._write_lock = threading.Lock()
        self.init_db()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ sessions

    def create_session(self, cfg: dict[str, Any]) -> int:
        ts = now_str()
        with self._write_lock, self.connect() as conn:
            cur = conn.execute(
                """INSERT INTO sessions
                   (name, route_a_raw, route_b_raw, coords_a_json, coords_b_json,
                    stays_a_json, stays_b_json, status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    cfg.get("name") or f"排练 {ts}",
                    cfg["raw_a"],
                    cfg["raw_b"],
                    json.dumps(cfg["coords_a"], ensure_ascii=False),
                    json.dumps(cfg["coords_b"], ensure_ascii=False),
                    json.dumps(cfg.get("stays_a_1based", []), ensure_ascii=False),
                    json.dumps(cfg.get("stays_b_1based", []), ensure_ascii=False),
                    "active",
                    ts,
                    ts,
                ),
            )
            return int(cur.lastrowid)

    def get_session(self, session_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return self._session_row(row) if row else None

    def list_sessions(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM registrations r WHERE r.session_id = s.id) AS reg_count,
                       (SELECT p.id FROM plans p
                         WHERE p.session_id = s.id AND p.status = 'active'
                         ORDER BY p.id DESC LIMIT 1) AS active_plan_id,
                       (SELECT p.total_beats FROM plans p
                         WHERE p.session_id = s.id AND p.status = 'active'
                         ORDER BY p.id DESC LIMIT 1) AS active_beats
                FROM sessions s
                ORDER BY s.id DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def update_session_status(self, session_id: int, status: str) -> None:
        with self._write_lock, self.connect() as conn:
            conn.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE id = ?",
                (status, now_str(), session_id),
            )

    def delete_session(self, session_id: int) -> bool:
        with self._write_lock, self.connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            return cur.rowcount > 0

    @staticmethod
    def _session_row(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for key in ("coords_a_json", "coords_b_json", "stays_a_json", "stays_b_json"):
            d[key.replace("_json", "")] = json.loads(d.pop(key))
        return d

    # --------------------------------------------------------------------- plans

    def add_plan(
        self,
        session_id: int,
        kind: str,
        base_a_step: int | None,
        base_b_step: int | None,
        result: dict[str, Any],
        status: str,
    ) -> int:
        with self._write_lock, self.connect() as conn:
            cur = conn.execute(
                """INSERT INTO plans
                   (session_id, kind, base_a_step, base_b_step, feasible, total_beats,
                    reason, beats_json, status, explored, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    session_id,
                    kind,
                    base_a_step,
                    base_b_step,
                    1 if result.get("feasible") else 0,
                    result.get("total_beats"),
                    result.get("reason"),
                    json.dumps(result.get("beats", []), ensure_ascii=False),
                    status,
                    result.get("explored", 0),
                    now_str(),
                ),
            )
            return int(cur.lastrowid)

    def list_plans(self, session_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM plans WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        plans = []
        for row in rows:
            p = dict(row)
            p["beats"] = json.loads(p.pop("beats_json"))
            p["feasible"] = bool(p["feasible"])
            plans.append(p)
        return plans

    def supersede_others(self, session_id: int, keep_plan_id: int) -> None:
        """成功续排后，把其余 active 排法标记为 superseded（保留记录）。"""
        with self._write_lock, self.connect() as conn:
            conn.execute(
                "UPDATE plans SET status = 'superseded' "
                "WHERE session_id = ? AND status = 'active' AND id <> ?",
                (session_id, keep_plan_id),
            )

    def withdraw_active(self, session_id: int) -> int:
        """续排接不下去：撤下当前生效排法（原排法或上一版续排），返回受影响行数。"""
        with self._write_lock, self.connect() as conn:
            cur = conn.execute(
                "UPDATE plans SET status = 'withdrawn' "
                "WHERE session_id = ? AND status = 'active'",
                (session_id,),
            )
            return cur.rowcount

    # ------------------------------------------------------------- registrations

    def add_registration(
        self, session_id: int, a_step: int, b_step: int, note: str = ""
    ) -> int:
        ts = now_str()
        # 登记先落库并提交：无论后续续排是否可行，实走记录都保留。
        with self._write_lock, self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO registrations (session_id, a_step, b_step, note, created_at) "
                "VALUES (?,?,?,?,?)",
                (session_id, a_step, b_step, note or "", ts),
            )
            reg_id = int(cur.lastrowid)
            conn.execute(
                "UPDATE sessions SET current_a_step = ?, current_b_step = ?, "
                "updated_at = ? WHERE id = ?",
                (a_step, b_step, ts, session_id),
            )
            return reg_id

    def list_registrations(self, session_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM registrations WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        return [dict(r) for r in rows]
