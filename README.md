# NodeKeeper

> 原名「AWS Lightsail 管理平台」。仓库目录、Docker 镜像与数据卷仍沿用 `aws-lightsail`，改名只涉及界面与文档。

通过 Docker 部署、面向个人运维的代理节点控制台：在 AWS Lightsail 上开机、自动部署后端程序、
把节点挂进 XiaoV2board 面板，并在节点被封锁或流量超限时自动自愈。

## 功能

- 多用户登录（默认管理员可创建其他用户）
- **每用户可绑定多组 AWS Access Key**（加密存储，可设默认、按凭证筛选实例）
- 自动扫描各区域已有 Lightsail 实例（可跨多组 Key 汇总）
- 开通实例：地区 / 套餐 / 系统镜像（Ubuntu、Debian、Windows 等）/ 名称 / **自定义密码** / **默认开放全部防火墙端口** / 自动静态 IP / 选择凭证
- 开机、关机、重启
- **一键换 IP**（分配新静态 IP → 解绑旧 IP → 绑定新 IP → 释放旧 IP）
- **删除实例并释放关联静态 IP**（避免残留计费）
- 实例流量监控（NetworkIn + NetworkOut）
- 创建实例时注入首次启动脚本，Linux 可选安装为每次开机执行的 systemd 服务
- 管理机 TCP + 面板节点心跳双信号检测、连续失败告警、限频自动更换静态 IP
- 创建实例时可同时绑定现有 XiaoV2board 节点；删除实例时可选择保留、停用或删除节点
- 合并显示 AWS 状态、公网 IP、TCP 探测、面板心跳、节点 Host 与两侧流量差异
- 手动或自动换 IP 后同步节点 Host，失败自动回滚旧 IP
- 通用 Webhook、Telegram、Bark、企业微信事件通知
- SQLite 在线备份、完整性校验与恢复脚本
- 实例月流量限额 + **可选「超限自动关机」勾选**（默认关闭，仅告警）
- **按地区汇总流量**：同区 2 台各 1024 GB → 显示 2048 GB

> 流量数据直接读取 AWS Lightsail `NetworkIn` / `NetworkOut` Metrics，月份按 **UTC 自然月** 统计。Lightsail 套餐额度按入站和出站合计消耗，但超额计费口径更细，最终费用仍以 AWS 账单为准。

## 快速开始

### 1. 准备环境变量

```bash
cd lightsail-manager
cp .env.example .env
```

编辑 `.env`，**务必修改**：

```env
SECRET_KEY=随机长字符串
ENCRYPTION_KEY=用下面命令生成
ADMIN_USERNAME=admin
ADMIN_PASSWORD=请改成强密码
```

生成 `ENCRYPTION_KEY`：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

> 更换 `ENCRYPTION_KEY` 后，已绑定的 AWS Key 将无法解密，需要用户重新绑定。

### 2. 启动

```bash
docker compose up -d --build
```

浏览器打开：http://localhost:8080

默认账号（若用户表为空时自动创建）：

- 用户名：`admin`（或 `.env` 中配置）
- 密码：使用 `.env` 中的 `ADMIN_PASSWORD`，首次启动前必须修改示例值

### 3. 使用流程

1. 使用管理员登录
2. （可选）在「用户管理」创建普通用户
3. 在「AWS 凭证」添加一组或多组 Access Key，并可设默认
4. 在「实例」查看已有机器（可按凭证筛选），或「开通实例」时选择使用哪组 Key
5. 在实例「限额」中设置月流量上限，并**可选勾选「超限自动关机」**
6. 在「流量」页可手动同步当月用量，查看地区汇总与超限告警
7. 在实例详情中配置探测端口；先使用「立即测试」，观察稳定后再开启自动换 IP

### Xiaov2board 联动（可选）

管理员登录后可直接进入左侧「面板联动」，填写面板地址、管理员路径、邮箱和密码，并点击「保存并测试连接」。密码使用 `ENCRYPTION_KEY` 加密保存在数据库中，API 不会返回密码明文。配置成功后，可在实例「监控设置」中选择需要同步的节点。

环境变量仅用于兼容旧部署；没有面板配置记录时才会读取：

如需沿用旧版环境变量，可在服务器本地 `.env` 配置以下内容；仓库中的 `.env.example` 仅提供占位示例：

```env
XIAOV2BOARD_URL=https://panel.example.com
XIAOV2BOARD_ADMIN_PATH=面板后台安全路径
XIAOV2BOARD_EMAIL=管理员邮箱
XIAOV2BOARD_PASSWORD=管理员密码
XIAOV2BOARD_VERIFY_SSL=true
```

管理员可在实例详情中选择 Xiaov2board 节点。手动或自动换 IP 时，平台先保留旧静态 IP，确认新 IP 的 TCP 端口可达后更新节点 `host`，最后释放旧 IP；新 IP 探测或面板同步失败时会尝试恢复旧 IP。

连通性探测从本管理平台所在网络发起，因此应把平台部署在需要验证访问能力的内网出口。系统默认连续失败 3 次才判定异常、自动恢复默认关闭、AWS 静态 IP 在 24 小时内默认最多自动更换 1 次。判断逻辑故意采用非对称双信号：管理机 TCP 连续失败但绑定的 Xiaov2board 节点心跳仍在线，说明客户端入口可能被单向封锁，此时先切换健康入口，入口池耗尽才更换 AWS IP；TCP 与面板心跳都失败则判断服务故障，只告警。

左侧「入口池」可维护任意外部 IP/域名及服务端口、独立探测端口。新增和编辑后立即探活，后台按 IP 监控周期持续刷新健康状态。实例详情的「当前入口」支持从池中选择或手填地址；手填成功的地址会自动保存进入口池。入口切换默认冷却 10 分钟、24 小时最多 12 次，两项都可在实例详情调整，并与 AWS 换 IP 的冷却和次数分别统计。

左侧「探活日志」记录 DNS、TCP、入口增删、入口池耗尽和故障切换事件，可按入口、事件和级别筛选。日志默认保留 72 小时，管理员可直接在该页面修改保留期；`.env` 的 `ENTRY_LOG_RETENTION_HOURS` 只作为数据库尚未保存设置时的默认值。

## 架构

```
Browser → frontend(nginx:8080) → /api 反代 → backend(FastAPI/uvicorn)
                                         → SQLite (/data volume)
                                         → 用户各自的 AWS Lightsail API
```

- 后端单 worker（适配 SQLite）
- 每小时自动采集流量（`COLLECT_INTERVAL_MINUTES`，可用「立即同步」手动触发）
- 实例跨地区扫描默认缓存 60 秒（`INSTANCE_CACHE_TTL_SECONDS`），手动刷新会立即重新扫描

## 本地开发（可选）

### 后端

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
set DATABASE_URL=sqlite:///./dev.db
set SECRET_KEY=dev
set ENCRYPTION_KEY=（Fernet key）
uvicorn app.main:app --reload --port 8000
```

### 前端

```bash
cd frontend
npm install
npm run dev
```

Vite 已将 `/api` 代理到 `http://127.0.0.1:8000`。

## API 概览

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/auth/login` | 登录 |
| GET | `/api/auth/me` | 当前用户 |
| GET/POST | `/api/credentials` | 列出 / 新增 AWS 凭证（可多组） |
| PUT/DELETE | `/api/credentials/{id}` | 更新 / 删除指定凭证 |
| POST | `/api/credentials/{id}/default` | 设为默认凭证 |
| GET | `/api/catalog/regions?credential_id=` | 区域（可指定凭证） |
| GET | `/api/instances?credential_id=` | 跨区实例列表（空=全部凭证） |
| POST | `/api/instances` | 创建（body 可带 credential_id） |
| POST | `/api/instances/{region}/{name}/start\|stop\|reboot\|change-ip?credential_id=` | 生命周期 |
| POST | `/api/instances/{region}/{name}/probe?port=&credential_id=` | 从管理机立即测试 TCP 可达性 |
| PATCH | `/api/instances/{region}/{name}/settings` | 限额、节点绑定、探测与自动换 IP 设置 |
| DELETE | `/api/instances/{region}/{name}?panel_action=` | 删除实例+静态 IP，可联动保留/停用/删除节点 |
| GET | `/api/traffic/summary` | 流量汇总 |
| POST | `/api/traffic/sync` | 手动同步流量（并执行已勾选的超限关机） |
| GET | `/api/integrations/xiaov2board/nodes` | 管理员读取可绑定的面板节点 |
| GET/PUT | `/api/integrations/xiaov2board/config` | 管理员读取 / 保存加密面板配置 |
| POST | `/api/integrations/xiaov2board/test` | 测试连接并读取节点 |
| POST | `/api/integrations/xiaov2board/nodes/{type}/{id}/{action}` | 启用、停用或删除节点 |
| GET/PUT | `/api/integrations/notifications/config` | 管理事件通知配置 |
| POST | `/api/integrations/notifications/test` | 发送测试通知 |

## 安全建议

1. 修改默认管理员密码
2. 使用强随机 `SECRET_KEY` 与 `ENCRYPTION_KEY`
3. 生产环境建议置于反向代理 / HTTPS 之后
4. 为 AWS IAM 用户最小化 Lightsail 权限
5. 不要将 `.env` 提交到公开仓库

## 目录结构

```
lightsail-manager/
├── docker-compose.yml
├── .env.example
├── backend/          # FastAPI + boto3
├── frontend/         # React + Vite + Ant Design
└── ops/              # 备份、恢复与故障处理手册
```

## 许可

仅供授权的账号管理与运维使用。请遵守 AWS 服务条款与当地法律法规。
