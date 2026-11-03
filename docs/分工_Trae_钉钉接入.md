# 你的任务：钉钉平台接入（给 Trae）

> 你只负责这一个任务，**不要做任何其他任务**（不写文档、不改前端、不碰部署脚本、不动 AI 辅助回复）。
> 完成日期：2026-11-03 之后，请在产出文件顶部标注「完成人：Trae + 日期」。
> 本文档由 WorkBuddy 于 2026-11-03 基于全部真实代码核实后补全，所有代码锚点均与当前工作区一致。

---

## 0. 项目背景（必读，防止幻觉）

项目：赛题 A「多平台连接器与统一消息管理系统」（MessageHub），统一接入飞书、微信等平台，形成「接收 → 统一展示 → 处理 → 发送反馈」闭环。

技术栈：后端 FastAPI + Python，前端 Vue3，数据库 PostgreSQL，部署 Docker Compose。

代码仓库：`https://gitee.com/chenjiaxing061211/message-hub`
本地路径：`C:/Users/28559/Desktop/智创比赛`

### 已经完成、你不得重做的东西

- 飞书接入（长连接接收 + 发送）—— 已完成
- 微信接入（Webhook 接收 + 客服消息发送）—— 已完成
- 统一格式转换（UnifiedMessage）—— 已完成
- 前端「信号枢纽」控制台、WebSocket 实时推送、AI 辅助回复（DeepSeek）—— 均已完成

你的任务只有一件事：**新增钉钉接入，凑齐三平台拿 +3 分附加分**。

### ⚠️ Git 状态警告（必读）

本地工作区包含**未提交的最新改动**（AI 辅助回复等功能，晚于远端最新 commit `6209096`）。你：
- **以工作区文件为准**，先 Read 再动手；
- **禁止执行** `git pull` / `git checkout` / `git reset` / `git stash` 等任何会覆盖工作区的命令；
- **禁止执行** `git commit` / `git push`（由用户统一提交）。

---

## 1. 必读的真实代码结构（先 Read 再动手，禁止凭空想象）

| 文件 | 作用 |
|---|---|
| `backend/app/connectors/base.py` | 连接器基类 `BaseConnector`，抽象方法 `parse_inbound` / `send_message`，可选覆写 `verify_callback` |
| `backend/app/connectors/feishu.py` | 飞书连接器（**最接近的参考样板**，同为「企业内部应用机器人」模式：事件回调接收 + OpenAPI 发送） |
| `backend/app/connectors/wechat.py` | 微信连接器（参考：XML 解析 + 客服消息发送 + `build_passive_reply`） |
| `backend/app/connectors/__init__.py` | 连接器注册表 `_CONNECTORS`，新平台需在此注册 |
| `backend/app/schemas/message.py` | `UnifiedMessage`、`Platform`、`MessageType` 枚举 |
| `backend/app/api/routes.py` | 所有 HTTP 路由（`/webhook/feishu`、`/webhook/wechat` 写法在这里） |
| `backend/app/services/message_service.py` | 消息收发核心逻辑（`receive_message` / `reply_message`） |
| `backend/app/core/config.py` | 配置类 `settings`（钉钉变量已存在） |
| `docker-compose.yml` | 四服务编排（db / backend / feishu-listener / frontend） |

### 关键事实（已逐行核实，不要臆造不同版本）

1. `Platform` 枚举**已包含** `DINGTALK = "dingtalk"`（`schemas/message.py`），**不要新增枚举值**，直接用。
2. `MessageType` 枚举**已包含** `TEXT / IMAGE / FILE / TODO`，可直接映射。
3. `config.py` 的 `settings` **已有** `DINGTALK_APP_KEY: str = ""` 与 `DINGTALK_APP_SECRET: str = ""`，代码里直接 `settings.DINGTALK_APP_KEY` 即可；`docker-compose.yml` 的 backend 服务**已预留**透传：
   ```yaml
   DINGTALK_APP_KEY: ${DINGTALK_APP_KEY}
   DINGTALK_APP_SECRET: ${DINGTALK_APP_SECRET}
   ```
4. 基类契约（`base.py` 真实签名）：
   ```python
   class BaseConnector(ABC):
       platform: str = ""
       @abstractmethod
       def parse_inbound(self, raw: dict) -> UnifiedMessage: ...   # 同步
       @abstractmethod
       async def send_message(self, message: UnifiedMessage) -> dict: ...  # 异步
       def verify_callback(self, raw: dict) -> bool:   # 可选覆写，默认返回 True
   ```
5. 注册表（`__init__.py` 真实代码）：往 `_CONNECTORS` 字典加一行，并在顶部 import：
   ```python
   _CONNECTORS = {
       FeishuConnector.platform: FeishuConnector(),
       WechatConnector.platform: WechatConnector(),
       DingtalkConnector.platform: DingtalkConnector(),   # ← 你加这行
   }
   ```
6. **回复闭环零改动（重要架构事实）**：`message_service.reply_message()` 回复时按原消息平台调 `get_connector(msg.platform).send_message(...)`，成功后自动把原消息标记 `replied`。也就是说，**你只要完成「接收」和「发送」两端并注册，回复闭环自动打通，不需要改 message_service、routes 的 reply 端点、前端任何代码**。
7. 接收侧入库与实时推送的标准套路（照抄飞书回调路由）：`conn.verify_callback(payload)` → `conn.parse_inbound(payload)` → `message_service.receive_message(db, msg)` → `manager.broadcast("new_message", {"platform": msg.platform.value})`。
8. 数据库唯一性约束：`Message` 表按 `platform + platform_message_id` 判断重复入库由 `receive_message` 直接插入（无去重逻辑），钉钉重复推送事件时可能产生重复记录，属已知现状，**不要为此修改 message_service**（如需去重，在 `parse_inbound` 层面保证 `platform_message_id` 正确即可，或在你的接入说明里注明）。

### UnifiedMessage 字段契约（发送闭环的依赖关系，务必存对）

`reply_message` 会把原消息的 `platform_conversation_id` 与 `sender_id` **原样传回**你的 `send_message`。因此：

| UnifiedMessage 字段 | 接收时（parse_inbound）应填什么 | 发送时（send_message）如何用 |
|---|---|---|
| `platform_message_id` | 钉钉回调里的消息 ID（字段名待你核实） | 不使用 |
| `platform_conversation_id` | 会话标识（单聊建议存**发送者的 userId/openId**，群聊存 conversationId —— 以核实结果为准，并保证用它就能把消息发回去） | 作为发送目标 |
| `sender_id` | 发送者 userId/openId（字段名待核实） | 可作为兜底目标 |
| `sender_name` | 若回调带昵称就填，不带留空（前端会自动降级显示友好名称，无需担心为空） | 不使用 |
| `type` | text → `MessageType.TEXT`，图片/文件同理 | 不使用 |
| `content` | 消息文本内容 | 作为发送文本 |
| `raw` | 原始回调 dict 整个塞进去（可追溯） | 不使用 |

---

## 2. 技术方案决策（已替你分析好，不要重新发明）

钉钉机器人有两种接入方式，**必须选「企业内部应用机器人」**，二选一后把选择写进代码注释：

| 方式 | 接收消息 | 发送消息 | 结论 |
|---|---|---|---|
| 自定义机器人（Webhook） | ❌ 无回调接收能力（只能往群里发） | ✅ 往固定群 webhook POST | **不可行**：收不了消息，凑不齐「接收→回复」闭环，无法拿附加分 |
| 企业内部应用机器人（事件订阅 + 机器人消息发送 API） | ✅ HTTP 回调（事件订阅），消息以 JSON POST 到我们服务 | ✅ 服务端 API 发送 | ✅ **采用** |

选择该方案的理由与现状契合度：

- 和飞书连接器是同构模式（事件回调接收 + token 换取 + API 发送），参考样板最接近；
- `.env` / `config.py` / `docker-compose.yml` 预留的正是 `DINGTALK_APP_KEY` / `DINGTALK_APP_SECRET`（企业内部应用的凭据），无需改部署编排；
- 服务器是公网可访问的 `http://47.120.71.87`（80 端口，nginx 反代 `/api`），回调地址可填 `http://47.120.71.87/api/webhook/dingtalk`。

### 数据流（目标状态）

```
用户在钉钉 @机器人 发消息
   ↓ 钉钉开放平台 事件订阅（HTTP 回调）
POST /api/webhook/dingtalk   →  verify_callback（加签校验）
                             →  parse_inbound → UnifiedMessage
                             →  receive_message 入库（platform=dingtalk）
                             →  manager.broadcast("new_message", ...)
                             →  钉钉要求 200 响应（响应体格式以官方文档核实为准）
   ↓
前端信号枢纽（钉钉 Tab 出现消息，AI 建议可用）
   ↓ 用户统一入口回复
reply_message → get_connector("dingtalk") → send_message → 钉钉服务端 API → 用户钉钉收到
```

---

## 3. 你要做的事（具体步骤）

### 步骤 1：新建 `backend/app/connectors/dingtalk.py`

实现 `DingtalkConnector(BaseConnector)`。骨架如下（**所有标 TODO 的点必须查钉钉开放平台官方文档核实后再实现**）：

```python
"""钉钉连接器：企业内部应用机器人（事件订阅接收 + 服务端 API 发送）。

接入方式：企业内部应用机器人（已评估：自定义机器人无接收能力，不可用）。
文档：https://open.dingtalk.com（机器人开发 / 服务端 API 栏目，以官方最新文档为准）
需要用户在钉钉开放平台配置：应用凭证、事件订阅回调地址、消息接收模式。
"""
import httpx

from app.core.config import settings
from app.connectors.base import BaseConnector
from app.schemas.message import UnifiedMessage, Platform, MessageType, MessageDirection


class DingtalkConnector(BaseConnector):
    platform = Platform.DINGTALK.value

    def verify_callback(self, raw: dict) -> bool:
        # TODO: 钉钉回调加签校验（timestamp + sign，HMAC-SHA256，密钥为应用加签密钥）。
        #  签名串构造与编码方式必须以官方文档为准；密钥若需新增配置，见步骤 4。
        return True  # 实现校验前不得直接放行上线，完成 TODO 后删除本行

    def parse_inbound(self, raw: dict) -> UnifiedMessage:
        # TODO: 核实钉钉事件订阅回调 JSON 的实际字段名（消息 ID / 会话 ID /
        #  发送者 userId / 消息类型 / 文本内容的取值路径），再完成映射。
        raise NotImplementedError("字段名待核实")

    async def send_message(self, message: UnifiedMessage) -> dict:
        # TODO: 核实企业内部机器人发送消息的服务端 API 地址、鉴权方式
        #  （access_token 获取接口）、请求体格式后实现。
        raise NotImplementedError("API 待核实")
```

实现要求：

- token 获取与缓存参考 `feishu.py` 的 `_get_tenant_access_token` 写法（注释里已说明生产应加缓存，允许你先按同样方式实现，或加一个模块级简单缓存）；
- `send_message` 返回钉钉 API 的 JSON 响应（`reply_message` 依赖「抛异常 = 失败 / 不抛 = 成功」的语义，HTTP 非 2xx 或业务错误码时 `raise RuntimeError(...)`，参考 `wechat.py` 的处理风格）；
- 不要引入新依赖，只用 `httpx` + 标准库。

### 步骤 2：注册连接器（`connectors/__init__.py`）

按第 1 节第 5 条的真实代码片段添加一行 + import。**只加这两处，不改函数 `get_connector`**。

### 步骤 3：新增回调路由（`api/routes.py`）

在「微信回调」之后新增一段，模式照抄飞书路由：

```python
# ============ 钉钉回调 ============
@router.post("/webhook/dingtalk")
async def dingtalk_webhook(payload: dict, db: Session = Depends(get_db)):
    """钉钉企业内部应用机器人事件回调入口。"""
    conn = get_connector("dingtalk")
    if not conn.verify_callback(payload):
        return Response(status_code=401)
    msg = conn.parse_inbound(payload)
    message_service.receive_message(db, msg)
    manager.broadcast("new_message", {"platform": msg.platform.value})
    # TODO: 钉钉回调要求的响应体格式以官方文档核实为准（有的模式要求回显特定 JSON/加密包）
    return {"code": 0}
```

注意：钉钉事件订阅**首次配置时的 URL 校验**（类似飞书 `url_verification` / 微信 GET echostr）如何响应，**必须查官方文档**后补充处理，写在该路由开头。

### 步骤 4：配置变量（`core/config.py` + 提醒用户）

- `DINGTALK_APP_KEY` / `DINGTALK_APP_SECRET` 已存在，直接用；
- 若加签校验需要独立的加签密钥（如 `DINGTALK_APP_SECRET` 与「消息加签密钥」不是同一个值），在 `config.py` **新增** `DINGTALK_XXX: str = ""` 变量，并在 `docker-compose.yml` 的 backend 服务 `environment:` 里同样追加一行透传（`${DINGTALK_XXX}`），命名与 `.env` 保持一致。这是你允许触碰的部署文件改动范围。

### 步骤 5：写 `docs/钉钉接入说明.md`（用户操作手册）

必须包含（全部基于你核实过的官方文档，不要写凭空步骤）：

1. 钉钉开放平台创建「企业内部应用 → 机器人」的完整步骤（点击路径 + 需要开通的权限/能力清单）；
2. 事件订阅回调地址填什么（`http://47.120.71.87/api/webhook/dingtalk`）以及首次 URL 校验如何通过；
3. 消息接收模式如何选（对应你 `verify_callback` / 回调响应的实现）；
4. `.env` 需要填哪些变量（变量名与 config.py 一一对应）；
5. 服务器更新部署命令：`cd /root/message-hub && git pull && docker compose up -d --build backend`；
6. 验证步骤（对应第 6 节验收标准）。

---

## 4. 防幻觉红线（必须遵守）

- **钉钉的消息字段名、回调响应格式、URL 校验流程、签名算法、API 地址、鉴权方式，必须以钉钉开放平台官方文档为准**（入口：https://open.dingtalk.com ，机器人开发 / 服务端 API 栏目）。拿不准就在代码里写 `TODO: 字段名待核实` 注释，**绝不编造一个看起来合理但错的字段名**。
- **不要改动**：`feishu.py`、`wechat.py`、`base.py`、`schemas/message.py`、`message_service.py`、`ai_reply.py`、`core/config.py` 中钉钉以外的任何配置、前端任何文件。这些已被验证可用。
- **不要执行** 会覆盖工作区的 git 命令（见第 0 节警告）。
- **不要重构**现有代码来「顺便优化」—— 只做钉钉接入这一件事。
- 完成后在 `dingtalk.py` 和 `docs/钉钉接入说明.md` 顶部标注「完成人：Trae + 日期」。

---

## 5. 输出（交付物）

| 文件 | 操作 | 说明 |
|---|---|---|
| `backend/app/connectors/dingtalk.py` | 新增 | 钉钉连接器（含接入方式注释） |
| `backend/app/connectors/__init__.py` | 修改 | 注册表加一行 + import |
| `backend/app/api/routes.py` | 修改 | 新增 `/webhook/dingtalk` 端点（含 URL 校验处理） |
| `backend/app/core/config.py` | 修改（按需） | 仅在加签需要独立密钥时新增变量 |
| `docker-compose.yml` | 修改（按需） | 仅同步上面新增的环境变量透传 |
| `docs/钉钉接入说明.md` | 新增 | 用户配置操作手册 |

---

## 6. 验收标准（用户可执行检查）

1. **导入检查**：`python -c "import sys; sys.path.insert(0, 'backend'); from app.connectors.dingtalk import DingtalkConnector"` 不报错，且代码中无未实现的 `NotImplementedError`（TODO 全部完成）。
2. **路由生效**：启动后 `curl -X POST http://47.120.71.87/api/webhook/dingtalk -H "Content-Type: application/json" -d '{}'` 返回 401（签名校验拒绝）或按官方文档的校验失败响应，**不能 500**。
3. **接收闭环**：钉钉后台配置完成后，在钉钉里给机器人发消息，数据库 `messages` 表出现 `platform=dingtalk` 记录，前端「消息中心」钉钉 Tab 出现该消息。
4. **回复闭环**：在统一入口回复该钉钉消息，钉钉端能收到回复，消息状态变为「已回复」，信号链路图钉钉节点亮起。
5. **无回归**：飞书、微信原有收发不受影响（你没改它们的代码，但跑一遍确认）。

---

## 7. 提醒

- 你只改「钉钉相关」文件 + 注册表 + 路由。其他 AI 在同时改文档和部署脚本，但**不会碰后端 `connectors/` 和 `routes.py`**，所以你可以放心改这几个文件（`docker-compose.yml` 与 WorkBuddy 的 T4 有弱冲突，你只允许在「新增钉钉环境变量透传」时碰它，其他情况不碰）。
- 不确定的东西宁可留 TODO + 在接入说明里注明「待核实」，也不要编造 —— 编造一个错的字段名，浪费的是用户整晚排查时间。
