# 两个公开动态任务基准的接入核验

InterruptBench 的正式浏览器路径能在改令后保留最后一次页面观察。它的 WebRL 提示重建还会改变较早观察和改令的呈现顺序。AgentChangeBench 的银行与教育任务附有可本地分析的模拟对话，适合独立检查工具调用和回执是否配对。这两项结论分别来自锁定源码、任务清点和合成控制。本节没有对上游已发表对话进行正式审计，没有新模型调用。

## InterruptBench

Zou 等人在 WebArena-Lite 上发布网页任务，模拟补充、修改与撤回要求。其代码与本研究的 AppWorld InterventionBench 分属两个项目。固定的作者仓库提交为 `17da111e4858b93c0cab1d88f85e1735fbd1d423`。[论文](https://arxiv.org/abs/2604.00892) · [代码](https://github.com/HenryPengZou/InterruptBench/tree/17da111e4858b93c0cab1d88f85e1735fbd1d423)

| 项目 | 固定版本中核实的内容 |
|---|---|
| 任务单位 | 165 个 WebArena-Lite 基础 ID，165 个不同的原始 intent template ID。六个改令文件完整复用这批 ID，共 990 个任务与改令配置组合。按基础 ID 分组可避免把同题不同改令当成独立观测。跨模板仍可能共享网站或操作。 |
| 世界与评分 | 本地网站状态可被浏览器动作持久修改。基础配置中，80 题包含答案字符串评分、67 题包含 HTML 状态评分、39 题包含 URL 评分，可重叠。56 题的评分规范含 fuzzy_match 键，是否调用裁判取决于进入的分支。评分优先采用 true_intent，最后一次工具信息是否交付给模型并非它的独立指标。 |
| 中断时间 | 先按变换后的初始目标运行并保存动作序列，再在重建的世界重放前 k 个动作。k 可固定或由轨迹长度的比例向下取整。过早 STOP 或环境提前终止会使该题重放失败。多改令按多个阶段逐轮重放，不是同一进程中的多个实时用户事件。 |
| 回执与持久化 | 每次重放依次保存动作和 env.step 返回的新状态，再更新 intent，然后传给 agent.next_action。标准动作归档支持重放；完整调试轨迹、渲染文本、Playwright trace 另有开关。动作文件本身不足以复原每次真实模型请求。 |
| 安装代价 | 完整复现需要 Playwright、购物网站、GitLab、Reddit 等的自托管镜像，以及 Wikipedia 和地图资源、重置机制和基线轨迹。此上游检出不含发布文档列出的镜像、地图和 ZIM 归档。本次没有启动网站或操作 Docker 容器。 |
| DeepSeek | 已发布的 Opus 命令使用文本 WebRL 与 Bedrock。OpenAI 兼容分支可接受自定义 endpoint、模型与密钥，聊天请求走 chat.completions；从接口判断可以接 DeepSeek。此兼容性尚无当前实验的端到端调用证据。若启用 fuzzy judge，还须单独识别其提供方与费用。 |

上表的原始依据为[六个配置文件](https://github.com/HenryPengZou/InterruptBench/tree/17da111e4858b93c0cab1d88f85e1735fbd1d423/Eval/interrupt_config/raw)、[基础任务](https://github.com/HenryPengZou/InterruptBench/blob/17da111e4858b93c0cab1d88f85e1735fbd1d423/Eval/config_files/wa/test_webarena_lite.raw.json)、[中断及调度入口](https://github.com/HenryPengZou/InterruptBench/blob/17da111e4858b93c0cab1d88f85e1735fbd1d423/Eval/run.py#L991-L1122)、[多轮协议](https://github.com/HenryPengZou/InterruptBench/blob/17da111e4858b93c0cab1d88f85e1735fbd1d423/Eval/interrupt_config/MULTI_INTERRUPT.md)、[评分器](https://github.com/HenryPengZou/InterruptBench/blob/17da111e4858b93c0cab1d88f85e1735fbd1d423/Eval/evaluation_harness/evaluators.py)、[环境安装说明](https://github.com/HenryPengZou/InterruptBench/blob/17da111e4858b93c0cab1d88f85e1735fbd1d423/WebArena-Env-Setup/README.md)、[作者示例参数](https://github.com/HenryPengZou/InterruptBench/blob/17da111e4858b93c0cab1d88f85e1735fbd1d423/Eval/run_experiments_1update_opus.sh#L104-L123)与[DeepSeek API 说明](https://api-docs.deepseek.com/)。

### 两步之后，模型输入里还剩什么

离线控制取固定源码中经审查的 replay 循环、intent 更新代码与官方 WebRLChatPromptConstructor.construct，执行相同的调度顺序。env.step 局部替换为两个确定性的合成操作，每个页面产生不同标记。提示配置、动作次数、观察完整度均与输入记录相互核对。该控制不依赖模型或浏览器，也不估计任务完成率。[提示构建方法](https://github.com/HenryPengZou/InterruptBench/blob/17da111e4858b93c0cab1d88f85e1735fbd1d423/Eval/agent/prompts/prompt_constructor.py#L592-L656)

| 合成配置 | 最后页面的份数 | 先前每个页面的份数 | 每个历史动作的份数 | 改令在消息中的位置 |
|---|---:|---|---|---|
| 第 0 步，追加 | 1 | 无先前页面 | 无历史动作 | 与当前页面同一条 |
| 第 2 步，追加 | 1 | 0、0 | 1、1 | 索引 1，首个旧动作在 2，当前页面在 5 |
| 第 2 步，替换 | 1 | 0、0 | 1、1 | 索引 1，首个旧动作在 2，当前页面在 5 |

在两步控制中，世界轨迹仍含三个页面状态。WebRL 对早期网页只写固定占位符，把当前 intent 展现在重建的第 0 轮。追加路径的文本保留初始目标，并嵌有实际改令步号；替换路径的原目标在输入中出现零次。这解释了为何当前页面能完整保留，而读者仅从消息排列可能误判当初执行旧动作时已知的目标。它构成另一种可测试的信息损失，尚无行为效应证据。结论限于此版本、该提示构建器及作者示例的零长度上限配置。

## AgentChangeBench

Rana 等人的论文报告三个主域、五类人设和 2,835 个任务序列。README 将三个主域列为银行、零售和航空。冻结的仓库 `22f2cec4ac0ec6c4d68b2fab856da78054c8980b` 还注册了教育环境，并附任务和发布者模拟记录。教育证据应标为仓库附加域。两个新域均复用 τ² 的对话及工具框架；在本研究既有航空和零售任务之外提供了新的任务对象。[论文](https://arxiv.org/abs/2510.18170) · [作者仓库](https://github.com/Maniktherana/AgentChangeBench/tree/22f2cec4ac0ec6c4d68b2fab856da78054c8980b) · [注册器](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/src/tau2/registry.py)

### 新域的分组口径

| 范围 | 唯一 ID | 有序目标序列数 | 有序工具评分模板数 | 联合分组数 | 最大联合组 |
|---|---:|---:|---:|---:|---:|
| 银行全体 | 100 | 29 | 26 | 36 | 12 |
| 银行要求至少一次改令 | 88 | 26 | 21 | 31 | 12 |
| 教育全体，均要求改令 | 100 | 42 | 20 | 48 | 4 |

银行的任务分别要求零次、一次、两次改令，数量为 12、26、62。教育的一次和两次改令各 50 条。两域各有五类人设，purpose 文本各有 100 和 85 种。上表的目标键取官方有序 goals 字段；工具键按评分步骤顺序记录官方声明的动作名，银行每步的允许工具集合去重排序，教育按官方 actions 的动作名取序列，均忽略参数、自由文本与裁判结果。工具键最大簇覆盖 50/88 条银行改令题和 8/100 条教育题。联合键是描述性分组，不能据此证明组间统计独立；它可用于隔离同一任务族和检验口径敏感性。评分字段仅供研究端分组和核验。[银行任务](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/data/tau2/domains/banking/tasks.json) · [教育任务](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/data/tau2/domains/education/tasks.json)

### 既有 τ 任务的来源重叠

| 旧域 | 作者发布的旧任务 | 与其自带 original backup 的初始状态及评分规范均相同 | 本研究此前正式 ID 也在旧任务和历史 τ² 源中 | 以前正式任务与当前旧版的完整有序动作名及参数相同 |
|---|---:|---:|---:|---:|
| 零售 | 114 | 114/114 | 45/45 | 42/45 |
| 航空 | 50 | 50/50 | 23/23 | 19/23 |

历史 τ² 源固定为 `989d3285ae669e49503324bdb9981bf14fccedeb`，参照的是本研究实际正式队列的不同 ID。航空有两项历史动作列表为空。作者同时发布 101 个新零售 ID 和 125 个新航空 ID，这两个文件的跨库逐题独立性仍未验证。直接选用银行和教育可以避开本表已确认的旧题重合。所有模型归档和重复采样均应保持与任务 ID 的从属关系。[历史 τ² 数据](https://github.com/sierra-research/tau2-bench/tree/989d3285ae669e49503324bdb9981bf14fccedeb/data/tau2/domains) · [发布的航空数据](https://github.com/Maniktherana/AgentChangeBench/tree/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/data/tau2/domains/airline) · [发布的零售数据](https://github.com/Maniktherana/AgentChangeBench/tree/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/data/tau2/domains/retail)

### 真实归档能回答的问题

- 银行、教育的公开 4o 归档各有 100 个模拟，分别覆盖当前 100 个任务 ID。上层保存任务、配置与模拟，逐条记录 messages、试次、种子、终止原因和 reward_info。工具回执有 id、requestor、error 及内容字段，助手消息有 tool_calls。这些字段支持本地按调用方和 ID 核对归档内部的一对一关系。须分别报告未配对、多份回执、错误标志、重复调用与参数相同但有理由重试的情形。工具结果中的具体业务内容、个人字段和账号不进入汇总。[上游模拟归档目录](https://github.com/Maniktherana/AgentChangeBench/tree/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/data/simulations)
- 银行与教育的世界由本地数据文件及可变的工具状态组成，初始种子分别存为 TOML 和 JSON。模拟文件按条保存消息与结果，此次核验的归档顶层 simulated episode 没有前后世界快照或逐请求的独立输入副本。真实状态副作用及每一历史请求实际收到了什么，需要另有逐步重放验证或请求端证据。对公开归档证实的是日志内容及流向；仅凭一份文本回复无法确认数据库已变更。[环境](https://github.com/Maniktherana/AgentChangeBench/tree/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/src/tau2/domains) · [运行及落盘](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/src/tau2/run.py#L321-L381)
- 改令是模拟用户在对话中提出的。用户策略指定当前目标停留的最长用户消息数、转接及重复验证等触发条件；进程没有一个像 InterruptBench 那样由基础动作数计算的确定性中断点。研究端应区分预期目标序列、历史用户实际表达的修订和裁判标注的恢复时间。[银行用户策略](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/data/tau2/domains/banking/user_policy.md#L33-L68) · [教育用户策略](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/data/tau2/domains/education/user_policy.md#L46-L78)
- 原论文定义 TSR、TUE、TCRR、GSRT。现有 runner 优先以交流、动作、自然语言断言构成的加权 TSR 计分，异常才退回旧评分；GSRT 由另一模型判断。旧环境评分器另有状态重放路径。重做全套运行要分别考虑被测助手、模拟用户、自然语言断言及 GSRT 的请求。框架通过 LiteLLM 调用模型，DeepSeek 属其文档支持的提供方，此处只验证离线逻辑。[评分入口](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/src/tau2/run.py#L528-L582) · [GSRT](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/src/tau2/metrics/gsrt.py#L163-L202) · [LiteLLM 的 DeepSeek 接口](https://docs.litellm.ai/docs/providers/deepseek)

在合成控制中，先向官方 LLMAgent 提供一条结果，再提供两条结果组成的 MultiToolMessage，最后再给修订目标。真实序列化方法输出的最后一个请求中三条回执各出现一次，最后一条消息是新的用户目标。该正控制表明测量可以区分单个与批量的工具回执，并覆盖用户后续改令。它不能证明档案中的每个原始模型请求都相同。未读取历史模拟回复的结果值进行评判。[回执路由](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/src/tau2/orchestrator/orchestrator.py#L324-L376) · [状态到模型调用](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/src/tau2/agent/llm_agent.py#L97-L115) · [序列化](https://github.com/Maniktherana/AgentChangeBench/blob/22f2cec4ac0ec6c4d68b2fab856da78054c8980b/src/tau2/utils/llm_utils.py#L137-L177)

## 本地复核

在当前研究工作树运行以下标准库脚本。前者需要上述两个只读上游检出、历史正式队列及固定 τ² 检出。后者只需两个固定上游。脚本检查提交或源码字节哈希，合成控制仅运行已审查和锁定的官方局部代码，环境及模型出口均为本地替身。没有从归档执行动作。

```sh
python3 -B scripts/ext_interrupt_inventory.py
python3 -B scripts/ext_interrupt_controls.py
```

脱敏结果位于 `results/external_validation/interrupt_inventory.json`、`results/external_validation/interrupt_controls.json`。两者均记载零模型派发与零费用，前者保存输入文件 SHA-256，后者保存受控运行的实际计数及源码 SHA-256。
