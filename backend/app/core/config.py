"""应用配置：统一从环境变量 / .env 读取，所有可选项都有安全默认值。

部署约定：
- Docker Compose 读取**根目录 .env**，把变量注入容器环境；
- 本地直接运行后端时读取 backend/.env；
- 前端 VITE_* 变量在 build 阶段由 Vite 内联进静态产物。
所有新增配置项均为「可选」，不配置时系统仍可在纯净服务器零依赖启动。
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    APP_NAME: str = "POI云图·银行小区信息采集与查询系统"
    APP_VERSION: str = "1.0.0"  # 前端侧边栏、/health 与 API 文档共用
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    DATABASE_URL: str = "postgresql://postgres:postgres@localhost:5432/messagehub"

    # ---- 高德地图开放平台（POI 抓取，必填）----
    AMAP_KEY: str = ""
    AMAP_CITY: str = "深圳"
    # 定时自动抓取开关：个人开发者每月「基础搜索服务」减免额度有限
    # （15 元/月 ≈ 5000 次调用），额度紧张时关掉它，只保留手动触发。
    SCHEDULE_CRAWL_ENABLED: bool = True
    # 离线种子抓取模式：true 时抓取引擎在 HTTP 边界改为读取本地种子文件
    # （backend/db/seed/amap_seed.json，形状与高德响应同构），归一化 / 去重 /
    # upsert / 任务表 / 版本表全部真跑。用于配额耗尽日确定性演示
    # 「反馈 → 审核 → 区域重抓 → 入库可见」这一跳。种子数据在任务与
    # 版本记录里显式标 source=seed，绝不伪装成线上真实抓取。
    SEED_CRAWL_MODE: bool = False

    # ---- 合规网页爬虫（赛题四「爬虫策略」；全部可选，默认走离线演示镜像）----
    # WEB_CRAWL_TARGETS：分号分隔的公开列表页 URL；留空则使用随仓库分发的
    #   backend/db/seed/web_pages/ 离线镜像（file://），无外网也能完整演示。
    # WEB_CRAWL_ALLOWED_DOMAINS：逗号分隔的域名白名单。任何 http(s) 目标都
    #   必须显式列入，否则抓取前直接拒绝——这是「禁止暴力抓取」的第一道闸。
    WEB_CRAWL_ENABLED: bool = True
    WEB_CRAWL_TARGETS: str = ""
    WEB_CRAWL_ALLOWED_DOMAINS: str = ""
    WEB_CRAWL_USER_AGENT: str = (
        "POIYuntuCrawler/1.0 (+educational-project; contact: poi-yuntu@example.com)"
    )
    # 合规下限：界面可以调得更慢，但不能低于这个值（毫秒）
    WEB_CRAWL_MIN_INTERVAL_MS: int = 1000
    WEB_CRAWL_MAX_PAGES: int = 20
    WEB_CRAWL_MAX_BYTES: int = 2_000_000
    WEB_CRAWL_TIMEOUT: float = 10.0
    # 是否允许 http(s) 目标指向 127.0.0.1 / 内网（SSRF 防护，默认关闭）
    WEB_CRAWL_ALLOW_LOCAL: bool = False

    # ---- 房价采集（合规网页爬虫，独立于 POI 抓取）----
    # 房价是高德接口不返回的字段，改由公开汇总页合规采集；未配置目标时使用
    # db/seed/web_pages/prices/ 离线镜像，无外网也能完整演示。
    # 白名单留空时沿用 WEB_CRAWL_ALLOWED_DOMAINS；其它护栏（robots / 字节上限 /
    # 超时 / UA / SSRF）与 POI 爬虫共用，另有价格合理性闸门。
    PRICE_CRAWL_ENABLED: bool = True
    PRICE_CRAWL_TARGETS: str = ""
    PRICE_CRAWL_ALLOWED_DOMAINS: str = ""
    PRICE_CRAWL_MIN_INTERVAL_MS: int = 1000
    PRICE_CRAWL_MAX_PAGES: int = 20
    # 定时自动房价采集：运营页开关落库，本项同时是「首次默认值」与部署级
    # 硬闸门（HA 备副本必须设 false，否则两个副本会同时跑定时采集）。
    # 默认 false：避免未预期的周期性外部请求；评审现场在运营页一键开启即可
    # 演示「手动 / 自动两种触发方式都有界面」。
    PRICE_SCHEDULE_ENABLED: bool = False
    PRICE_SCHEDULE_INTERVAL_HOURS: int = 24

    # ---- 安全配置 ----
    # 当前系统不使用 JWT / 签名会话，该值不参与任何加解密，仅为兼容保留；
    # 部署时由 deploy.sh 生成随机值写入 .env，避免弱默认密钥出现在生产配置里。
    SECRET_KEY: str = ""
    # 审核接口鉴权：为空表示不启用（便于演示与纯净部署）；
    # 设置后，POST /api/poi/corrections/{id}/review 需带 X-Admin-Token 头。
    ADMIN_TOKEN: str = ""
    # 未配置 ADMIN_TOKEN 时是否放行匿名审核：
    # Python 裸跑（不经过 Compose / .env）默认 True，仅为本地直跑演示保留零依赖启动；
    # 实际部署一律为 False：.env.example、docker-compose.yml 的 :-false 兜底、
    # deploy.sh 的自动生成都把默认收紧为 fail-closed，未配置令牌就拒绝写操作。
    # 换句话说「默认 fail-closed」指部署态；改这里不会改变已部署环境的行为。
    ALLOW_ANONYMOUS_ADMIN: bool = True
    # 允许的前端来源，逗号分隔；"*" 表示不限制（此时自动关闭 credentials）
    CORS_ORIGINS: str = "*"

    # ---- 可选 AI 服务（辅助纠错审核）----
    # 不配置 LLM_API_KEY 时自动降级为本地规则引擎，系统功能不受影响。
    # 以下为 DeepSeek 官方现行值（2026-11 核实）：OpenAI 兼容 base_url 不带 /v1，
    # deepseek-chat 已退役，可用 deepseek-flash / deepseek-v4-pro。
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.deepseek.com"
    LLM_MODEL: str = "deepseek-flash"
    LLM_TIMEOUT: float = 15.0
    LLM_MAX_TOKENS: int = 400
    # V4 系列默认开启 thinking（思考链单独走 reasoning_content），若不关闭，
    # 小 token 预算下 content 为空会触发降级；换用其他兼容服务时可设为 False。
    LLM_DISABLE_THINKING: bool = True


settings = Settings()
