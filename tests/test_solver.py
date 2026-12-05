"""求解器与业务流程自测：解析、对穿拦截、交汇让行最优性、漏拍续排与撤下保留。"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.service import ValidationError, create_rehearsal, register_progress
from app.solver import (
    RouteParseError,
    StayParseError,
    is_swap,
    parse_route_text,
    parse_stay_steps,
    solve_plan,
    validate_plan,
    validate_route_adjacency,
)
from app.storage import Store

# 示例一：十字交汇。两条路线的交汇点 J=(1,1) 都是各自第 2 块；
# 若两人每拍都走，第 1 拍会同落 J，必须让 B 在第 1 步（(1,2)）停一拍。
JUNCTION_A = [(0, 1), (1, 1), (2, 1)]
JUNCTION_B = [(1, 2), (1, 1), (1, 0)]
JUNCTION_STAYS_B = [0]  # B 第 1 步可停留

# 示例二：共用一条横边 P=(1,2) <-> Q=(2,2) 的相向路线，两侧带岔出尾巴。
# 从头存在“让 B 先穿过共享边”的可行排法（A 可在第 1 步 (0,2) 等拍）；
# 但一旦登记成 A 第 2 步（在 P）、B 第 2 步（在 Q），即落入相向死锁：
# 同拍走=对穿，单方走=落对方位置，任何等待都无法解开 -> 续排无解 -> 撤下原排法。
TRAP_A = [(0, 2), (1, 2), (2, 2), (2, 3), (2, 4)]
TRAP_B = [(3, 2), (2, 2), (1, 2), (1, 1), (1, 0)]
TRAP_STAYS_A = [0]


class ParsingTests(unittest.TestCase):
    def test_label_and_pair_formats(self):
        # A1/A2/A3 = A 列第 1/2/3 行 -> 同一列纵向相邻
        self.assertEqual(parse_route_text("A1 A2 A3"), [(0, 0), (0, 1), (0, 2)])
        # A1,B1,C1 = 第 1 行横向三格
        self.assertEqual(parse_route_text("A1 B1 C1"), [(0, 0), (1, 0), (2, 0)])
        self.assertEqual(
            parse_route_text("A1,A2,B1"), [(0, 0), (0, 1), (1, 0)]
        )
        self.assertEqual(
            parse_route_text("(0,1),(1,1),(2,1)"),
            [(0, 1), (1, 1), (2, 1)],
        )
        self.assertEqual(
            parse_route_text("1,2;2,2、3，2"),
            [(1, 2), (2, 2), (3, 2)],
        )
        self.assertEqual(parse_route_text([[1, 2], [3, 4]]), [(1, 2), (3, 4)])
        self.assertEqual(
            parse_route_text(["A1", "(2,3)"]), [(0, 0), (2, 3)]
        )

    def test_garbage_rejected(self):
        with self.assertRaises(RouteParseError):
            parse_route_text("A1 -> B2")
        with self.assertRaises(RouteParseError):
            parse_route_text("")
        with self.assertRaises(RouteParseError):
            parse_route_text("1,2,3")

    def test_stay_steps(self):
        self.assertEqual(parse_stay_steps("2,4", 5), [1, 3])
        self.assertEqual(parse_stay_steps("第2步、第5步", 5), [1, 4])
        self.assertEqual(parse_stay_steps("[1, 3]", 5), [0, 2])
        self.assertEqual(parse_stay_steps("", 5), [])
        with self.assertRaises(StayParseError):
            parse_stay_steps("6", 5)

    def test_adjacency_validation(self):
        self.assertEqual(validate_route_adjacency([(0, 0), (1, 0)], "A"), [])
        errs = validate_route_adjacency([(0, 0), (2, 0)], "A")
        self.assertEqual(len(errs), 1)
        self.assertIn("不是横竖相邻", errs[0])


class SwapDetectionTests(unittest.TestCase):
    def test_head_on_swap_detected(self):
        # A: P=(1,0) -> Q=(2,0)；B: Q=(2,0) -> P=(1,0)
        self.assertTrue(is_swap((1, 0), (2, 0), (2, 0), (1, 0)))
        # 同向、交汇通过等非交换情形
        self.assertFalse(is_swap((0, 1), (1, 2), (1, 1), (1, 1)))
        # 落点相同由碰撞检查负责，这里不是交换
        self.assertFalse(is_swap((0, 0), (2, 0), (1, 1), (1, 1)))


class JunctionPlanTests(unittest.TestCase):
    def test_junction_minimal_plan_avoids_collision(self):
        result = solve_plan(JUNCTION_A, JUNCTION_B, [], JUNCTION_STAYS_B)
        self.assertTrue(result["feasible"], result.get("reason"))
        # 下界：A、B 各需前进 2 块，至少 2 拍；2 拍内两人必须每拍都走，
        # 第 1 拍会同落交汇点 J=(1,1)，故最少 >= 3；BFS 给出 3 拍即最优。
        self.assertEqual(result["total_beats"], 3)
        violations = validate_plan(
            JUNCTION_A, JUNCTION_B, [], JUNCTION_STAYS_B, result
        )
        self.assertEqual(violations, [], "\n".join(violations))

        beats = result["beats"]
        # 确定性 BFS（走优先于停）下的第一条最优路径：
        # 第 1 拍 A 走到 J，B 在起点 (1,2) 停一拍让行
        self.assertEqual(beats[0]["a"]["action"], "move")
        self.assertEqual(beats[0]["a"]["coord"], [1, 1])
        self.assertEqual(beats[0]["b"]["action"], "wait")
        self.assertEqual(beats[0]["b"]["coord"], [1, 2])
        # 第 2 拍 A 到末位 (2,1)，B 到 J
        self.assertEqual(beats[1]["a"]["action"], "move")
        self.assertEqual(beats[1]["a"]["coord"], [2, 1])
        self.assertEqual(beats[1]["b"]["action"], "move")
        self.assertEqual(beats[1]["b"]["coord"], [1, 1])
        # 第 3 拍 A 留末位，B 走到末位 (1,0)
        self.assertEqual(beats[2]["a"]["action"], "finish")
        self.assertEqual(beats[2]["b"]["action"], "move")
        self.assertEqual(beats[2]["b"]["coord"], [1, 0])

    def test_no_wait_permission_makes_junction_infeasible_or_longer(self):
        # 双方都不允许停留时，交汇同步冲突无法解开（BFS 无解）。
        result = solve_plan(JUNCTION_A, JUNCTION_B, [], [])
        self.assertFalse(result["feasible"])


class TrapAndContinuationTests(unittest.TestCase):
    def test_trap_original_feasible_but_deadlock_registration_fails(self):
        original = solve_plan(TRAP_A, TRAP_B, TRAP_STAYS_A, [])
        self.assertTrue(original["feasible"], original.get("reason"))
        self.assertEqual(
            validate_plan(TRAP_A, TRAP_B, TRAP_STAYS_A, [], original), []
        )

        # 登记 A 第 2 步（下标1，P）、B 第 2 步（下标1，Q）= 相向死锁
        dead = solve_plan(
            TRAP_A, TRAP_B, TRAP_STAYS_A, [], start=(1, 1)
        )
        self.assertFalse(dead["feasible"])
        self.assertIn("无法", dead["reason"])

        # 另一组登记（A 仍在起点第1步、B 已到 P 第3步）可续排 4 拍
        good = solve_plan(
            TRAP_A, TRAP_B, TRAP_STAYS_A, [], start=(0, 2)
        )
        self.assertTrue(good["feasible"], good.get("reason"))
        self.assertEqual(good["total_beats"], 4)
        self.assertEqual(
            validate_plan(TRAP_A, TRAP_B, TRAP_STAYS_A, [], good, start=(0, 2)),
            [],
        )

    def test_start_collision_rejected(self):
        # 两条路线起点相同 -> 第 0 拍就同处
        r = solve_plan([(0, 0), (1, 0)], [(0, 0), (0, 1)], [], [])
        self.assertFalse(r["feasible"])
        self.assertIn("重合", r["reason"])


class ServiceAndStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "test.db")
        self.store = Store(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_flow_register_continue_and_withdraw_keeps_registration(self):
        # 1) 新建交汇示例排练 -> 原始 3 拍
        detail = create_rehearsal(self.store, {
            "name": "对拍自测-交汇",
            "route_a": "(0,1),(1,1),(2,1)",
            "route_b": "(1,2),(1,1),(1,0)",
            "stays_a": "",
            "stays_b": "1",
        })
        sid = detail["session"]["id"]
        self.assertEqual(detail["session"]["status"], "active")
        self.assertEqual(len(detail["plans"]), 1)
        orig = detail["plans"][0]
        self.assertEqual(orig["kind"], "original")
        self.assertEqual(orig["status"], "active")
        self.assertEqual(orig["total_beats"], 3)

        # 2) 漏拍登记：A 实际到第 2 步(J)、B 到第 1 步(起点) —— 正是原计划第1拍后状态
        detail2 = register_progress(self.store, sid, 2, 1, note="漏了一拍")
        self.assertEqual(detail2["session"]["status"], "active")
        cont = detail2["plans"][-1]
        self.assertEqual(cont["kind"], "continuation")
        self.assertEqual(cont["status"], "active")
        self.assertEqual(cont["base_a_step"], 2)
        self.assertEqual(cont["base_b_step"], 1)
        self.assertEqual(cont["total_beats"], 2)
        # 原排法被取代但保留记录
        statuses = {p["id"]: p["status"] for p in detail2["plans"]}
        self.assertEqual(statuses[orig["id"]], "superseded")
        self.assertEqual(len(detail2["registrations"]), 1)
        self.assertEqual(detail2["registrations"][0]["note"], "漏了一拍")
        # 会话当前步号已落库
        fetched = self.store.get_session(sid)
        self.assertEqual((fetched["current_a_step"], fetched["current_b_step"]), (2, 1))

        # 3) 对穿死锁示例：原始可行
        trap = create_rehearsal(self.store, {
            "name": "对拍自测-死锁",
            "route_a": "0,2 1,2 2,2 2,3 2,4",
            "route_b": "3,2 2,2 1,2 1,1 1,0",
            "stays_a": "1",
            "stays_b": "",
        })
        tsid = trap["session"]["id"]
        torig = trap["plans"][0]
        self.assertTrue(torig["feasible"])

        # 4) 登记死锁步号 (2,2) -> 续排无解 -> 撤下原排法，登记保留
        bad = register_progress(self.store, tsid, 2, 2, note="现场错位")
        self.assertEqual(bad["session"]["status"], "withdrawn")
        plans = {p["kind"] + ":" + str(p["id"]): p for p in bad["plans"]}
        orig_after = next(p for p in bad["plans"] if p["id"] == torig["id"])
        self.assertEqual(orig_after["status"], "withdrawn")
        failed = bad["plans"][-1]
        self.assertEqual(failed["kind"], "continuation")
        self.assertEqual(failed["status"], "failed")
        self.assertFalse(failed["feasible"])
        # 实走登记一条不丢
        regs = self.store.list_registrations(tsid)
        self.assertEqual(len(regs), 1)
        self.assertEqual((regs[0]["a_step"], regs[0]["b_step"]), (2, 2))
        self.assertEqual(regs[0]["note"], "现场错位")

        # 5) 老师核对后重新登记正确步号 (1,3) -> 再次续排成功；历史登记仍在
        good = register_progress(self.store, tsid, 1, 3)
        self.assertEqual(good["session"]["status"], "active")
        new_active = good["plans"][-1]
        self.assertEqual(new_active["status"], "active")
        self.assertEqual(new_active["total_beats"], 4)
        regs2 = self.store.list_registrations(tsid)
        self.assertEqual([(r["a_step"], r["b_step"]) for r in regs2], [(2, 2), (1, 3)])
        # 被撤下的原排法状态不被翻案
        orig_now = self.store.list_plans(tsid)[0]
        self.assertEqual(orig_now["status"], "withdrawn")

    def test_validation_and_range_errors(self):
        with self.assertRaises(ValidationError) as ctx:
            create_rehearsal(self.store, {
                "route_a": "A1 A5",  # 不相邻
                "route_b": "A1 A2",
            })
        self.assertTrue(any("横竖相邻" in e for e in ctx.exception.errors))

        detail = create_rehearsal(self.store, {
            "route_a": "A1 A2 A3",
            "route_b": "B1 B2 B3",
        })
        sid = detail["session"]["id"]
        with self.assertRaises(ValidationError):
            register_progress(self.store, sid, 9, 1)
        with self.assertRaises(ValidationError):
            register_progress(self.store, sid, "x", 1)

    def test_persistence_reopen(self):
        detail = create_rehearsal(self.store, {
            "name": "持久化",
            "route_a": "(0,0),(1,0)",
            "route_b": "(0,1),(1,1)",
        })
        sid = detail["session"]["id"]
        # 用新 Store 连接模拟进程重启
        store2 = Store(self.db)
        reopened = store2.get_session(sid)
        self.assertEqual(reopened["name"], "持久化")
        self.assertEqual(reopened["coords_a"], [[0, 0], [1, 0]])
        self.assertEqual(len(store2.list_plans(sid)), 1)
        sessions = store2.list_sessions()
        self.assertTrue(any(s["id"] == sid for s in sessions))


if __name__ == "__main__":
    unittest.main(verbosity=2)
