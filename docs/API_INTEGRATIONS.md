# 集成契约登记

|来源|复用入口|待验证|
|---|---|---|
|AWS|services/lightsail.py、instance_cache、collector、quota_requests|凭证、区域、实例身份，分页与限流。不得把历史地址当当前 SSH 地址|
|Komari|阶段 04 新增只读适配器|版本、认证、稳定主机 ID、心跳、资源、流量单位、设备间历史与方向、数据权限|
|XiaoV2board|services/xiaov2board.py:195–434、routers/integrations.py|实际版本、分页、节点类型与编号、标签、权限组、上报时间可见性。使用公开字段白名单|
|SSH|routers/server_ops.py、services/server_ops.py、routers/terminal.py|指纹固定、认证方式、Linux 权限、日志读取范围、证书目标|

每次验证填写日期、部署版本、代码位置、脱敏请求与响应字段、权限、分页、时区、超时和错误语义。区分已实测、仅代码可见、版本相关、不可用、待验证。禁止将凭证、完整原始配置或客户日志写入仓库。只读同步不调用写方法。跨来源优先明确绑定，IP 相同仅生成候选。部分返回不触发解绑。
