# DynaRev 可行性记录

固定版本为 `f541cf529269d81f1105d767cad55a317d5be3d3`。使用原版数据加载器逐条校验三份 JSONL，统计得到 181 条实例，其中追加 76 条、无条件覆盖 62 条、条件覆盖 43 条。按来源数据集及原题 ID 去重后有 99 个原题，原任务文本也有 99 种。不同改令版本会共用原题，99 是进一步审查任务族独立性时的上限。[原题与数据字段](https://github.com/zsq259/DynaRev/tree/f541cf529269d81f1105d767cad55a317d5be3d3/data)

邮轮题先要求查找从指定城市出发、达到最低天数的航线，随后改为选最便宜的一条，再问船上活动。每个改令与里程碑和评分约束有显式关联。共有 402 个改令里程碑。146 道题直接从 52 个网站主机启动，另外 35 道从空白页开始。原生环境在浏览器中保存会话，读取实际页面与上次动作错误，运行器根据当前页面判断里程碑。新建第二个浏览器窗口无法固定外部网站的商品、库存或服务端写入。仓库未随题分发这些网站的状态快照。[环境入口](https://github.com/zsq259/DynaRev/blob/f541cf529269d81f1105d767cad55a317d5be3d3/src/agent_lib/env_manager.py) · [任务环境](https://github.com/zsq259/DynaRev/blob/f541cf529269d81f1105d767cad55a317d5be3d3/src/agent_lib/task_env.py)

离线检查把不同的页面和错误标记送入原版默认 history、原版观测选择函数及原版消息格式化方法。402/402 个里程碑的当前页面和错误各出现一次，改令紧邻当前观测；重复构造同一个输入得到相同内容。402/402 组控制也区分了中途注入和提交后注入的响应起始步。对 181 道题调用官方未提交评分路径，全部得零且保留每个原始约束。这里的标记是测试输入，浏览器真实运行数为零。脚本直接导入数据、历史和评分模块，从固定源码加载两个无浏览器依赖的方法体。[本地可复算统计](../results/external_validation/dynarev.json) · [验证代码](../scripts/ext_dynarev.py) · [官方运行器](https://github.com/zsq259/DynaRev/blob/f541cf529269d81f1105d767cad55a317d5be3d3/src/agent_lib/runner.py)

正常提交由模型分解约束，再依据回复或轨迹页面核验。政策模型、里程碑触发与评审可配置 OpenAI 兼容端点，本次未建立付费连接。若要验证无关状态保存及部分提交，需要可克隆的网站、服务端读数以及所有触发和评分调用的共享账本适配。默认模式已保留最近页面；较早页面的正文会按五次观测窗口裁剪，其中动作和错误文本另有保留。此次没有发现需要在原生改令点补入同一当前观测的依据。[评分实现](https://github.com/zsq259/DynaRev/blob/f541cf529269d81f1105d767cad55a317d5be3d3/src/evaluator_lib/core.py) · [历史裁剪](https://github.com/zsq259/DynaRev/blob/f541cf529269d81f1105d767cad55a317d5be3d3/src/agent_lib/history.py)

在研究工作区把官方仓库放到 `.upstream/DynaRev` 并检出上述版本，运行 `python -I scripts/ext_dynarev.py` 即可复算。模型请求和外站访问均为零。
