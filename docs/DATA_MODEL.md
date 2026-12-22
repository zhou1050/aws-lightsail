# 数据模型与 01 实施单

backend/app/models.py:96–152 的 InstanceSetting 唯一键为 user_id、credential_id、region、instance_name。外部资产 credential_id 为空，SQLite 允许同键多行。凭证删除有级联影响。ServerOpsProfile（395 起）使用唯一 setting_id 外键，含 SSH 身份、密文、指纹、TLS 目标、巡检开关与摘要。节点绑定为一对单值字段。流量、登录、历史 IP 仍依赖 AWS 维度。

2026-12-22 对 /data/app.db 以 mode=ro 聚合。sqlite_master 中 table 计数 20，284 条设置，7 条外部，4 条节点 ID 非空，7 份运维档案，scheduled 合计 0。外部按用户、地区、名称重复组 0，pragma_foreign_key_check 返回 0 条。升级前重新统计，避免把设置数当在线数。

## 目标与迁移顺序

1. 阅读 database.py:25–28、54–148、373–379。SQLite WAL、外键、busy_timeout 5000。沿用 create_all → migrate_schema → create_all 和幂等加列。隔离复现旧凭证非空表重建。
2. 增量建立 Asset 稳定 ID、所有者、来源、生命周期，setting_id 唯一映射。AWS 仅在清单存在时保留只读候选。IP、名称可变，同名重建需核对身份。外部重名先报告再评估部分索引。
3. PanelRef 固定映射旧全局面板。NodeRef 唯一键为面板、类型、远端 ID。Binding 保留资产、节点、起止、来源、修订号。每节点至多一个有效主归属，资产允许多个节点。线路角色独立建模，见 NETWORK_QUALITY.md。
4. 本地分批回填，事务同时保存映射和进度。缺类型、重复、孤儿列冲突，重跑无重复。旧字段继续作为旧动作唯一依据。核对新增、改绑、解绑和删除入口，影子比对差异。禁止将旧动作扩展到全部关联。
5. 阶段 02 加标签、地址历史；03 加任务与子项；04 加时序观测；06 加服务与脱敏修订；07 加故障事件。按所有者、目标、时间、状态建必要索引。避免删除凭证时误删审计历史。
6. 核验主键集合、密文完整性、旧 API、跨用户和外键。失败关闭新读路径，保留旧字段。用隔离快照演练恢复。
