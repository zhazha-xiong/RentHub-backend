# RentHub Backend（栖居后端）

RentHub（栖居）智能房屋租赁平台后端服务，基于 FastAPI、SQLAlchemy 2.0、PostgreSQL 16 与 Redis 7 构建，承载三角色权限鉴权、大连全区房源多维检索与综合排序、租约状态机、商家资质审核及 AI 辅助能力。

## 部署与网络拓扑

生产环境采用单机轻量进程模型，Uvicorn、PostgreSQL 与 Redis 全部仅监听回环地址 `127.0.0.1`，公网 `80` 端口由 Nginx 独占并作为前端 Web 服务入口，后端不向公网直接暴露任何独立端口或交互式文档路径。

```text
Public :80 (Nginx / Frontend SPA)
   ├── /api/v1/*  ──► 127.0.0.1:8000 (FastAPI / Uvicorn, 1 worker)
   ├── /files/*   ──► 127.0.0.1:8000 (HMAC 签名 / 鉴权私有材料)
   └── /media/*   ──► Local Disk var/media (公开房源图片直出)
                           │
                           ├──► 127.0.0.1:5432 (PostgreSQL 16)
                           └──► 127.0.0.1:6379 (Redis 7)
```

## 核心模块

- **认证与角色守卫**：单一登录入口按角色（`tenant` / `merchant` / `admin`）签发 JWT Access Token 与一次性轮换 Refresh Token，密码使用 Argon2id 哈希；连续 5 次密码错误当场返回 `423 AUTH_LOCKED` 锁定 15 分钟；账号禁用或改密通过 `token_version` 即时吊销存量令牌。
- **房源检索与可解释排序**：覆盖大连 13 个区域、地铁线路、租金档位、室数、整租/合租、9 类房屋类型、10 类朝向与配套设施筛选；内置五分量综合评分（新鲜度、价格竞争力、商家信用、文本相关度、收藏热度，权重和恒为 1），并由高分维度生成房源特征标签。
- **订单五态流转与并发锁**：订单覆盖 `pending` / `confirmed` / `completed` / `rejected` / `cancelled` 五态及审计日志，落库保存房源快照；创建订单通过条件更新原子锁定房源（`online` → `locked`，冲突返回 `409 LISTING_LOCKED`）；支付流水强制校验 `Idempotency-Key` 保证幂等，金额按 `月租 × 月数 + 押金 + 首月租金 × 5% 服务费` 以整数分精确计算。
- **资质闸门与治理**：商家未通过资质审核前房源恒处于下架态，禁止上架；管理员支持在线审阅私有资质原件、强制下架违规房源、禁用账号并自动联动下架其名下房源。
- **AI 智能体服务**：
  - 对话找房（`POST /api/v1/ai/chat`）：SSE 流式返回增量文本、结构化筛选条件、追问选项与真实在架房源卡片，外部模型不可用时自动切换内置规则抽取兜底。
  - 租金参考价（`POST /api/v1/ai/price-reference`）：基于平台自有房源分桶统计 P25 / P50 / P75 分位数，同口径样本不足 5 套时按「扩大面积段 → 同区域全户型 → 合并租赁方式」逐级放宽并返回对标样本。
  - 文案生成（`POST /api/v1/ai/copy`）：将分单位租金与字典编码转换为中文事实后调用模型生成候选，逐条核验小区、地铁、楼层、面积、租金与装修是否越界，需商家人工确认选用后才写入房源。
- **进程内定时任务**：APScheduler 每日定时更新 `price_stats` 租金分位快照并自动关闭超期未确认订单。

## 目录结构

```text
RentHub-backend/
├── app/
│   ├── api/                # 路由层（仅做入参解析与响应装配，不开事务）
│   ├── constants/          # 区域、地铁、朝向、装修、房屋类型与设施字典
│   ├── core/               # 配置校验、数据库会话、Redis、JWT/签名、四字段异常处理器、日志与调度器
│   ├── models/             # SQLAlchemy 2.0 ORM 模型（bigint 主键、带时区时间戳、软删除列）
│   ├── repositories/       # 仓储层（统一收敛 deleted_at IS NULL 过滤与底层查询）
│   ├── schemas/            # Pydantic v2 入参与出参契约模型
│   ├── services/           # 领域服务与事务边界
│   └── main.py             # 应用入口与中间件挂载
├── alembic/                # 数据库迁移版本脚本（0001–0007）
├── scripts/
│   ├── seed.py             # 幂等演示种子脚本（三角色测试账号、房源、资质与订单）
│   ├── import_dalian_xlsx.py # 大连房源 Excel 数据集清洗与配图导入脚本
│   └── nightly.py          # 手动触发租金分位统计与超期订单清理
├── tests/
│   ├── unit/               # 纯逻辑单元测试
│   ├── contract/           # 单接口契约测试
│   ├── flows/              # 多接口业务流与并发测试
│   └── jobs/               # 定时任务幂等性测试
├── .env.example            # 环境变量模板
└── pyproject.toml          # Python 3.11 依赖锁与 Ruff / Mypy / Pytest 配置
```

## 接口契约约定

所有业务接口挂载在 `/api/v1` 下，所有金额字段统一为**整数分**，时间统一为带时区的 **ISO 8601** 字符串。异常统一由全局处理器转换为固定四字段结构并附带 `X-Trace-Id` 响应头：

```json
{
  "code": "VALIDATION_ERROR",
  "message": "参数校验失败",
  "details": {
    "fields": {
      "check_in_date": "入住日期不早于次日"
    }
  },
  "trace_id": "6ff49e23ff53"
}
```

AI 对话接口 `POST /api/v1/ai/chat` 采用 `text/event-stream` 按序推送以下事件帧：

```json
{"event": "session", "data": {"session_id": 12}}
{"event": "delta", "data": {"content": "为您在沙河口区找到以下近地铁两居室："}}
{"event": "conditions", "data": {"region_code": "210204", "rooms": 2, "near_metro": true}}
{"event": "cards", "data": {"items": [{"id": 108, "title": "...", "rent": 260000}]}}
{"event": "done", "data": {"fallback": false}}
```

## 本地启动与配置

环境要求 Python `3.11.x`、PostgreSQL `16` 与 Redis `7`：

```bash
python3.11 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
cp .env.example .env
```

`.env` 核心配置项（完整列表见 `.env.example`，缺失必填项或密钥不合规时启动直接报错退出）：

```ini
DATABASE_URL=postgresql+psycopg://renthub:<password>@127.0.0.1:5432/renthub
REDIS_URL=redis://127.0.0.1:6379/0
JWT_SECRET=<至少16位随机密钥>
MEDIA_SIGN_SECRET=<与JWT_SECRET不同的至少16位随机密钥>
LLM_BASE_URL=https://api.example.com/v1
LLM_API_KEY=<可选，留空自动启用规则引擎降级>
LLM_MODEL=<可选，模型标识>
```

初始化库表、种子数据并启动服务：

```bash
alembic upgrade head
python scripts/seed.py            # 初始化 tenant01/02、merchant01/02、admin01/02（默认密码见脚本常量）
python scripts/nightly.py --stats # 生成初始租金统计快照
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

## 质量门禁与部署

每次提交代码前需通过静态检查、类型检查与测试门禁：

```bash
ruff check app tests scripts
mypy app
pytest                            # 本地纯单元测试
pytest tests/contract -q          # 接口契约测试（需配置 TEST_DATABASE_URL 与 Redis）
```

服务器部署使用 `venv + systemd` 单 worker 模式运行 `uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1`，由同机 Nginx 在 `80` 端口托管前端静态站并仅反代 `/api/v1/` 与 `/files/`。仓库内严禁提交 `.env`、`var/`、`media/`、密钥文件或真实公网 IP。
