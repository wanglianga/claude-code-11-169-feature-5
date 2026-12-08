# 网店售后退换货演练平台（React + TypeScript + FastAPI + SQLite）

一个可一键启动的网店售后（退货退款 / 同款同价换货）全流程演练应用，完整落实题目要求的
**库存承诺时点协议**、角色分工、逐件验收、差异复核、按合格件原实付退款、替换真实补发、
支付回执丢失查询、获准调整与逐项对账，并新增完整的**供应商协同处理（限域授权）**：
商家从基础售后单按「具体单 + 具体件 + 字段」发起授权，供应商以本地模拟账号在限域内核产品事实、
给处理建议、请求补证；退换批准、退款收款人与商家责任始终归原商家。
承运、库存、款项、供应商客服全部为**本地演练端**，不接真实商店、快递、银行、客服或邮件。

- 前端：React 18 + TypeScript + Vite + React Router（中文界面，角色化工作台）
- 后端：FastAPI + Pydantic + 原生 sqlite3（WAL，`BEGIN IMMEDIATE` 写事务保证竞争安全）
- 数据库：SQLite（文件 `data/aftersales.db`，首次启动自动建表并播种）
- 部署：根目录多阶段 `Dockerfile` + `docker-compose.yml`，单容器同时提供 API 与前端构建产物

> 本项目是**全栈应用**（含供用户完成业务操作的前端页面）；FastAPI 仍自带 OpenAPI/Swagger：
> 启动后访问 <http://localhost:8000/docs>。

---

## 1. 核心决策：换货替换件何时形成库存承诺？

题目给出两种商家都认可的承诺时点，并要求「落实一套库存协议，不要求两个库存引擎」。
本平台**选定并实现协议一：`APPROVE_RESERVE_V1` —— 客服批准换货申请的同一数据库事务内，
把同款同规格替换件从可售库存原子转为「预留」**。承诺说明页（`/commitment`）同时用纯计算轨迹
对照协议二（验收入仓后才预留）在题目五日样例下的不同结果，但不实现第二套库存引擎。

精确规则（后端 `backend/app/domain.py`）：

1. 库存按 **SKU（商品型号 + 规格的精确键）** 分三个桶记账：
   `stock_on_hand`（可售在库，含已预留）、`stock_reserved`（换货预留）、`stock_quarantine`（退回合格件隔离保管）；
   `available = on_hand - reserved`。所有变动追加 `stock_ledger`（append-only）。
2. 客服「批准换货」与预留处于**同一事务**：`available ≥ 1` 时生成 `ACTIVE` 预留、`reserved + 1`，
   **库存承诺此刻形成**；`available = 0` 时生成 `WAITING` 预留并进入 FIFO 等待队列，
   页面明确提示「承诺尚未形成」，顾客必须**明确选择继续等补货或改退款**，不假称批准保证现货。
3. **预留 ≠ 出库**。顾客撤销只释放本申请、本具体件名下未消耗的预留（`ACTIVE→RELEASED`）并解锁具体件，
   释放/补货触发等待队列 FIFO 分配（销售等待→出库交付；换货等待→激活预留）。
4. 补发岗真实发货时才同时 `on_hand -1, reserved -1`（`EXCHANGE_OUT`），预留转 `CONSUMED`；
   **已发出的预留不可能再释放回可售**。
5. 同型号不同规格是不同 SKU，库存与预留绝不按型号名混用；一张申请只能含同一精确规格的具体件。
6. **同一具体件任一时刻只能占用一张未结束售后申请**（申请即置 `IN_RMA + current_rma_id`，
   并有跨单重复校验）；并发争用由 SQLite 写锁 + 读-改-写守卫保证「两人争最后件只许一人取得有效占用」。

题目五日样例在本协议下的真实演算结果（剧本 `canonical-five-days`，13 项断言全过）：

| 时间 | 动作 | 本协议演算结果 |
| --- | --- | --- |
| 第0日 | A/B 获准换货 | 各预留 1 件，`reserved=2, available=0`，承诺形成 |
| 第1日 | C/D 依序各买1件 | 无现货，进入销售等待队列 |
| 第2日 | B 未寄并撤销 | 仅释放 B 自己的预留 → FIFO 分给 C，C 当日交付 |
| 第3日 | A 退物验收合格 | A 的预留早已有效 → 当日真实补发并妥投；A 原物入隔离桶 |
| 第5日 | 补货 2 件到仓 | D 按队列取得 1 件；最终 `on_hand=1, reserved=0, quarantine=1` |

协议二的对照（C/D 第1日买走两件、A 第3日无替换件只能等第5日或明确改退款）由
`GET /api/drill/whatif/protocol-b` 纯函数生成、在承诺说明页与演练中心展示，**不写库**。

---

## 2. 供应商协同处理（限域授权，本地模拟）

供应商最懂零件为何装不上，但让顾客「自己去找厂家」不算商家完成售后；厂家技术答复也不能直接变成退款承诺。
本模块让商家把所需问题**在限域内**转交供应商，同时保持商家是售后责任主体。后端 `backend/app/collab.py`，
剧本 `backend/app/collab_scenarios.py`，前端页面 `/collab`（按登录角色分发）与 `/collab/grant/:id`。

### 2.1 两种协作组织（均实现，按授权单选择，顾客已同意两种模式及必要披露）

| 模式 | 组织方式 | 题目计时样例 | 取舍 |
| --- | --- | --- | --- |
| `RELAY` 商家唯一窗口中转 | 商家立项（1h）→ 正式转交 → 供应商限域答复（1h）→ 商家复核后正式回复顾客（1h） | 四题各阶段并行，顾客**最早 3 小时**获正式回复 | 口径集中、对客资料最少，但有转述与等待 |
| `DIRECT` 限域服务会话 | 供应商在授权范围内直接向顾客补问/说明获准的产品事实，每条对客消息**强制标明身份与权限边界** | 顾客**最早 1 小时**看到标明供应商身份的产品回复（**不等于已退款**） | 中转少、弄清问题快，但身份权限清楚可辨，商家可看待决并接回 |

两种模式的等待时长、转述次数、材料披露由「推进时钟（剧本注入时间）+ 实际任务记录」在
`GET /api/collab/metrics` 统计，**不会预先给顾客写结论**：RELAY 供应商答复在商家复核前不对客可见。

### 2.2 授权按「具体售后单 + 具体件 + 字段」生效

- 授权单 `collab_grants` 绑定 `rma_id`、勾选的 `rma_item_id` 列表与字段白名单（`symptom/item_spec/inspect/
  proof_text/attachments/order_line/shipping_address`）；须顾客明确同意（`PENDING_CONSENT→ACTIVE`）后供应商才可见任何资料。
- **硬禁止字段**（后端 400 `FIELD_FORBIDDEN`）：付款号、原付款人、退款/钱账、其他购买记录；顾客地址默认不含，
  须单独勾选并经顾客同意。同型号不会自动共享任何额外资料。
- 接口返回、附件缩略图（`thumb_status=GRANT_SCOPED`）、导出（`/grants/{id}/export`）全部走同一限域投影；
  供应商只有 `/api/collab/*` 入口，访问 `/api/rmas`、`/api/orders`、财务、库存、对账、演练等通用端点一律 403。

### 2.3 责任边界与完整闭环

- 供应商只能做三件事：核**产品事实(FACT)**、给**处理建议(SUGGEST)**、**请求补证(REQUEST_PROOF)**；
  其金额建议（如退 100 元）不构成退款承诺，系统中不存在供应商触发支付或修改收款人的任何路径。
- **承诺冲突**：供应商建议 100 元、商家规则仅认可 50 元时，`collab_decisions` 并列两个来源与理由，
  商家明确作 `PARTIAL/ACCEPT/REJECT` 决定并向顾客解释；真实退款仍走商家既有审批与财务付款。
- 顾客不认可技术解释可继续补证/追问（问题回到 `CUSTOMER_ANSWERED`），**供应商点完成不会关闭顾客原单**。
- **撤权/合同终止**：授权置 `REVOKED` 后供应商即刻冻结——撤权后的新材料、新答对其不可见，撤权前历史回复保留其当时身份；
  未决问题必须交回有接收人的商家接回队列（`handback_user_id`），已有承诺不因外部账号停用而清空。
- **一个供应商服务多家店**按授权严格隔离：试取其他单/外厂访问均 403 并写 `collab_access_logs` 审计；
  不同顾客的同型号重复问题禁止关联串资料；附件照片换成另一件时置 `recheck_required=1`，
  供应商必须勾选「按新物复核」（`recheck_ack`）才能作答，旧回复不会自动贴到新物。
- **真实进度一致**：售后单已退款/办结后，供应商再要求顾客寄物会被 409 `RMA_ALREADY_REFUNDED` 拦截。

### 2.4 供应商协同演练剧本（4 个，42 项断言）

| 剧本 key | 演示点 | 断言 |
| --- | --- | --- |
| `collab-four-questions` | 四题同刻并行：RELAY 最早 3h 正式回复、DIRECT 最早 1h 标身份产品回复；未转交不可答、复核前无对客结论 | 10 |
| `collab-scope-guard` | 试取其他单/外厂 403、付款字段硬禁止、附件缩略图与导出按范围、重复问题不串资料、审计留痕 | 13 |
| `collab-revoke-handback` | 撤权与答复同刻竞争（写锁唯一生效）、视图冻结保身份、未决交回接收人、商家迟到 SLA 超时仍处理 | 10 |
| `collab-conflict-recheck` | 100 vs 50 口径并列商家决定、不认可不关单、照片换件强制复核、退款后要求寄物被拦截 | 9 |

---

## 3. 页面与交付物地图

| 题目要求的页面 | 路由 | 说明 |
| --- | --- | --- |
| 顾客申请与承诺说明 | `/apply`、`/commitment` | 选订单→勾选具体件→退货退款/同款换货；未知交付日期强制补证；两种承诺时点对照 |
| 客服处理 | `/cs` | 资格/30日期限/规格/补证核验，批准（同事务预留）/驳回/要求补证 |
| 仓检差异 | `/warehouse` | 包裹到场登记、逐件验收（合格/错物/少件/损坏）、差异由**非原经办**复核 |
| 替换库存与真实补发 | `/dispatch` | 三桶库存、台账、等待队列、补货分配、补发发货、承运妥投、末件竞争、对账 |
| 退款及未完事项 | `/finance`、`/pending` | 退款发起/回执丢失按号查询/幂等；资金调整审批付款；九类待办聚合 |
| 我的售后与详情 | `/my-rmas`、`/rma/:id` | 时间线、预留状态、运单、退款、按角色开放的全部操作 |
| 供应商协同 | `/collab`、`/collab/grant/:id` | 按角色分发：商家授权/转交/复核/冲突决定/撤权接回、顾客同意/补证/追问、供应商限域工作台 |
| 演练中心 | `/drill` | 14 个可重复运行的剧本，含轨迹与逐项断言 |
| 登录 | `/login` | 11 个测试账号一键填充登录 |

每个售后单详情页（`/rma/:id`，组件 `src/components/RmaPanel.tsx`）按登录角色内联开放
补证、批准、交寄、到场、验收、复核、撤销、等待/改退款选择、退款发起与查询、调整申请、
补发与妥投等全部操作，并展示 append-only 事件时间线。

### 演练剧本（`backend/app/scenarios.py`，均调用与 HTTP 相同的领域服务）

| 剧本 key | 对应题目演示点 | 断言 |
| --- | --- | --- |
| `canonical-five-days` | 五日样例（批准即预留协议完整演算） | 13 |
| `short-pack` | **拆包少件**：两件各实付50、合格退1件只退50；原经办不能自审 | 6 |
| `wrong-extra` | **错物/多塞一件独立核查**，不按整单退款、不混规格库存 | 4 |
| `duplicate-unit` | **跨申请重复退同一具体件**被 `UNIT_OCCUPIED` 拦截，撤销后恢复 | 5 |
| `cancel-race` | **撤销与收货同刻**：8 轮真实线程竞争，唯一生效且账目一致 | 9 |
| `last-unit-race` | **旧库存页抢末件**：并发购买仅一人出库，另一人排队 | 4 |
| `payment-lost` | **支付回执丢失**：UNKNOWN→按原退款号查询→幂等唯一钱账 | 6 |
| `miscount-stock` | **换货后原物被误计销售库存**：错误更正 422 拦截，RESHELF 获批后才转可售 | 6 |
| `post-exchange-adjust` | **换货已发后又请求退钱**：直接退款被拒，走获准调整单独付款、不双履约 | 6 |
| `stockout-choice` | 无库存时顾客**明确选择继续等补货 / 改退款**两条路径 | 7 |
| `collab-four-questions` | 供应商协同四题并行：中转最早 3h 正式回复、直答 1h 标身份产品回复 | 10 |
| `collab-scope-guard` | 供应商限域/多店隔离：试取其他单 403、字段/附件/导出按范围、审计留痕 | 13 |
| `collab-revoke-handback` | 撤权同刻竞争、视图冻结保身份、未决交回商家、商家迟到留痕 | 10 |
| `collab-conflict-recheck` | 100 vs 50 冲突决定、不认可不关单、照片换件复核、退款后寄物拦截 | 9 |

---

## 4. 技术栈与目录

```
/workspace/169-feature-5
├── Dockerfile                 # 多阶段：node 构建前端 → python:3.12-slim 运行
├── docker-compose.yml         # 一键启动，SQLite 数据卷持久化
├── .dockerignore
├── README.md
├── data/                      # 运行时 SQLite（首次启动自动生成，已 gitignore）
├── backend/
│   ├── requirements.txt
│   ├── pytest.ini
│   ├── scripts/verify_e2e.py  # 对运行中服务的 73 项 HTTP 端到端验证
│   ├── tests/                 # 15 个 pytest（剧本断言 + 领域不变量 + HTTP 流程 + 协同）
│   └── app/
│       ├── main.py            # FastAPI、CORS、SPA 托管与深链接回退
│       ├── db.py              # SQLite schema（含 collab_* 七表）、事务、种子数据、密码哈希
│       ├── auth.py            # HMAC 令牌与角色依赖
│       ├── domain.py          # 售后领域服务/状态机/库存台账/退款/调整/对账
│       ├── collab.py          # 供应商协同：限域授权、问题/会话/附件、撤权冻结、冲突决定、审计
│       ├── scenarios.py       # 10 个售后剧本 + 协议二纯算对照（聚合协同剧本）
│       ├── collab_scenarios.py# 4 个供应商协同剧本（42 项断言）
│       └── routers/api.py     # 全部 /api 路由（含 /api/collab/*）
└── frontend/
    ├── package.json / vite.config.ts / tsconfig.json
    └── src/
        ├── api.ts             # 类型化 API 客户端、金额/状态字典
        ├── auth.tsx           # 登录态 Context
        ├── App.tsx            # 路由与角色化导航
        ├── styles.css
        ├── components/        # ui.tsx、RmaPanel.tsx、ScenarioView.tsx
        └── pages/             # Login/Shop/Apply/Commitment/MyRmas/RmaDetail
                               # CsWorkspace/Warehouse/Finance/Dispatch/Drill/Pending
                               # CollabEntry/CollabMerchant/CollabCustomer/CollabSupplier/CollabGrantDetail
```

金额一律以**整数分**存储与计算（前端显示元）；订单行快照保存商品规格、整数分实付单价、
已交付量与原付款人；售后退款始终回到订单 `payer_user_id`。

---

## 5. 本地启动

> 容器内已预装运行时：Python 3.12.10（`/opt/python-3.12/bin/python3`）、Node 22.14 / npm 10.9
> （`/opt/node-22/bin/node`、`/opt/node-22/bin/npm`）。下列命令在本工作区已实际执行通过。

### 方式 A：Docker Compose 一键启动（推荐交付方式）

```bash
cd /workspace/169-feature-5
docker compose up --build
# 打开 http://localhost:8000 （前端与 API 同源；Swagger 在 /docs）
# 数据持久化在命名卷 aftersales-data（容器内 /app/data/aftersales.db）
docker compose logs -f
docker compose down          # 停止；加 -v 同时删除数据卷
```

Dockerfile 内 pip 使用清华镜像、npm 使用 npmmirror（均带官方源回退）。
当前验证容器内无 Docker 守护进程，故镜像构建未在本环境执行；应用本身已用下述本机方式完整验证。

### 方式 B：本机单进程（后端托管已构建的前端）

```bash
# 1) 后端依赖（工作区已创建 backend/.venv 并安装好依赖）
cd /workspace/169-feature-5/backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt \
  -i https://pypi.tuna.tsinghua.edu.cn/simple

# 2) 前端构建（依赖已安装在 frontend/node_modules）
cd /workspace/169-feature-5/frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com
./node_modules/.bin/npm run build        # 产物 frontend/dist

# 3) 启动后端（会自动托管 frontend/dist，并把 /cs 等深链接回退到 index.html）
cd /workspace/169-feature-5/backend
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

打开 <http://localhost:8000>。删除 `data/aftersales.db*` 后重启即恢复初始种子。

### 方式 C：前后端开发模式（热更新）

```bash
# 终端 1：后端
cd /workspace/169-feature-5/backend && .venv/bin/uvicorn app.main:app --reload --port 8000

# 终端 2：前端（Vite 5173，/api 代理到 127.0.0.1:8000）
cd /workspace/169-feature-5/frontend && /opt/node-22/bin/npm run dev
# 打开 http://localhost:5173
```

### 重置演示数据

- 界面：用 `admin` 登录 → 调用 `POST /api/admin/reset`（管理员工具，或在演练页重新运行剧本，剧本按 tag 自清重跑）。
- 命令行：`rm -f /workspace/169-feature-5/data/aftersales.db*` 后重启后端。

---

## 6. 测试账号（密码均为 `demo123`）

登录页提供一键填充按钮；也可直接在登录表单输入。

| 账号 | 姓名 | 角色 | 用途 |
| --- | --- | --- | --- |
| `lin` | 林晓 | 顾客 | 主顾客：订单含 14/25 天内交付、45 天超 30 日期限、**交付日期未知需补证**等样例；原付款人 |
| `he` | 何雨 | 顾客 | 第二位顾客 |
| `cs01` | 陈静 | 客服 | 核资格、批准换货（形成预留）、要求补证、调整审批、**供应商协同发起/复核/撤权接回** |
| `wh01` | 王仓 | 仓管 | 到场登记、逐件验收（差异原经办） |
| `wh02` | 李复核 | 仓管 | **仓检争议非原经办复核**（wh01 不能自审，后端 403） |
| `fin01` | 钱进 | 财务 | 退款发起 / 按原退款号查询 / 调整付款 |
| `dp01` | 赵发 | 补发岗 | 替换件真实出库发货、模拟妥投 |
| `sup01` | 声达声学·周工 | 供应商 | 本地模拟供应商：耳机厂家，限域回答产品事实（同一账号服务多店，授权按单隔离） |
| `sup02` | 键界原厂·吴工 | 供应商 | 本地模拟供应商：键盘厂家技术支持 |
| `sup03` | 外厂·郑工 | 供应商 | **无本店任何授权**：用于演示试取其他单/附件/导出被 403 并写审计 |
| `admin` | 管理员 | admin | 全部权限（仍受职责分离业务校验约束）、补货、重置、运行演练 |

建议体验路径：`admin` 登录 → 演练中心「一键运行全部剧本」查看 14 个剧本轨迹与断言；
或用 `lin` 登录 → 商城/订单对 `O-SEED-001`（两件耳机）发起申请，切 `cs01` 在「供应商协同」页
向 `sup01` 发起 RELAY/DIRECT 授权，再用 `lin` 同意、`sup01` 在限域工作台作答、`cs01` 复核与处理冲突，
最后用 `sup03` 验证越权被拒。

---

## 7. 验证方式与已实际执行的结果

以下验证均在本工作区真实执行（2026-12-08），结论只记录实际输出：

1. **后端单元/集成测试**：`cd backend && .venv/bin/python -m pytest tests/`
   → **`15 passed`**。覆盖：14 个剧本全部内置断言（含 4 个协同剧本）、同一具体件唯一占用、
   部分合格只退 5000 分、争议复核非原经办 403、回执丢失幂等、末件并发唯一胜者、撤销/验收竞争恒一致、
   全剧本运行后 `reconcile()` 全平衡，以及协同 HTTP 全流程（授权/中转/直答/越权 403/撤权冻结/换件复核/冲突决定）。
2. **剧本演算**：直接调用 `scenarios.run_all()` → 14/14 剧本 `ok=True`，
   断言合计 **108/108 通过**（售后 10 剧 66 项 + 协同 4 剧 42 项）；
   含 8 轮撤销/收货真实线程竞争、末件双线程竞争，以及撤权与供应商答复同刻竞争。
3. **真实 HTTP 端到端**：启动 `uvicorn app.main:app --port 8000` 后运行
   `.venv/bin/python scripts/verify_e2e.py` → **`VERIFY_OK`，73 项检查全部 PASS、0 FAIL**：
   健康检查、`/`、`/drill`、`/cs`、`/collab` 深链接 SPA 回退、构建 JS 资源、11 个账号登录角色、
   错误密码/无令牌 401、`run-all` 十四剧本、五日样例最终状态、lin 补证换货完整角色协作流程，
   以及供应商协同链路（通用端点 403、付款字段 400、同意前 403、未转交 409、100 vs 50 冲突决定、
   外厂试取/导出 403、限域视图屏蔽付款地址、供应商无法触发退款、撤权后写入 403、工作台/统计/审计、全局对账）。
4. **前端类型与构建**：`cd frontend && ./node_modules/.bin/tsc --noEmit` → 退出码 0；
   `./node_modules/.bin/vite build` → 成功（`dist/index.html` + CSS 14.4KB + JS 284.6KB，56 模块）。
5. **前端路由渲染冒烟**：用 esbuild + `react-dom/server` 对 17 条路由（含 `/collab` 与
   `/collab/grant/:id` 及四个协同页面）做 `renderToString` 初始渲染 → 全部 `RENDER_OK`，无组件级异常
   （冒烟脚本为临时文件，已删除）。
6. **手工/页面验证建议**：启动后按第 6 节路径点击；演练中心每个剧本可展开完整轨迹与断言；
   「供应商协同」页可按角色体验授权、同意、限域作答、复核、冲突决定、撤权接回与审计。

> 说明：本容器内没有 Docker 守护进程/`docker` CLI，因此未实际执行 `docker compose build`；
> Dockerfile/compose 按标准多阶段与 Compose 规范编写，应用已用等价的本机运行时（同一 Python/Node 版本体系）
> 完成上述全部验证。

---

## 8. 关键业务与合规规则（与题目逐条对应）

- **订单快照**：商品规格、整数分实付单价、已交付量、原付款人；无优惠券、无运费争议。
- **30 日售后期限**为虚构商家规则，按服务端/剧本时间与订单 `delivered_at` 计算；
  **交付日期未知时必须补证**（`proof_text`），申请与客服批准两处强制，绝不改用下单日。
- **交寄、包裹到场、逐件验收合格/不符分别记录**（`shipments` + `rma_events` + `rma_items`）；
  客服动作不产生实收效果。
- **退款**：仅对 `refund_eligible=1` 的合格件按 `unit_price_fen` 汇总，退到 `order.payer_user_id`；
  两件各 50 元、退 1 件合格只退 50 元；少件/错物/多塞件独立核查，不按整单退款、不给额外物退款。
- **支付未知**：退款置 `UNKNOWN`，禁止再次发起（`PAY_UNKNOWN_QUERY`），只能按原退款号查询
  本地网关交易；查询成功幂等补记唯一钱账（`money_ledger.idempotency_key` 唯一）。
- **仓检争议**：`review_cases` 记录原经办，复核人等于原经办时后端 403 `REVIEWER_CONFLICT`。
- **真实钱物只能经获准调整**：`adjustments` 有 PROPOSED→APPROVED→EXECUTED 流程；
  库存更正不得把隔离桶退件直接转入可售（执行层 422），再上架必须走 `RESHELF`；
  换货已发后的退款走 `MONEY_ADJUST` 独立退款单（`idempotency_key=ADJUST:{id}`），不双履约；
  所有历史通过事件/台账追加，不覆写。
- **对账** `GET /api/ops/reconcile`：库存桶与台账重算一致、ACTIVE 预留合计=reserved、
  具体件无跨单重复占用、退款金额=合格件原实付、成功退款钱账唯一、换货出库=CONSUMED 预留、
  等待队列与预留/订单状态一致等。
- **供应商协同限域**：授权按售后单/具体件/字段生效且须顾客同意；付款证据、其他购买记录硬禁止共享，
  地址默认不授权；供应商仅 `FACT/SUGGEST/REQUEST_PROOF`，无退换批准、退款承诺、改收款人或支付路径；
  RELAY 答复须商家复核才对客，DIRECT 对客消息强制标身份与权限；撤权即冻结且未决交回有接收人的商家；
  多店隔离、重复问题不串资料、换件照片强制复核、退款后不得要求寄物；所有越权访问写审计日志。
- 全部操作有角色令牌鉴权（`Authorization: Bearer <token>`），前端按角色显示操作，后端强制角色与职责规则。

## 9. API 速览（完整文档见 `/docs`）

- 认证：`POST /api/auth/login`、`GET /api/auth/me`、`GET /api/meta/demo-accounts`、`GET /api/meta/protocol`
- 商城/订单：`GET /api/catalog/skus`、`POST /api/shop/orders`、`GET /api/orders`
- 售后：`POST /api/rmas`、`GET /api/rmas`、`GET /api/rmas/{id}`、`POST /api/rmas/{id}/proof|cancel|decision|request-refund|return-handover|cs-decision|cs-proof-request|inspect|ship-replacement|money-adjustment`
- 复核/承运：`POST /api/reviews/{caseId}/decide`、`POST /api/sim/return-shipments/{id}/arrive`、`POST /api/sim/shipments/{id}/deliver`
- 财务/调整：`GET /api/finance/refunds`、`POST /api/finance/refunds/{id}/submit|query`、`GET/POST /api/adjustments`、`POST /api/adjustments/{id}/review|execute`
- 运营：`GET /api/ops/inventory|ledger|waitlist|reconcile`、`POST /api/ops/restock|inventory-adjustments`、`GET /api/workbench`、`POST /api/admin/reset`
- 供应商协同：`GET /api/collab/field-catalog|suppliers|grants|metrics|access-logs`、`POST /api/collab/grants`、
  `GET /api/collab/grants/{id}|/export`、`POST /api/collab/grants/{id}/consent|revoke`、
  `POST /api/collab/questions`、`POST /api/collab/questions/{id}/forward|supplier-answer|supplier-request-proof|customer-material|customer-followup|relay-note|merchant-reply|merchant-decision|close|link`、
  `GET /api/collab/questions/{id}|attachments/{id}`、供应商限域 `GET /api/collab/supplier/grants|questions|rmas/{rmaId}`、
  商家工作台 `GET /api/collab/merchant/workbench`
- 演练：`GET /api/drill/scenarios|runs|whatif/protocol-b`、`POST /api/drill/run/{key}|run-all`
