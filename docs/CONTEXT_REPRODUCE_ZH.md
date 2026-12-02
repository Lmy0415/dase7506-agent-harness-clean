# 从冻结源代码复核本研究

正式实验从当前分支可追溯至源归档 0f87278。公开文件包含完整研究实现、冻结设置、逐题判定和 SHA-256。完整模拟器世界、模型输入、工具输出和计费账本留在受控实验机。只从公开分支即可重算配对统计及阅读逐条依据；验证数据库内容需要相同的本地官方数据和原始记录。

## 环境与账本

使用 macOS、Python 3.11 和 APFS。官方 InterventionBench 固定于 7fe53126b93e8d3ef7e28bafbf8db6c6060e679e，AppWorld 固定于 42b5bcf3cd334fee33f0c37c02070a9f5807add5，数据版本 0.2.0。[锁定环境与官方包安装步骤](UPSTREAM_ENVIRONMENT_ZH.md) · [累计授权和计费流程](../BUDGET.md)

在本机，这个独立 worktree 在忽略目录中拥有前一阶段两个公开代码库和 Python 环境的独立 APFS 副本，以及一份自己的 AppWorld 数据目录；Python 可编辑安装指向本工作区。无需复制任何私有轨迹进新仓库。P0 通过只读路径使用相邻的官方基线归档。模型在无凭据、禁止网络访问的 Seatbelt 子进程中使用模拟器；只有宿主计费代理访问模型服务。每条调用都在派发之前登记最坏费用预留。独立新安装可按上述环境文档构建，真实付费运行还需要用户授权及来自同一项目的共享账本。

## 运行次序与恢复

```sh
.venv/bin/python -m src.upstream_budget
.venv/bin/python -m unittest discover -s tests -p 'test_upstream_budget.py'
.venv/bin/python -m pytest -q tests/test_context_integrity_receipt.py
.venv/bin/python -m scripts.context_run p1
.venv/bin/python -m scripts.context_run p1 --live
.venv/bin/python -m scripts.context_run p2 --live --workers 2
.venv/bin/python -m scripts.context_run p3 --live --workers 2
.venv/bin/python -m scripts.context_results
python3 -m scripts.context_results --public
.venv/bin/python -m scripts.context_semantic_audit --mode live
python3 -m scripts.context_semantic_summary
python3 -m scripts.context_verify
```

回放中的模型生成代码只能经上述模拟器沙箱运行。默认没有 `--live` 只执行固定回复，两个模式的轨迹严格分目录。P2/P3 启动前验证冻结文件摘要，已有终态自动跳过。安全恢复以冻结单元为单位。若目录有 dispatch.started 而没有终态，核对已落盘的请求、回执和共享费用账本，再决定能否从相同状态复原；程序不会把尚无回执的费用默认为零。各阶段 PID（字段表示启动时的 PID）、恢复命令以及各单元 worker.log 在本地 artifacts/raw/context/ 下，正式实验不需重复运行即可完成公开表格重算。

论文的数值根据逐题结果生成。使用系统 Tectonic 与 Poppler，运行 `.venv/bin/python -m scripts.build_context_paper`，程序会从归档中解包后编译，形成 `deliverables/context_integrity/report.pdf`、`main.tex`、`data.tex` 和可上传的 ZIP。需要的标准 IEEEtran 类由 TeX 发行版或 Overleaf 提供。历史两个 τ-bench 分支的来源与聚合数字已记录在公开 JSON 中。

P4 按用户决定暂缓。P5 的四次决策已全部派发并取得回执。勘误冻结于 f300ff6，逐项比较原始请求、边界状态、回复和费用可在原实验机运行 `.venv/bin/python -m scripts.context_p5_reconcile` 和 `.venv/bin/python -m scripts.context_budget_report`。公开复核直接使用[四条单步记录](../results/context_integrity/p5/live_cells.json)和[费用与派发统计](../results/context_integrity/p5/verified_requests.json)。[冻结设计](../protocol/context_p5_cart.md)

## 独立外部回放

外部研究使用 Python 3.11。原始公开归档和解释器放在本地忽略目录。首次安装及下载上游 Git 对象时需要网络，审计与论文重建全程无需模型凭据。已有研究分支可以先运行最后一条公开交叉检查命令。完整重放所需文件、两个归档指纹、样本与分析范围已固定于 f941825，历史数据只在本地读取。

```sh
git clone https://github.com/Maniktherana/AgentChangeBench.git .upstream/agentchangebench
git -C .upstream/agentchangebench checkout --detach 22f2cec4ac0ec6c4d68b2fab856da78054c8980b
git -C .upstream/agentchangebench fetch origin af6db8987ad237ab909f327319a7aef6c9264edd bc02c6c28b3ede084e0ab640db0d217d26dc173d
python3.11 -m venv .upstream/agentchange-venv
.upstream/agentchange-venv/bin/pip install -r protocol/ext_acb_requirements.txt
.upstream/agentchange-venv/bin/pip install --no-deps .upstream/agentchangebench
python3 -m scripts.ext_acb_lineage
python3 -m scripts.ext_acb_receipts
python3 -m scripts.ext_acb_effects
.upstream/agentchange-venv/bin/python scripts/ext_acb_scores.py
python3 -m scripts.ext_acb_error_sensitivity
.upstream/agentchange-venv/bin/python -m scripts.ext_acb_loop_audit
.upstream/agentchange-venv/bin/python scripts/ext_acb_loop_followup.py
python3 -m scripts.ext_acb_remaining
python3 -m scripts.ext_acb_verify
```

逐题文件分别保留了回执完整性、状态效果、原官方成绩和事后复评的证据。直接重编综合论文可运行 `python3 -m scripts.build_context_paper`。[外部验证报告](EXTERNAL_VALIDATION_ZH.md)

重复读取另有一个独立冻结的 20 目标样本。上述检查核对其与发现集在有序目标上没有重合。
