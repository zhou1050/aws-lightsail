# 内网体验环境

仅限受信内网 http://192.168.88.104:8081 。登录 preview，初始密码保存在主机 /root/nodekeeper-preview/preview.env（600）。不要提交或分享该文件。修改登录密码后以独立卷内账号为准。HTTP 明文，仅使用独立测试密码。严禁录入真实密钥、服务器与节点信息。

从顶栏进入资产与线路。5 台第三方示例、双中转和 4 条模拟巡检。健康中心可评估已有观测。20 分钟后示例会显示过期，已打开的事件仍保留。首页无 AWS 凭证属正常。无云、SSH、面板或监控外联，排队任务不会执行。不能将预览库转作生产。

在仓库根运行 (cd frontend && npm run build) 后运行 bash ops/preview/install.sh。依赖当前主机已有的 aws-lightsail-backend:latest 与 frontend 基础镜像及其依赖。依赖升级时单独重新核验。安装使用独立镜像、Compose 项目、密钥和卷，不加载生产数据库。核查 backend 网络为 none，前端只挂载 ipc，检查两端 /api/health。启动期间可能短暂 502。临时构建目录保留在 /root/nodekeeper-preview/build.*。

仅停止测试环境使用 docker compose -p nodekeeper-preview -f ops/preview/compose.yaml down 。保留卷和密钥，不使用 -v。重启使用同一命令将 down 改为 up -d。
