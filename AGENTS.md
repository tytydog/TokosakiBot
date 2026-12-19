# 常咲公开仓库协作指南

本指南适用于整个 TokosakiBot 仓库。面向使用 Windows 本机版或 Ubuntu 自托管版的用户开发。项目概览见 [中文首页](README.md) 和 [English README](README.en.md)。

## 修改前

- 先运行 `git status -sb`，保留工作区中与任务无关的改动。查阅 [使用手册](USER_GUIDE.md) 确认现有行为，区分 [路线图](ROADMAP.md) 中的计划和已经实现的功能。
- 让新功能适用于全新安装。个人偏好通过配置表达，避免依赖开发者的本机路径、相邻项目、特定账号或服务器。
- 修改资料、记忆或排程逻辑时，检查对已有 SQLite 数据、来源追溯和撤销行为的影响。涉及迁移时说明备份、升级及恢复方法。

## 测试与隐私

使用临时数据库、虚构样本和模拟接口。不要读取真实聊天、访问密钥或私人提示词来构造测试。避免在日志、截图和问题报告中披露完整访问链接。

在已安装本机依赖的 Windows 环境中，从仓库根目录另开 PowerShell 运行基础回归。

```powershell
$env:MYAI_ENV = "test"
.\.venv\Scripts\python.exe tests\smoke.py
.\.venv\Scripts\python.exe tests\receipts_local.py
```

根据改动补充针对性测试。常规验证不使用 `--live`，不连接真实模型或 QQ 网关。只改文档时，检查链接、命令和差异格式即可。提交说明中列出已执行的检查及未验证的部分。

## 文档与提交

- 安装、配置、功能或限制变化时，同步更新中英文 README，并按需更新使用手册和 [应用内功能说明](SELF_KNOWLEDGE.md)。
- 将用户可见的变化记入 [更新日志](CHANGELOG.md) 的「未发布」部分。记录实际影响和必要的升级步骤。仅在维护者明确安排发布时创建版本标签或 GitHub Release。
- 公开内容仅引用公开可访问的资料。保留 [Apache-2.0 许可证](LICENSE) 和第三方声明，引入新组件时核实授权及分发条件。
- 按 [安全清单](SECURITY.md) 配置提交钩子，逐项审阅暂存差异并运行 `git diff --cached --check`。发现真实凭据时停止推送，私下通知维护者。
