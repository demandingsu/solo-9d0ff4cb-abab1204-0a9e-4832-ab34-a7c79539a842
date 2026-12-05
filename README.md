# 双人舞对拍排练台（Flask + SQLite + Docker Compose）

老师录入两位舞者各自的**方格地贴路线**与**允许停留的步号**，系统求出
**拍数最少**的协同走法，逐拍标出两人的位置与“走 / 停 / 终位”，并强制：

- 每拍只能走到路线上下一块**横竖相邻**的地贴，或在登记过的步上**等一拍**；
- 先走完的人**留在末位**；
- 两人**同拍不得落在同一格**；
- 两人**不得对穿交换相邻位置**（`A: x→y` 且 `B: y→x`）。

排练中发现漏拍时，老师可登记两人**实际各走到第几步**；实走进度写入 SQLite，
系统按登记步数**续排**。若续排在上述约束下接不下去，就**撤下当前原排法**，
但**实走登记全部保留**，老师核对后可重新登记再续。

---

## 1. 快速启动（Docker Compose，推荐）

```bash
docker compose up --build -d
# 浏览器打开 http://localhost:8000
```

- 首次构建会从 PyPI 安装 Flask / gunicorn（见 `Dockerfile`、`requirements.txt`）。
- SQLite 数据库位于容器内 `/data/dance.db`，由命名卷 `dance-data` 持久化；
  容器重建、`docker compose restart` 都不会丢失排练与实走登记。
- 查看日志：`docker compose logs -f`；停止：`docker compose down`；
  连数据卷一起清空：`docker compose down -v`。
- 镜像内置健康检查 `GET /api/health`。

> 本交付环境内没有 Docker 运行时（无 docker CLI / daemon），因此未能在本机实际
> 执行 `docker compose build`；已用与镜像相同的 gunicorn 入口
> （`gunicorn app.wsgi:app`）在本地启动验证，并用 YAML 解析校验了 compose 文件。
> 详见第 5 节“自测结果”和第 6 节“未完成项”。

## 2. 本地直接运行（无 Docker）

需要 Python 3.11+：

```bash
pip install -r requirements.txt
python -m app.wsgi            # 等价于 flask 开发服务器，监听 0.0.0.0:8000
# 或生产方式：
gunicorn --bind 0.0.0.0:8000 app.wsgi:app
```

可选环境变量：`DANCE_DB=/path/to/dance.db`（默认 `<项目根>/data/dance.db`）、
`PORT=8000`（仅 `python -m app.wsgi` 时生效）。

测试与自测：

```bash
pip install -r requirements-dev.txt
python -m pytest tests/ -q          # 17 个用例（求解器 + 存储编排 + HTTP API）
python scripts/selftest.py          # 服务层端到端自测（临时 SQLite，打印逐拍计划）
python scripts/selftest.py --url http://127.0.0.1:8000   # 对运行中的网页做 HTTP 自测
```

## 3. 网页操作流程

1. 打开首页，在“新建排练”卡片填写：
   - **A / B 路线坐标串**：支持 `A1 B1 C1`（列字母+行号，`A1=(0,0)`）、
     `A1,A2,B1`、`(0,1),(1,1),(2,1)`、`1,2;2,2、3，2` 等写法；
     分隔符可为空白、逗号、顿号、分号（全角标点自动归一）。
     相邻坐标必须曼哈顿距离为 1，否则表单返回逐条错误。
   - **A / B 可停留的步**：步号按路线地贴顺序从 **1** 编号，
     如 `2,4` 或 `第2步、第5步`；留空表示全程不可等拍（到达末位后仍自动留驻）。
   - 页面提供两个一键示例：**交汇让行（3 拍）** 与 **对穿死锁续排**。
2. 提交后自动求解并跳转排练详情页：
   - 顶部状态徽章与横幅（进行中 / 原排法已撤下 / 原排法无解）；
   - 路线与停留设置芯片（橙色描边标出两条路线共用的地贴）；
   - **最少拍数、等待次数、BFS 探索状态数**等统计；
   - SVG 路线图 + 两位舞者当前拍位置，可拖动滑块 / 点行 / 播放（含可选节拍音）逐拍核对；
   - 逐拍表：拍号、每人的步号、坐标、动作（`走`/`停`/`终位` 彩色药丸）、
     以及前端即时复核的“无冲突 / 同拍同处 / 对穿”校验列。
3. 排练中发现漏拍：在“登记实走进度”卡片填入两人**实际走到的步号**
   （下方有 `步号=坐标` 对照芯片）与备注，点“登记并续排”。
   - 成功：生成一条 `continuation` 生效排法，旧排法标记 `已被续排取代`（仍可点回查看）；
   - 无解：生成 `failed` 记录，当前生效排法标记 `已撤下`，会话进入 `withdrawn`，
     登记记录原样保留；老师可更正步号再次登记，流程恢复。
4. 右侧“实走登记与排法记录”列出全部登记（只追加）与全部排法（点击切换查看）；
   底部可删除整个排练（级联删除排法与登记，需确认）。

## 4. 实现说明

### 4.1 目录结构

```
app/
  solver.py      # 坐标/步号解析、相邻性校验、BFS 最少拍求解、方案复核（纯标准库）
  storage.py     # SQLite：sessions / plans / registrations 三张表与存取方法
  service.py     # 入参校验、新建排练、登记+续排+撤下的事务性编排（网页与自测共用）
  web.py         # Flask 蓝图：页面路由 + JSON API + 错误处理
  __init__.py    # create_app 工厂（注入 Store，读取 DANCE_DB）
  wsgi.py        # gunicorn / python -m app.wsgi 入口
  templates/     # base / index / session / 404 / 500（Jinja，中文界面）
  static/css/app.css, static/js/app.js   # 无构建、无 CDN 的原生前端
tests/           # test_solver.py（12）、test_api.py（5），unittest 风格，pytest 可收集
scripts/selftest.py   # 交付自测脚本（逻辑模式 + --url HTTP 模式）
Dockerfile / docker-compose.yml / requirements*.txt / .dockerignore / .gitignore
```

### 4.2 求解模型与最优性

把每位舞者在某拍边界的状态抽象为其路线下标 `i ∈ [0, nA-1]`、`j ∈ [0, nB-1]`。
联合状态 `(i, j)` 上，每个联合动作恰好消耗 **1 拍**：

- 舞者在非末位：恒有 `前进 (i→i+1, 走)`；若 `i` 在可停留集合中，另有
  `留步 (i→i, 停)`；
- 舞者在末位：只有 `(i→i, 终位)`（“先走完的人留在末位”）。

对每条候选边执行两条硬约束检查：

1. 落点不同：`coordsA[ni] != coordsB[nj]`；
2. 非对穿：`not (coordsA[i] == coordsB[nj] and coordsB[j] == coordsA[ni])`。

初始状态 `(0,0)`（续排时为登记步号 `(a-1, b-1)`）同样检查落点重合与步号范围。

在该无权图上从起点做 **BFS**，首次到达目标 `(nA-1, nB-1)` 时距离即最少拍数；
父指针还原出确定性的逐拍动作序列（选项顺序固定为“走优先于停、A 外层 B 内层”，
同一最优长度下结果可复现）。纯双方等待的自环不会出现在最短路径中（删除后仍是
合法且更短的方案），而“一人停、另一人走”的让行边会被正常探索。

`solver.validate_plan()` 会对还原出的方案逐条复核：动作合法性、停留权限、
路线坐标一致性、移动相邻性、每拍重位与对穿、终点到达；自测中对所有生成方案
都调用它，要求零违规。

### 4.3 持久化与状态机

SQLite（标准库 `sqlite3`，每请求短连接，开启外键与 30s 忙等）：

- `sessions`：原始输入串、规范坐标 JSON、停留步 JSON（1-based）、
  会话状态 `active | withdrawn | infeasible`、最近登记步号；
- `plans`：`kind=original|continuation`、续排基准步号、`feasible/total_beats/
  reason/beats_json`、状态 `active | superseded | withdrawn | failed`；
- `registrations`：每次登记追加一行（步号、备注、时间），**不提供修改/删除**。

登记接口的顺序保证“实走不丢”：**先提交 registrations 并更新当前步号，
再求解续排**。续排成功 → 新 plan 置 `active`，其余 active 置 `superseded`，
会话 `active`；续排无解 → 失败尝试留档 `failed`，当前 active 排法置 `withdrawn`，
会话 `withdrawn`，登记与当前步号保留。之后再次登记成功可恢复 `active`。

### 4.4 JSON API

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/health` | 健康检查 |
| `GET /`、`GET /sessions/<id>` | 网页 |
| `POST /api/solve` | 不落库试算；body 同新建，可选 `reg_a_step/reg_b_step` 从登记进度试算 |
| `GET /api/sessions` | 排练列表（含最近生效排法拍数、登记次数、状态） |
| `POST /api/sessions` | 新建排练并求解原始排法；`{name, route_a, route_b, stays_a, stays_b}`（坐标/停留也接受数组）；校验失败 400 `{details:[...]}` |
| `GET /api/sessions/<id>` | 详情：会话 + 全部 plans（含逐拍 beats）+ 全部 registrations + active_plan_id |
| `POST /api/sessions/<id>/register` | `{a_step, b_step, note?}`：登记实走并自动续排，返回最新详情（含 `last_registration_result`） |
| `DELETE /api/sessions/<id>` | 删除排练及其排法/登记 |

逐拍 beat 结构示例：

```json
{"beat": 1,
 "a": {"action": "move", "action_label": "走", "index": 1, "step": 2,
       "coord": [1, 1], "from_index": 0, "from_step": 1, "from_coord": [0, 1]},
 "b": {"action": "wait", "action_label": "停", "index": 0, "step": 1,
       "coord": [1, 2], "from_index": 0, "from_step": 1, "from_coord": [1, 2]}}
```

---

## 5. 自测结果（交付前实际执行）

环境：Python 3.11.2、Flask 3.1.3、pytest 9.2.0（本地 `/tmp` 隔离环境安装，
不写入项目；Docker 内由 `requirements.txt` 安装）。

### 5.1 自动化测试 `python -m pytest tests/ -q`

```
..................                                                        [100%]
============================== 17 passed in 0.52s ==============================
```

覆盖：坐标/步号解析（`A1`、`(x,y)`、全角分隔、垃圾片段拒绝、越界）、
相邻性校验、对穿判定、交汇场景 3 拍最优且逐拍复核零违规、
无停留权限时交汇无解、反向同廊无解、起点重合拒绝、
完整“新建→登记续排→死锁登记撤下并保留登记→更正重排→重启重开 SQLite”流程、
Flask 测试客户端下的页面/API/400/404/删除。

### 5.2 交付自测脚本 `python scripts/selftest.py`

```
=== 结果：20 passed, 0 failed ===
```

其中“对穿”固定场景（交汇路线
A=`(0,1),(1,1),(2,1)`，B=`(1,2),(1,1),(1,0)`，B 第 1 步可停）求出的
最少 3 拍走法为：

```
 拍 | A步 位置        动作 | B步 位置        动作
 0 | A1  (0,1)      就位 | B1  (1,2)      就位
 1 | A2  (1,1)      走   | B1  (1,2)      停     ← B 让行，避免第1拍同落交汇点 (1,1)
 2 | A3  (2,1)      走   | B2  (1,1)      走
 3 | A3  (2,1)      终位 | B3  (1,0)      走
```

最优性说明：两人各需前进 2 块，至少 2 拍；若 2 拍完成则每拍都必须走，
第 1 拍两人会同落 `(1,1)`，故下界为 3；BFS 给出 3 拍，且 `validate_plan` 零违规。

“漏拍续排”：在该排练登记 `A=2 / B=1`（对应上表第 1 拍后的实际进度），
续排立即给出 2 拍方案（A 到末位、B 过交汇点到终点），原排法转为 `superseded`，
登记入库。

“接不下去 → 撤下保留”固定场景（共用横边的相向路线，A 第 1 步可停）：

- 原始排法可行，最少 6 拍（A 在起点等 2 拍，让 B 先穿过共享边，避免对穿死锁）；
- 登记 `A=2 / B=2`（两人实际卡在共享边两端 `(1,2)` 与 `(2,2)`）后，
  该状态任何联合动作都违反约束（同拍走=对穿，单方走=落对方位置，等待无解），
  续排判定不可行；
- 系统将原始排法置 `withdrawn`、会话置 `withdrawn`、失败续排留档 `failed`，
  而 `registrations` 中的 `(2,2)` 与备注完整保留，会话当前步号仍为 2/2；
- 老师更正登记 `A=1 / B=3` 后，续排成功（4 拍），两次登记均在，
  用新 Store 重新打开同一 SQLite 文件数据仍在。

### 5.3 对运行中服务的 HTTP 自测

用最终代码启动 `python -m app.wsgi`（端口 8000，独立临时 DB）后执行
`python scripts/selftest.py --url http://127.0.0.1:8000`：

```
=== HTTP 自测：http://127.0.0.1:8000 ===
  [PASS] GET /api/health 200
  [PASS] GET / 可访问
  [PASS] POST /api/sessions 交汇场景 201 — status=201
  [PASS] 原始排法 3 拍
  [PASS] 登记续排 200 且 2 拍
  [PASS] 死锁登记后会话 withdrawn
  [PASS] 原排法已撤下且登记保留
  [PASS] GET 详情持久化状态正确
  [PASS] 越界登记返回 400
  [PASS] 删除排练 200
=== 结果：10 passed, 0 failed ===
```

另完成的核对：`python -m compileall app tests scripts` 通过；
`node --check app/static/js/app.js` 通过；用 jsdom 加载真实渲染的会话页执行
完整 `app.js`，覆盖初始渲染、SVG 双舞者、滑块/行点击换拍、历史排法切换、
登记表单真实提交到 API 并刷新（21 项 DOM 断言全部 PASS、无 JS 运行时错误）；
用 `gunicorn app.wsgi:app` 启动验证 Docker CMD 等价入口返回健康检查；
`docker-compose.yml` 通过 YAML 解析；手工验证反向同廊无解、单格路线 0 拍、
起点重合、非法坐标 400、`/api/solve` 带登记起点等边界。

## 6. 未完成项与限制（如实说明）

1. **未在本环境实际构建/启动 Docker 镜像**：沙箱内没有 docker CLI 与 daemon
   （仅有 `docker-init` 二进制），故 `docker compose up --build` 的首次构建
   未经本机执行；已验证 Dockerfile 使用的基础镜像/依赖版本可安装、
   启动命令 `app.wsgi:app` 经 gunicorn 实测可用、compose YAML 合法。
   在有 Docker 的机器上按第 1 节执行即可；如构建环境无外网需配置 PyPI 镜像。
2. **未做真实浏览器视觉验证**：环境无 Chromium；前端通过 `node --check` 与
   jsdom 交互冒烟验证逻辑与 DOM 渲染，SVG 像素级布局、动画与 WebAudio 节拍音
   未在真实浏览器中人工目检（代码无外部 CDN 依赖）。
3. **无账号/权限/多用户**：定位为排练室单机/局域网可信工具，未加登录鉴权；
   容器默认以 root 运行（数据卷内写 SQLite 无问题），如需多用户或公网暴露，
   应再加认证、反向代理与 HTTPS。
4. **坐标系约定**：`A1` 式坐标按“列字母→x=0,1,…、行号→y=行号-1”归一化；
   `(x,y)` / `x,y` 数值坐标原样使用。两条路线必须采用同一坐标系，
   否则共用格/对穿判定会失真（界面芯片与表格均显示规范坐标）。
5. **路线拓扑约束按题意严格执行**：相邻地贴必须横竖相邻，不支持斜走、跳点或
   非路线移动；舞者只能沿自己录入的路线前进/停留。
6. “对拍”在本应用中指**拍级排法与走停核对**（含可选 WebAudio 提示音与播放动画），
   不包含音频节拍识别、舞者动作视觉捕捉等功能。
7. 未配置 CI、镜像仓库推送与自动化备份；SQLite 数据备份即复制
   `/data/dance.db`（或宿主机卷）文件。

## 7. 交付核对

- 改动均在工作区 `/workspace`（初始提交为空树基线，新增上述全部文件），
  未执行 git commit（按约定仅在明确要求时提交）。
- 交付前已跑通：17 个 pytest、20 项逻辑自测、10 项 HTTP 自测、
  jsdom 前端冒烟、编译与 JS 语法检查；结果见第 5 节。
- 建议验收路径：`docker compose up --build -d` → 打开 `http://localhost:8000`
  → 点“填入示例：交汇让行”→ 求解并逐拍播放 → 登记 `A=2,B=1` 看续排；
  再用“对穿死锁续排”示例，登记 `2/2` 观察“原排法已撤下、登记保留”横幅与记录。
