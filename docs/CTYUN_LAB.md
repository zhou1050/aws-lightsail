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
