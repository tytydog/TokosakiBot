# 安全与隐私

## 报告安全问题

发现疑似漏洞或凭据泄露时，请私下联系维护者，提供受影响版本、文件位置和使用虚构数据的复现步骤。不要在公开 Issue、截图或日志里贴出真实聊天、完整访问链接、绑定码或密钥。

如果凭据已经泄露，请先撤销或轮换凭据，更新相关服务并核对访问记录。删除当前文件无法使旧凭据失效。涉及 Git 历史时参阅 [GitHub 敏感数据清理指南](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)。

## 使用时保护数据

- 启动前检查[密钥来源](README.md#快速开始--windows)。启用在线模型后，输入、相关记忆、对话和附件可能发送给模型服务。需要本地处理时，在设置中开启仅本地检索并用 `/状态` 确认。
- 不要分享启动器打开的完整地址，其中包含访问密钥。不同人格可能共享已确认的资料和记忆，不能用作账号隔离。
- 保护整个 `private/` 目录、云端数据目录和备份。删除应用中的记录不会同步清除旧备份。恢复前先停止服务并保留现有数据库及 WAL 文件。详见[使用手册](USER_GUIDE.md#启动与数据)。

## 提交前检查

每个克隆单独设置。先审阅[提交钩子](.githooks/pre-commit)和[扫描规则](.gitleaks.toml)，检查已有钩子，避免覆盖。安装 [Gitleaks v8](https://github.com/gitleaks/gitleaks/releases) 并加入 PATH。Windows 也可将已校验的程序放在 `.git/myai-tools/gitleaks.exe`。

```sh
git config --show-origin --get core.hooksPath
git rev-parse --git-path hooks
```

确认没有钩子冲突后启用检查。如需隐藏邮箱，将下方示例换成 [GitHub 邮箱设置](https://github.com/settings/emails)里的 noreply 地址。该设置只影响后续提交。

```sh
git config --local user.email "ID+USERNAME@users.noreply.github.com"
git config --local core.hooksPath .githooks
git hook run pre-commit
```

只暂存需要提交的文件，运行 `git diff --cached --check` 并审阅 `git diff --cached`。钩子检查暂存区中的忽略路径，并扫描本次暂存差异。它不能覆盖全部历史，也不能可靠识别所有个人信息、图片或压缩包内容。测试只用虚构样本，原始评测结果留在仓库外或 `private/` 中。
