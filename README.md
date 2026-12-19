<img src="static/icon-192.png" width="64" height="64" alt="Tokosaki">

# Tokosaki · 常咲

**简体中文** · [English](README.en.md) · [使用手册](USER_GUIDE.md) · [安全与隐私](SECURITY.md) · [开发路线图](ROADMAP.md)

常咲（Tokosaki）是一款面向个人的中文助手。把散落在聊天、文档和日历里的事项放进自己的 SQLite 资料库，在网页或 QQ 私聊中查出处、排时间、做复盘。你可以切换人格，也可以只使用本地检索。

**v0.9.0** · Windows 本机运行 · Ubuntu 自托管 · 可选 DeepSeek 和 QQ 官方机器人

## 从一条消息开始

| 想做的事 | 在对话框中试试 |
| --- | --- |
| 保存一个偏好 | `/记住 我喜欢早晨散步` |
| 找回一条记录 | `/查找 散步` |
| 查看明天的安排 | `/日程 明天` |
| 尝试安排一项任务 | `下周五之前写完报告，需要六小时` |
| 了解当前渠道的指令 | `/帮助` |

**排程前先看设置。** 只想查看方案时，选择手动模式。半自动模式等你确认草稿，全自动模式在条件满足时可以直接写入日历。排程使用北京时间。

- **资料与记忆**　支持 PDF、DOCX、XLSX、TXT、Markdown、CSV 和常见图片。结合全文和本地向量检索，保留记录来源，可更正、停用或删除。自动记忆默认开启，可在设置中关闭。
- **人格与对话**　可编辑人设、独立试聊和恢复旧版本。不同人格分别读取近期对话和相处记录，已确认的个人资料与长期记忆可共享。人格切换不能用作账户隔离。
- **计划与复盘**　按截止时间和空档拆分任务，查看日、周、月复盘。程序核对执行结果，支持审计和部分操作撤销。
- **网页与 QQ**　网页支持流式回复，绑定后的 QQ 私聊可查询资料、处理任务和查看出处。当前不支持 QQ 主动推送或第三方日历同步。

## 快速开始 · Windows

准备 Git 和可从 PowerShell 运行的 Python，项目本地验证环境为 Python 3.14。首次启动需要联网安装依赖并从 Hugging Face 下载中文检索模型。

> **首次使用前检查密钥。** 本机优先读取 `private/model.key`，文件不存在时才读取环境变量 `DEEPSEEK_API_KEY`。启用在线模型后，问题、相关历史、记忆、文档或图片可能发给 DeepSeek 并产生费用。只使用本地功能时，请先确认没有可用密钥，启动后勾选「设置 → 仅本地检索，关闭 DeepSeek」。

```powershell
git clone https://github.com/tytydog/TokosakiBot.git
cd TokosakiBot
.\start-local.cmd
```

启动器会创建 `.venv`，安装依赖并在浏览器中打开本机服务 `127.0.0.1:8799`。保留运行窗口。再次双击 `start-local.cmd` 可以重新打开网页。**请勿分享自动打开的完整链接，其中含访问密钥。**

先发送 `/状态` 查看当前配置。没有模型密钥时仍可管理资料、检索本地记录和使用本地指令。生成式对话、图片理解和在线分析需要模型服务。

<details>
<summary>依赖或下载中断后如何重试</summary>

在项目根目录运行以下命令。已有可用虚拟环境时可跳过第一行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv\Scripts\python.exe download_model.py
.\start-local.cmd
```

</details>

## 配置与数据

| 可选项 | 使用方式 |
| --- | --- |
| DeepSeek | 把自己的密钥写入本机 `private/model.key`，或设置环境变量。重启后在设置中确认模型状态和用量 |
| QQ 私聊 | 按[绑定说明](USER_GUIDE.md#本机-qq-官方机器人)配置 `private/qq-bot.json`。同一个机器人只运行一个网关 |
| Ubuntu | 参阅[独立部署](USER_GUIDE.md#云端独立部署)。云端默认监听 `127.0.0.1:8788`，数据库与本机相互独立，不自动同步 |

本机资料库位于 `private/personal.sqlite3`。请保护整个 `private/` 目录，备份时注意数据库及 WAL 的一致性。临时对话不会写入正式聊天或新增长期记忆，但仍可能查阅已有资料。请用虚构数据报告问题，勿上传真实聊天、密钥、数据库或私人提示词。

## 模型兼容性

常咲目前仅支持 DeepSeek 官方 API，设置中暂不支持切换模型服务商。无需配置 API 密钥即可管理资料、检索本地记录和使用部分指令。

如需接入兼容 OpenAI Chat Completions API 的其他服务或本地模型，可自行修改以下文件：

- [config.py](config.py) 中的 `ENDPOINT` 和 `MODEL` 分别指定 API 地址和模型名称。
- [provider.py](provider.py) 负责读取密钥、构造请求、处理流式响应和查询 DeepSeek 余额。更换服务商时，请确认密钥只会发送到对应服务商的接口。

其他模型尚未经过兼容性验证。结构化输出、思考模式和图片理解等功能可能需要额外适配。

## 验证与参与

使用启动器创建的环境，在 PowerShell 中运行隔离测试。以下命令只模拟模型和 QQ，不需要正式凭据。

```powershell
$env:MYAI_ENV = "test"
.\.venv\Scripts\python.exe tests\smoke.py
.\.venv\Scripts\python.exe tests\receipts_local.py
```

提交前请先阅读[仓库安全清单](SECURITY.md)，新克隆需单独启用提交钩子。更多资料见[功能与指令](SELF_KNOWLEDGE.md)、[更新日志](CHANGELOG.md)、[评测方法和结果](benchmarks/README.md)及[后续计划](ROADMAP.md)。

## 许可与第三方组件

常咲的项目代码采用 [Apache License 2.0](LICENSE)。第三方修改版请明确标注来源和改动，避免让用户误认为是常咲官方版本。

界面使用 Tabler Icons 字体子集，见 [MIT 许可声明](static/tabler-LICENSE.txt)。首次安装另行下载 [BGE 中文向量模型的 ONNX 版本](https://huggingface.co/Xenova/bge-small-zh-v1.5)。外部组件和服务遵循各自的许可及使用条款。
