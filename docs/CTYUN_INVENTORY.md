# 天翼云资产接入

ctyun 开机备份 88a668e 的构建产物调用 POST https://ctecs-global.ctapi.ctyun.cn/v4/ecs/list-instances，使用 regionID、pageNo 和 pageSize。此地址来自现有项目，未核对官方当前文档或实网调用。独立开机程序按备份部署配置使用 https://<部署主机>:18443/api/。当前 NodeKeeper 主机未发现该项目容器。

本阶段实现离线清单入口。输入为规范化 JSON 数组，每项含 account、region、instance_id、name、ip，可附 status 和 flavor。account 使用稳定的账号代号，不填密钥。示例

```json
[{"account":"demo","region":"demo","instance_id":"ecs-1","name":"样例","ip":"192.0.2.10"}]
```

在隔离环境从后端运行 python -m app.ctyun_import inventory.json --owner 1 预览。加 --apply 才写 NodeKeeper 本地档案。按管理员、账号、地域和实例 ID 去重，使用现有外部资产能力，服务商标识为 ctyun。同名同地域或相同 IP 的现有外部档案需要核对。已关联档案的 IP 变化仅报告，避免改变 SSH 目标。清单缺失不会自动删除。规格和云状态保存在映射表中。

尚未接入在线取数。需要确定实际部署地址及其可用的只读导出入口，或以专用凭证接入天翼云只读 API。保留原程序的数据库、账号和购买续费流程。
