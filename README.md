# 购物审批委员会 / Shopping Approval Committee

一个完全本地运行的轻量购物审批 Web 服务，适合家庭、小团队或任何想要让“买买买”变得更理性的场景。

> 所有数据（用户、申请、图片、配置）均保存在本地，默认不上传任何个人隐私信息。

## 功能特性

- **用户登录**：基于 Session Cookie，区分普通成员与管理员
- **发起申请**：商品名、价格、数量、图片、链接、购买理由
- **投票审批**：「批准败家」或「冷静一下」，达到阈值自动流转状态
- **状态流转**：审批中 / 已批准 / 被否决 / 已购买 / 已撤回
- **评论互动**：针对每个申请进行讨论
- **统计榜单**：本月统计、趣味榜单（剁手王/败家指数只统计已批准和已购买的申请）、首页卡片流
- **AI 陪审团**：可选接入 OpenAI-compatible LLM，三位 AI 委员给出参考意见（不影响真实审批结果）
- **AI 审计员**：每笔申请自动打上结构化标签（消费分类 + 必要性 + 关键词），按月聚合消费结构分析
- **AI 月度锐评**：基于评审统计与消费结构，由 AI 生成幽默的月度消费点评
- **Web Push 通知**：支持 PWA，订阅后可在新申请、投票、评论等事件时收到系统通知

## 技术栈

- [FastAPI](https://fastapi.tiangolo.com/) + [Jinja2](https://jinja.palletsprojects.com/) + [Bootstrap 5](https://getbootstrap.com/)
- [SQLAlchemy](https://www.sqlalchemy.org/) + SQLite
- [Pydantic Settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) 管理配置
- 本地文件存储商品图片

## 快速开始

### 环境要求

- Python 3.10+
- （可选）本地 [Ollama](https://ollama.com/) 或任意 OpenAI-compatible LLM 服务

### 1. 安装依赖

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. 创建配置文件

```bash
cp .env.example .env
```

按需编辑 `.env`，例如修改 LLM 地址、API Key、AI 委员模型等。详见下方「配置说明」。

### 3. 创建第一个管理员

```bash
source .venv/bin/activate
python scripts/init_admin.py <用户名> <显示名> <密码>
```

示例：

```bash
python scripts/init_admin.py admin 管理员 your_secure_password
```

### 4. 启动服务

开发模式：

```bash
source .venv/bin/activate
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

生产模式可直接使用 `run.sh`：

```bash
./run.sh
```

访问 http://localhost:8000，用第 3 步创建的管理员账号登录。

## 配置说明

配置优先级：**数据库中的网页配置** > **`.env` 环境变量** > **代码默认值**。

### 基础配置

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `SECRET_KEY` | 随机生成 | 用于加密 Session，生产环境请务必修改 |
| `APP_NAME` | `购物审批委员会` | 应用显示名称 |
| `DEBUG` | `false` | 调试模式 |
| `DATABASE_URL` | `sqlite:///data/app.db` | 数据库地址 |
| `UPLOAD_DIR` | `uploads` | 上传文件目录 |
| `MAX_IMAGE_SIZE` | `10485760` | 单张图片最大体积（字节） |
| `APPROVAL_THRESHOLD` | `1` | 自动批准/否决所需的票数 |

### AI 陪审团

管理员可在「管理后台 → AI 陪审团设置」中动态修改，无需重启服务。

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `AI_BASE_URL` | `http://127.0.0.1:11434/v1` | OpenAI-compatible endpoint |
| `AI_API_KEY` | 空 | 官方 API 需要，本地 Ollama 可留空 |
| `AI_TIMEOUT` | `120` | 单个模型调用超时（秒） |
| `AI_JURY_ENABLED` | `true` | 总开关 |
| `AI_MOCK_MODE` | `false` | 是否返回 Mock 结果，不调用真实模型 |
| `AI_JSON_SCHEMA_MODE` | `true` | `true` 使用 `json_schema`，`false` 使用 `json_object` |
| `AI_JURORS` | 空 | JSON 字符串，覆盖默认三位委员配置 |

默认对接本地 Ollama，模型为 `qwen3:8b`、`gpt-oss:20b`、`gemma3:4b`，可按需替换。

### AI 备用 API（可选）

当主服务（如本地 Ollama）不可用时，陪审团评审、审计打标、月度锐评会自动切换到备用 API：

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `AI_FALLBACK_ENABLED` | `true` | 备用切换总开关 |
| `AI_FALLBACK_BASE_URL` | 空 | 备用 OpenAI-compatible endpoint |
| `AI_FALLBACK_API_KEY` | 空 | 备用 API Key |
| `AI_FALLBACK_MODEL` | 空 | 备用模型名，如 `deepseek-chat` |
| `AI_FALLBACK_TIMEOUT` | `60` | 备用调用超时（秒） |
| `AI_FALLBACK_JSON_SCHEMA_MODE` | `false` | 备用端点的 JSON 约束模式 |

三项关键配置（`BASE_URL`/`API_KEY` 等）任一为空时不会启用备用切换。

### AI 审计员

独立的消费结构分析功能，与陪审团共用 AI 配置：

- **自动打标**：每笔申请创建后由后台任务自动打三个维度的标签
  - 消费分类：数码 / 餐饮 / 服饰 / 家居 / 出行 / 学习 / 娱乐 / 健康 / 其他
  - 必要性：必需 / 可选 / 可提升
  - 关键词：2-4 个短标签
- **审计页 `/ai-audit`**：按月查看消费结构（分类金额占比进度条、必要性分布、高频关键词），金额区分「已审批购买 / 未通过 / 审批中」；同页包含 AI 评审统计与月度锐评
- **补打兜底**：打标失败不会阻塞创建流程，审计页会列出未打标申请并提供「一键补打」
- **月度锐评**：融入标签统计生成月度消费点评，首页仅展示评语，完整内容在审计页；支持指定历史月份重新生成

### Web Push 通知（可选）

```bash
source .venv/bin/activate
python scripts/generate_vapid_keys.py
python scripts/generate_icons.py
```

密钥会写入 `data/` 目录，已被 `.gitignore` 排除，不会被提交。

相关环境变量：

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `VAPID_PRIVATE_KEY_PATH` | `data/vapid_private.pem` | VAPID 私钥路径 |
| `VAPID_PUBLIC_KEY_PATH` | `data/vapid_public.pem` | VAPID 公钥路径 |
| `VAPID_CLAIMS_SUB` | `mailto:admin@example.com` | 订阅者联系方式，部署时请替换 |

## 部署

### 使用 systemd（Linux）

1. 将项目复制到服务器目录，例如 `/opt/shopping-approval`
2. 按「快速开始」完成依赖安装、`.env` 配置和管理员创建
3. 复制并调整服务文件：

```bash
sudo cp shopping-approval.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable shopping-approval
sudo systemctl start shopping-approval
```

`shopping-approval.service` 中的 `User` 和 `WorkingDirectory` 请根据实际服务器环境修改。

### 公网访问

- 必须配置 HTTPS，否则浏览器会拒绝 Push API 订阅
- 建议通过 Nginx/Caddy 反向代理
- 生产环境务必修改 `SECRET_KEY`，并设置强密码

## 目录结构

```text
.
├── app/                        # FastAPI 应用
│   ├── main.py                 # 入口
│   ├── config.py               # 配置定义
│   ├── database.py             # 数据库连接
│   ├── models.py               # SQLAlchemy 模型
│   ├── auth.py                 # 认证逻辑
│   ├── routers/                # 路由
│   ├── services/               # 业务逻辑
│   ├── templates/              # Jinja2 模板
│   └── static/                 # 静态资源
├── data/                       # SQLite 数据库、VAPID 密钥
├── uploads/products/           # 商品图片
├── scripts/                    # 初始化脚本
├── .env.example                # 环境变量模板
├── run.sh                      # 生产启动脚本
├── shopping-approval.service   # systemd 服务示例
└── requirements.txt
```

## 备份与恢复

所有需要持久化的数据都在：

```text
data/app.db
uploads/
```

定期备份这两个目录即可。VAPID 密钥也在 `data/` 内，恢复时请一并保留，否则已订阅客户端会失效。

## 隐私与安全

- 默认设计为局域网或可信网络使用
- 所有图片、数据库、密钥均保存在本地，不会被 Git 跟踪（见 `.gitignore`）
- 请勿将 `.env`、数据库文件或 VAPID 密钥提交到公开仓库
- 生产环境请修改 `SECRET_KEY` 并启用 HTTPS

## 参与贡献

欢迎通过 Issue 和 Pull Request 参与改进。提交前请确保：

1. 不提交任何包含个人配置、密码或密钥的文件
2. 保持代码风格与现有项目一致
3. 在可能的情况下补充测试或更新文档

## 开发致谢

本项目借助 [Kimi](https://kimi.moonshot.cn/) 辅助开发，全程共消耗约 56M token。

## 许可证

本项目采用 [MIT License](LICENSE) 开源。
