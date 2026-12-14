# 在独立机器上复跑 Agent

审核人从 Review 页取得提交的源码包或 GitHub 地址与完整提交号，下载同一题集版本的公开 `tasks.jsonl`。复跑成功后，在 Review 页选中原提交，上传新生成的 `results.jsonl`。系统会按同一份参考标注重新计分。发布前请核对两次结果及差异。

## 环境和操作

使用专门的复测机或一次性虚拟机，安装 Python 3.10+ 和能运行 Linux 容器的 Docker。使用 GitHub 方式还需要 Git。复测机只存放公开输入、运行镜像和本次提交的必要文件。请在项目根目录执行命令，终端里的 `python` 应指向 Python 3。

先准备团队认可的运行镜像。内置样例只需要 Python 标准库。

```sh
docker pull python:3.13-slim
python tools/retest.py --source agent.zip --tasks tasks.jsonl --output results.jsonl
```

对于公开 GitHub 仓库，用实际仓库地址和 40 位提交号替换下面两个值。工具只拉取指定版本，校验提交号后用 `git archive` 生成 ZIP，跳过子模块。私有仓库请由提交方打包提供源码。

```sh
python tools/retest.py --github https://github.com/OWNER/REPO --commit 0123456789abcdef0123456789abcdef01234567 --tasks tasks.jsonl --output results.jsonl
```

程序会显示源码和结果的 SHA-256，可记录到审核备注。ZIP 提交的源码摘要可与 Review 页核对。如果输出文件已存在，请选择新文件名。

## 执行约定

- 在容器的 `/agent` 目录执行 `python agent.py /input/tasks.jsonl /output/results.jsonl`，每道题输出一行诊断 JSON。源码和输入只读。结果需直接写入已挂载的 `/output/results.jsonl`，不可用临时文件替换它。其他临时文件可使用 `/tmp`。
- ZIP 上限 20 MiB，解压后上限 100 MiB，最多 2,000 个条目。仅支持 Store 和 Deflate 压缩的普通文件及目录。默认入口 `agent.py` 放在压缩包根目录。
- 容器以非特权用户运行，断开网络，限制 1 颗 CPU、1 GiB 内存、128 个进程、128 MiB 临时空间和 8 MiB 结果文件，超时默认 600 秒。工具不会向容器传递管理令牌、参考答案或主机的环境变量。
- 若依赖额外软件包，团队应预先构建并核验镜像，推荐按摘要固定镜像。脚本只用本地镜像。需要外部模型 API 的 Agent 需要单独的受控复测环境。请勿直接在 Web 服务器上执行提交的代码，也不要把 Docker 套接字挂载给网站。
- 自定义命令放在所有选项的最后，逐项传入程序与参数。下面以团队预装的 `rtl-runtime:1` 和子目录中的入口文件为例。

```sh
python tools/retest.py --source agent.zip --tasks tasks.jsonl --output rerun.jsonl --image rtl-runtime:1 --timeout 1200 --command python src/main.py /input/tasks.jsonl /output/results.jsonl
```

如容器启动或执行失败，检查镜像是否存在、入口路径是否正确、运行用户是否有权读取源码，以及程序是否依赖外部网络。失败时不会发布分数。
