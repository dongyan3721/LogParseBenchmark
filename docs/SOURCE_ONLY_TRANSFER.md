# 非目标源码监督与合成试验入口

`run_transfer_corpus.py` 是与原意图检索/知识库流水线并存的保守入口。它不访问 LogHub2.0，不读取目标错例清单，不修改现有知识库，也不将 LLM 输出的模板当作标签。

允许的源码项目为 Mihomo（使用 Meta 分支，而不是同仓库中的 Python main 分支）、Dropbear、Mosquitto、ipmitool 与 AdGuardHome。它们都不是这次 LogHub2.0 的目标软件项目。来源固定在 `source_manifest.json` 中的 Git 提交；后续复现应 checkout 这些提交，而不是再次拉取最新版本。

默认从各项目自己的 Git checkout 读取提交和标签。若要在 IDE 中只显示主仓库，可将各项目的 Git 元数据放到仓库外的同一目录，分别命名为 `<项目目录名>.git`，并将该目录的绝对路径写入本机的 `repos/.donor-git-dir`。源码仍放在 `repos/<项目目录名>/`。

## 处理流程

1. 保守识别明确的日志调用与字面量格式串，剔除注释、字符串内伪调用、测试目录、动态格式、参数不齐、未支持格式与多行输出。处理 Go `%`、C printf 精度参数、`%%`、errno `%m`，把可确定的字面量实参内联为静态文字。模板是 source-format contract，不等同于任何目标基准的抽象粒度。
2. LLM 只接收公开源码格式、参数表达式及局部上下文，返回槽位类型与值池 JSON。禁止生成可执行钩子或修改模板；槽数、基本格式、多样性、长度与占位符检查不通过的结果不采用。
3. 严格组装 `message/vars/template`，逐行逆向还原模板；不使用旧对齐器的自动补齐参数行为。
4. 按规范化模板整组划分验证，整个 AdGuardHome 留作跨项目测试。重复格式跨仓库时使用相同分组。剔除与已有非目标测试集重合的模板；跨项目测试模板也不允许出现在已有非目标训练中。
5. 私有 service 日志只在本地匹配源码格式，输出模板计数和全部槽值被替换后的示例。匹配歧义时弃权；当前版本源码不保证与运行时构建一致，因此这些示例不自动进入训练。

## 运行

从本工程根目录运行，使用包含原工程依赖的 Python。LLM 新增请求可通过环境变量 `DEEPSEEK_API_KEY` 或无回显交互输入提供凭据；代码不保存密钥。

```powershell
python run_transfer_corpus.py --stage extract --repos repos `
  --output output/transfer

python run_transfer_corpus.py --stage audit `
  --service-logs data/service-logs `
  --output output/transfer

python run_transfer_corpus.py --stage generate --llm --llm-limit 240 `
  --existing-train data/source/train.jsonl `
  --existing-test data/source/test.jsonl `
  --output output/transfer
```

`--llm` 会对尚未缓存的模板发起最多指定数量的请求。仅复现组装时不传此参数，自动复用已经通过最终验证的值池，无新增 API 请求。值池缓存必须与源码目录、manifest 一起保留。

`dataset_manifest.json` 保存输入声明、切分规则、输出 SHA256；`llm_run.json` 保存请求数和 token 用量；`source_catalog.jsonl` 保存每个打印点的路径、行号、提交与原始格式。规则池只保证已检查的类型/格式性质，不保证所有槽值都满足完整程序的业务约束，须与 LLM 池分开做消融和人工抽查。

在解析器工程中运行 `code/tools/prepare_transfer_training.py` 可检查 Cell 图/渲染兼容性，分别导出旧解码器可用集、低语义置信度被排除的推荐集和候选图可用集。`source_boundary_ready` 仅表示关闭强制剥离后的覆盖，`source_graph_ready` 对应独立的 `logtempl.source_graph` 候选实现；后者尚未接入原训练 CLI，不能直接当作原入口已支持的模式。

本入口不保证研究过程未曾查看目标评测反馈；它保证的是本轮新增数据的实际来源和生成输入可追溯。严格实验应先冻结非目标验证上的数据/方法/超参数，再一次性进行目标评测，不能用目标金标挑模板、选模型或筛值池。

## 固定内核版本的真实日志对齐（2026-10-25）

`run_align_mihomo.py` 使用独立的 `repos/mihomo_1_19_13` checkout，不改变前面的 Meta 分支源码或既有合成产物。运行前验证 HEAD 与 `v1.19.13` 一致，再按源码的格式串及网络/地址/端口类型约束进行匹配；若多个模板或区间仍然成立则弃权，不按相似度挑选。

```powershell
python run_align_mihomo.py --repo repos/mihomo_1_19_13 --version 1.19.13 `
  --logs data/mihomo-logs `
  --output output/mihomo-alignment
```

输出目录必须不存在。程序按输入开始时的字节数保存快照，扫描所有消息，并导出全部唯一的可靠匹配，不做每模板条数截断。实际地址/域名等槽值只留在本地，凭据样式值会脱敏后重新计算偏移，不调用 LLM。

该批结果经解析器工程 `code/tools/build_logtraindata_v2.py` 合并到 `logtraindata_v2`；原训练文件不改写。全部文件哈希、区间、跨分区交集与 L1/BIOES 配对通过 `code/tools/verify_logtraindata_v2.py` 独立全量校验。详细来源、过滤和数量以新版根目录 manifest.json 为准。
