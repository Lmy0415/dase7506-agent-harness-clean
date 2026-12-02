# 官方 AppWorld 环境和零费用验证

本分支在 macOS arm64、CPython 3.11.2、APFS 上启用了独立的 Python 环境。AppWorld 是 `0.2.0.dev0`，数据和数据库版本均为 `0.2.0`。项目原先使用的 AppWorld 提供另一套数据和依赖，本实验单独安装了新副本。

| 核验对象 | 版本或内容标识 |
| --- | --- |
| InterventionBench | Git `7fe53126b93e8d3ef7e28bafbf8db6c6060e679e` |
| AppWorld Python 源码 | Git `42b5bcf3cd334fee33f0c37c02070a9f5807add5`。InterventionBench 给出了开发版本号，未给 AppWorld 的完整 SHA |
| AppWorld 保护部分的应用 / 测试 | 官方 Git LFS 两个指针的 SHA-256，与下载内容一致。完整摘要见 `scripts/prepare_upstream_bundles.py` |
| AppWorld 数据 | 官方 S3 的加密包，SHA-256 为 `c9299e6cafe92bce4592a3c117c047c973d1554a667c21dd81537e78ab2f532e` |
| InterventionBench v1.1 题表 / 已知限制 | Git blob `ba20faaa576f4909937f329dd8ea506ed7648e61` / `d34d47813a5882961f55d4b263a278d1208a1c29` |

首次直接用当前依赖时，FastAPI 导入 Pydantic 发生 `TypeError: match_type() takes 2 positional arguments but 3 were given`。改用固定兼容组合后，`uv pip check` 的 91 个包全部通过。组合包括 Pydantic 2.12.5、FastAPI 0.121.3、Starlette 0.50.0、SQLModel 0.0.27、SQLAlchemy 2.0.44 和 HTTPX 0.28.1。其余包也已记录。AppWorld 数据许可对受保护内容的公开再分发有加密要求。InterventionBench 的固定树未提供单独的 LICENSE 文件。代码从官方源安装，解包数据、评估源码和轨迹保存在忽略目录。[AppWorld 固定源码](https://github.com/StonyBrookNLP/appworld/tree/42b5bcf3cd334fee33f0c37c02070a9f5807add5) · [InterventionBench 固定源码](https://github.com/jhn25/InterventionBench/tree/7fe53126b93e8d3ef7e28bafbf8db6c6060e679e)

## 在新的研究 worktree 安装

以下命令以新 worktree 为当前目录。环境锁对应 Python.org 的 macOS 3.11 framework 安装；原生沙箱使用系统自带的 `/usr/bin/sandbox-exec`。本机有分析 CLI `uv`。完整安装需要能访问两个官方仓库、GitHub LFS、PyPI 和 AppWorld 的 S3。模型密钥不参与安装。

```sh
mkdir -p .upstream
git clone https://github.com/jhn25/InterventionBench.git .upstream/InterventionBench
git -C .upstream/InterventionBench checkout --detach 7fe53126b93e8d3ef7e28bafbf8db6c6060e679e
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/StonyBrookNLP/appworld.git .upstream/appworld-src
git -C .upstream/appworld-src checkout --detach 42b5bcf3cd334fee33f0c37c02070a9f5807add5
uv venv --cache-dir .upstream/uv-cache --python /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 .venv
uv pip install --python .venv/bin/python --cache-dir .upstream/uv-cache -e .upstream/appworld-src -e .upstream/InterventionBench -r protocol/upstream_environment_requirements.txt
bundle_base=https://media.githubusercontent.com/media/StonyBrookNLP/appworld/42b5bcf3cd334fee33f0c37c02070a9f5807add5/src/appworld/.source
curl -fLsS "$bundle_base/apps.bundle" -o .upstream/apps.bundle
curl -fLsS "$bundle_base/tests.bundle" -o .upstream/tests.bundle
curl -fLsS https://s3.us-west-2.amazonaws.com/appworld.dev/data-0.2.0.bundle -o .upstream/data-0.2.0.bundle
.venv/bin/python scripts/prepare_upstream_bundles.py
uv pip check --python .venv/bin/python --cache-dir .upstream/uv-cache
.venv/bin/python .upstream/InterventionBench/scripts/run.py --help
.venv/bin/python scripts/check_upstream_environment.py
```

官方 CLI 的环境选项包含 `--domain aw`、`--condition A|B|A_to_B`、`--workers` 和 `--limit`。本地使用固定版本的原生 worker 来精确选择一条正式题目，同时将模型调用交给单独的预算进程。旧的默认输入路径及评分辅助模块适配见研究报告。直接运行官方 CLI 并提供 API 密钥会绕开本研究的共享预留流程。

## 实际观测

第 450 条是官方 BothSwap，任务标识为 `166f4ff_1`。修订要求创建指定标题的一条便签。在两个全新的世界中运行了预写的 API 调用，然后调用发布版的 `scripts/score_add_assertions.py::run_inline_evaluator` 检查该行的真实修订断言。两组都对模拟 supervisor 声明完成。未创建便签的一组通过 1/4 项，登录后实际创建便签的一组通过 4/4 项。这个负例解释了宣告完成与完成任务之间的区别。控制脚本定制了本题的可见要求，不进入被评测模型上下文。本题排除在模型正式队列之外。

沙箱用最小环境启动子进程，隐藏主机环境变量、禁止网络及宿主项目文件读取、保留私有临时目录和显式列出的模拟器资源。SQLite 对源库尝试以读写模式打开，因此每个运行目录使用 APFS 的独立数据库副本。只有父进程持有服务端密钥与预算账本，标准输入输出管道传递模型请求和返回。单独测试得到三个结果。

- worker 直接读取两个未列入白名单的宿主文件均被拒绝。到本机回环地址的 TCP 连接在建立前被权限检查拒绝。
- worker 环境没有继承带 KEY 或 TOKEN 的变量。
- 受信评分端可读一份临时生成的标记。送给真实 REPL 的普通文件读取语句无法读出该标记。AppWorld 的静态和运行时安全检查在测试和模型运行中均使用上游默认开启设置。

这些控制覆盖了模型正常调用路径。操作系统级隔离允许受信评分代码读取官方数据，也允许读取 Python 运行库；REPL 层仍需依靠 AppWorld 的安全检查。这里未进行对抗性沙箱评估。模型调用次数和费用均为零。
