#!/usr/bin/env python3
"""交付前自测脚本：对穿拦截 + 漏拍登记续排 + 撤下保留。

两种用法：
  python3 scripts/selftest.py                 # 直接调用服务层 + 临时 SQLite（无需 Flask 服务）
  python3 scripts/selftest.py --url http://127.0.0.1:8000   # 对已启动的网页服务做 HTTP 自测

退出码 0 表示全部通过。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.service import create_rehearsal, register_progress  # noqa: E402
from app.solver import solve_plan, validate_plan  # noqa: E402
from app.storage import Store  # noqa: E402

PASS = 0
FAIL = 0
LINES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def print_plan(title: str, result: dict) -> None:
    print(f"\n  ── {title}（最少 {result.get('total_beats')} 拍）──")
    if not result.get("feasible"):
        print("     无解：" + str(result.get("reason")))
        return
    print("   拍 | A步 位置        动作 | B步 位置        动作")
    init = result["initial"]
    print(f"   0 | A{init['a']['step']}  {fmt(init['a']['coord']):<10} 就位 | "
          f"B{init['b']['step']}  {fmt(init['b']['coord']):<10} 就位")
    for b in result["beats"]:
        a, bb = b["a"], b["b"]
        print(f"  {b['beat']:>2} | A{a['step']}  {fmt(a['coord']):<10} {a['action_label']:<2} | "
              f"B{bb['step']}  {fmt(bb['coord']):<10} {bb['action_label']:<2}")


def fmt(c) -> str:
    return f"({c[0]},{c[1]})"


# 与 tests/test_solver.py 相同的两个固定场景
JUNCTION = {
    "name": "自测·交汇让行",
    "route_a": "(0,1),(1,1),(2,1)",
    "route_b": "(1,2),(1,1),(1,0)",
    "stays_a": "",
    "stays_b": "1",
}
TRAP = {
    "name": "自测·对穿死锁",
    "route_a": "(0,2),(1,2),(2,2),(2,3),(2,4)",
    "route_b": "(3,2),(2,2),(1,2),(1,1),(1,0)",
    "stays_a": "1",
    "stays_b": "",
}


def run_logic_selftest() -> None:
    print("\n=== 1. 对穿（交换相邻位置）拦截与最优性 ===")
    ca = [(0, 1), (1, 1), (2, 1)]
    cb = [(1, 2), (1, 1), (1, 0)]
    r = solve_plan(ca, cb, [], [0])
    print_plan("交汇路线：B 第1步可停", r)
    check("交汇场景可解", r["feasible"], r.get("reason") or "")
    check("最少拍数=3（下界2拍且2拍必撞交汇点）", r.get("total_beats") == 3,
          f"actual={r.get('total_beats')}")
    violations = validate_plan(ca, cb, [], [0], r)
    check("逐拍复核无碰撞/无对穿/动作合法", violations == [], "; ".join(violations))
    check("方案中确实出现等待让行",
          any(b["b"]["action"] == "wait" for b in r["beats"]))

    # 直接构造对穿一拍，验证检测器
    from app.solver import is_swap
    check("对穿判定：P->Q 与 Q->P 被识别",
          is_swap((1, 0), (2, 0), (2, 0), (1, 0)) is True)

    # 经典反向同廊路线：任何调度都无法既不重位又不对穿 -> 无解
    corridor_a = [(0, 0), (1, 0), (2, 0)]
    corridor_b = [(2, 0), (1, 0), (0, 0)]
    rc = solve_plan(corridor_a, corridor_b, [0, 1], [0, 1])
    check("反向同廊（无避让岔路）判定无解", not rc["feasible"], rc.get("reason", ""))

    print("\n=== 2. 漏拍登记 -> SQLite 持久化 -> 按步数续排 ===")
    tmp = tempfile.TemporaryDirectory()
    store = Store(os.path.join(tmp.name, "selftest.db"))

    d1 = create_rehearsal(store, JUNCTION)
    sid = d1["session"]["id"]
    check("新建排练并生成原始排法", d1["plans"][0]["total_beats"] == 3)

    d2 = register_progress(store, sid, 2, 1, note="自测：A 走到交汇点，B 还在起点")
    cont = d2["plans"][-1]
    print_plan("登记 A=2/B=1 后的续排", cont_to_result(cont))
    check("续排成功且为 2 拍", cont["feasible"] and cont["total_beats"] == 2,
          f"feasible={cont['feasible']} beats={cont['total_beats']}")
    check("续排方案通过逐拍复核",
          validate_plan(
              d2["session"]["coords_a"], d2["session"]["coords_b"],
              d2["session"]["stays_a"], d2["session"]["stays_b"],
              cont_to_result(cont), start=(1, 0)) == [])
    check("原排法被标记 superseded 但保留",
          any(p["id"] == d1["plans"][0]["id"] and p["status"] == "superseded"
              for p in d2["plans"]))
    check("实走登记已入库", len(store.list_registrations(sid)) == 1)

    print("\n=== 3. 续排接不下去 -> 撤下原排法，保留实走登记 ===")
    dt = create_rehearsal(store, TRAP)
    tsid = dt["session"]["id"]
    torig = dt["plans"][0]
    check("死锁场景原始排法可行（存在让行排法）", torig["feasible"],
          f"beats={torig['total_beats']}")
    print_plan("死锁场景原始排法", cont_to_result(torig))

    bad = register_progress(store, tsid, 2, 2, note="自测：两人实际卡在共享边两端")
    check("登记死锁步号后会话状态=withdrawn",
          bad["session"]["status"] == "withdrawn")
    orig_after = next(p for p in bad["plans"] if p["id"] == torig["id"])
    check("原排法被撤下 status=withdrawn", orig_after["status"] == "withdrawn")
    failed = bad["plans"][-1]
    check("失败的续排尝试留档 status=failed",
          failed["status"] == "failed" and not failed["feasible"])
    regs = store.list_registrations(tsid)
    check("实走登记仍然保留（1 条，步号 2/2）",
          len(regs) == 1 and (regs[0]["a_step"], regs[0]["b_step"]) == (2, 2))
    fetched = store.get_session(tsid)
    check("会话当前步号保留为 2/2",
          (fetched["current_a_step"], fetched["current_b_step"]) == (2, 2))

    # 重新登记正确进度 -> 恢复续排；历史登记追加不丢
    good = register_progress(store, tsid, 1, 3)
    check("更正登记 (1,3) 后续排成功（4 拍）",
          good["session"]["status"] == "active"
          and good["plans"][-1]["total_beats"] == 4)
    regs2 = store.list_registrations(tsid)
    check("两次实走登记均保留",
          [(r["a_step"], r["b_step"]) for r in regs2] == [(2, 2), (1, 3)])

    # 重新打开数据库文件，验证持久化
    store2 = Store(os.path.join(tmp.name, "selftest.db"))
    check("重启后 SQLite 数据仍在",
          len(store2.list_registrations(tsid)) == 2
          and len(store2.list_plans(tsid)) == len(good["plans"]))
    tmp.cleanup()


def cont_to_result(plan: dict) -> dict:
    """把存储中的 plan 行还原成 solve_plan 结果形状，供打印/复核。"""
    return {
        "feasible": plan["feasible"],
        "total_beats": plan["total_beats"],
        "beats": plan["beats"],
        "reason": plan.get("reason"),
        "initial": plan["beats"][0] and {
            "a": {"step": plan["beats"][0]["a"]["from_step"],
                  "coord": plan["beats"][0]["a"]["from_coord"]},
            "b": {"step": plan["beats"][0]["b"]["from_step"],
                  "coord": plan["beats"][0]["b"]["from_coord"]},
        },
    }


def run_http_selftest(base_url: str) -> None:
    print(f"\n=== HTTP 自测：{base_url} ===")

    def request(method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            base_url.rstrip("/") + path, data=data, method=method,
            headers={"Content-Type": "application/json"} if data else {},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode()
                ctype = resp.headers.get("Content-Type", "")
                if "application/json" in ctype:
                    return resp.status, json.loads(raw)
                return resp.status, raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            try:
                return e.code, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, raw

    status, health = request("GET", "/api/health")
    check("GET /api/health 200", status == 200 and health.get("ok") is True, str(health))

    status, page = request("GET", "/")
    check("GET / 可访问", status == 200)

    status, created = request("POST", "/api/sessions", JUNCTION)
    check("POST /api/sessions 交汇场景 201", status == 201, f"status={status}")
    sid = created.get("session", {}).get("id")
    check("原始排法 3 拍", created["plans"][0]["total_beats"] == 3)

    status, reg = request("POST", f"/api/sessions/{sid}/register",
                          {"a_step": 2, "b_step": 1})
    check("登记续排 200 且 2 拍",
          status == 200 and reg["plans"][-1]["total_beats"] == 2, f"status={status}")

    status, trap = request("POST", "/api/sessions", TRAP)
    tsid = trap["session"]["id"]
    status, bad = request("POST", f"/api/sessions/{tsid}/register",
                         {"a_step": 2, "b_step": 2})
    check("死锁登记后会话 withdrawn",
          status == 200 and bad["session"]["status"] == "withdrawn", f"status={status}")
    check("原排法已撤下且登记保留",
          any(p["status"] == "withdrawn" for p in bad["plans"])
          and len(bad["registrations"]) == 1)

    status, detail = request("GET", f"/api/sessions/{tsid}")
    check("GET 详情持久化状态正确",
          status == 200 and detail["session"]["status"] == "withdrawn"
          and len(detail["registrations"]) == 1)

    status, badreg = request("POST", f"/api/sessions/{tsid}/register",
                             {"a_step": 99, "b_step": 1})
    check("越界登记返回 400", status == 400)

    status, _ = request("DELETE", f"/api/sessions/{sid}")
    check("删除排练 200", status == 200)


def main() -> int:
    print("双人舞对拍排练台 · 交付自测")
    if "--url" in sys.argv:
        url = sys.argv[sys.argv.index("--url") + 1]
        run_http_selftest(url)
    else:
        run_logic_selftest()
    print(f"\n=== 结果：{PASS} passed, {FAIL} failed ===")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
