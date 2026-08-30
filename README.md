# New API 数据看板 ♡

一个简洁美观的 New API 数据统计看板，支持用户认证、使用日志、模型统计等功能。

## 功能特性

- 📊 总览统计（调用次数、Token 用量、花费）
- 📈 时间趋势图表（按小时/天）
- 🕒 小时粒度图表修正时区偏移，单模型筛选显示完整小时序列
- 🏷️ 按模型统计
- 👤 按用户统计
- 🎫 按令牌筛选（令牌名称下拉框 + 日志表令牌列）
- 🔍 渠道筛选 + 可搜索下拉组件（模型/用户/令牌/渠道下拉点击展开变搜索框，实时过滤选项）
- 📋 详细使用日志（含报错记录、IP 地址显示，渠道数字 ID 下方显示备注名/渠道名）
- 🔐 用户认证（复用 New API 用户系统）
- 🎨 粉色主题 UI

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置

复制 `.env.example` 为 `.env` 并编辑：

```bash
cp .env.example .env
```

| 环境变量 | 默认值 | 说明 |
|---------|--------|------|
| `DASHBOARD_DB_PATH` | `/root/new-api/data/one-api.db` | New API 数据库路径 |
| `DASHBOARD_PORT` | `6650` | 看板服务端口 |
| `DASHBOARD_API_BASE` | `http://localhost:6600` | New API 服务地址 |

### 3. 启动

```bash
python server.py
```

访问 `http://localhost:6650` 即可。

## 测试

项目提供了测试数据生成脚本，可以快速体验看板功能：

```bash
# 生成测试数据库（含 4 个用户、500 条日志）
python test_data.py

# 用测试数据启动看板（指定端口）
DASHBOARD_PORT=6660 DASHBOARD_DB_PATH=./data/one-api.db python server.py
```

测试账号：

| 用户名 | 密码 | 角色 |
|--------|------|------|
| `admin` | `admin123` | 管理员（可看所有用户数据） |
| `testuser` | `test123` | 普通用户（只能看自己数据） |
| `alice` | `alice123` | 普通用户 |
| `bob` | `bob123` | 普通用户 |

## 配合 systemd 使用

```ini
[Unit]
Description=New API Dashboard v2
After=network.target

[Service]
WorkingDirectory=/root/new-api-dashboard-v2
ExecStart=/usr/bin/python3 server.py
Environment=DASHBOARD_DB_PATH=/root/new-api/data/one-api.db
Environment=DASHBOARD_PORT=6650
Environment=DASHBOARD_API_BASE=http://localhost:6600
Restart=always

[Install]
WantedBy=multi-user.target
```

## IP 地址显示

看板会在日志的「用户」列下方显示请求来源 IP。

需要用户在 New API 个人设置 → 其他设置 → 隐私设置中开启「记录 IP」。

管理员可通过数据库批量开启：

```sql
-- 为所有用户开启 IP 记录
UPDATE users SET setting = json_set(
  COALESCE(setting, '{}'),
  '$.record_ip_log', json('true')
) WHERE deleted_at IS NULL;
```

## 项目结构

```
├── server.py          # 后端服务
├── index.html         # 主页面
├── login.html         # 登录页面
├── test_data.py       # 测试数据生成脚本
├── icon.jpg           # 图标
├── .env.example       # 环境变量示例
├── requirements.txt   # Python 依赖
├── LICENSE            # MIT 许可证
└── README.md          # 项目说明
```

## 技术栈

- Python 3 + http.server（零框架依赖）
- SQLite（直接读取 New API 数据库）
- Chart.js（图表渲染）
- bcrypt（密码验证）

## 更新记录

- 2026-08-30：新增渠道筛选（图表/统计/日志联动），模型/用户/令牌/渠道下拉改为可搜索下拉组件（点击展开变搜索框，实时过滤选项）。
- 2026-07-09：日志列表纳入 type=5 报错记录，并将时间显示精确到秒。
- 2026-07-09：日志渠道列改为显示数字渠道 ID，并在下方补充 channels.remark 备注名，备注为空时回退显示渠道名。
- 2026-07-07：修复小时粒度趋势图在单模型筛选时出现 23 时 / 00 时偏移的问题。

## 许可

[MIT](LICENSE)
