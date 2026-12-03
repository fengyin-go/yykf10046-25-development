# 案例归因台

本地文本分类模型根据标注案例判断问题归属类别，展示判断依据，并将低置信度预测交给人工复核。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 案例登记 | `case` | 案例 | 案例描述、收集渠道、收件日期 |
| 分类树 | `category` | 类别 | 类别名称、父级类别、判定说明 |
| 标注样本 | `annotation` | 标注样本 | 案例编号、标注类别、标注人员 |
| 模型版本 | `model` | 模型版本 | 版本号、训练日期、训练样本数 |
| 预测结果 | `prediction` | 预测结果 | 案例编号、预测类别、置信度 |
| 置信度规则 | `confidence` | 置信度规则 | 规则名称、最低阈值、适用类别 |
| 人工复核 | `review` | 人工复核 | 预测编号、复核人员、复核意见 |
| 纠错反馈 | `feedback` | 纠错反馈 | 预测编号、错误说明、正确类别 |
| 性能指标 | `metric` | 性能指标 | 指标名称、当前值、基线值 |
| 实体提取 | `entity` | 实体提取 | 案例编号、实体名称、实体类型 |
| 关键词映射 | `keyword` | 关键词映射 | 关键词、映射类别、权重系数 |
| 批量处理 | `batch` | 批量处理 | 任务名称、案例数量、开始时间 |
| 数据来源 | `source` | 数据来源 | 来源名称、来源类型、接入方式 |
| 导出报告 | `export` | 导出报告 | 报告名称、时间范围、包含类别 |
| 审计追踪 | `audit` | 审计追踪 | 操作时间、操作类型、操作人员 |
| 阈值配置 | `threshold` | 阈值配置 | 配置名称、阈值参数、生效范围 |
| 重训触发 | `retrain` | 重训申请 | 触发原因、触发时间、新增样本数、执行状态、申请编号、目标类别 |
| 取样轮次 | `sampling` | 取样轮次 | 轮次编号、关联申请、候选快照、回执状态、签收材料、撤销链路 |
| 重训拒绝凭单 | `voucher` | 拒绝凭单 | 凭单编号、拒绝原因、耗尽撤销、在线模型状态、可再办时间、登记消费记录 |
| 补样待办 | `todo` | 补样待办 | 待办编号、关联申请、事项、处理状态、来源凭单、截止时间 |
| 对比视图 | `comparison` | 对比视图 | 对比名称、版本A、版本B |
| 标签建议 | `tag` | 标签建议 | 案例编号、建议标签、关联案例、关联申请 |
| 超时提醒 | `overdue` | 超时提醒 | 案例编号、超时时长、提醒次数 |

> 前 18 个为原有业务模块；`sampling` / `voucher` / `todo` 是「重训缺少合格样本全空」
> 接续场景新增的三个流程模块，同样走统一资源路由与服务注册表。前端左侧导航新增
> 「重训接续台」（`/scenario`，`frontend/src/views/ScenarioView.vue`），可按剧本一键演练。

## 重训空集接续流程（S11）

场景种子数据在 `backend/app/seed.py` 的 `SCENARIO_SEED` 中：

- 申请 **APP-A**（`retrain` id=1，`RETR-A-001`，负责人林岚，状态「待确认」）目标类别
  「账单扣费」，名下只有 **1 条合格标注** `ANNO-BILL-A1`（id=1，已确认）；另有 1 条草稿标注不计入池。
- 申请 **APP-B**（`RETR-B-002`）是独立的「物流配送」申请，有 2 条合格标注；给 B 加标签不影响 A 的待办。
- 在线旧模型 **MODEL-V230 / v2.3.0**（`model` id=1，`是否在线=是`）由
  `app/domain/classifier.py` 的加权关键词 + 冻结训练材料分类器驱动，任何时候都返回版本、类别与依据。

流程与状态闸口（编排集中在 `backend/app/domain/workflow.py`，跨模块写入用 `store.edit_many` 原子提交）：

1. `POST /api/retrain/1/actions {"action":"确认重训","actor":"林岚"}`
   → 生成轮次 `RND-APP-A-R01`（`sampling`，状态「待领取」），写审计。重复确认幂等。
2. `POST /api/sampling/1/claim {"actor":"独立执行器-秦力"}`
   → 保存候选快照：标注编号、读取时状态/合格性、证明哈希（`candidates`）。
3. `POST /api/annotation/1/actions {"action":"撤回记录",...}`
   → 标注置「已撤回」；写撤销审计，并把撤销事件挂到轮次 `revocations`
   （含审计编号、撤销后申请合格数、`导致耗尽` 标记）。
4. `POST /api/sampling/1/receipt/send` 首次固定登记「发送失败」；
   `POST /api/sampling/1/receipt/resend` 补交成功（`receipt.发送记录` 保留失败/成功两次尝试）。
5. `POST /api/sampling/1/sign` 确切签收裁决：按当前合格池复核 `materials`。
   空集 → 开具凭单 `RJ-APP-A-R01`（`voucher`），轮次置「样本耗尽已拒绝」。
   凭单内含：哪次撤销耗尽样本（标注+审计编号+时间+操作人）、在线模型 v2.3.0 可服务、
   `可再办时间`（最早受理时间 + 补样条件）、候选阶段合格证据。
6. 模型登记闸门（模型版本页登记这次输出）：
   - 通用 `POST /api/model`（`values` 带 `轮次编号`/`round_id`/`拒绝凭单` 或附注里的 `RND-*`/`RJ-*`）；
   - 或专用 `POST /api/model/register {"round_id":"RND-APP-A-R01","version":"v2.4.0"}`。
   轮次持有有效凭单 → 消费凭单、记 `登记消费记录`、返回 `ok=false/reason=voucher_blocked`，
   **不创建任何模型**；若尚未签收且材料为空，闸门会当场裁决开凭单（`reason=empty_set`）再拒绝。
7. `POST /api/retrain/1/actions {"action":"创建补样待办"}` → `todo` 生成 `TODO-APP-A-01`（待处理，来源凭单）。
   `POST /api/tag` 给 APP-B 加标签只写 `tag`+审计，不触碰 A 的待办。
8. 真实推理：`POST /api/prediction/infer {"text":"...明确分类描述..."}`
   （别名 `/api/predict/infer`、`/api/infer`、`/api/inference`）→ 返回旧模型
   `model_version=v2.3.0`、`category`、`confidence`、`basis`（关键词命中+冻结材料）与
   `attribution`；同时落一条 `prediction` 回执（`PRED-INFER-*`），`GET /api/prediction/{id}` 可核对原回执。
9. 补回标注：`POST /api/annotation` 登记 `ANNO-BILL-A2`（案例 `CASE-BILL-A1` 自动归属 APP-A），
   再 `POST /api/annotation/{id}/actions {"action":"确认标注"}`。
10. `POST /api/retrain/1/actions {"action":"恢复重训"}` → 生成 `RND-APP-A-R02`，
    实际材料恰为 `ANNO-BILL-A2`（带合格证明），A 的待办自动「已完成」，R1 凭单置「已归档」但原因保留。
11. `POST /api/model/register {"round_id":"RND-APP-A-R02","version":"v2.4.0"}`
    → 材料非空且无阻挡凭单，创建 `MODEL-V240`（状态已确认、`可用=true`、`是否在线=否`，
    在线指针仍是 MODEL-V230），R2 置「已登记模型」。
12. 查询：`GET /api/retrain/1/detail`（申请+合格池+两轮+凭单+待办聚合）、
    `GET /api/sampling/RND-APP-A-R02/materials`（这次实际使用的标注）、
    `GET /api/voucher/RJ-APP-A-R01`（上一轮没有放行的原因）、`GET /api/workflow/state`（全量场景快照）、
    `GET /api/model/current`（当前在线模型）。

另有语义化别名路由：`POST /api/retrain/{ref}/confirm|todo|recover`、
`POST /api/sampling/{ref}/claim|receipt/send|receipt/resend|sign`、
`POST /api/annotation/{ref}/revoke`、`POST /api/tag/add`、`GET /api/workflow/vouchers`。
所有业务失败沿用项目约定：HTTP 200 + `ok=false`（通用动作/登记接口）或结构化 `rejected` 证据。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
