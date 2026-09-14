# AGENTS.md

本文件是给 AI 编码助手看的项目交接说明。**开始任何改动前请先完整读一遍。**

---

## 一、这是什么项目

一个**个人自用**的代理节点控制面：在云服务器上开机、自动安装后端程序、把节点挂进
Xiaov2board 面板，并在节点被封锁或流量超限时自动自愈。

- **单管理员部署**，不是多租户 SaaS。全局唯一的面板配置（`Xiaov2boardConfig` id 固定为 1）
  是有意设计，不要改成按用户隔离。
- **Xiaov2board 面板是未经修改的上游项目**，本仓库只通过它现有的管理端 HTTP API 与之通信
  （`backend/app/services/xiaov2board.py`）。**永远不要提议 fork 或修改面板源码**，新能力一律
  做在本仓库里。
- 面板这一侧是 wyx2685 的 v2board 分支 + `wyx2685/v2node` agent。
- 计划改名为 **NodeKeeper**（尚未执行）。

---

### 实际在用的协议

用户**只用这三种直连协议**：`vless`（REALITY）、`hysteria2`、`anytls`。

代码对其余协议（shadowsocks / vmess / trojan / tuic）的支持保留着，不必删，但
**做改动、写测试、排查问题时优先保证上面这三种**。用户已明确表示不再使用 Shadowsocks。

⚠️ `hysteria2` 是 UDP/QUIC，现有的 TCP 探测对它无效，自愈有专门的保护逻辑，改动前先看清楚。

**证书需求**：`vless` 用 REALITY（`tls=2`）**不需要证书**；`hysteria2` 和 `anytls` 需要，
在节点的 `tls_settings.cert_mode` 里三选一：

| 模式 | 前提 | 说明 |
|---|---|---|
| `self` | 无 | v2node 源码确认支持：证书不存在时自动生成自签证书，不走 ACME，**不需要域名解析也不占用 80 端口**，但也**不会启动自动续期任务**。客户端需开启 `allowInsecure` |
| `http` | 域名已解析到该机 + 80 端口空闲 | HTTP-01 签发，自动续期 |
| `dns` | 面板里配好 DNS provider 凭证 | DNS-01 签发，不占 80 端口，自动续期 |

### 术语对照

用户的习惯用词和代码/面板里的字段不完全一致，理解偏了会白做功：

| 用户说 | 实际指 |
|---|---|
| SSR | 曾用来指面板下拉里的 **Shadowsocks**（不是 ShadowsocksR 分支协议）。现已明确不再使用该协议 |
| 换机 | 把节点整体迁到一台新开的同规格服务器，老机只停不删 |
| 自愈 | `ip_monitor.py` 的探测 + 自动换 IP / 入口切换那一整套 |
| 直连 / 中转 | 直连＝客户端直接连这台云服务器；中转＝前面还有一层转发机（**中转不在本仓库范围内**） |
| 面板 | Xiaov2board，不是本项目自己的管理界面 |

遇到不确定的用词，**先问清楚再动手**。

---

## 二、工作方式

1. **一次只做一个任务。** 任务描述里要求什么就做什么，**不要顺带实现其它阶段的功能**，
   哪怕你觉得很简单、很相关。此前发生过一次交代一个任务、结果一口气做了三个的情况。
2. **不要 push，不要合并到 main。** 工作分支是 `codex/performance-stability-regions`，
   提交留在本地。
3. 完成后按任务要求汇报：改动文件列表、测试结果、以及任务里点名要的验证结论。
4. 不确定的事**先问再做**，尤其是涉及删除资源、改动既有行为、或本文件第三节列出的任何一条。

---

## 三、绝对不要做的事

以下每一条都是已经做过的决策，**不要"顺手改进"它们**。括号里是改错的实际后果。

### 自愈与检测

- **双信号检测是故意非对称的，不要改成对称。**
  - TCP 探测失败 **+ 面板心跳仍在线** → 换 IP。这是 IP 被单向封锁的特征：机器活着、能主动
    向面板心跳（出站），但客户端入站连不上。
  - TCP 探测失败 **+ 面板心跳也离线** → **只告警，不换 IP**。两个信号都挂说明服务本身死了，
    换 IP 治不好，还会白白消耗每日换 IP 额度、把真实故障伪装成"已修复"。
  - ⚠️ **这条已经被"修正"成对称过一次**（见 2026-09-13 附近的 git 历史），后果是封锁场景下
    自愈被静默关闭——因为只有客户端端口被封时，面板几乎总是报节点在线。

- **dnsmgr 只是执行器，绝不是第二个决策者。** 决策权只属于 `ip_monitor.py`。不要启用
  dnsmgr 自带的故障切换功能去管同一批记录（两套系统会抢着"修复"同一条记录，而且
  dnsmgr 的健康检查是简单阈值，没有面板心跳交叉验证）。

- **入口池只覆盖直连节点，不覆盖中转。** 中转/转发由外部平台负责（用户在用 pass、ny 面板、
  ForwardX 等多个），怎么纳入还没想清楚，**本仓库当前不做任何转发相关的对接**。

### 面板交互

- **永远不要写 `server_port`。** v2board 的节点有两个端口字段：`port` 是客户端连接端口，
  `server_port` 是后端本地监听端口，由 node agent 自己读取。入口切换只改 `host` + `port`。
  现有的 `sync_node_ip` 会把读回的节点整体回写但排除一个denylist，`server_port` 靠这个机制
  保持原值，**不要把它加进任何写入路径**。

- **只用 `v2node` 统一表，不要碰遗留的分协议表。** 面板里同时存在 `ServerVmess`/
  `ServerShadowsocks`/`ServerTrojan`/`ServerVless`/`ServerTuic`/`ServerHysteria`/`ServerAnytls`
  七张老表，和统一的 `v2node` 表。本仓库一律只对 `v2node` 操作。

- **从模板创建节点不要用面板的 `copy` 接口。** 它只返回 `{"data": true}`，拿不到新节点的 id，
  事后无法定位。正确做法见 `create_node_from_template`：读模板字段、去掉 id、覆盖
  name/host/port、剥掉 `template` 标签，然后走 `create_node`。

- **REALITY 的伪装字段在 `tls_settings` 里，注意是单数 `server_name`。** 已对四个真实
  REALITY 节点验证：面板实际使用 `tls_settings.dest` 和 `tls_settings.server_name`，
  **没有任何节点返回复数的 `server_names`**（v2node 源码虽然两者都兼容，但当前面板数据用单数）。
  写入时必须用 `**tls_settings` 展开保留其余字段，否则会抹掉 REALITY 密钥等配置。

- **一台实例只绑一个节点。** `InstanceSetting.xiaov2board_node_id` / `xiaov2board_node_type`
  是单值字段，这是确认过的真实用法，不要重构成一对多。

- 模板的定义：`tags` 包含 `template` 且 `show=0` 的 v2node 行，由用户手工创建。没有独立的
  模板表，不要新建。

### 伪装配置

- **不要在代码里内置任何具体的 `dest` / `serverNames` 域名。** 选哪个域名伪装是有实际后果的
  判断，由用户人工决定。程序只能提供判断标准和校验，**不能生成候选域名**。
- REALITY（`tls=2`）和后量子加密的密钥由**面板自己生成**，本仓库不需要也不应该生成或存储
  任何密钥材料，只需要传标志位。

### 破坏性操作

- **永远不要自动删除或停止任何云服务器。** 节点迁移只做解绑，一键换机只做停机。
  **删除永远是人工动作。**
- **不要修改仓库目录名 `/root/aws-lightsail`。** docker compose 的项目名来自目录名，
  volume 名 `aws-lightsail_ls_data` 由此推导。改了目录名会挂载一个全新的空卷，
  看起来就像所有数据（AWS 凭证、面板密码、全部实例设置）凭空消失。
  对外叫什么名字和目录名无关，改名只需改界面文案和 README。
- 部署时**不要**给 `docker compose down` 加 `-v`，不要删除 volume。

### 密钥

- AWS 凭证、面板密码、dnsmgr apikey、实例登录密码都用 `backend/app/security.py` 的
  Fernet（`encrypt_secret` / `decrypt_secret`）加密存储。
- **明文密钥绝不能出现在日志、`OperationLog` 或异常信息里。**
- `ENCRYPTION_KEY` 丢失等于全部凭证报废，没有任何找回手段。

---

## 四、架构速查

| 关注点 | 位置 |
|---|---|
| IP 自愈 / 探测 / 自动换 IP | `backend/app/services/ip_monitor.py` |
| 面板 API 适配器（登录、节点 CRUD、同步、模板） | `backend/app/services/xiaov2board.py` |
| AWS Lightsail 封装 + 开机脚本生成 | `backend/app/services/lightsail.py` |
| dnsmgr 签名 API 客户端（仅作执行器） | `backend/app/services/dnsmgr.py` |
| 实例路由：创建 / 删除 / 换 IP / 迁移 / 换机 / 设置 | `backend/app/routers/instances.py` |
| 面板与 dnsmgr 配置、节点列表 | `backend/app/routers/integrations.py` |
| 入口池 CRUD 与探活 | `backend/app/routers/entries.py`、`services/entry_points.py` |
| 操作日志查询 | `backend/app/routers/logs.py` |
| 流量采集、超限预警、自动关机、定时任务注册 | `backend/app/services/collector.py` |
| 外发通知（Telegram / Bark / webhook） | `backend/app/services/notifications.py` |
| 数据模型 + 启动时自动加列 | `backend/app/models.py`、`database.py` |

**前端**：`frontend/src/pages/` 下按页面组织；共享的状态映射放 `frontend/src/utils/`
（`status.ts` 状态徽标、`operationLogs.ts` 动作中文名、`nodePresets.ts` 节点预设），
新增同类映射请沿用这个位置和写法。

**数据库**：SQLite，位于 docker volume `aws-lightsail_ls_data` 的 `/data/app.db`。
**加字段不写迁移脚本**，在 `database.py` 用现有的 `_add_column_if_missing(...)` 追加一行，
启动时自动执行。

---

## 五、开发与验证

### 跑测试

本机没有装 pytest，测试是 `unittest` 风格，在 backend 容器里跑（容器已有全部依赖）：

```bash
docker run --rm -v /root/aws-lightsail/backend:/src -w /src \
  -e PYTHONPATH=/src \
  -e ENCRYPTION_KEY=dGVzdC1rZXktZm9yLXVuaXQtdGVzdHMtMzJieXRlcw== \
  aws-lightsail-backend python -m unittest discover -s tests
```

新功能必须补测试，放在 `backend/tests/` 下，沿用现有文件的风格。

### 前端构建

```bash
cd frontend && npm run build     # 必须无 TypeScript 报错
```

### 部署（代码改动不会自动生效）

前后端代码都是**构建进镜像**的：前端是多阶段构建把 `npm run build` 产物烤进 nginx 镜像，
后端是 `COPY app ./app`，都没有挂载源码、也没开 reload。所以改完代码**必须重新构建**，
只刷新浏览器看不到任何变化。

```bash
cd /root/aws-lightsail
docker compose build && docker compose up -d
```

验证：`docker compose ps` 两个容器 Up 且 backend 为 healthy；
`curl -s localhost:8080/api/health` 正常。构建失败时保留现有容器继续运行，不要强行停掉。

nginx 已给 `index.html` 设了 `Cache-Control: no-cache`，assets 是带 hash 的文件名，
所以重建后普通刷新即可，不需要硬刷新。

---

## 六、当前状态

**已完成并上线**：入口池与秒切 · v2node 节点 CRUD · 节点模板与开机自动部署（REALITY 直连
三档 + Nginx 掩护档）· dnsmgr 集成 · BBR 与 TCP 调优开关 · 流量核对 · 节点迁移与接管 ·
流量超限预警 · 节点预设与伪装引导 · 实例登录密码留存 · 一键换机与失败回滚 · 操作日志与
监控历史。

**工作分支**：`codex/performance-stability-regions`，最新提交 `9817188`，已部署，工作区干净。

**队列**（由用户按顺序下发，不要自行提前做后面的）：

1. 多协议自动部署 —— 现在只支持 vless + REALITY + 443，根源是 `lightsail.py` 里
   `_v2node_agent_user_data` 的健康检查写死了 `ss -ltn ... :443`（端口固定且只查 TCP）。
   需按节点实际 `server_port` 与协议判断，UDP 协议（hysteria2 / tuic）改用 `ss -lun`，
   证书模式做成可选（REALITY 与无 TLS 组合不需要证书）。
2. SNI 库 —— 用户维护的伪装域名库，一个 SNI 只绑一个节点，可自动校验 TLS1.3 / HTTP/2 /
   是否跳转站；**"大陆是否可访问"本机测不出来**，只能接第三方探测或手动标记，
   不要把未验证显示成合格。
3. 一致性巡检 —— 自动比对面板 host、实例真实 IP、DNS 记录、面板心跳与本地探测是否一致。
4. 改名 NodeKeeper（只改界面文案与 README，**不改目录名**）。
5. 后端程序可插拔 —— 当前 agent 安装脚本写死了 v2node，要支持 soga / heki 等需改成配置驱动。
6. 备份自动化与恢复演练 —— `ops/backup.sh` 目前是手工脚本，没有定时也没验证过恢复。

**待用户决策，不要自行开工**：探测升级为协议级握手（现在只是裸 TCP connect，
证明不了代理协议真的可用，但判定口径需用户确定）；转发/中转节点如何纳入；多云
（阿里云/腾讯云/GCP/Azure）抽象层——**明确建议等真正接入第二家云时再做**，
现在只有 AWS 一个样本，提前抽象几乎必错。
