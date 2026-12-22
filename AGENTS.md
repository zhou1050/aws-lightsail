# AGENTS.md

## 2026-12-22 分阶段交接

先完整阅读本文件，再读 [进度入口](docs/PROGRESS.md) 和 [决策记录](docs/DECISIONS.md)。按用户指定阶段与 [路线](docs/DEVELOPMENT_ROADMAP.md) 执行。下文单面板、单绑定描述现有生产约束。新资产模型可增量记录多关联，旧写路径仍只认原主绑定。入口、中转、落地角色与多跳路径仅用于资产记录和质量观测。阶段开发、独立复检和生产上线分开，明确指定上线时执行部署条款。文档任务只校验文档和 Git。每轮更新进度。

本文件是给 AI 编码助手看的项目交接说明。**开始任何改动前请先完整读一遍。**

---

## 一、这是什么项目

一个**个人自用**的 AWS Lightsail 机器管家：开机、换机、换 IP、开机密码、按实例独立的开机脚本，
探测绑定节点的 IP 是否被墙并自动更换 IP，换 IP 时联动域名解析。

**范围已在 2026-09-19 收窄：节点参数不在本工具里配置。** 协议、REALITY、证书、SNI 等一律在
Xiaov2board 面板里维护，需要在机器上落地的伪装与配置写进该实例的开机脚本。已删除：v2node
节点 CRUD / 模板 / 预设 / 开机自动部署、入口池与探活日志、SNI 与节点的绑定。**不要把这些加回来**；
本工具对面板只剩「读取节点状态」和「换 IP / 换机时改节点地址（或 dnsmgr 的 A 记录）」。

- **单管理员部署**，不是多租户 SaaS。全局唯一的面板配置（`Xiaov2boardConfig` id 固定为 1）
  是有意设计，不要改成按用户隔离。
- **Xiaov2board 面板是未经修改的上游项目**，本仓库只通过它现有的管理端 HTTP API 与之通信
  （`backend/app/services/xiaov2board.py`）。**永远不要提议 fork 或修改面板源码**，新能力一律
  做在本仓库里。
- 面板这一侧是 wyx2685 的 v2board 分支 + `wyx2685/v2node` agent。
- 界面与文档已改名 **NodeKeeper**，仓库目录名、镜像与数据卷仍是 `aws-lightsail`。

---

### 实际在用的协议

用户**只用这三种直连协议**：`vless`（REALITY）、`hysteria2`、`anytls`。

代码对其余协议（shadowsocks / vmess / trojan / tuic）的支持保留着，不必删，但
**做改动、写测试、排查问题时优先保证上面这三种**。用户已明确表示不再使用 Shadowsocks。

⚠️ `hysteria2` 是 UDP/QUIC，没有 TCP 服务。自愈对它（以及 `tuic`）按 **IP 是否被封** 判断：TCP 连上或
被拒绝都算 IP 可达，只有超时才算被封，改动前先看第三节「自愈与检测」。

**证书需求**：`vless` 用 REALITY（`tls=2`）**不需要证书**；`hysteria2` 和 `anytls` 需要，
在节点的 `tls_settings.cert_mode` 里三选一：

| 模式 | 前提 | 说明 |
|---|---|---|
| `self` | 无 | v2node 源码确认支持：证书不存在时自动生成自签证书，不走 ACME，**不需要域名解析也不占用 80 端口**，但也**不会启动自动续期任务**。客户端需开启 `allowInsecure` |
| `http` | 域名已解析到该机 + 80 端口空闲 | HTTP-01 签发，自动续期 |
| `dns` | 面板里配好 DNS provider 凭证 | DNS-01 签发，不占 80 端口，自动续期 |

> 以下「七协议字段矩阵」「节点配置标准流程」是**面板侧配置的参考资料**，用来写开机脚本或排查面板里的节点；
> 本工具已不再编辑节点，不要据此重新实现节点表单或体检。

### v2node 七协议字段矩阵（以源码为准）

下表区分“面板保存接口为兼容旧表而要求提交的字段”和“v2node agent 实际消费的字段”。
面板 `/server/v2node/save` 会统一要求 `group_id`、`name`、`host`、`port`、`server_port`、
`protocol`、`tls`、`network`、`disable_sni`、`zero_rtt_handshake`、`rate`；其中
Hysteria2/TUIC 的 `network` 只是保存接口兼容占位，面板 UI 不展示，agent 也不读取，不能据此
把它们误判成 TCP 协议。

| 协议 | TLS | 实际传输 / `network_settings` | 必填或协议特有字段 | 明确不适用 |
|---|---|---|---|---|
| `shadowsocks` | 仅 `tls=0` | `network=tcp/http`；仅 HTTP 混淆读取 `network_settings` | `cipher` | `tls_settings`、`flow`、`encryption`、`udp_relay_mode`、`congestion_control`、`up_mbps/down_mbps`、`obfs`、`padding_scheme` |
| `vmess` | `tls=0/1` | `tcp/ws/grpc/httpupgrade/xhttp`；非 TCP 传输需相应 `network_settings` | `network` | `cipher`、`flow`、`encryption`、TUIC/HY2/AnyTLS 特有字段 |
| `vless` | `tls=0/1/2` | `tcp/ws/grpc/httpupgrade/xhttp`；非 TCP 传输需相应 `network_settings` | `network`；`flow` 仅 TCP/XTLS Vision；`encryption`/`encryption_settings` 仅 VLESS | `cipher`、TUIC/HY2/AnyTLS 特有字段 |
| `trojan` | 面板强制 `tls=1` | `tcp/ws/grpc`；非 TCP 传输需相应 `network_settings` | `network` + 证书配置 | `cipher`、`flow`、`encryption`、TUIC/HY2/AnyTLS 特有字段 |
| `tuic` | 面板强制 `tls=1` | 内置 QUIC，不读取 `network`/`network_settings` | `congestion_control`、`udp_relay_mode`；另支持 `zero_rtt_handshake`、`disable_sni` | `network`/`network_settings`（除保存接口占位）、`cipher`、`flow`、`encryption`、HY2/AnyTLS 特有字段 |
| `hysteria2` | 面板强制 `tls=1` | 内置 Hysteria2/QUIC，不读取 `network`/`network_settings` | `up_mbps`、`down_mbps` 必须显式存在，`0` 表示使用 BBR；可选 `obfs`，设置后必须有 `obfs_password` | `network`/`network_settings`（除保存接口占位）、`cipher`、`flow`、`encryption`、`congestion_control`、`padding_scheme` |
| `anytls` | 面板强制至少 `tls=1`，也支持 `tls=2` | `tcp/ws/grpc/httpupgrade/xhttp`；非 TCP 传输需相应 `network_settings` | `network`；可选 `padding_scheme` | `cipher`、`flow`、`encryption`、TUIC/HY2 特有字段 |

证书与 REALITY 子字段：

| 模式 | 必须/应当设置 | 不应残留 |
|---|---|---|
| `tls=1, cert_mode=self` | `cert_mode=self`；客户端配置由面板生成时必须有 `allow_insecure="1"`；`server_name` 可选 | REALITY 的 `dest`、`short_id`/`short_ids`、`xver`、公私钥等 |
| `tls=1, cert_mode=http` | `server_name`，且 `host` 必须是已解析到实例的域名；80 端口空闲 | REALITY 字段、DNS provider 字段 |
| `tls=1, cert_mode=dns` | `server_name`、`provider`、`dns_env`，且 `host` 必须是域名 | REALITY 字段 |
| `tls=2`（REALITY） | 当前面板数据使用单数 `server_name`；另有 `dest`、`xver`、`short_id`，密钥由面板生成 | `cert_mode`/ACME provider 字段 |

传输配置：`ws`/`httpupgrade` 至少需要 `path`，`grpc` 需要 `service_name`，`xhttp` 读取
`path`/`host`/`mode`/`headers`，Shadowsocks 的 `http` 读取 HTTP 混淆配置；纯 `tcp` 通常无需
`network_settings`。端口跳跃是客户端连接 `port` 范围与单个 `server_port` 的组合，机器上必须另配 UDP NAT 把跳跃端口
转发到实际监听端口；**范围不需要包含监听端口**（Hysteria 官方端口跳跃文档示例即把 `20000:50000`
重定向到 `443`，https://v2.hysteria.network/docs/advanced/Port-Hopping/）。

**依据（固定到本次核对的上游提交）**：

- Xiaov2board `99f8526eddb72a4e8f6cbccd58cc0656bb91fe88`：
  `app/Http/Controllers/V1/Admin/Server/V2nodeController.php:13-54,218-233` 的 `save()` 校验、
  协议 TLS 强制和 HY2/SS 默认值；`public/assets/admin/umi.js:104650-104780,106183-106590`
  的 TLS 编辑器、节点表单显示条件与协议特有字段；
  `app/Protocols/Singbox/Singbox.php:54-90,130-500` 的七协议客户端配置生成。
- v2node `ad749f5220c800dc2dca65992d4b3f6864027855`：
  `api/v2board/node.go:34-101,150-210` 的 `CommonNode`/`TlsSettings`；
  `core/inbound.go:51-180,193-530` 的公共监听/TLS 与七协议 inbound 构造；
  `node/cert.go:35-90` 的 `self/http/dns` 分支；`node/lego.go:70-91` 的 HTTP-01 80 端口和
  DNS provider 处理；`node/task.go:35-52` 的证书续期范围。

以后修改预设、自动部署或体检规则必须先回到这些源码核对，不能再按协议名称推断字段。

### 节点配置标准流程

`docs/node-config-flow.md` 按协议写清了**配置步骤、必填字段、不适用字段和真实故障清单**，
作为在面板里配置节点时的参考。它与上面的字段矩阵是同一套事实的两种呈现。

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

## 二、工作方式（标准化流程，必须遵守）

以下每一条都对应一次真实发生过的问题，不是形式主义。

### 开工前

1. **完整读本文件**，尤其第三节「绝对不要做的事」和上面的协议字段矩阵。
2. **先复述任务清单**：把本轮要做的事逐条编号列出来再动手。漏项几乎都是从「没列清单」
   开始的——曾经一个四条的任务，第四条被静默跳过，直到人工核查才发现。
3. 任务里若有「先确认再动手」的研究步骤（读源码、探测真实接口），**先做完并汇报结论**，
   等确认后再写代码。

### 开发中

4. **只做清单里的条目，不多不少。** 不要顺带实现其它阶段的功能，哪怕你觉得简单、相关。
   曾发生过交代一个任务、结果一口气做了三个的情况。
5. **涉及外部系统（面板 / AWS / dnsmgr）的行为，以源码或真实调用为准，禁止推断。**
   每条关于外部系统的断言都要能给出依据：源码文件与行号，或真实调用的输出。
   **说不出依据的，标注为「未验证」，不要写成结论。** 协议字段靠推断已经造成过多次线上故障。
6. **mock 不得掩盖外部系统的真实约束。** mock 掉面板的测试，其断言必须来自已验证的真实契约。
   曾有一个测试断言「只提交指定字段」，把面板要求全字段必填这个事实反过来固化成了
   「正确行为」，于是上百个测试全绿却挡不住线上 422。

### 完成后（缺一不可，少一条就不算完成）

7. `cd frontend && npm run build` 无 TypeScript 错误。
8. 全量后端测试通过，**汇报具体数字**。
9. **提交。** 按逻辑分成若干提交，不要一个巨型提交。**不允许留下未提交的改动**——
   曾经积压到 21 个文件、1854 行横跨四轮工作，而线上跑的正是这些未提交的代码。
10. **部署。** `docker compose build && docker compose up -d`，确认两个容器 Up、backend healthy。
    **代码改了不部署等于没做**——前后端都是构建进镜像的，刷新浏览器看不到任何变化。
11. **逐条对照任务清单自查**，在汇报里明确写出每一条是「已完成」还是「未做 + 原因」。
    **不允许静默跳过任何一条。**
12. 汇报必须包含任务点名要的验证输出（某个节点的实际检查结果、某个接口的真实返回等）。
    拿不到就说明为什么拿不到，不要省略。

### 汇报模板（照此填写，不要自由发挥）

```
任务清单自查
  1. <任务第1条> —— 已完成 / 未做（原因：...）
  2. <任务第2条> —— 已完成 / 未做（原因：...）
  ...（任务里有几条就写几条，一条都不能省）

改动文件
  <逐个列出，每个一句话说明改了什么>

提交
  <hash> <说明>
  ...
  未提交改动：无 / <如有，说明为什么>

测试与构建
  后端全量：N/N 通过
  前端 npm run build：通过 / 失败（原因）

部署
  docker compose ps 输出
  健康检查返回

任务点名要的验证输出
  <原样贴出，拿不到就说明原因>

外部系统断言的依据
  <凡是关于面板/AWS/dnsmgr 行为的结论，列出源码位置或实测输出；没有断言则写「无」>
```

### 红线（触发任何一条，停下来问，不要自行决定）

13. 需要删除或停止任何云服务器、数据库 volume、面板节点。
14. 需要改动第三节列出的任何既定决策。
15. 发现任务描述与代码现实冲突——**以代码为准，但先说明冲突，不要自行改写任务**。
16. **不要 push，不要合并到 main。** 工作分支是 `codex/performance-stability-regions`。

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

- **UDP 协议（hysteria2 / tuic）用 TCP 判断 IP 是否被封（2026-09-15 用户决定）。** 这类节点只监听 UDP，
  TCP 连过去被拒绝恰好证明数据包到了机器，所以 `probe_tcp(..., refused_is_reachable=True)`：连上或被拒绝
  = IP 可达，超时或其它网络错误 = 被封。之后照常走非对称双信号：超时 + 面板在线 → 先切入口再 AWS 换 IP，
  换 IP 后验证新 IP 同样按此口径；超时 + 面板离线 → 只告警。已放开 UDP 节点开启自动换 IP 的限制。
  前提是防火墙放行探测端口的 TCP（开机默认放行全部端口），否则 TCP 会被丢弃成超时而误判；误判时
  新 IP 验证同样超时，会回滚且受冷却期与每日次数限制。只能发现整 IP 被封，发现不了单独封 UDP 或限速。
  实例页手动探测与换机后的就绪校验同样按绑定节点的协议决定口径。

- **所有探测一律连 IP，绝不直接连域名。** 本机在墙内，纯 IP 流量墙内直出，但域名做了分流：系统解析
  返回 fake-ip（`198.18.0.0/15`）并走代理出墙，连域名测到的是代理链路，节点被墙也会显示可达。
  域名一律先经公共 DNS（`probe_address.resolve_probe_ip`，DoH）拿到真实 IP 再探测；公共 DNS 失败记为
  `probe_unknown`，**不计入连续失败**，避免 DNS 抖动触发换 IP。

- **dnsmgr 只是执行器，绝不是第二个决策者。** 决策权只属于 `ip_monitor.py`。不要启用
  dnsmgr 自带的故障切换功能去管同一批记录（两套系统会抢着"修复"同一条记录，而且
  dnsmgr 的健康检查是简单阈值，没有面板心跳交叉验证）。

- **自愈只有「更换 AWS 静态 IP」这一个动作，入口池已删除。** 中转/转发由外部平台负责，
  **本仓库不做任何转发相关的对接**。

- **换 IP 只能治「IP 被封」，治不了防火墙没放行或服务没起。** 自动换 IP 前先读 Lightsail 防火墙，
  监控端口的 TCP 没放行就不换、只告警；换 IP 后「新 IP 验证失败」连续 2 次（`InstanceSetting.rotation_verify_failures`）
  就熔断并告警，探测恢复健康后清零。2026-09-19 事故：新机 443 没开，自动换 IP 白白烧了 7 个 IP。

### 开机与换机

- **创建 / 换机必须等实例进入 `running` 才能改防火墙。** AWS 在 `pending` / `unknown` 期间会拒绝
  （`Cannot change ports on Instance X because it is in an unknown state`）。放行要带重试并**读回校验**；
  Lightsail 把「全部协议」规则读回成协议 `-1`，不是 `all`。放行失败**不是警告**：`create_instance`
  返回 `firewall_ok=False`，创建流程跳过节点绑定、换机流程不切换也不停老机。
- **换机必须确认新机监控端口可连之后才停老机。** 顺序固定：创建新机 → 切节点地址（或 DNS）→
  等新机端口可连（默认最长 10 分钟）→ 才停老机。任一步失败都走回滚，老机保持运行；老机只停不删。
- **开机脚本是「全局默认模板 + 变量 + 单实例覆盖」，而且不能写死。**（`services/startup_script.py`）
  模板和自定义变量存在 `StartupScriptDefault`（Fernet 加密），实例自己的脚本/变量存在 `InstanceSetting`；
  `boot_template.sh` 只是「推荐起点」，不是运行时依赖。用户会升级 r7 等脚本，所以**脚本地址和哈希必须是变量**
  （`R7_URL`、`R7_SHA256`），不要写进模板或代码；档位/域名由模板在开机时向面板查询节点配置后判断，
  **不要把这套判断搬进 Python**。`{{NAME}}` 在创建/换机时渲染，值一律 `shlex.quote`；未定义变量报错并点名，
  `{{NAME|默认值}}` 可选；内置变量只有 PANEL_URL / SERVER_TOKEN / NODE_ID / INSTANCE_NAME / REGION，自定义变量名不得重名。
  实例没有脚本时跟随默认模板，**有效脚本为空时换机默认拒绝**（`allow_empty_startup_script` 才放行）。
  日志、`OperationLog`、异常信息里不得出现渲染后的明文（含 Server Token）。
- AWS 只在创建时读取 userData，编辑后不会推到运行中的机器；`startup_script_applied_hash` 是「模板+运行方式+自定义变量」
  的哈希，与当前有效内容比对后界面提示「尚未应用」。长度限制用真实 `build_instance_user_data` 以最坏情况的内置变量值预演
  （按字节、含 base64 膨胀），不要改回「字符数上限」。
- **域名节点的 dnsmgr 盲区。** dnsmgr 对部分托管商（已见 Spaceship）读记录为空而公网 DNS 有解析。
  `plan_ip_change` 在 dnsmgr 无记录但公网已有 A 记录时直接拒绝，避免「记录不存在就新建」造成重复；
  写入后用 dnsmgr 自己的记录读回，**不要用公网 DNS 读回**（解析器缓存会让正确的修改被误回滚）。

### 面板交互

- **`sync_node_ip` 回写节点时必须保留面板生成的密钥字段。** Xiaov2board
  `app/Http/Controllers/V1/Admin/Server/V2nodeController.php` 的 `save()` 在 `tls=2` 且提交体缺少
  `private_key` 时会生成新密钥；它会整块替换 `tls_settings`，不会与旧值合并。因此更新必须以面板
  原始读回值为底，保留 `private_key` / `public_key`、ECH 等面板生成字段，只覆盖用户实际修改项。
  2026-09-14 的事故曾因此重置 #4、#6、#8、#14 的 REALITY 密钥，导致全部客户端断线；#8
  公钥前缀由 `0aUV6Y3B` 变为 `cNptz78V`。新建节点仍不得提交密钥，继续由面板首次生成。

- **节点 host 是域名时，换 IP（自动 / 手动 / 换机）只改 dnsmgr A 记录，绝不把面板 host 改成 IP。**
  真实证书续期和客户端订阅都依赖这个域名。统一走 `node_endpoint.plan_ip_change` → `apply_ip_change` →
  失败时 `rollback_ip_change`，并且必须在调用 AWS 换 IP 之前完成预检。**IP 以 AWS 返回的为准**：不核对 A 记录
  旧值，直接改成新 IP，记录不存在就新建。只有域名不在 dnsmgr 管理下、或同名有多条 A 记录（无法判断改哪条）
  时才不换 IP；自动换 IP 遇到这两种情况标为 `needs_confirmation`，只在状态变化时告警。

- **永远不要写 `server_port`。** v2board 的节点有两个端口字段：`port` 是客户端连接端口，
  `server_port` 是后端本地监听端口，由 node agent 自己读取。入口切换只改 `host` + `port`。
  现有的 `sync_node_ip` 会把读回的节点整体回写但排除一个denylist，`server_port` 靠这个机制
  保持原值，**不要把它加进任何写入路径**。

- **只认 `v2node` 统一表。** 面板里同时存在七张分协议老表和统一的 `v2node` 表，且**两边的节点 ID 会重名**
  （例如老表 trojan#4 与 v2node#4）。任何按 ID 匹配节点的地方都必须同时比对 type。

- **当前只支持一个 Xiaov2board 面板，禁止在「面板联动」里把地址改成另一个面板。** 实例绑定
  只记节点 ID、不记面板，换面板后会指向新面板里恰好同 ID 的无关节点，自愈换 IP 会改错节点的 host。
  用户已明确要求不要动生产面板；多面板支持未排期，要做须先出方案并获用户确认。

- **一台实例只绑一个节点。** `InstanceSetting.xiaov2board_node_id` / `xiaov2board_node_type`
  是单值字段，这是确认过的真实用法，不要重构成一对多。

### 伪装配置

- **不要在代码里内置任何具体的 `dest` / `serverNames` 域名。** 选哪个域名伪装是有实际后果的
  判断，由用户人工决定。程序只能提供判断标准和校验，**不能生成候选域名**。
- REALITY（`tls=2`）和后量子加密的密钥由**面板自己生成**，本仓库不生成、不存储任何密钥材料。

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
| 面板 API 适配器（登录、读取节点、`sync_node_ip`、启停/删除） | `backend/app/services/xiaov2board.py` |
| 换 IP 的落点（面板 host 或 dnsmgr A 记录）：预检 / 应用 / 回滚 | `backend/app/services/node_endpoint.py` |
| AWS Lightsail 封装 + 开机脚本 userData 生成 + 防火墙放行与校验 | `backend/app/services/lightsail.py` |
| 开机脚本模板/变量：加密存取、渲染、长度预演、漂移哈希；推荐模板 `boot_template.sh` | `backend/app/services/startup_script.py`、`routers/startup_script.py` |
| dnsmgr 签名 API 客户端（仅作执行器） | `backend/app/services/dnsmgr.py` |
| 实例路由：创建 / 删除 / 换 IP / 迁移 / 换机 / 设置 | `backend/app/routers/instances.py` |
| 面板与 dnsmgr 配置、节点列表 | `backend/app/routers/integrations.py` |
| SNI 库（用户维护的伪装域名参考库，已不绑定节点） | `backend/app/routers/sni.py`、`services/sni_library.py` |
| 操作日志查询 | `backend/app/routers/logs.py` |
| 流量采集、超限预警、自动关机、定时任务注册 | `backend/app/services/collector.py` |
| 外发通知（Telegram / Bark / webhook） | `backend/app/services/notifications.py` |
| 数据模型 + 启动时自动加列 | `backend/app/models.py`、`database.py` |

**前端**：`frontend/src/pages/` 下按页面组织；共享的状态映射放 `frontend/src/utils/`
（`status.ts` 状态徽标、`operationLogs.ts` 动作中文名、`attention.ts` 总览待办），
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
  -e PYTHONPATH=/src -e PYTHONDONTWRITEBYTECODE=1 \
  -e ENCRYPTION_KEY=dGVzdC1rZXktZm9yLXVuaXQtdGVzdHMtMzJieXRlcyE= \
  aws-lightsail-backend python -m unittest discover -s tests
```

`ENCRYPTION_KEY` 必须是合法的 Fernet 密钥（32 字节 base64）。旧文档里那把只有 31 字节，
测试一旦真的加解密（如开机脚本）就会报 `Fernet key must be 32 url-safe base64-encoded bytes`。

新功能必须补测试，放在 `backend/tests/` 下，沿用现有文件的风格。

### 前端构建

```bash
cd frontend && npm run build                 # 必须无 TypeScript 报错
cd frontend && node --test tests/attention.test.mjs   # 前端纯函数测试
```

改了 `database.py` 的迁移后，除了单测，还要在三种库上各启动一次：**全新空库**、**线上库的在线备份副本**
（`sqlite3` 的 `.backup` 取快照，不要直接拷贝正在写的文件）、**老结构库**（`credential_id` 非空，会走表重建）。
2026-09-19 就是靠这个发现残留的入口池迁移会让全新库的所有 `instance_settings` 写入报
`no such table: main.entry_points`。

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

**范围**（2026-09-19 收窄，详见第一节）：AWS 开机 / 换机 / 换 IP / 开机密码 · 按实例独立的开机脚本 ·
被墙探测与自动换 IP（非对称双信号 + 防火墙前置诊断 + 熔断）· 换 IP / 换机联动域名 ·
流量监控与超限预警 · 操作日志 · 一致性巡检 · 通知 · SNI 参考库（已不绑定节点）· 外部节点监控。

**工作分支**：`codex/performance-stability-regions`。提交历史见 `git log`；改完必须提交并部署，
工作区不得留未提交改动。

**未做 / 待办**：

1. 备份自动化与恢复演练 —— `ops/backup.sh` 目前是手工脚本，没有定时也没验证过恢复。
2. 旧实例遗留提醒 —— 换机只停不删，Lightsail 对已停止的实例照常计费；可加「没绑任何节点的已停机实例」提醒
   （删除仍然只能人工做）。
3. 面板节点配置的定期导出备份 —— 节点配置的唯一来源现在是面板，换机依赖它。

**待用户决策，不要自行开工**：探测升级为协议级握手（现在只是裸 TCP connect，
证明不了代理协议真的可用，但判定口径需用户确定）；转发/中转节点如何纳入；SNI 库、外部节点、
一致性巡检页面是否继续保留；多云（阿里云/腾讯云/GCP/Azure）抽象层——**明确建议等真正接入第二家云时再做**，
现在只有 AWS 一个样本，提前抽象几乎必错。
