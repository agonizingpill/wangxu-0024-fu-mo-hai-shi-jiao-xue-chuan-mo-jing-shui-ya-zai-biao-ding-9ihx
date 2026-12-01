# 浮模 · 海事教学船模静水压载标定

北栈海事实训室有两只教学池、两艘可换压载的船模和四名教员。教员原先凭经验选两块配重，用纸尺记录首尾吃水。排课容易撞池，同一编号配重可能被两班领用，高波读取又会进入开课单。实训室提供船模编号、单独首尾加载校样和池面读数。本服务生成实际配重建议，协调实装、复测与授权，教务凭签发的池证放行教学船模。演示数据均为合成数据，适用小比例模型实训。

| 角色 | 操作 |
|---|---|
| admin | 登记船模和配重、录入历史双口袋校样、独立签发池证 |
| operator | 排课、登记初始吃水，提交计算、装配锁签、实测复核 |
| viewer | 读取设备、校样、试验记录与许可 |

## 当班剧本

1. 09:00 确认北栈教学一号 `NP-TRAINER` 使用圆形口袋，单袋上限 1000 g。
2. 09:10 为上午课程在 `NORTH-POOL` 开一个 45 分钟静水窗口。
3. 09:15 用水位尺 `TIDE-AM` 抄裸船首尾 43.0/44.0 mm，波动 0.2 mm。
4. 09:18 调用模型，按六条历史校样估算两口袋各自对首尾吃水的影响。
5. 09:22 将 600 g 的 `NP-A600` 放船首，700 g 的 `NP-B700` 放船尾，记录实装锁签。
6. 09:26 若复测首端偏差超过 0.9 mm，保留该笔记录并复测。
7. 09:29 实测首尾 49.2/50.8 mm，波动 0.3 mm，得到通过记录。
8. 09:31 主管凭当前最新合格记录签教学池证，证据封存。

## 启动

```sh
cp .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
```

网关地址用 `docker compose port gateway 80` 查询。通过 `POST /auth/login` 登录，字段为 `username`、`password`。后续请求 Bearer Token。演示用户名为 `admin`、`operator`、`viewer`，密码分别为 `admin-wangxu-demo`、`operator-wangxu-demo`、`viewer-wangxu-demo`。`GET /health` 为探针，`GET /openapi.json` 为接口契约。`GET /equipment` 可直接读取演示池、船模和配重。

`POST /basin-trials` 预约，依次调用子路径 `/draft`、`/ballast-plans`、`/locked-layouts`、`/trim-checks`、`/permits`。模型结果用 `GET /jobs/{id}` 轮询。每个试验的证据汇总用 `GET /basin-trials/{code}`。

### 拟合版本与验收

压载试算用的响应系数不再每次临时拟合，而是固化为可追溯的**拟合版本**。首次对一艘船模 `POST /hulls/{code}/fit-versions` 会把当前校样冻结为基线并直接置为在用；此后同一路径每次冻结一个新**候选**（可用 `references` 只取部分校样）。`GET /hulls/{code}/fit-versions` 查看在用与历史版本。

验收读数与拟合校样严格分离，只能用 `POST /acceptance-readings` 记录、`PATCH /acceptance-readings/{reference}` 更正（更正会递增 `revision`）。验收批次中若出现被任一比对所用校样引用过的读数会被拒绝。

`POST /hulls/{code}/fit-comparisons` 用一批留出读数把候选与**当时在用**的版本比对，判定规则为：首、尾两端各自的最大绝对误差都不增大，且至少一端变小才算通过。`GET /fit-comparisons/{id}` 与 `GET /hulls/{code}/fit-comparisons` 给出比对依据：两端版本、响应矩阵、留出批次、逐条读数误差，以及两版各自用了哪些校样行。

`POST /hulls/{code}/fit-activations` 按提交顺序启用，每项都必须在轮到时对**当时在用**的版本重新比对：若验收读数在比对后被更正，或排在前面的一项刚换了在用版本，旧结论即作废，服务按当前在用版本重算并记下新比对，然后拒绝该次启用（返回 409，`failed.comparison_id` 指向重算结果）。这不是事务回滚：先前已通过并换上的版本保留。

排队的压载试算在 `POST /basin-trials/{code}/ballast-plans` 提交时固化当时在用的拟合版本（`GET /jobs/{id}` 的 `fit_version` 字段）；即使排队期间跨过换版，worker 仍按提交时的版本计算，并在结果中标注该版本是否已被替换（`fit_still_active`、`active_fit_version`）。

| 技术 | 用途 |
|---|---|
| FastAPI / Python 3.12 | 账号、设备、试验、放行 |
| scikit-learn / NumPy | 非负最小二乘和配重推算 |
| PostgreSQL | 排课、观测、任务、实装和许可 |
| Redis | worker 心跳 |
| Nginx | API 网关 |
| Docker Compose | 五服务隔离和健康检查 |

`.env.example` 提供三个宿主端口、数据库配置、签名密钥和 seed 开关。初次 seed 可分别覆盖 `DEMO_ADMIN_PASSWORD`、`DEMO_OPERATOR_PASSWORD`、`DEMO_VIEWER_PASSWORD`。本地在 `backend/` 安装 `requirements.txt`，设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID`，分别运行 `uvicorn main:app` 与 `python -m core.queue_worker`。

## 计算与代码

以首尾口袋的质量（kg）为两个自变量，历史实测首尾增加量（mm）为两个响应，通过无截距非负最小二乘拟合两个响应系数。校样至少六组且首尾载荷须满秩，返回校样摘要和总体残差。拟合结果连同所用校样行冻结为版本（见上节），排队试算固定用提交时在用的版本。把预测增量加到裸船读数，遍历当前兼容且未被相交课次领用的实际配重对，选最大绝对偏差最小的配对，按重量和序号打破平局。放行依据当前锁签布局的实际吃水读数，静水波动不得超过 0.7 mm。

`backend/domain/` 实现资产、排课、试算、实装、复核和许可，`backend/domain/fit_versions.py` 与 `domain/acceptance.py` 实现拟合版本、留出验收与启用门禁，`backend/migrations/` 定义持久化（迁移 040 为拟合版本），`backend/core/` 含认证与任务基础设施。接口枚举 `Socket`、`TrimStatus` 定义于 `domain/contracts.py`，对应迁移 010 的接口和迁移 030 的复核状态约束。MIT License，见 [LICENSE](LICENSE)。
