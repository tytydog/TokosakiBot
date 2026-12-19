<img src="static/icon-192.png" width="64" height="64" alt="Tokosaki">

# Tokosaki · 常咲

[简体中文](README.md) · **English** · [User guide (中文)](USER_GUIDE.md) · [Security (中文)](SECURITY.md) · [Roadmap (中文)](ROADMAP.md)

Tokosaki (常咲) is a self-hosted assistant for one person. It keeps notes, documents, tasks and schedules in SQLite. Search your records, check where an answer came from, or plan your week in a browser or a private QQ chat. The interface and natural-language commands are primarily in Chinese.

**v0.9.0** · Windows desktop launcher · Ubuntu server · Optional DeepSeek and QQ integrations

## Try a conversation

The examples below work with the Chinese interface. Type them directly into the chat box.

| Goal | Message |
| --- | --- |
| Remember a preference for morning walks | `/记住 我喜欢早晨散步` |
| Find records about walks | `/查找 散步` |
| Check tomorrow’s schedule | `/日程 明天` |
| Plan six hours of report writing before next Friday | `下周五之前写完报告，需要六小时` |
| Show commands for this channel | `/help` |

**Check your scheduling mode first.** Choose manual mode for suggestions only. Semi-automatic mode asks you to confirm a draft. Automatic mode can write directly to the calendar when all requirements are met. Schedules use Beijing time (Asia/Shanghai).

- **Documents and memory.** Import PDF, DOCX, XLSX, TXT, Markdown, CSV and common image formats. Combine full-text search with local embeddings, inspect sources, and correct, deactivate or delete records. Automatic memory is on by default and can be disabled.
- **Personas.** Edit a profile, try it in a separate chat and restore earlier versions. Recent dialogue and relationship notes are scoped to a persona. Confirmed personal records and long-term memories can be shared across personas. Switching personas does not isolate accounts.
- **Planning and reviews.** Split tasks across free time, review daily, weekly and monthly progress, inspect the activity log and undo supported changes. The application verifies action results.
- **Web and QQ.** Stream replies in the browser or use a paired QQ account for private messages, tasks and source lookups. Proactive QQ messages and third-party calendar sync are not currently supported.

## Quick start on Windows

Install Git and Python and make sure `python` works in PowerShell. The local test environment uses Python 3.14. First launch needs internet access to install dependencies and download a Chinese embedding model from Hugging Face.

> **Check for existing credentials before launch.** The local app reads `private/model.key` first. If the file is absent, it uses the `DEEPSEEK_API_KEY` environment variable. With the online model enabled, prompts, relevant history, memories, documents or images may be sent to DeepSeek and incur charges. For local-only use, start without a discoverable key and select **设置 → 仅本地检索，关闭 DeepSeek** in Settings.

```powershell
git clone https://github.com/tytydog/TokosakiBot.git
cd TokosakiBot
.\start-local.cmd
```

The launcher creates `.venv`, installs dependencies and opens the local service at `127.0.0.1:8799`. Keep the service window open. Run `start-local.cmd` again to reopen the browser. **Keep the full browser URL private. It contains an access key.**

Send `/状态` to check your configuration. Without a model key you can still manage documents, search local records and use local commands. Generative chat, image interpretation and online analysis require a model service.

<details>
<summary>Retry an interrupted installation or download</summary>

Run these commands from the project root. Skip the first line if the virtual environment already works.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv\Scripts\python.exe download_model.py
.\start-local.cmd
```

</details>

## Configuration and data

| Option | Setup |
| --- | --- |
| DeepSeek | Store your key in `private/model.key` or set the environment variable above. Restart and check model status and usage in Settings. |
| QQ private chat | Create `private/qq-bot.json` with string fields `appId` and `clientSecret`. Restart, open **设置 → QQ 私聊绑定** and send the pairing code to your bot in a private chat. Run only one gateway per bot. [Pairing guide (中文)](USER_GUIDE.md#本机-qq-官方机器人) |
| Ubuntu | See [server setup (中文)](USER_GUIDE.md#云端独立部署). The service binds to `127.0.0.1:8788` by default. Desktop and server databases are separate and do not sync automatically. |

The desktop database lives at `private/personal.sqlite3`. Protect the entire `private/` directory and use a consistent SQLite backup that includes pending WAL changes. Temporary chats do not add conversation history or new long-term memories, but they can still retrieve existing data. Use fictional data in bug reports. Never attach real conversations, credentials, databases or private persona prompts.

## Model compatibility

Tokosaki currently supports only the official DeepSeek API. You cannot switch providers in Settings. Without an API key, you can still manage documents, search local records and use some commands.

To use another service or a local model that exposes an OpenAI-compatible Chat Completions API, edit these files:

- [config.py](config.py) defines the API endpoint (`ENDPOINT`) and model name (`MODEL`).
- [provider.py](provider.py) loads the API key, builds requests, handles streaming responses and checks your DeepSeek balance. When switching providers, make sure each key goes only to its own provider’s endpoints.

Compatibility with other models has not been tested. Structured output, thinking mode and image understanding may require additional changes.

## Verification and contributions

Run these checks in PowerShell after setup. They use isolated storage and simulate model and QQ interactions without production credentials.

```powershell
$env:MYAI_ENV = "test"
.\.venv\Scripts\python.exe tests\smoke.py
.\.venv\Scripts\python.exe tests\receipts_local.py
```

Read the [security checklist (中文)](SECURITY.md) before submitting changes. Each clone needs its own hook setup. Further documentation in Chinese covers [commands](SELF_KNOWLEDGE.md), [changelog](CHANGELOG.md), [benchmarks](benchmarks/README.md) and the [roadmap](ROADMAP.md).

## License and third-party components

Tokosaki is licensed under the [Apache License 2.0](LICENSE). Please identify the source and changes in modified versions and avoid presenting them as official Tokosaki releases.

The bundled Tabler Icons font subset has its own [MIT license](static/tabler-LICENSE.txt). The [ONNX version of the Chinese BGE embedding model](https://huggingface.co/Xenova/bge-small-zh-v1.5) downloads separately on first setup. External components and services have their own licenses and terms.
