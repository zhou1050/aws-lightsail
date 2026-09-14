# 节点配置标准流程

这份文档定义**每种协议按什么顺序配置、哪些字段必填、哪些根本不该出现**。

两个用途：

1. **人工配节点时照着查**，不用面对一整屏不知道该不该填的字段。
2. **表单实现的规格**：界面按这里的步骤分区、按这里的「不适用」清单隐藏字段。
   实现细节见本文末尾「表单设计规则」。

字段归属的唯一依据是 `AGENTS.md` 的「v2node 七协议字段矩阵」，那份对着
Xiaov2board 与 v2node 的源码 commit 逐条核过。**本文不引入任何未经核对的字段。**

> ⚠️ 参考实现 `/root/aws-lightsail-backups/3x-ui` 只能借鉴**配置逻辑**，不能借鉴实现。
> 两个项目本质不同，具体区别和可学/不可学的清单见第六节。

---

## 一、通用五步流程

任何协议都按这个顺序走，**后一步的可选项取决于前一步的选择**：

| 步骤 | 内容 | 说明 |
|---|---|---|
| **1. 基础** | 节点名称、权限组、客户端 Host、客户端端口、后端端口、协议、倍率 | 面板保存接口强制要求这些字段 |
| **2. 安全与证书** | 由 `tls` 的取值决定后续表单形态 | 见第三节 |
| **3. 传输** | `network` 及其配置 | **hysteria2 / tuic 跳过这一步**，它们用协议内置 QUIC |
| **4. 协议特有** | 各协议自己的字段 | 见第二节各协议小节 |
| **5. 高级（默认不用管）** | 监听 IP、路由 ID、父节点 ID、排序、标签 | 监听 IP 直连档固定 `0.0.0.0` |

---

## 二、按协议

用户实际在用的是 **VLESS、Hysteria2、AnyTLS** 三种，放在前面细写。

### VLESS + REALITY —— 推荐默认

**为什么推荐**：REALITY 借用真实站点的 TLS 握手，**不需要自己的证书，也不需要域名**。
主动探测看到的是被伪装站点的真实证书链。

| 步骤 | 怎么填 |
|---|---|
| 1. 基础 | 客户端端口与后端端口都用 `443`；Host 填实例公网 IP |
| 2. 安全 | `tls = 2`（REALITY）。`dest` 与**单数** `server_name` **从 SNI 库勾选**，不要手填；`short_id`、`xver` 由面板管理；**密钥面板自动生成，本平台不碰** |
| 3. 传输 | `network = xhttp`（推荐）或 `tcp` |
| 4. 协议特有 | XHTTP 需要 `network_settings.mode`（`auto` 或 `packet-up`）；**只有 TCP + Vision 才填 `flow=xtls-rprx-vision`，XHTTP 下不能填 flow** |
| 5. 高级 | `listen_ip = 0.0.0.0` |

**不适用（不该出现）**：`cipher`、`up_mbps`/`down_mbps`、`obfs`、`congestion_control`、
`udp_relay_mode`、`cert_mode` 及一切 ACME 字段。

---

### Hysteria2

**特点**：UDP/QUIC，抗丢包好。**需要证书**，且**没有传输方式可选**。

| 步骤 | 怎么填 |
|---|---|
| 1. 基础 | 后端端口即实际监听端口；客户端端口可填单值或范围（端口跳跃，见下） |
| 2. 安全 | `tls = 1`（面板强制）。`cert_mode` 三选一，见第三节 |
| 3. 传输 | **跳过**——协议内置 QUIC，界面上不该出现传输方式 |
| 4. 协议特有 | **`up_mbps` 与 `down_mbps` 必须显式存在**，填 `0` 表示使用 BBR；`obfs` 可选，**一旦设了就必须填 `obfs_password`** |
| 5. 高级 | `listen_ip = 0.0.0.0` —— **填 `127.0.0.1` 是致命错误**，Nginx 反代不了 QUIC，外部永远连不上 |

**不适用（不该出现）**：`network`、`network_settings`、`cipher`、`flow`、`encryption`、
`encryption_settings`、`congestion_control`、`padding_scheme`。

**obfs 的取舍**（没有标准答案，看威胁模型）：

- **不开 obfs**：流量看起来像标准 QUIC/HTTP-3，是合理流量，但可被指纹识别成 hysteria
- **开 salamander**：抗主动探测，但流量变成无法识别的随机 UDP，**反而破坏了「像 HTTP/3」的伪装**

对抗被动识别建议不开 + 用真实证书；对抗主动探测才开。

**端口跳跃**：客户端在一段范围内随机跳，**服务端仍只监听单个端口**。
- 范围**必须覆盖**后端端口，否则一个都连不上
- 机器上必须有 UDP NAT 把整段转发到监听端口
- **由 NodeKeeper 开通并自动部署的实例会自动下发持久化 NAT**；手工搭建或外部节点需自行配置

---

### AnyTLS

| 步骤 | 怎么填 |
|---|---|
| 1. 基础 | 端口 `443` |
| 2. 安全 | 至少 `tls = 1`，也支持 `tls = 2`（REALITY）。用 `tls=1` 时按第三节配证书 |
| 3. 传输 | `network` 必填：`tcp` / `ws` / `grpc` / `httpupgrade` / `xhttp` |
| 4. 协议特有 | `padding_scheme` 可选 |
| 5. 高级 | `listen_ip = 0.0.0.0` |

**不适用**：`cipher`、`flow`、`encryption`、以及 TUIC / Hysteria2 的特有字段。

---

### 其余四种（当前未使用，保留支持）

| 协议 | TLS | 传输 | 必填/特有 | 主要不适用 |
|---|---|---|---|---|
| `shadowsocks` | 仅 `tls=0` | `tcp` / `http` | `cipher`（推荐 `2022-blake3-aes-128-gcm`） | `tls_settings`、`flow`、`obfs`、带宽字段 |
| `vmess` | `tls=0/1` | 五种传输 | `network` | `cipher`、`flow`、QUIC 系字段 |
| `trojan` | 强制 `tls=1` | `tcp`/`ws`/`grpc` | `network` + 证书 | `cipher`、`flow`、QUIC 系字段 |
| `tuic` | 强制 `tls=1` | **内置 QUIC** | `congestion_control`、`udp_relay_mode` | `network`、`cipher`、`flow`、HY2 字段 |

---

## 三、证书怎么选（第 2 步的展开）

只有 `tls=1` 需要这一节；`tls=0` 不需要证书，`tls=2`（REALITY）借用伪装目标的证书。

| 模式 | 前提 | 必须一起设置 | 隐蔽性 |
|---|---|---|---|
| `self` 自签 | 无 | **`allow_insecure="1"`**，否则客户端校验失败、节点不可用 | ⚠️ **弱**。真实网站不会给出自签证书，主动探测一碰即露 |
| `http`（HTTP-01） | host 必须是**已解析到该实例的域名**；80 端口空闲 | `server_name` | 好，真实证书链 |
| `dns`（DNS-01） | host 必须是域名；面板配好 DNS 凭证 | `server_name`、`provider`、`dns_env` | 好，且不占 80 端口 |

**裸 IP 只能用 `self`** —— ACME 无法为 IP 签发证书。想用真实证书就得先给这台机器一个域名。

**NodeKeeper 的自动化**：选 `http`/`dns` 并填了域名时，开通实例后会自动通过 dnsmgr
建 A 记录，并**在安装 v2node 之前等待解析生效**，避免 ACME 抢在 DNS 之前失败。

**切换模式时必须清理残留**：从 REALITY 节点复制再改协议是常见做法，但
`dest`/`short_id`/`xver` 这些 REALITY 字段会留在 `tls_settings` 里。
`tls=1` 的节点不该有它们。

---

## 四、真实故障清单

以下每条都实际发生过，配置体检会检出它们：

| 现象 | 根因 | 怎么改 |
|---|---|---|
| 面板显示在线，客户端全连不上 | `cert_mode=self` 但没有 `allow_insecure="1"` | 补上该字段 |
| 节点始终离线 | `listen_ip=127.0.0.1` 配在 hysteria2 上 | 改 `0.0.0.0` |
| 时好时坏 / 大部分连接超时 | 端口跳跃范围没有 NAT，或范围不覆盖监听端口 | 调整范围或配 NAT |
| 证书签发失败 | `cert_mode=http`/`dns` 但 host 是裸 IP | 改用域名，或退回 `self` |
| 配置看着对但行为异常 | 从 REALITY 节点复制后改协议，REALITY 字段残留 | 清理 `dest`/`short_id`/`xver` |

---

## 五、表单设计规则（实现用）

参考 `/root/aws-lightsail-backups/3x-ui` 的**结构**，字段仍以矩阵为准。

1. **分区按第一节的五步**，每步一个区块；高级与 JSON 直接编辑默认折叠。
2. **三种字段状态，不要混淆**：
   - **不适用** → **不渲染**（不是置灰）。例如 hysteria2 的 `flow`、`cipher`
   - **固定值** → **显示但禁用**，让用户知道值是什么而不是疑惑它去哪了
   - **必填** → 明确标记。例如 hysteria2 的 `up_mbps`/`down_mbps`
3. **嵌套渐进披露**：后一层只在前一层选定后出现。
   例如 `tls=1` → 出现 `cert_mode` 三选一 → 选 `dns` 才出现 `provider`/`dns_env`。
4. **能力判定写成纯函数**，接收最小字段切片（参考 3x-ui 的 `protocol-capabilities.ts`），
   以便同一判定能用于部分数据、完整表单和测试夹具。
5. **矩阵必须单一来源**。前端不要誊写一份，否则与后端必然漂移。
6. **校验失败跳转到出错字段所在分区**（参考 3x-ui 的 `tabForValidationPath()`），
   不要只弹一长串报错。
7. **自动填充**：选 `self` 自动带 `allow_insecure="1"`；设了 `obfs` 要求密码并提供一键生成；
   端口默认 `443`。**绝不生成任何密钥材料**——REALITY、后量子、ECH 的密钥一律由面板生成。

---

## 六、与 3x-ui 的区别：学配置逻辑，不学实现

3x-ui 的表单组织值得学，但两个项目**本质不同**，照搬会出错。

**最根本的一条：3x-ui 是「代理配置生成器」，NodeKeeper 是「面板记录编辑器」。**
3x-ui 表单里的值就是最终的 Xray 配置，保存后直接推给代理核心；
NodeKeeper 表单里的值只是写进 Xiaov2board 的一条节点记录，
中间还隔着面板的保存校验和 v2node 的翻译，才变成机器上真正运行的配置。

| 维度 | 3x-ui | NodeKeeper | 对表单的影响 |
|---|---|---|---|
| 本质 | 保存即推送给 Xray（`internal/xray/api.go:134` 的 `AddInbound`） | 只写面板记录，v2node agent 自己去面板拉配置 | 必须满足面板 `/save` 的全字段必填约束，包括 hysteria2 / tuic 那个不起作用的 `network` 占位——3x-ui 永远不会遇到这种事 |
| 代理核心 | Xray | v2node，字段集不同 | 字段一律以矩阵为准。例如 3x-ui 的 hysteria 是 `version`/`masquerade`，v2node 是 `up_mbps`/`obfs` |
| 密钥 | 表单里一键生成 REALITY、ML-DSA、ECH 密钥（`useSecurityActions.ts` 第 50、69、190 行） | 由面板生成，本项目不碰 | **不能照抄「生成密钥」按钮** |
| 用户 | 客户端挂在 inbound 上（`pages/inbounds/clients/AttachClientsModal.tsx` 等） | 用户和订阅全部由面板管理 | 节点表单里不该出现任何用户或 UUID 字段 |
| 伪装目标 | 即时扫描器，扫完挑一个 | SNI 库：持久保存、一个域名只绑一个节点、定期复检 | 用我们自己的 SNI 选择器 |
| 管理范围 | 单机代理 | 多台云服务器：开机、自动部署、自愈、换机 | 节点表单要和「开通实例」「自动部署档」联动 |

### 可以学的（配置逻辑）

- 能力判定写成纯函数，接收最小字段切片（`lib/xray/protocol-capabilities.ts`）
- 按协议、传输、安全分区，每块一个组件（`pages/inbounds/form/{protocols,security,transport}/`）
- 嵌套渐进披露，后一层只在前一层选定后出现（`protocols/hysteria.tsx` 的 masquerade）
- 校验失败自动跳到出错字段所在分区（`InboundFormModal.tsx` 的 `tabForValidationPath()`）
- 固定值显示但禁用，不适用才隐藏

### 不能学的（实现）

- 任何字段定义
- 在表单里生成密钥
- 在节点上管理用户
- 表单值直接当最终配置用
