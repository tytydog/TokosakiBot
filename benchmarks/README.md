# 性能与对话评测

以下脚本使用虚构资料。默认先跑离线测试。真实模型评测单独执行，会向 DeepSeek 发送测试内容并产生费用。

## 离线复跑

在仓库根目录打开 PowerShell，使用按[快速开始](../README.md#快速开始--windows)安装的虚拟环境。

```powershell
$env:MYAI_ENV = "test"
$env:OPENBLAS_NUM_THREADS = "1"
.\.venv\Scripts\python.exe tests\performance_local.py
.\.venv\Scripts\python.exe tests\dialogue_local.py
.\.venv\Scripts\python.exe benchmarks\perf.py 500
.\.venv\Scripts\python.exe benchmarks\perf.py 5000
.\.venv\Scripts\python.exe benchmarks\scenes.py
```

[perf.py](perf.py) 在临时数据库中测量检索和首页接口耗时。[scenes.py](scenes.py) 拦截模型调用，检查 QQ 对话送入模型的资料。缺少本地 BGE 模型时会显示 `bge=false`，这组结果应单独比较。两者都可用 `--source` 指向另一个可信源码目录做对照。

## 如何解读结果

以下是开发期间的一次本机测量，用于说明测试覆盖范围。机器配置、数据分布和依赖版本都会影响结果。

| 虚构笔记数 | 关键词检索 | 含向量打分的检索 | 首页精简接口 |
| ---: | ---: | ---: | ---: |
| 500 | 5.52 ms | 9.33 ms | 2.95 ms |
| 5,000 | 58.25 ms | 90.57 ms | 5.46 ms |

每项预热后取 5 次中位数。向量测试使用固定种子的 512 维向量，不含模型编码时间。首页使用 Flask 测试客户端，不含网络传输和浏览器渲染。

对话测试用 500 条虚构资料检验上下文选择。重复 10 次询问周六安排，10 次都选中了相关画室日程。重复 10 次要求夸奖，均未带入该日程。这里检查的是请求内容，无法据此判断最终回答质量。

## 可选的在线评测

[roles.py](roles.py) 生成 84 条测试请求。[sample.py](sample.py) 只有在显式传入 `--live` 时才会付费调用模型。先检查生成的请求，再通过 `DEEPSEEK_API_KEY` 或 `BENCH_KEY_FILE` 指定测试密钥或密钥文件。不要上传原始请求、回答或评分表。

```powershell
$dir = "private/benchmarks/run-$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory -Path $dir
.venv/Scripts/python benchmarks/roles.py | Set-Content -Encoding ascii "$dir/jobs.jsonl"
```

检查 `jobs.jsonl`，确认使用测试密钥并接受费用后，在同一窗口运行以下命令。

```powershell
Get-Content "$dir/jobs.jsonl" | .venv/Scripts/python benchmarks/sample.py --live | Set-Content -Encoding ascii "$dir/frames.jsonl"
.venv/Scripts/python benchmarks/score.py $dir
```

[score.py](score.py) 检查编号、正文、来源和执行边界。把 `blind.csv` 复制为 `ratings.csv`，对自然度、性格、情绪和事实分别打 0–2 分，再运行评分命令汇总。0 表示明显违背，1 表示一般，2 表示贴合且有依据。高峰费率使用 `--peak`，不同费率时段分开采集。

一次固定历史回放中，三个角色在第 1、10、30、100 轮的 12 个检查点均通过核对。检查点回答不会写回下一轮，不能据此推断连续生成 100 轮时的人格稳定性。
