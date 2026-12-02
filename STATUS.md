# Harness Diagnosis & Context Integrity

研究分支从 0f87278 创建。正式后缀前的配置与题单已提交为 9505103。下表记录截至 2026-12-02 的结果。

| 阶段 | 可核验结果 |
|---|---|
| P0 已完成 | 90/90 轨迹、30/30 回放引用、45 个空动作控制。17 假阴性、5 假阳性、3 个完成信号差异、6 个未知 |
| P1 已完成 | 四臂独立控制和 15 条历史 H 轨迹；1 个新开发家族的 4 条真实分支，61 份回执 |
| P2 已完成 | 4 家族，16 条真实分支、4 个严格家族配对。H0/H1 官方各 2/4，独立语义 1/4 和 2/4 |
| P3 已完成 | 6/6 单因素配对。原生与限 1 的 A 为 2/4、1/4，改令后为 2/2、2/2 |
| P4 暂缓 | 按用户决定，第二模型调用为零。跨模型推广仍待验证 |
| P5 已完成 | 两个历史决策各做一对单步对照。原生分别移除 14、2 件无关商品，各加购 1 件合格商品。加提示后各查看一次购物车，损失和合格加购均为零。四臂均未下单 |

最终研究结论见[中文报告](docs/CONTEXT_INTEGRITY_ZH.md)与[英文论文](deliverables/context_integrity/report.pdf)。复算见[证据索引](docs/CONTEXT_EVIDENCE_INDEX.md)、[账本](BUDGET.md)和[阶段登记](EXPERIMENT_REGISTRY.json)。完整论文署名仍待学生填写。

P5 公开发布版本为 [092fc82](https://github.com/Lmy0415/dase7506-agent-harness-clean/commit/092fc820b1cd6e8292b94038803d3606dca89bee)。四个外部题库的实测条件、评分方法与可用任务族见[可行性调查](docs/EXTERNAL_FEASIBILITY_ZH.md)。

独立子分支已公开 48 个目标序列的回执与状态审计，以及另 20 个目标的重复读取检查。526 次决策的重建回执全部对齐。保留组两题出现同一校园搜索的连续空读（5 次、94 次）。跨模型 P4 暂缓，外部验证未新增模型费用。[外部报告](https://github.com/Lmy0415/dase7506-agent-harness-clean/blob/research/harness-external-validation/docs/EXTERNAL_VALIDATION_ZH.md) · [综合论文与逐题证据](https://github.com/Lmy0415/dase7506-agent-harness-clean/tree/research/harness-external-validation)
