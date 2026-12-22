# 阶段 00 审计

2026-12-22，分支 codex/performance-stability-regions，源码 37ffb4e。线上 Compose 前后端均 Up，backend healthy，宿主 8080 的 GET /api/health 返回 {"status":"ok","database":"ok"}。未独立确认运行镜像对应提交。

|模块|证据与现状|缺口|
|---|---|---|
|页面|frontend/package.json 为 React 18、Ant Design 5、Vite。frontend/src/pages 下 Dashboard、Instances、ExternalNodes、ServerOps、Consistency、Traffic、Integrations 分页呈现|资产和状态分散。build 只执行 vite build，需单独检查类型|
|API|backend/app/main.py:50–105 注册 17 组 /api 路由。auth/users、credentials/catalog/organization/resources、instances/terminal/server_ops/external_nodes、integrations/metrics/logs/sni/consistency/startup_script/saved_scripts|复用已有授权与所有者检查|
|批量|frontend/src/components/BatchInstanceActions.tsx:168–351 浏览器 runBatch，backend/app/services/operation_locks.py:8 进程锁|关页剩余任务、重启恢复、跨进程互斥|
|运维|backend/app/routers/server_ops.py:130–260，services/server_ops.py:31–161，指纹、Linux 验证、BBR、systemd、TLS、日志。近 15 分钟最多 80 行，摘要去除日志与监听详情|关键词仅作线索。缺少多版本识别与故障历史|
|集成|services/xiaov2board.py:148–558 有认证重试、列表、状态与写入函数。node_endpoint、xiaov2board_cache 可复用|backend/app 和 frontend/src 未找到 Komari 代码。已有 IP 检查不足以证明设备间质量|
|调度|services/collector.py:322–389 UTC BackgroundScheduler，流量最短 5 分钟，IP 监控最短 1 分钟，日志清理与 SNI 每 24 小时，一致性每小时，运维每 5 分钟|max_instances=1 与合并触发限于单调度器，增加 worker 前处理重复调度|

后端简写相对 backend/app。流量、通知、历史 IP、配置一致性已有 services/traffic、notifications、known_ips、consistency。数据库证据见 DATA_MODEL.md。

优先风险为旧绑定误写、SQLite 级联与空值唯一性、浏览器任务丢失、过期指标误报。现场版本、第三方接口权限、网络历史覆盖及恢复演练待专项验证。阶段 00 未运行应用测试或实际设备巡检。
