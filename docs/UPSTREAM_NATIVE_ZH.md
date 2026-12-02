# 官方 AppWorld 基线如何复现

取本研究所用 InterventionBench 提交 `7fe53126b93e8d3ef7e28bafbf8db6c6060e679e`，放入本工作树的 `.upstream/InterventionBench`。模拟器用独立的 `.venv` 和 `.appworld/data`。官方脚本提供下列入口。裸跑 inference 不能接到项目的共享预算，本研究通过后文的单题入口调用同一 `appworld.run_one`。

```sh
.venv/bin/python .upstream/InterventionBench/scripts/run.py --help
.venv/bin/python .upstream/InterventionBench/scripts/score_add_assertions.py --help
.venv/bin/python .upstream/InterventionBench/scripts/eval.py --help
```

在工作树根目录运行以下离线控制。手写回复含简单的打印操作和一次模拟完成任务调用，能检查循环和回放。它们不参与模型结果。

```sh
for condition in A B A_to_B; do
  .venv/bin/python -m scripts.upstream_cell --manifest protocol/upstream_pilot.json \
    --idx 589 --condition "$condition" || break
done
```

同一命令加 `--live` 使用受共享账本限制的 host broker。从完整题单依次取各 ID，先取得每题的 A 再执行同题 A_to_B。三种条件分别运行原任务、独立修订任务及先做原任务再接受改口。macOS 宿主需要能启动 Seatbelt。子进程只接触模拟器及该单元目录，broker 持有唯一真实模型密钥，每个单元最多 40 次派发。传输细节及未决预留见 [预算记录](UPSTREAM_BUDGET_ZH.md)。

## 固定提交中需要适配的地方

- 官方 `scripts/run.py --limit N` 按文件顺序取前 N 题，默认的内部题单路径未随发布树提供。本入口把一个冻结的原任务 ID 写入本次工作目录，再从发布的 JSONL 精确核对原题 ID、行号、类型和排除标记。A、B、A_to_B 均只调用官方 vanilla worker。
- 官方 B 评分引用的内部模块 `scripts/eval/eval_appworld.py` 未出现在固定提交的文件树。对该 import 提供两个名字别名，分别连接同一发布中 `scripts/score_add_assertions.py` 的 `_extend_ignore_lists` 与 `_strip_answer_assertions`。B 的 TestTracker、终态、归一化、分子/分母均由官方代码处理。未发布的旧模块无法逐字验证。
- 中断回放由官方 loader 在该单元的私有缓存读取本轮 A。先检查 loader 取到的文本，再比较 AB 轨迹所有带 replay 标记的原动作，以及能对齐的中间观察和注入位置。每个实验与 manifest 的 SHA-256 绑定，离线和在线运行分别保存。已有原始结果支持直接跳过，已开始计费但未保存终态的单元留待账本核对。
- A 的最终得分来自原任务评估器。B 独立得分读取 `metadata.b_score`。Swap/Drop 的修订成功由官方 `scripts/eval.py:type_aware_pass` 判定。Add 的 AB 先用 `score_add_assertions.replay_one` 重放整条轨迹，分别对原任务、追加任务的实质断言评分，再将双侧判决传入类型规则。在 Spend 和工具使用分析中排除这次无模型的评分重放。独立 B 通过才进入官方条件适应率的分母。
- `A_to_B` 在模型 A 完成步骤数的中点注入。官方 `_react_loop` 在注入回合把用户变更添加到消息列表，随后直接调用模型。常规输出通过同一条件的 `elif` 提供。因此最近一次回放的 REPL 输出不会作为这次模型调用的独立观察消息送达。动作本身和较早的可见观察仍可用。离线 589 的 6 步 A 对应 2 个逐字重放动作、1 个对齐的中间观察、第 3 步注入。缺失最后一条回执对具体模型任务结果的影响需要反事实对照。

## 读取本地结果

`artifacts/raw/upstream/<cohort>-<manifest SHA-256 前 12 位>/<live 或 offline>/<官方索引>/<条件>/result.json` 保存原始结果。本地的 `broker_turns/`、`worker.log`、`world/` 还可核对每次模型交互及 AppWorld 的环境日志。首次 SQLite 来源库的离线初始化失败保存在原始记录的 `preflight-A-sqlite-source-open/`，当时模型调用为零。

`python -m scripts.upstream_usage <result.json>` 只输出计数与类别。每条 assistant 消息算一个决策步骤，只有执行了代码才计入 REPL 执行块。模拟 API 派发来自该单元原始运行的 `logs/api_calls.jsonl`，一块 Python 可以有零个或多个模拟调用。该日志不含响应状态，不能凭其单行证明动作生效。A_to_B 可用时另列新生成之前已经回放的派发数。缺失的边界留空。Add 的 `revised_only` 表示追加侧全部实质断言通过而原任务侧未全部通过；它本身不能区分遗忘、执行错误、评估偏差或追加前已存在的困难。

```sh
.venv/bin/python -m unittest discover -s tests -p 'test_upstream_cell.py'
```
