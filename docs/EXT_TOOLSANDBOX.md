# ToolSandbox 外部验证

Apple 的 ToolSandbox 有可变模拟状态、原生执行循环和按轨迹评分的里程碑。检查了固定版本的 129 个基础场景，包含 28 个多轮场景；完整注册表的 1,032 个条目含每题七种工具增强。我们在 **1 个官方事后反转族** 验证了原生消息交付，在 **1 个设备依赖族的 3 道官题** 验证了部分执行。没有发现可用来独立检验 InterventionBench 回执补丁的新任务族。以上为脚本控制，模型调用 0 次。[Apple 研究页](https://machinelearning.apple.com/research/toolsandbox-stateful-conversational-llm-benchmark) · [固定源码](https://github.com/apple-aiml-research/ToolSandbox/tree/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1)

## 原生任务和执行语义

| 基础场景 | 数量 | 仅合并名称的 `_alt` 后 |
|---|---:|---:|
| 单工具 | 19 | 19 |
| 多工具 | 54 | 33 |
| 多轮用户 | 28 | 19 |
| 信息不足 | 28 | 20 |

最后一列仍包含共用同一前置条件或同一任务意图的不同场景。逐项审阅官方用户角色的任务目标后，找到一题明确要求在先前写入完成后撤销该写入，即先改变两名模拟联系人的关系，随后恢复。三道关于 Grand Canyon 今日、明日最低气温的多轮题共用一个连续追加查询意图，实际天气查询使用 RapidAPI。此轮仅做可本地执行的模拟，天气查询没有实测。其他原生多轮场景也有澄清、识别联系人后追加操作等安排。没有发现由官方将一组预先独立的 A、B 任务与固定中断点配套提供的设置。[反转题定义](https://github.com/apple-aiml-research/ToolSandbox/blob/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1/tool_sandbox/scenarios/multiple_user_turn_scenarios.py#L1103-L1240) · [追加天气查询](https://github.com/apple-aiml-research/ToolSandbox/blob/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1/tool_sandbox/scenarios/multiple_user_turn_scenarios.py#L1629-L1652) · [工具增强构造](https://github.com/apple-aiml-research/ToolSandbox/blob/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1/tool_sandbox/scenarios/__init__.py)

`Scenario.play` 从起始环境的深拷贝出发，根据最后一条消息的收件人调度用户、代理或执行器。每次模拟工具回执按调用 ID 写入同一个消息数据库。OpenAI 格式的原生代理按角色可见性过滤全部历史，再把每条真实执行回执转换为一条工具消息。官方用户模拟角色可在代理发回文本后继续发言。直接在工具返回和代理下一次决策之间插入指令需要额外调度，这个时间点与官方联系人反转发生的时机不同。状态包含设备设置、联系人和消息历史，也包含可深拷贝的 Python 执行环境。官方评估器按照里程碑顺序、状态快照和可选禁区，对不同可能的轨迹打分。[角色调度](https://github.com/apple-aiml-research/ToolSandbox/blob/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1/tool_sandbox/common/scenario.py#L60-L112) · [回执序列化](https://github.com/apple-aiml-research/ToolSandbox/blob/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1/tool_sandbox/common/message_conversion.py#L137-L224)

## 实测

使用官方 `Scenario.play`、执行器、OpenAI 格式请求构建器和里程碑评分器。我们用本地角色确定性地产生工具调用和用户发言，观察原生请求构建器实际提供的消息。额外的中点对照单独标明。所有写入仅发生在内存模拟的设备或联系人数据库。

| 试验 | 实际结果 |
|---|---|
| 官方 `wifi_off` 正负控制 | 真正关闭 Wi-Fi 再告知用户，里程碑 1.0，终态关闭。仅发送同样的完成声明，里程碑 0.5，终态仍开启。0.5 来自部分里程碑，不能计为完整通过。 |
| 官方联系人反转 | 首次查得两名朋友。两次修改均成功后，按官方用户角色目标在其正常回合要求恢复。新请求中两次修改的回执各出现一次，关联 ID 正确。最终两个关系都恢复为朋友，官方里程碑 1.0。 |
| 研究者定时的改令 | 从官方关 Wi-Fi 任务的已执行写入后复制两份环境。副本初始状态相同。在其中一份的原生回复后追加“改为打开”，下一模型输入完全等于无改令输入加这一句。旧回执出现一次且在改令之前；再打开后分别保留两次操作的回执。用户再说一句话，没有新增工具回执。另一副本的设备维持关闭。 |
| 同批两次请求关 Wi-Fi | 2 条请求各有单独回执。第 1 条成功并真实改变设置，第 2 条返回已关闭的错误。两条回执都有相应的调用 ID。 |
| 官方低电量设置任务 | Wi-Fi、蜂窝服务、定位服务三题均要求先关闭省电模式才能启用对应功能。两步串行，3/3 个目标设置启用。把同样两步放入一个原生并行批次，执行器会检查不同顺序，3/3 保留省电模式已关闭、目标功能仍关闭的状态。三次均返回与逆序执行对应的显式失败和显式成功及正确 ID。 |

原生并行执行器在每种顺序的起始状态各自复制环境，遇到首个失败顺序就保留该顺序产生的状态和回执。因此，**一个批次部分生效可在外部原生系统复现，混合回执本身足以识别哪个工具成功**。低电量官题自然需要这两个有依赖关系的操作，触发混合结果还需要代理把它们放进同一个并行批次。三个设置共享同一依赖规则，不能当作三个独立机制族。此研究没有观测自然模型做出这种选择的频率。联系人反转是唯一发现的显式写入反转族，已用于本次诊断。对已试的正常原生路径，没有观察到 InterventionBench 的丢最新回执或重复旧回执。满足“独立新族且已确认原生回执缺陷”的数量为 **0**。现有证据不支持付费进行该补丁的跨环境泛化验证。[原生置换及保留规则](https://github.com/apple-aiml-research/ToolSandbox/blob/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1/tool_sandbox/roles/execution_environment.py#L137-L216) · [逐控制结果](../results/external_validation/toolsandbox_controls.json)

## 与现有 DeepSeek 运行路径的关系

此固定版本的 CLI 没有注册 DeepSeek 角色；上游 OpenAI 角色的客户端、重试和 SDK 默认调用也没有接入本项目的共享费用账本。本次成功验证了原生 OpenAI 格式消息与多工具 ID 的构建路径。若未来有足够自然案例，最小接入点是 `OpenAIAPIAgent.model_inference`，将原生消息交给受信计费宿主，显式设置非思考、输出上限及重试规则，模拟器只接收无凭据的消息。官方用户模拟器本身使用模型时也需逐笔计费。此处没有发送任何请求以验证在线供应商兼容性。[官方 OpenAI 角色](https://github.com/apple-aiml-research/ToolSandbox/blob/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1/tool_sandbox/roles/openai_api_agent.py) · [角色注册表](https://github.com/apple-aiml-research/ToolSandbox/blob/c8571d7854316d2e1c5f288e59fe1e34e53f6dd1/tool_sandbox/cli/utils.py)

## 本地复算

运行平台为 macOS、Python 3.11。下载公开源码和安装依赖需要网络；控制进程本身使用 Seatbelt 禁网、空白账户环境和临时用户目录。源码和独立虚拟环境均在工作区忽略的 `.upstream` 目录内，发布文件仅含本地脚本和汇总计数。完整实测依赖版本在 JSON 的 `runtime_packages` 中。下例在本研究分支根目录执行。

```sh
git clone https://github.com/apple-aiml-research/ToolSandbox.git .upstream/ToolSandbox
git -C .upstream/ToolSandbox checkout --detach c8571d7854316d2e1c5f288e59fe1e34e53f6dd1
python3.11 -m venv .upstream/toolsandbox-venv
python3 -c 'import json; d=json.load(open("results/external_validation/toolsandbox_controls.json")); print("\n".join(f"{name}=={version}" for name,version in d["runtime_packages"].items()))' > .upstream/toolsandbox-runtime.txt
.upstream/toolsandbox-venv/bin/pip install -r .upstream/toolsandbox-runtime.txt
python3 -m scripts.ext_toolsandbox_control
```
