# 集成契约登记

|来源|复用入口|待验证|
|---|---|---|
|AWS|services/lightsail.py、instance_cache、collector、quota_requests|凭证、区域、实例身份，分页与限流。不得把历史地址当当前 SSH 地址|
|Komari|阶段 04 新增只读适配器|版本、认证、稳定主机 ID、心跳、资源、流量单位、设备间历史与方向、数据权限|
|XiaoV2board|services/xiaov2board.py:195–434、routers/integrations.py|实际版本、分页、节点类型与编号、标签、权限组、上报时间可见性。使用公开字段白名单|
|SSH|routers/server_ops.py、services/server_ops.py、routers/terminal.py|指纹固定、认证方式、Linux 权限、日志读取范围、证书目标|

每次验证填写日期、部署版本、代码位置、脱敏请求与响应字段、权限、分页、时区、超时和错误语义。区分已实测、仅代码可见、版本相关、不可用、待验证。禁止将凭证、完整原始配置或客户日志写入仓库。只读同步不调用写方法。跨来源优先明确绑定，IP 相同仅生成候选。部分返回不触发解绑。

## Komari 1.5.0-fix1 预检

NodeKeeper 主机只读调用 GET /api/version，确认版本 1.5.0-fix1，提交 0ca87aafd184ed75f9030ede0902772142af5eec。匿名 GET /api/nodes 与 GET /api/task/ping 均返回私有站点提示。未取得带鉴权样本，节点数量、主机上报、任务范围和历史覆盖仍待确认。

- 该时间点的默认前端把旧版 API Key 放在「系统 → 登录」。后端接入时通过受控服务端配置读取密钥并使用 HTTPS Bearer 认证。CORS 允许列表用于浏览器来源，与 NodeKeeper 服务间拉取无关。[对应前端源码](https://github.com/komari-monitor/komari-web/blob/dec649518a769882308ab80794c633bf6bfc265b/src/pages/admin/settings/sign-on.tsx) · [官方 API 文档](https://komari-document.pages.dev/dev/api)
- 以主机 UUID 人工确认绑定。GET /api/recent/:uuid 可核验带 updated_at 的近期报告，CPU 为百分数，内存、磁盘和网络字段按实际样本与上游结构核对。[近期报告源码](https://github.com/komari-monitor/komari/blob/0ca87aafd184ed75f9030ede0902772142af5eec/protocol/v2/jsonrpc.go#L69)
- 设备对历史需要已有 Komari 任务与线路方向对应。用源 UUID、task_id、hours=24 查询 GET /api/records/ping。任务真实目标、类型、间隔和授权仍待实测。公共返回可能隐藏目标，应先核对只读任务配置再建立映射。[历史接口源码](https://github.com/komari-monitor/komari/blob/0ca87aafd184ed75f9030ede0902772142af5eec/web/rpc/jsonrpc/public.go#L284)
- 此版本取查询时间桶末值，负数表明失败结果。仅可呈现可见样本的趋势、分位与覆盖，不能推断包计数、真实丢包率或原始 RTT P95。采集端缺报另记。[聚合源码](https://github.com/komari-monitor/komari/blob/0ca87aafd184ed75f9030ede0902772142af5eec/internal/metricstore/ping_records.go#L65)

## XiaoV2board 阶段 05

使用既有 getNodes 读取全局面板节点，登录重用缓存，认证失效时刷新一次。节点读取响应为列表，尚未验证分页契约。即便列表成功返回，也将缺项视为本次未确认。只保存显示字段，状态码按上游值展示，组编号兼容整数和十进制字符串。回退可停用新档案入口并继续使用既有节点列表，本地快照表可保留。
