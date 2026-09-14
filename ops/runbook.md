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
