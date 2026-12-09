# 借弦 · 吉他琴桥琴弦张力换套审核

近禾社区吉他教室有三架用于借还的练习琴。检查员以前用单列弦长查表预估张力，很难同时判断弦距；未开封的弦套常被多个工单预留，归还库的人也会漏附原台实测。此后端用同桥型工作台历史训练双输出回归，核对实物套装编号并记录调音，核签人确认琴可归借用架。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18636/health
docker compose down -v --remove-orphans
```

网关 18636，API 19636，PostgreSQL 18136。Python 3.11、FastAPI、SQL 工作队列、Redis 心跳、Nginx。契约 `/openapi.json`。在 `backend` 安装 requirements，设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID` 后本地启动 Uvicorn 和 `python -m core.queue_worker`。默认 `SEED_DEMO=true`。admin、operator、viewer 口令分别为 admin-wangxu-demo、operator-wangxu-demo、viewer-wangxu-demo。管理员维护台架参照和归架，操作员领套、作业和调音，三角色可查询。

1. 08:30 核对 `GT-101` 固定琴桥和 `KIT-16` 同类弦套。
2. 08:40 根据封套 `PKG-016` 开换套单，桥型不兼容时退回。
3. 09:00 历史 48 次工作台预估弦组总张力与弦距。
4. 09:40 安装时同时扫描原封套和本单工作表。
5. 10:00 首次调音 `TUNE-WRONG` 出现偏差，归架被阻止。
6. 10:15 录第二次实际调音 `TUNE-FINAL`，另一人出 `LOAN-016` 并归架。

偏最小二乘 PLS 用带内部缩放的三成分模型，输入弦长与弦套规格附件，输出张力和弦距。每类至少 20 次同桥台数据，所有输入须落在实际训练范围内。归架用最后一次现场测量，保留失败的先前测量。演示数值为仿真量测。状态在迁移 010/020、`orders.py`、`installation.py` 和 `clearance.py`。许可证见 LICENSE。

## 回南天近况窗口、异常稳健与整批估算

回南天半个月的台架读数整体上移后，用年初以来的全部旧样本拟合会系统性偏低。估值链路（迁移 `040_estimate_batches.sql`）改为：

- **近况时间窗**：`bench_histories.measured_at` 记录登记时刻；每次估值默认选最近 15 天的同桥型读数，不足 20 条时确定性向前补足到最近 20 条。窗口起止时间、实际取用的样本编号写入 `fit_predictions.window_start/window_end/window_codes`，并冗余在 `prediction.window` 中，每张单都能回查“用了哪段时间的读数”。
- **单次异常不带动整桥**：窗口内先做 Huber 稳健残差 + MAD 尺度检测（稳健 z>4），把单次粗大异常读数剔出 PLS 拟合语料，剔除编号与 z 值记录在 `excluded_codes` / `prediction.window.excluded`；同一桥型的窗口、清洗结果与三成分 PLS 束在一个批次内只构建/拟合一次。
- **估值快照不可变、查询不自变**：`fit_predictions(order_code)` 有唯一索引，一张单只有一张估值；重复查询、重复触发只返回原行，不会因停测几天后的时间推移而重算。已经 `installed`（装琴）或 `signed`（签过归架）的单引用的都是当时那条 prediction，数值永久保留。
- **批次幂等与断点续跑**：`POST /estimate-batches`（请求体可省略；可选 `order_codes`/`codes`/`orders`、`recent_days`、`min_rows`、`limit`）一次覆盖全部 `state='planned'` 且尚无估值的单；批次与逐项状态落 `estimate_batches` / `estimate_batch_items`，按 50 项分块提交检查点。`GET /estimate-batches` 列表、`GET /estimate-batches/{id}` 看进度与逐项估值；`POST /estimate-batches/{id}/resume` 与 `/retry` 接着**同一个原批**处理 `pending/failed` 项，已成功项复用原 `prediction_id`，重试同一批不重复出新估值。worker 任务类型 `estimate_batch` 走同一服务。动作别名：`POST /orders/batch-predict`、`POST /orders/predict-batch`、`POST /predictions/batch`。
- **回查接口**：`GET /orders/{code}/prediction`（别名 `/orders/{code}/estimate`）返回该单估值快照与窗口凭据；`GET /histories?bridge_type=fixed&since=...&until=...&limit=...` 回查原始登记读数（`POST /histories` 仍仅 admin，可选传 `measured_at`）。
- **性能**：240 张未出单在同一批内共享模型、批量打分与写入，2 秒预算内一次出齐（本机高负载容器实测服务耗时约 0.2–0.8s，HTTP 全链路约 0.3–1.1s）。
- **命令行**：`python -m scripts.batch_estimate [--codes CODE ...] [--recent-days 15] [--limit N] [--resume BATCH_ID]`。
- 纯算法回归测试：`cd backend && python -m pytest tests/test_bench_window.py -q`（不需要数据库）。

## 目录结构

```text
├── backend/                 FastAPI 应用、业务处理和后台任务
│   ├── main.py              应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile           构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt     Python 依赖清单
│   ├── core/                运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py        读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py   登录和身份查询接口
│   │   ├── jobs.py          后台任务入队与状态查询
│   │   └── queue_worker.py  从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/              练习琴库存、换弦工单、张力弦距估计和调音验收
│   │   ├── routes.py        业务 API 的路由入口
│   │   ├── bridge_book.py   登记练习琴及琴桥规格
│   │   ├── pls_model.py     近期时间窗 + 稳健剔异常 + 三成分 PLS
│   │   ├── history.py       台架历史读数（含 measured_at 登记时间）
│   │   ├── predictions.py   估值快照幂等落库与窗口凭据
│   │   ├── batches.py       可续跑整批：分块检查点、批量打分、幂等复用
│   │   ├── batch_routes.py  批次创建/查询/续跑 API 与动作别名
│   │   ├── orders.py        登记换弦工单和物理弦套预留
│   │   ├── installation.py   安装绑定与每次实际调音记录
│   │   ├── clearance.py     复核实际调音记录并确认归架
│   │   ├── tasks.py         为 worker 注册本项目的异步任务
│   │   └── seed.py          准备业务演示数据
│   ├── migrations/          按编号执行的 PostgreSQL 迁移，覆盖琴桥库存、换弦工单和台架见证
│   │   ├── 001_core.sql     创建账号、审计事件和任务队列表
│   │   ├── 010_instrument_book.sql
│   │   ├── 020_change_order.sql
│   │   ├── 030_witness.sql
│   │   └── 040_estimate_batches.sql  读数时间、窗口凭据、批次表、单单唯一估值
│   ├── scripts/             演示环境初始化与整批估算命令
│   │   ├── seed_demo.py     初始化演示账号并导入业务样例
│   │   └── batch_estimate.py 240 单级整批估算 / 断点续跑
│   └── tests/
│       └── test_bench_window.py  窗口选择与异常稳健的纯算法测试
├── gateway/                 Nginx 网关配置
│   └── default.conf         转发 HTTP 请求到 API，并限制登录频率
├── .env.example             本地启动所需的环境变量示例
└── docker-compose.yml       编排网关、API、worker、PostgreSQL 与 Redis
```
