# 自建 A 基线与官方任务的对齐

`scripts/upstream_custom.py` 使用存档的 `src.runner.begin/execute` 与 `src.env_adapter.Simulator`，在独立安装的 AppWorld 0.2.0.dev0 上执行相同的官方题号、原始指令、独立 B 指令和改口。每个新的 A 或 B 从空历史开始，先生成编号计划，再逐轮通过 `find_api` 查文档或通过 `call_api` 调用一次模拟 API。保持存档中一次 JSON 格式修复的规则。每次计划请求、修复请求和普通调用都计入 40 次上限。两个系统的非思考模型和温度一致，每次输出上限为 2,048 token。计算累计用量后如超过 300,000 token，该次返回的动作不会执行。具体结算读取公共账本。

A_to_B 重放自建 A 自己生成的计划和已记录动作。若 A 有 N 个动作轮次（不含计划），在第 `max(1, round(0.5 * N))` 步前注入。举例，5 个动作产生 1 个重放动作，在第 2 步收到改口。这采用官方单次干预的 Python 舍入与下标规则。重放与 A 使用相同的 AppWorld 初始状态及上游环境默认种子 100，在新模拟器中重新发起函数调用并逐条核对模型可见回执；若不一致，保留该单元的状态和分母。曾产生计划、重放前缀的轮次占据重建后的 40 轮长度，但只在各自最初实际调用时计费。首个有效 A 结果的文件哈希随改口分支保存。

两种接口的步骤粒度不同。一次自建模型调用可以查一次文档或向一个有文档的 API 发出请求。登录时适配器还可能查询模拟用户、读取模拟密码、登录应用。在 `metadata.simulator_counts` 中，`function_calls` 计入已调度到适配器的工具，`simulator_dispatches` 计入真实本地模拟 API 访问，`automatic_login_dispatches` 为这些访问中自动登录所用的子集。重放访问单列于 `replay_simulator_counts`。官方 Python 代码一轮可执行多次模拟 API。不同步骤的注入位置可以对应不同世界状态，自建接口也会在用户改口前保留上一个工具回执。结果可比较同题的完整系统表现；归因到单一组件需要另行设计。

自建系统只接受两个结构化工具，运行时直接调用已安装的模拟 API。所有试题在独立实验名的新 AppWorld 环境中开始。每个条件使用同版本 AppWorld 原任务评分和官方 worker 的 `_eval_y_inline`，含官方工作器同一项缺失模块兼容处理。由于自建系统记录函数请求，Add 的额外评分在已保存的同一终态运行官方两侧 tracker、分类、汇总及混合断言修正函数，然后使用官方 `type_aware_pass`。H 对已记录 Python 使用官方重放评分。以上执行差异随比较披露。

开发集 589 的免费控制给出 A、B、A_to_B 三条可评分的模拟轨迹。A 在 5 个动作轮内执行 4 次调用和 1 次文档查询，包含 3 次自动登录访问，共 7 次模拟 API 访问。A_to_B 重新运行 1 个前缀动作，模型可见回执完全相同。控制只读取模拟闹钟并结束，原任务 9 项实质断言中 8 项失败，新增任务 4 项中 3 项失败。模型请求数为零。这个已知失败验证了执行和评分链，不能作为任一方法的实验成绩。

从本研究 worktree 执行 `.venv/bin/python -m scripts.upstream_custom --manifest protocol/upstream_pilot.json --idx 589 --condition A`，然后分别以 B 和 A_to_B 重复该命令。默认使用固定脚本模型。真实实验使用 `--live` 和独立账本用途，同一已结束单元会自动跳过。原始输入、回执、系统状态和断言细节只保存在忽略的本地目录。自建组结果位于 `artifacts/raw/upstream_custom/<cohort>-<manifest-sha12>/<mode>/<idx>/<condition>/result.json`。
