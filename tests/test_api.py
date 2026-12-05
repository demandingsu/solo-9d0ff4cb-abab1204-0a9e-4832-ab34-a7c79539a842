"""Flask HTTP 层测试：页面可打开、API 流程、错误码、SQLite 落库。"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "api.db")
        self.app = create_app({"DANCE_DB": self.db})
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_health_and_pages(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])

        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("双人舞对拍排练台".encode(), r.data)

        r = self.client.get("/sessions/999")
        self.assertEqual(r.status_code, 404)

    def test_stateless_solve(self):
        r = self.client.post("/api/solve", json={
            "route_a": "(0,1),(1,1),(2,1)",
            "route_b": "(1,2),(1,1),(1,0)",
            "stays_b": "1",
        })
        self.assertEqual(r.status_code, 200, r.data)
        data = r.get_json()
        self.assertTrue(data["result"]["feasible"])
        self.assertEqual(data["result"]["total_beats"], 3)

    def test_create_register_continue_and_withdraw_over_http(self):
        # 创建交汇排练
        r = self.client.post("/api/sessions", json={
            "name": "HTTP 自测",
            "route_a": "(0,1),(1,1),(2,1)",
            "route_b": "(1,2),(1,1),(1,0)",
            "stays_b": "1",
        })
        self.assertEqual(r.status_code, 201, r.data)
        detail = r.get_json()
        sid = detail["session"]["id"]
        self.assertEqual(detail["plans"][0]["total_beats"], 3)

        # 详情页渲染（JSON 数据嵌入）
        r = self.client.get(f"/sessions/{sid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"session-data", r.data)

        # 正常续排
        r = self.client.post(f"/api/sessions/{sid}/register",
                             json={"a_step": 2, "b_step": 1, "note": "漏拍"})
        self.assertEqual(r.status_code, 200, r.data)
        d = r.get_json()
        self.assertEqual(d["session"]["status"], "active")
        self.assertEqual(d["plans"][-1]["total_beats"], 2)

        # 死锁示例排练
        r = self.client.post("/api/sessions", json={
            "route_a": "(0,2),(1,2),(2,2),(2,3),(2,4)",
            "route_b": "(3,2),(2,2),(1,2),(1,1),(1,0)",
            "stays_a": "1",
        })
        trap_id = r.get_json()["session"]["id"]
        orig_id = r.get_json()["plans"][0]["id"]

        # 登记死锁步号 -> 撤下原排法但保留登记
        r = self.client.post(f"/api/sessions/{trap_id}/register",
                             json={"a_step": 2, "b_step": 2})
        self.assertEqual(r.status_code, 200, r.data)
        d = r.get_json()
        self.assertEqual(d["session"]["status"], "withdrawn")
        orig = next(p for p in d["plans"] if p["id"] == orig_id)
        self.assertEqual(orig["status"], "withdrawn")
        self.assertEqual(len(d["registrations"]), 1)
        self.assertEqual((d["registrations"][0]["a_step"],
                          d["registrations"][0]["b_step"]), (2, 2))

        # 再次 GET：登记与撤下状态都在（SQLite 持久化）
        r = self.client.get(f"/api/sessions/{trap_id}")
        d2 = r.get_json()
        self.assertEqual(d2["session"]["status"], "withdrawn")
        self.assertEqual(len(d2["registrations"]), 1)

        # 非法登记 -> 400，且不产生登记
        r = self.client.post(f"/api/sessions/{trap_id}/register",
                             json={"a_step": 99, "b_step": 1})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.get_json()["details"])
        r = self.client.get(f"/api/sessions/{trap_id}")
        self.assertEqual(len(r.get_json()["registrations"]), 1)

        # 不存在的排练
        r = self.client.post("/api/sessions/12345/register",
                             json={"a_step": 1, "b_step": 1})
        self.assertEqual(r.status_code, 404)

        # 删除
        r = self.client.delete(f"/api/sessions/{sid}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(f"/api/sessions/{sid}").status_code, 404)

    def test_bad_route_returns_400(self):
        r = self.client.post("/api/sessions", json={
            "route_a": "A1 A9",
            "route_b": "A1 A2",
        })
        self.assertEqual(r.status_code, 400)
        self.assertIn("details", r.get_json())

    def test_session_list(self):
        self.client.post("/api/sessions", json={
            "route_a": "A1 A2", "route_b": "B1 B2"})
        r = self.client.get("/api/sessions")
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(len(r.get_json()["sessions"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
