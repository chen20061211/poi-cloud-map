# POI 云图 —— 银行·小区信息采集与查询系统（赛题四）

自动抓取银行、小区 POI 信息，提供地图式 + 列表式多维度查询，形成「数据抓取 → 清洗存储 → 查询展示 → 用户反馈 → 触发更新」的完整业务闭环。

## 核心能力

- **数据抓取**：高德地图「搜索 POI」API（合法、免费额度），支持定时 + 手动 + 反馈触发，增量更新与去重
- **多维度查询**：地图式（图层切换/信息弹窗/关联查询）、列表式（筛选/排序/分页）、组合关联查询、统计图表
- **业务闭环**：用户纠错/补充 → 审核 → 更新库 → 同步展示；查询热点驱动抓取频率调整
- **合规**：官方 API 抓取，遵守限频，不爬房产网站（房产字段用模拟 + 用户纠错补齐）

## 技术栈

- 后端：Python / FastAPI + SQLAlchemy
- 前端：Vue 3 + Vite + 高德地图 JS API
- 数据库：PostgreSQL 15
- 部署：Docker / Docker Compose

## 目录结构

```
├── backend/
│   ├── app/
│   │   ├── api/poi_routes.py    # POI API 路由（13个接口）
│   │   ├── services/            # crawler(抓取) / poi_service(查询) / feedback_service(闭环)
│   │   ├── models/poi.py        # 六张表模型
│   │   └── core/                # 配置、数据库
│   └── tests/                   # 单元测试（pytest）
├── frontend/
│   └── src/
│       ├── views/               # MapView / ListView / StatsView / AdminView
│       ├── api/poi.js           # POI 接口封装
│       └── utils/amap.js        # 高德地图加载器
├── deploy.sh                    # 一键部署脚本
├── clean.sh                     # 环境清理脚本
├── docker-compose.yml
└── docs/项目文档.md              # 六阶段完整文档
```

## 快速开始

### 1. 配置密钥

- `backend/.env`：填入高德 Key（`AMAP_KEY`）
- `frontend/.env`：填入前端地图 Key（`VITE_AMAP_KEY`）

高德 Key 申请：https://console.amap.com/ （创建应用 → 添加 Key，Web服务类型用于后端抓取，JS API 类型用于前端地图）

### 2. 一键部署

```bash
./deploy.sh          # 首次部署 / 更新部署
./deploy.sh --clean  # 清理旧容器镜像后重新部署
```

或手动：

```bash
docker compose up -d --build
```

### 3. 首次抓取

打开前端「数据运营」页 → 手动触发抓取（银行 / 小区），或调用：

```bash
curl -X POST "http://localhost:8000/api/poi/crawl?category=bank"
```

### 4. 运行测试

```bash
cd backend
python -m pytest tests/ -v
```

### 5. 环境清理（赛题切换后重置）

```bash
./clean.sh           # 清理容器/镜像（保留数据）
./clean.sh --with-db # 连旧数据库表一并清理（危险，需确认）
```

## API 概览

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/poi/crawl` | 触发抓取 |
| GET | `/api/poi/crawl/tasks` | 抓取任务列表 |
| GET | `/api/poi/banks` | 银行列表（筛选/分页） |
| GET | `/api/poi/communities` | 小区列表（价格/年代筛选） |
| GET | `/api/poi/map` | 地图坐标点 |
| GET | `/api/poi/community/{id}/nearby-banks` | 小区周边银行 |
| GET | `/api/poi/bank/{id}/nearby-communities` | 银行服务范围小区 |
| GET | `/api/poi/stats/*` | 统计图表数据 |
| POST | `/api/poi/corrections` | 提交纠错 |
| GET | `/api/poi/corrections` | 纠错队列列表 |
| POST | `/api/poi/corrections/{id}/review` | 审核纠错 |

完整接口文档见 `http://localhost:8000/docs`（FastAPI 自动生成）。

## 项目文档

详见 `docs/项目文档.md`（含需求分析 / 设计 / 实现 / 测试 / 部署 / 业务闭环六阶段）。
