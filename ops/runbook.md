# Lightsail 管理平台恢复手册

## 首次部署检查

- 生成稳定的 `SECRET_KEY` 与 Fernet `ENCRYPTION_KEY`，只写入服务器本地 `.env`。
- 把 `ENCRYPTION_KEY` 复制到密码管理器；不要把密钥写入仓库、备份脚本或聊天记录。
- 从 `docker-compose.override.yml.example` 复制本地覆盖文件，并把宿主机备份目录改成实际路径。
- 执行 `ops/backup.sh`，确认宿主机目录中出现数据库文件。
- 使用一份测试备份演练 `ops/restore.sh`。

## 自动备份

建议每天执行一次：

```cron
15 3 * * * cd /root/aws-lightsail && ./ops/backup.sh >> /var/log/aws-lightsail-backup.log 2>&1
```

默认保留 14 天。可在 cron 中设置 `LIGHTSAIL_BACKUP_RETENTION_DAYS=30`。

## 恢复数据库

1. 确认本地 `.env` 中的 `ENCRYPTION_KEY` 与备份时一致。
2. 确认备份文件位于映射到容器 `/backups` 的宿主机目录。
3. 执行 `./ops/restore.sh app-YYYYMMDDTHHMMSSZ.db`。
4. 登录平台，校验一组 AWS 凭证并在「面板联动」执行连接测试。

恢复脚本会先校验备份，停止前后端，原子替换 SQLite 文件，再重新启动容器。

## 丢失 ENCRYPTION_KEY

没有原密钥就无法解密数据库中的 AWS Secret Access Key、面板密码和 Webhook 地址。生成新密钥并更新 `.env` 后，需要在页面重新录入这些敏感配置。不要尝试把密钥硬编码进代码。

## 面板联动故障

- 在「面板联动」页面执行连接测试，确认地址、管理员路径和账号。
- 检查面板节点 Host 是否与 Lightsail 静态 IP 一致。
- 自动换 IP 失败时先看实例详情的最近结果；旧 IP 会在新 IP 或面板同步失败时尝试恢复。
- 删除实例后若面板清理失败，可在「面板联动」节点表中手动停用或删除节点。

## 阶段 08 日志保留与恢复

先在任务中心运行维护预检，核对档案和可用空间。保留策略是主机管理员在维护窗口内执行的单机操作。NodeKeeper 的任务中心继续提供只读预检和预约。配置工具使用目标机上的 Python 3.9 或更新版本。

- Journal 片段作用于专用命名空间 nodekeeper-maintenance。目标服务必须已经明确使用该命名空间，且版本支持命名空间配置。默认 journal 与审计日志继续使用自身策略。
- Logrotate 只匹配 /var/log/nodekeeper-maintenance/*.log。确认目录只含获准轮转的应用日志，写入程序能在文件重命名后重新打开日志，现有规则无重复匹配。14 代表按日轮转后保留 14 份，空日志跳过。
- 变更前按组织保留要求备份须保留的日志。恢复配置只恢复配置文件，轮转后已经清理的日志需从独立备份恢复。

预览用 python3 ops/retention_policy.py preview journal --days 14，或将 journal 换为 logrotate。先在临时目录用 --root 演练 apply 和 restore。正式变更时在目标机执行相同命令，将 preview 换为 apply 并加 --confirm。回退时用 restore 加 --confirm。备份位于 /var/lib/nodekeeper-retention。工具记录首份原始内容与权限，检测人工修改，重复提交可恢复半途写入。

复检 journal 时使用 systemd-analyze cat-config systemd/journald@nodekeeper-maintenance.conf 核对优先级。正式激活由管理员按该主机运维流程处理。复检 logrotate 时执行 logrotate -d /etc/logrotate.conf，检查冲突及语法。恢复后重做同样的检查。工具本身只写入或恢复配置片段，服务重载与实际轮转由目标主机运行机制负责。

依据 [journald 命名空间配置](https://www.freedesktop.org/software/systemd/man/latest/journald.conf.html) 和 [logrotate 手册](https://man7.org/linux/man-pages/man8/logrotate.8.html)。
