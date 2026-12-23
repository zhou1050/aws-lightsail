# 11A 全平台质量审计

基线 018edf1，工作分支 codex/performance-stability-regions。范围为源码入口、阶段交付差距、隔离回归与 8081 预览。没有执行生产升级、真实 SSH、面板写入或云操作。未发现本轮可复现的 P0 数据破坏。P1 现场证据缺口仍阻止发布。审计不替代完整安全评估。

## 验收矩阵

|范围|入口与检查|结果与后续|
|---|---|---|
|00 交接|路线、决策、数据模型、网络质量、部署和测试计划|11 拆分，12 单独授权|
|01 兼容|asset_inventory、test_asset_inventory，预览空库初始化、重启和内存备份|通过。旧结构、生产快照最新对比归 11B，历史 284 条不能作为当前数量|
|02 资产|Assets、assets、test_assets_api|实测 5 台、双中转，直接打开和刷新已修。大规模及 AWS 合并归 11E/G|
|03 任务|Tasks、tasks、test_task_queue|模拟领取互斥、取消、重启、断联、导出、权限撤销。预览禁用执行，历史最近 100 项。原实例批量入口仍需单独验收|
|04 监控|Komari、test_komari|乱序、方向、缺报、历史覆盖模拟。预览无凭证返回 409。真实 24h、包计数与采集开销归 11G/H|
|05 面板|PanelInventory、test_panel_inventory|同号不同类型、认证刷新、保留旧主绑定模拟通过。未接上游，禁止把本地关联当成面板发布|
|06 程序|ServerOps、program_inventory、test_program_inventory|重复扫描刷新已修。Docker 标签不能证明运行版本，证书来自上次巡检，未知版本需现场核验|
|07 故障|HealthCenter、test_health_center|点击评估生成 DEMO-01 服务确认异常和 DEMO-02 认证疑似。历史截断已修。云和线路独立规则待 11D|
|08 维护|ServerOps、maintenance、test_maintenance|预检及任务逻辑隔离回归。未执行系统变更，日志轮转后服务重新打开文件待 11G|
|09 批量|AssetBatches、test_asset_batches|局部应用、修订冲突、防止破坏路径角色的模拟通过。历史最近 50 项，跨页操作归 11C/F|
|10 演练|MigrationDrills、test_migration_drills|架构过期、未来时间、跨用户、容量、重复请求和回退模拟。已加历史游标。备份编号只作登记，不能证明可恢复|
|旧业务|instances、traffic、logs、server_ops、terminal 等|回归覆盖旧策略、登录、换 IP 回滚、日志。无 AWS 凭证时首页及流量页提示绑定。未在生产验证新代码|

## 问题与风险

- P1 已修。health_center.py 按所有事件倒序取 200 会漏掉持续故障。改为所有未恢复加最近 200 条已恢复，用 201 条恢复记录覆盖旧故障场景。大规模活跃事件需测响应体大小。
- P1 已修。相同程序扫描不新增修订时没有刷新观测时间。现在成功重复采集只更新 observed_at，失败不刷新。演练架构证据沿用健康中心 20 分钟窗口，缺失、过期、未来时间均待核对。
- P1 已修。nginx 将 /assets 作为静态目录重定向到 80，Edge 复现拒绝连接。精确匹配 /assets 和 /assets/，保留静态文件缓存，直访复测成功。
- P2 已修。演练只暴露最近 50 条。保持原数组契约，按 before 游标加载更早记录，拒绝越界编号，限定所属用户。浏览器未手动创建 51 条。
- P1 未验证。真实恢复能力、指定双机故障定位、权限与日志全链路、长时间采集、千台压力。未查实前不发布。
- P2 待改。无凭证时部分页面仍请求 instances 或面板节点并收到 400，Komari 返回 409。统一无配置提示、减少空请求、分页和结构化详情归 11C。P3 主入口 653.83 kB，按加载测量再拆包。

## 复测记录

- AST 枚举 routers 下路由的身份依赖。登录和三个 WebSocket 使用独立逻辑，抽查终端首帧令牌。匿名请求 assets、health-center、tasks、migration-drills、其 pool、komari/bindings、asset-batches 均被拒绝。未逐个做所有角色的写操作测试。
- 断网 unittest 483 项 12.655 秒，专项 inventory 19 项通过。Node 51 项 4.605 秒，tsc --noEmit 和生产构建通过，Vite 27.22 秒。测试中的模拟失败日志未计为真实故障。
- Edge 1366×768 登录后直访首页、资产、批量、健康、服务器、任务、Komari、面板、演练、实例、流量、日志。760×900 复测资产、健康、演练、服务器，页面根节点横向溢出均 0。未逐按钮验收。
- 8081 后端重启后 SQLite 在线备份到内存，integrity_check 为 ok，外键异常 0。5 资产、4 档案、4 跳点、2 故障、0 AWS 凭证。后端仅 lo。8080 两个容器 ID 前后一致，两端健康接口均正常。未对生产库做逐行比对。
