# 交接入口

**00 文档审计已完成。下一个任务为 01A，尚未实施任何新数据迁移。**

## 新会话直接发送

> 继续 NodeKeeper。完整阅读根目录 AGENTS.md 和 docs/PROGRESS.md，核对 Git 分支、差异和最新提交。按 docs/DEVELOPMENT_ROADMAP.md 的公共提示与下一未完成阶段开发，按当前进度执行，首次从 01A 开始，完成该阶段、独立复检、更新文档并提交。只做本阶段，生产上线另行安排。特别核对旧绑定兼容、多角色、多中转和 24 小时指标数据模型。

以后只需说「按交接记录继续下一阶段」。如进度已更新，以最新已验收记录为准。

## 阅读顺序

- [目标](PROJECT_VISION.md) · [现状审计](CURRENT_ARCHITECTURE.md) · [目标架构](TARGET_ARCHITECTURE.md) · [决策](DECISIONS.md)
- [阶段提示词](DEVELOPMENT_ROADMAP.md) · [数据迁移](DATA_MODEL.md) · [线路和质量](NETWORK_QUALITY.md)
- [接口](API_INTEGRATIONS.md) · [兼容矩阵](COMPATIBILITY_MATRIX.md) · [复检](TEST_PLAN.md) · [上线](DEPLOYMENT.md)

## 00 记录

2026-12-22。源码起点 37ffb4e。仓库 /root/aws-lightsail，分支 codex/performance-stability-regions。完成源码入口、数据库只读聚合、部署健康核查和规划。01–11 待开发。Komari 设备间历史可用性、线上 API 版本、AWS 测试机、恢复演练待核实。既有 7 台第三方接入记录不能代替新版本实测。

## 每轮追加

日期、阶段及子任务、基线与开发提交、变更文件、数据库/API/UI 影响、测试命令与数字、实测范围、未验证项、部署与回滚状态、下个可执行任务。禁止记录凭证。
