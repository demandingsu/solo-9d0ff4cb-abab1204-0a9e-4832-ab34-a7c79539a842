"""双人舞对拍排法求解核心（纯标准库，无 Web 依赖）。

模型
----
- 每条路线是一串有序方格坐标 ``coords = [p0, p1, ..., p(n-1)]``，
  相邻两块地贴必须横竖相邻（曼哈顿距离为 1）。
- 舞者在第 ``i`` 块地贴（0-based 步号）上，每拍有两类合法动作：
  * 走：前进到 ``coords[i+1]``（未到末位时始终允许）；
  * 停：留在 ``coords[i]`` 等一拍，仅当 ``i`` 在该舞者的“可停留步”集合中。
- 到达末位后即走完，按题意“先走完的人留在末位”，之后每拍强制为终位停留。
- 约束（按拍边界状态检查）：
  * 两人同一拍不能落在同一坐标；
  * 不能对穿交换相邻位置：``(A_old == B_new and B_old == A_new)``。

联合状态为 ``(i, j)``（两人各自的路线下标），每个联合动作恰好消耗一拍，
因此在该状态图上做 BFS 即得到拍数最少的走法；父指针用于还原逐拍走停。
"""

from __future__ import annotations

import re
from collections import deque
from typing import Any, Iterable, Sequence

Coord = tuple[int, int]

ACTION_MOVE = "move"
ACTION_WAIT = "wait"
ACTION_FINISH = "finish"
ACTION_LABELS = {
    ACTION_MOVE: "走",
    ACTION_WAIT: "停",
    ACTION_FINISH: "终位",
}


class RouteParseError(ValueError):
    """路线坐标串无法解析。"""


class StayParseError(ValueError):
    """可停留步号列表无法解析或越界。"""


# ---------------------------------------------------------------------------
# 输入解析
# ---------------------------------------------------------------------------

# 依次匹配：(x,y) / x,y / A1 式方格名
_COORD_RE = re.compile(
    r"\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)"
    r"|(-?\d+)\s*,\s*(-?\d+)"
    r"|([A-Za-z])\s*(\d+)"
)
# 坐标之间允许出现的分隔符（全角标点已在解析前归一化）
_SEPARATOR_RE = re.compile(r"[\s,;]*")


def parse_coord_token(token: str) -> Coord:
    """解析单个坐标 token，支持 ``A1``、``(1,2)``、``1,2``。"""
    t = token.strip()
    m = re.fullmatch(r"\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)", t)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.fullmatch(r"(-?\d+)\s*,\s*(-?\d+)", t)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.fullmatch(r"([A-Za-z])(\d+)", t)
    if m:
        # 列字母 A->0、B->1 …；行号 1 -> y=0（仅用于归一化，不影响相邻/重合判定）
        return ord(m.group(1).upper()) - ord("A"), int(m.group(2)) - 1
    raise RouteParseError(
        f"无法识别的方格坐标 {token!r}；支持 A1 式（如 A1、B12）或 (列,行) 式（如 (0,0)、1,2）"
    )


def normalize_coord(value: Any) -> Coord:
    """把 API 可能传入的坐标（字符串 / [x,y] / {x,y}）归一化为整数二元组。"""
    if isinstance(value, str):
        return parse_coord_token(value)
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return int(value[0]), int(value[1])
    if isinstance(value, dict) and "x" in value and "y" in value:
        return int(value["x"]), int(value["y"])
    raise RouteParseError(f"无法识别的坐标值：{value!r}")


def parse_route_text(text: Any) -> list[Coord]:
    """解析两串方格坐标之一。

    接受字符串（分隔符可为空白、逗号、顿号、分号，坐标可为 ``A1`` / ``A1,A2``
    / ``(0,0) (1,0)`` / ``1,0;2,0``），或坐标列表。
    """
    if text is None or (isinstance(text, str) and not text.strip()):
        raise RouteParseError("路线坐标为空")
    if isinstance(text, (list, tuple)):
        if not text:
            raise RouteParseError("路线坐标为空")
        return [normalize_coord(c) for c in text]

    s = str(text)
    for old, new in (
        ("，", ","),
        ("、", ","),
        ("；", ";"),
        ("（", "("),
        ("）", ")"),
        ("　", " "),
    ):
        s = s.replace(old, new)

    coords: list[Coord] = []
    cursor = 0
    for m in _COORD_RE.finditer(s):
        gap = s[cursor:m.start()]
        if gap and not _SEPARATOR_RE.fullmatch(gap):
            raise RouteParseError(
                f"坐标串中存在无法识别的片段：{gap.strip()!r}（请用空格/逗号分隔坐标，"
                "坐标写作 A1 或 (x,y)）"
            )
        if m.group(1) is not None and m.group(2) is not None:
            coords.append((int(m.group(1)), int(m.group(2))))
        elif m.group(3) is not None and m.group(4) is not None:
            coords.append((int(m.group(3)), int(m.group(4))))
        elif m.group(5) is not None and m.group(6) is not None:
            coords.append(
                (ord(m.group(5).upper()) - ord("A"), int(m.group(6)) - 1)
            )
        cursor = m.end()
    tail = s[cursor:]
    if tail and not _SEPARATOR_RE.fullmatch(tail):
        raise RouteParseError(
            f"坐标串末尾存在无法识别的片段：{tail.strip()!r}"
        )
    if not coords:
        raise RouteParseError("路线坐标为空")
    return coords


def parse_stay_steps(text: Any, route_len: int) -> list[int]:
    """解析“可以停留的步”，输入为 1-based 步号，返回 0-based 下标列表（去重排序）。

    容忍 ``"2,4"``、``"2 4"``、``"[2, 4]"``、``"第2步、第5步"`` 等写法。
    """
    if text is None:
        return []
    if isinstance(text, (list, tuple)):
        nums = [int(x) for x in text]
    else:
        nums = [int(x) for x in re.findall(r"\d+", str(text))]
    indices: set[int] = set()
    for k in nums:
        if not 1 <= k <= route_len:
            raise StayParseError(f"可停留步号第 {k} 步超出路线范围（共 {route_len} 步）")
        indices.add(k - 1)
    return sorted(indices)


def format_coord(coord: Sequence[int]) -> str:
    return f"({coord[0]},{coord[1]})"


def validate_route_adjacency(coords: Sequence[Coord], name: str) -> list[str]:
    """检查路线中相邻地贴是否横竖相邻，返回错误信息列表（空列表表示通过）。"""
    errors: list[str] = []
    for k in range(1, len(coords)):
        px, py = coords[k - 1]
        x, y = coords[k]
        dist = abs(px - x) + abs(py - y)
        if dist != 1:
            errors.append(
                f"{name}第 {k} 块 {format_coord(coords[k - 1])} → "
                f"第 {k + 1} 块 {format_coord(coords[k])} 不是横竖相邻"
                f"（曼哈顿距离 {dist}，要求为 1）"
            )
    return errors


# ---------------------------------------------------------------------------
# 求解
# ---------------------------------------------------------------------------


def _dancer_options(index: int, coords: Sequence[Coord], stays: set[int]):
    """返回某舞者在当前下标下本拍所有合法的 ``(新下标, 动作)``。"""
    n = len(coords)
    if index >= n - 1:
        # 已走完：留在末位
        return ((index, ACTION_FINISH),)
    options = [(index + 1, ACTION_MOVE)]
    if index in stays:
        options.append((index, ACTION_WAIT))
    return tuple(options)


def is_swap(prev_a: Coord, prev_b: Coord, new_a: Coord, new_b: Coord) -> bool:
    """判断一拍内两人是否对穿交换了相邻位置。"""
    return prev_a == new_b and prev_b == new_a


def solve_plan(
    coords_a: Sequence[Coord],
    coords_b: Sequence[Coord],
    stays_a: Iterable[int] = (),
    stays_b: Iterable[int] = (),
    start: tuple[int, int] = (0, 0),
) -> dict[str, Any]:
    """求最少拍走法。

    参数
    ----
    coords_a/coords_b: 两条路线的规范坐标（已解析、已校验相邻性）。
    stays_a/stays_b: 允许停留的 0-based 路线下标集合/序列。
    start: 续排时的起始下标 ``(i0, j0)``，默认从头 ``(0, 0)``。

    返回
    ----
    dict: ``{feasible, total_beats, beats, initial, reason, explored, start}``。
    """
    ca = list(coords_a)
    cb = list(coords_b)
    sa = set(stays_a)
    sb = set(stays_b)
    na, nb = len(ca), len(cb)
    i0, j0 = start

    if not (0 <= i0 < na and 0 <= j0 < nb):
        return _infeasible(
            start,
            explored=0,
            reason=f"登记步号超出路线范围：A 第 {i0 + 1 if i0 >= 0 else i0} 步"
            f"（共 {na} 步）、B 第 {j0 + 1 if j0 >= 0 else j0} 步（共 {nb} 步）",
        )

    initial_a, initial_b = ca[i0], cb[j0]
    if initial_a == initial_b:
        return _infeasible(
            start,
            explored=0,
            reason=f"起始位置重合于 {format_coord(initial_a)}："
            "两人不能同拍落在一处，无法从该登记进度续排",
        )

    start_state = (i0, j0)
    goal = (na - 1, nb - 1)

    dist: dict[tuple[int, int], int] = {start_state: 0}
    parent: dict[tuple[int, int], tuple[tuple[int, int], tuple[str, str]]] = {}
    queue: deque[tuple[int, int]] = deque([start_state])
    explored = 0
    reached = False

    while queue:
        state = queue.popleft()
        explored += 1
        if state == goal:
            reached = True
            break
        i, j = state
        prev_a, prev_b = ca[i], cb[j]

        for ni, action_a in _dancer_options(i, ca, sa):
            new_a = ca[ni]
            for nj, action_b in _dancer_options(j, cb, sb):
                new_b = cb[nj]

                # 约束 1：同拍落点相同
                if new_a == new_b:
                    continue
                # 约束 2：对穿交换相邻位置
                if is_swap(prev_a, prev_b, new_a, new_b):
                    continue

                nxt = (ni, nj)
                if nxt in dist:
                    continue
                dist[nxt] = dist[state] + 1
                parent[nxt] = (state, (action_a, action_b))
                queue.append(nxt)

    if not reached:
        return _infeasible(
            start,
            explored=explored,
            reason="在“同拍不同处、禁止对穿”的约束下，从登记进度无法让两人都走完"
            "（可能存在相向死锁或末位阻挡）",
        )

    # 还原路径
    chain: list[tuple[tuple[int, int], tuple[int, int], tuple[str, str]]] = []
    cur = goal
    while cur != start_state:
        prev, actions = parent[cur]
        chain.append((prev, cur, actions))
        cur = prev
    chain.reverse()

    beats: list[dict[str, Any]] = []
    for beat_no, (prev_state, new_state, (action_a, action_b)) in enumerate(
        chain, start=1
    ):
        i, j = prev_state
        ni, nj = new_state
        beats.append(
            {
                "beat": beat_no,
                "a": _dancer_view(ca, i, ni, action_a),
                "b": _dancer_view(cb, j, nj, action_b),
            }
        )

    return {
        "feasible": True,
        "total_beats": len(beats),
        "beats": beats,
        "initial": {
            "a": _position_view(ca[i0], i0),
            "b": _position_view(cb[j0], j0),
        },
        "reason": None,
        "explored": explored,
        "start": [i0, j0],
    }


def _position_view(coord: Coord, index: int) -> dict[str, Any]:
    return {"step": index + 1, "index": index, "coord": [coord[0], coord[1]]}


def _dancer_view(
    coords: Sequence[Coord], old_index: int, new_index: int, action: str
) -> dict[str, Any]:
    return {
        "action": action,
        "action_label": ACTION_LABELS[action],
        "index": new_index,
        "step": new_index + 1,
        "coord": [coords[new_index][0], coords[new_index][1]],
        "from_index": old_index,
        "from_step": old_index + 1,
        "from_coord": [coords[old_index][0], coords[old_index][1]],
    }


def _infeasible(
    start: tuple[int, int], explored: int, reason: str
) -> dict[str, Any]:
    return {
        "feasible": False,
        "total_beats": None,
        "beats": [],
        "initial": None,
        "reason": reason,
        "explored": explored,
        "start": [start[0], start[1]],
    }


# ---------------------------------------------------------------------------
# 方案复核（自测 / 防错）
# ---------------------------------------------------------------------------


def validate_plan(
    coords_a: Sequence[Coord],
    coords_b: Sequence[Coord],
    stays_a: Iterable[int],
    stays_b: Iterable[int],
    result: dict[str, Any],
    start: tuple[int, int] | None = None,
) -> list[str]:
    """逐条复核求解结果，返回违规描述列表；空列表表示方案完全合法且最优可达终点。

    注意：本函数验证“合法性与终点”，拍数最优性由 BFS 本身保证
    （自测中另以穷举/最短距离断言交叉核对）。
    """
    violations: list[str] = []
    ca, cb = list(coords_a), list(coords_b)
    sa, sb = set(stays_a), set(stays_b)
    i0, j0 = start if start is not None else tuple(result.get("start", [0, 0]))
    beats = result.get("beats", [])

    if not result.get("feasible"):
        violations.append(f"方案本身标记为不可行：{result.get('reason')}")
        return violations

    if ca[i0] == cb[j0]:
        violations.append(f"开场第 0 拍两人同在 {format_coord(ca[i0])}")

    prev_a, prev_b = ca[i0], cb[j0]
    prev_i, prev_j = i0, j0

    for expected_no, beat in enumerate(beats, start=1):
        no = beat.get("beat")
        if no != expected_no:
            violations.append(f"拍号不连续：期望 {expected_no}，实际 {no}")
            continue
        av, bv = beat["a"], beat["b"]

        # --- A 动作与路线一致性 ---
        ai, ani = av["index"], av["from_index"]
        if av["coord"] != list(ca[ai]):
            violations.append(f"第{no}拍 A 坐标与路线第 {ai + 1} 块不符")
        if av["from_coord"] != list(ca[ani]):
            violations.append(f"第{no}拍 A 起点坐标与路线不符")
        if av["action"] == ACTION_MOVE:
            if ai != ani + 1:
                violations.append(f"第{no}拍 A 标记“走”但步号未前进一格")
            if abs(ca[ai][0] - ca[ani][0]) + abs(ca[ai][1] - ca[ani][1]) != 1:
                violations.append(f"第{no}拍 A 移动不横竖相邻")
        elif av["action"] == ACTION_WAIT:
            if ai != ani:
                violations.append(f"第{no}拍 A 标记“停”但步号发生变化")
            if ai not in sa:
                violations.append(f"第{no}拍 A 在第 {ai + 1} 步停留，但该步未登记为可停留")
        elif av["action"] == ACTION_FINISH:
            if ai != len(ca) - 1 or ani != len(ca) - 1:
                violations.append(f"第{no}拍 A 标记“终位”但不在末位")
        else:
            violations.append(f"第{no}拍 A 存在未知动作 {av['action']!r}")

        # --- B 同上 ---
        bj, bnj = bv["index"], bv["from_index"]
        if bv["coord"] != list(cb[bj]):
            violations.append(f"第{no}拍 B 坐标与路线第 {bj + 1} 块不符")
        if bv["from_coord"] != list(cb[bnj]):
            violations.append(f"第{no}拍 B 起点坐标与路线不符")
        if bv["action"] == ACTION_MOVE:
            if bj != bnj + 1:
                violations.append(f"第{no}拍 B 标记“走”但步号未前进一格")
            if abs(cb[bj][0] - cb[bnj][0]) + abs(cb[bj][1] - cb[bnj][1]) != 1:
                violations.append(f"第{no}拍 B 移动不横竖相邻")
        elif bv["action"] == ACTION_WAIT:
            if bj != bnj:
                violations.append(f"第{no}拍 B 标记“停”但步号发生变化")
            if bj not in sb:
                violations.append(f"第{no}拍 B 在第 {bj + 1} 步停留，但该步未登记为可停留")
        elif bv["action"] == ACTION_FINISH:
            if bj != len(cb) - 1 or bnj != len(cb) - 1:
                violations.append(f"第{no}拍 B 标记“终位”但不在末位")
        else:
            violations.append(f"第{no}拍 B 存在未知动作 {bv['action']!r}")

        # --- 冲突约束 ---
        new_a: Coord = (av["coord"][0], av["coord"][1])
        new_b: Coord = (bv["coord"][0], bv["coord"][1])
        if new_a == new_b:
            violations.append(f"第{no}拍两人同落于 {format_coord(new_a)}")
        if is_swap(prev_a, prev_b, new_a, new_b):
            violations.append(
                f"第{no}拍发生对穿交换：A {format_coord(prev_a)}->{format_coord(new_a)}，"
                f"B {format_coord(prev_b)}->{format_coord(new_b)}"
            )

        prev_a, prev_b = new_a, new_b
        prev_i, prev_j = ai, bj

    if beats:
        last_a, last_b = beats[-1]["a"], beats[-1]["b"]
        if last_a["index"] != len(ca) - 1:
            violations.append("方案结束时 A 尚未走完路线")
        if last_b["index"] != len(cb) - 1:
            violations.append("方案结束时 B 尚未走完路线")
    elif (i0, j0) != (len(ca) - 1, len(cb) - 1):
        violations.append("方案为空且起始状态不是双方末位")

    return violations
