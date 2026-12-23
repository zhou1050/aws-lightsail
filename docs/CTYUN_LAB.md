# 天翼云开机程序合并与复测

本版在 integrations/ctyun 收录 ctyun-buy-backup 88a668e 的前端、Fastify 构建产物和 30 个迁移。缺少原开发源码。NodeKeeper 管理员入口由前端构建参数 VITE_CTYUN_ORIGIN 开启。保留独立的开机账号、PostgreSQL、任务和主密钥。NodeKeeper 登录不授予天翼云权限，退出时分别注销。两个站点须同站、不同源，均使用 HTTPS，父站点由 NK_ORIGIN 指定，均不带尾斜杠。

## 隔离实验

首次在独立目录 integrations/ctyun 执行 bash lab-init.sh 生成仅用于实验的随机 .env 和七天自签证书。已有配置时拒绝覆盖。运行 docker compose -f compose.yaml -f lab.yaml up -d --build --wait。两套系统各自使用空白数据卷，后续重启保留。用 SSH 转发本机 18444、18443 到远端同号回环端口，用隔离浏览器访问 https://localhost:18444 和 https://localhost:18443，核实实验用证书。登录分别使用 admin 与 LAB_ADMIN_PASSWORD、INIT_ACCOUNT 与 INIT_PASSWORD。结束运行 docker compose -f compose.yaml -f lab.yaml down，保留卷与密钥。禁止将实验数据卷和密钥用于真实业务。

执行器仅接入 internal 网络。prepare.mjs 从固定版本生成 runtime.js，检查唯一的云请求入口，关闭云端请求并给地域等查询返回隔离提示。原程序的账号管理、库存、配额、报价、确认价格和请求 ID、批量开通、实例操作、密钥、IP、重装、释放、任务与日志均保留。续费沿用开通时自动续费选项、状态和云控制台跳转。没有新增直接扣款续期接口。不可用真实密钥、真实订单或真实服务器测试。

## 资产衔接

管理员点击导入到资产，原应用从 /api/cloud/state 读取缓存。bridge.js 校验父窗口和来源，仅传递账号记录 ID、地域、实例 ID、名称、主公网 IP、规格与状态。缺失主公网地址或必要标识的记录跳过。父页面校验来源和窗口，再进入现有资产预览与确认。IP 变化继续人工核对。同一云账号在开机程序删除再录入可能产生新账号记录 ID，须人工核对。不会自动开 SSH 或接管 AWS 任务。

## 复测及上线前工作

在 api 目录 npm ci --ignore-scripts 后执行 node --test transport.test.mjs。在有本机 PostgreSQL 工具的隔离环境以 root 运行 bash integrations/ctyun/smoke.sh，使用临时库与回环 37181、37182。构建 VITE_CTYUN_ORIGIN=https://localhost:18443 的 frontend/dist 后从仓库根运行 python integrations/ctyun/browser.py，需 Chrome 和 Playwright，拦截网络使用模拟响应。

CTYUN_SOCKS5 格式为 socks5://用户:密码@主机:端口，特殊字符 URL 编码。只作用于执行器的云请求。Undici SOCKS5 为实验性功能。实验网络不可访问公网代理。上线前需另建受控出站配置、核验生产 TLS 与账号权限、以真实只读凭证验证地域与报价、演练备份和恢复，并单独确认付费操作。优先补充身份注销联动和任务只读汇总，再评估拆分原界面。

## 天翼云开机 → 代理与告警

开机程序管理员登录后可设置全局默认策略，或按已有云账号覆盖。新账号首次校验使用默认策略。默认强制代理，无可用代理会暂停。首次无配置可继承运维环境 CTYUN_SOCKS5，面板保存后优先使用数据库。账号覆盖可恢复为继承。更新时重填完整主备，留空备用会移除它。域名保存时解析并固定公网 IPv4，变更后重新保存。隔离模式只允许模拟 IPv4，不对外探测。代理参数沿用开机程序主密钥加密，接口不回传。数据库表 nk_proxy 在程序初始化时创建。

每分钟对主备出口发起无凭证 HTTPS HEAD 到天翼云 ECS 域名，任何有效 HTTP 响应只表示链路可达，不代表账号、额度或业务接口正常。失败后新请求选健康备用。仅明确选择代理优先且主备均不可用时探测直连。直接连接和代理优先需明确确认。出口 IP 按需经当前线路访问 api.ipify.org，需单独确认，不带云凭证。面板上的检测检查已保存策略。请求失败不在传输层重发，原程序 K 创建流程取消 Network 重试，订单结果不明先核对。云厂商限流及原业务轮询仍保留。

出口变化、连续三次失败、恢复记录在进程内，重启清空。开机工作台前台每 15 秒刷新提示，代理页面显示最近事件。外部通知单独设置 CTYUN_ALERT_WEBHOOK 为可信 HTTPS 接收地址，直接发送 JSON 字段 scope、message、time，不经过被检测的代理。无自动重投，隔离模式禁止推送。生产未配置或验收 Webhook。本轮未开通真实代理、查询真实公网出口或进行云端交易。

后端验证用 node --test api/transport.test.mjs 和 bash smoke.sh（integrations/ctyun 下）。原静态程序和 dist/index.js 未改，prepare.mjs 对账号凭证传递、创建重试等插入点检查匹配次数，升级构建产物需重新核对。

## 8080 生产版（取代上文独立登录实验）

在 integrations/ctyun 运行 python3 stage.py 生成同源静态目录 dist。生产执行器由 docker compose -p nk-ctprod --env-file .env.prod -f stack.yaml -f online.yaml 管理，仅私网连接。生产参数 .env.prod、.env.bridge、.env.proxy 和根目录 .env 不入库。后端与执行器通过相同 NK_BRIDGE 内部认证，主密钥需妥善保管。代理已由管理接口存入加密表，.env.proxy 仅保留注释。根目录 docker-compose.override.yml 已合并 nodekeeper.yaml 并保留原备份挂载，先启动执行器再从根目录正常 compose build 和 up。check.yaml 仅用于本机测试，连接真实业务执行器时仅做只读操作。

业务账号字段仅 id、user_id、provider、name、remark、key_masked、credentials_enc、owner_id。原加密密钥在受限配置中保留。未迁移登录会话、旧用户、SSH 密钥、订单、库存缓存或任务。原站仍独立运行。新的开机记录等待云端同步进执行器缓存后每分钟自动关联外部档案。无公网 IP、同 IP 冲突等须人工处理，SSH 接入仍由管理员完成。费用为天翼云本月已同步分类消费及到期日，余额为空时不显示金额。任务中心列出近期云任务，日志下钻原程序。AWS 保留独立操作区。回退前暂停新操作，恢复升级前 override 和 before-ct27 前后端镜像，再用原项目和原数据卷启动，不自动覆盖数据库。
