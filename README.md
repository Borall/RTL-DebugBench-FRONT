# RTL-DebugBench

参赛者提交逐题 RTL 诊断结果，并提供可复跑的 Agent 源码。服务器即时给出初评，团队在独立环境复测。审核人确认后，仅复测成绩进入同版本排行榜。没有补丁上传环节。

第一次演示请看 [使用说明](使用说明.md)。界面延续原站英文样式，亮暗跟随操作系统。旧 SWE-bench 静态快照在 Reference boards，不参与 RTL 评分。

## 模块和优先级

| 优先级 | 源码 | 职责 |
| --- | --- | --- |
| P0 | `benchmark.py`、`benchscore.py` | 校验题集和预测、导出公开输入、根因级评分 |
| P0 | `app.py`、`storage.py`、`schema.sql` | Flask API、权限检查和 SQLite 事务。benchmarks 锁定版本，submissions 保存两次评分和状态，artifacts 保存结果和源码，events 记录审核历史 |
| P0 | `site/index.html`、`submit.html`、`review.html`、`format.html` 及 `site/js` 和 `site/css` | 同源前端、下载、提交、回执查分、复测审核及按指标排序 |
| P1 | `tools/retest.py`、[复测说明](tools/RETEST.md) | 独立复测机获取 ZIP 或固定 Git 版本，在离线容器中执行，输出 JSONL |
| P1 | `serve.py`、`Dockerfile`、`compose.yaml` | Waitress 服务、本地启动和单机部署 |

## 安装和运行

使用 Python 3.11+，开发验证环境为 Python 3.13。Web 依赖 Flask 3.1.3 和 Waitress 3.0.2。SQLite 来自 Python 标准库。无需 Node 或另装数据库服务。

在项目根目录打开 PowerShell。Windows 用户也可以直接双击 `打开网站.cmd`，首次运行会建立虚拟环境并安装依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe serve.py
```

浏览器打开 http://127.0.0.1:8000/ 。按 Ctrl+C 停止。端口被占用时先运行 `$env:RTL_PORT='8001'` 再启动。Linux 和 macOS 对应使用 `python3 -m venv .venv` 和 `.venv/bin/python`。

### 环境变量

本地直接运行读取进程环境变量。`.env` 仅供 Docker Compose 自动加载。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| RTL_HOST | 127.0.0.1 | 仅允许此地址自动生成本地审核令牌。网络监听须显式配置令牌 |
| RTL_PORT | 8000 | 直接启动时为服务端口，0 自动选空闲端口。Compose 下为宿主机端口 |
| RTL_OPEN_BROWSER | 1 | 本地自动打开浏览器，0 关闭 |
| RTL_ADMIN_TOKEN | 本地每次随机生成 | 24 到 256 个不含空格的可打印 ASCII 字符。自设值不会在控制台显示 |
| RTL_DATABASE | var/bench.sqlite3 | 数据库文件路径，不能放在 site 目录下 |
| RTL_DATASET | 留空 | 服务器私有、带标准标注的 JSONL 路径。留空使用两道合成题 |
| RTL_VERSION | demo-v1 | 指定正式题集时必须另设唯一版本号，不能以 demo 开头 |

如需固定审核权限，可先用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成随机令牌。安全保存后在当前 PowerShell 设置 `$env:RTL_ADMIN_TOKEN='替换成生成的令牌'`。切勿把真实令牌写入源码、仓库或参赛者说明。

## 题集和评分约定

默认的 `demo/gold.jsonl` 只含合成标注。`demo/agent.py` 是两条规则的演示程序。演示与正式提交按版本隔离，不会相互排名。正式数据沿用 rtl-benchmark-build 的 `agent.export_dataset` 格式。先在该仓库根目录用其项目环境导出经团队确认的样本，替换下列示例路径。

```powershell
python -m agent.export_dataset --examples-dir "D:\approved\examples" --output "D:\private\rtl-v1.jsonl"
```

然后在网站项目根目录执行以下命令。

```powershell
$env:RTL_DATASET='D:\private\rtl-v1.jsonl'
$env:RTL_VERSION='rtl-v1'
.\.venv\Scripts\python.exe serve.py
```

题集文件不超过 256 MiB，每行一个含 `input` 和 `bug_info` 的 JSON 对象。可显式给出 `task_id`，缺省按 `repo#pr_id` 生成。服务会记录原始文件 SHA-256 和评分版本，复用版本号但文件内容或计分版本变化将拒绝启动。切换版本前请先处理队列。切回原文件和原版本可继续审核旧记录。

**仅将允许参赛者查看的材料放入 input。** 下载接口输出任务 ID、规格、缺陷 RTL 以及存在的仓库、PR、提交号等公开元数据，过滤标准标注。正式比赛若要隐藏来源，请先给题目分配独立 ID、清理可追溯元数据及代码内的答案提示，再生成正式题集。发布前确认数据授权和评测规则。

### entry-v1

默认参照 `agent/experiments/agent_baseline.md`，按独立根因统计。单文件行号形如 `[[2,2]]`，多文件使用 `[{"file":"top.sv","lines":[[2,2]]}]`。从第 1 行起，区间包含首尾。详见 Format 页面及同目录评分测试。

- 每道题一行结果，包含 `task_id`、按可疑度排序的 `candidate_ranking` 和最终诊断 `bug_info`。可用两个空数组表示无判断。最终诊断位置必须出现在候选中。同一条诊断可有多个区间。
- 同题同文件有行号重叠才可匹配。先最大化一对一匹配的根因数，再最大化总 IoU。全题集根因级 F1 为 `2 × 匹配数 / (预测数 + 标准根因数)`。同分并列。
- 同时报告 Precision、Recall、平均行号 IoU、两级类型准确率和 Hit@1/5。IoU 与类型准确率分母均为全部标准根因数。Hit@K 以展平后的前 K 个区间命中任一标注的题目占比计算。`bug_desc` 和 `fix_hint` 必填，当前不评价文字质量。
- 初评与复测均由服务端计算。忽略每题记录顺序和 JSON 键顺序后，若任一预测内容不同，审核人须填写差异说明才能发布。审核备注对提交人可见。

## 接口

同源调用，失败返回 `{"error":"说明"}`。个人回执与审核令牌均经 `Authorization: Bearer <令牌>` 发送。个人回执只在创建时返回一次，数据库只保留其摘要。不要写入 URL。

| 方法和路径 | 权限 | 输入或返回 |
| --- | --- | --- |
| GET /api/benchmark | 公开 | version、demo、tasks、fingerprint、scoring_version 和文件限制 |
| GET /api/tasks、/api/template | 公开 | 题目或空白作答模板 |
| GET /api/demo/results、/api/demo/source | 仅演示 | 演示结果和 Agent 源码包 |
| POST /api/submissions | 公开 | multipart 表单，返回 201 和 receipt、submission |
| GET /api/status | 个人回执 | 该次提交的分数、状态和历史 |
| GET /api/leaderboard | 公开 | 当前版本和审核发布的复测分数 |
| GET /api/reviews | 审核令牌 | 当前版本的审核队列 |
| GET /api/reviews/{id}/source、/results、/rerun | 审核令牌 | 源码 ZIP、提交结果、复测结果。GitHub 方式通过队列中的地址和提交号取源码 |
| POST /api/reviews/{id}/retest | 审核令牌 | multipart 中的 results 和可选 note，服务器复评 |
| POST /api/reviews/{id}/demo-retest | 审核令牌 | 仅对与内置样例摘要完全一致的演示 ZIP 复跑内置规则 |
| POST /api/reviews/{id}/publish、/reject | 审核令牌 | JSON 对象 `{"note":"审核说明"}`，驳回或差异发布必填 |
| GET /api/retest-guide | 公开 | 独立复测指南 |

提交表单必须包含 `version, agent, model, team, instructions, results`。代码用 `source` 文件或 `github` 加 `commit` 二选一。仅接受公开 GitHub 仓库 HTTPS 地址与完整的 40 位提交号，提交时校验格式，实际可访问性在独立复测时核实。结果上限 8 MiB，源码 ZIP 上限 20 MiB，整个请求上限 30 MiB。推荐入口为 `python agent.py tasks.jsonl results.jsonl`。可以用以下方式在本地演示版验证 API。

```powershell
$base='http://127.0.0.1:8000/api'
Invoke-WebRequest "$base/demo/results" -OutFile demo-results.jsonl
Invoke-WebRequest "$base/demo/source" -OutFile sample-agent.zip
curl.exe -F "version=demo-v1" -F "agent=SignalCheck" -F "model=Rules" -F "team=Demo" -F "instructions=python agent.py tasks.jsonl results.jsonl" -F "results=@demo-results.jsonl" -F "source=@sample-agent.zip" "$base/submissions"
```

状态流转为 `pending → retested → published`，前两种状态均可驳回为 `rejected`。400 表示输入不合规，401 表示缺少或无效令牌，403 表示禁止操作，404 表示资源不可用，409 表示状态或版本冲突，413 表示请求过大。重复发布会被拒绝。

## 单机部署与维护

安装 Docker 和 Compose。在项目根目录执行以下 PowerShell 命令。首次部署时复制配置，已有 .env 时保留原文件。

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
New-Item -ItemType Directory -Path private -Force
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

将随机值填入 `.env` 的 `RTL_ADMIN_TOKEN`，需要正式题集时将其放在 `private/tasks.jsonl` 并启用示例中的两个数据变量。容器内读取只读的 `/data/tasks.jsonl`。请确保容器用户 10001 可读取题集，数据库位于持久卷 data。

```powershell
docker compose up -d --build
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/api/benchmark
docker compose down
```

最后一条用于停止服务，运行期间无需执行。不要使用 `down -v` 删除数据库卷。单机备份可在项目根目录运行以下命令。备份包含私有提交和源码，请将其转存到受控位置。还应单独备份对应版本的题集和配置。

```powershell
python -c "import sqlite3; sqlite3.connect('var/bench.sqlite3').backup(sqlite3.connect('var/backup.sqlite3'))"
```

上例用于默认本地数据库。容器内可在该命令前加 `docker compose exec web`，再用 `docker compose cp web:/app/var/backup.sqlite3 ./backup.sqlite3` 取出备份。恢复时应先停止服务，保留原数据库和 WAL 文件，使用备份恢复到空目录。

当前版本面向团队试用。审核权限共用一个令牌，未接入用户账号。公开部署前请配置 HTTPS 反向代理、访问控制、按用户或来源限流、提交次数与存储配额、日志脱敏和数据保留策略。请将审核页和审核接口限定在团队网络。不要在网站主机执行外部提交或挂载 Docker 套接字。独立复测工具默认断网，需要模型 API 的 Agent 需由团队另配受控执行环境。平台依赖审核人如实上传独立结果，尚无自动任务调度或复跑来源证明。

## 来源

原始静态快照来自 [SWE-bench Team](https://github.com/SWE-bench/swe-bench.github.io/tree/f69263e105774b47b3bdce78a07e5d4ee509ee70)，保留原始 LICENSE。已改动导航、主题、页脚和提交页面，新增 RTL 评测服务。参考页的第三方文档、图表或日志可能需要联网。图标使用 [Font Awesome Free 6.2.0](https://fontawesome.com/license/free)，本地资源位于 site/css/vendors/fa。
