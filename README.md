# 统一消息管理平台（赛题 A）

多平台连接器与统一消息管理系统 —— 对接飞书、微信（公众号测试号）、钉钉，实现消息的集中管理与发送。

## 技术栈

- 后端：Python / FastAPI
- 前端：Vue 3 + Vite
- 数据库：PostgreSQL
- 部署：Docker / Docker Compose

## 目录结构

```
├── backend/            # FastAPI 后端
│   ├── app/
│   │   ├── api/        # 路由（webhook 回调 + 统一入口 API）
│   │   ├── connectors/ # 平台连接器（飞书/微信/钉钉，消息格式统一转换）
│   │   ├── core/       # 配置、数据库
│   │   ├── models/     # 数据模型
│   │   ├── schemas/    # 统一消息格式定义
│   │   └── services/   # 业务逻辑（闭环处理）
│   └── requirements.txt
├── frontend/           # Vue 3 统一入口
├── deploy/             # docker-compose 编排
└── docs/               # 设计文档
```

## 快速开始

### 1. 配置密钥

```bash
cp backend/.env.example backend/.env
# 编辑 backend/.env，填入飞书、微信测试号的 AppID/Secret 等
```

### 2. 启动数据库 + 后端

```bash
cd deploy
docker compose up -d
```

### 3. 启动前端

```bash
cd frontend
npm install
npm run dev
```

访问 http://localhost:5173

## 回调地址

- 飞书：`http://<你的公网地址>/api/webhook/feishu`
- 微信：`http://<你的公网地址>/api/webhook/wechat`

> 本地开发需内网穿透（如 ngrok / frp）让平台回调可达。
