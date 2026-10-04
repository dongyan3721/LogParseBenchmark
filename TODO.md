# LogParseBenchmark 闭环开发待办清单 (TODO.md)

已全面实现从“源码 AST 抽取”、“规则钩子库与大模型双轨多层路由”、“64k Token 动态分块批量大模型请求优化”、“正态分布随机长尾仿真与意图驱动双流水线”、“动态参数合成与真值对齐”，到“Drain 解析标杆评测”的全流程闭环。

---

## 阶段一：源码 AST 挖掘与知识库构建 (已完成)
- [x] **Step 1.1: 运行环境与依赖验证**：绑定 Conda `torchdl` 环境与 `javalang` 解析器。
- [x] **Step 1.2: 知识库数据模型与存储层实现**：SQLite 关系主表、FTS5 全文索引虚表与 JSONL 同步。
- [x] **Step 1.3: 函数级上下文深度扩充**：利用大括号深度配对提取日志所在整个方法体（≤ 5000 Token）。
- [x] **Step 1.4: 全量扫描入库**：扫描 ZooKeeper 947 个源文件，入库 2,293 条日志与丰富上下文。

---

## 阶段二：规则钩子库与大模型双轨多层路由生成引擎 (已完成)
- [x] **Step 2.1: 去除所有硬编码启发式推断**：彻底清理并禁用 `id_{rand}`, `aclExpr_{rand}`, `val_{rand}` 等虚假 mock 数据，清理数据库中 47 条历史脏数据。
- [x] **Step 2.2: 公共规则钩子库目录 (`src/generator/rule_hooks/`)**
  - 建立标准模块库，包含 `ipv4`, `mac_address`, `uuid`, `port`, `socket_addr`, `session_id`, `zxid`, `znode_path`, `file_path`, `duration_ms`, `boolean`, `integer`, `exception_msg`, `peer_id` 等。
  - 每个文件固定文件头注释标明 `HOOK_ID` 与 `DESCRIPTION`。
- [x] **Step 2.3: 规则管理器与提示词自动注入 (`src/generator/rule_manager.py`)**
  - 自动扫描规则目录并提取元数据，在生成 Prompt 时自动渲染规则目录列表。
  - 槽位数量严格以模板中实际 `<*>` 占位符数量为准，彻底修复因异常参数导致的槽位多层击穿。
- [x] **Step 2.4: 提示词模板重构与容错重试加固 (`templates/param_synthesis_prompt.md`, `src/generator/llm_synthesizer.py`)**
  - 明确“优先复用已有规则 `hook_id`”与“特定业务编写合法 Python `code`”的决策逻辑。
  - 增强 JSON 容错提取（`<think>` 标签剥离、`strict=False` 支持代码换行、尾随逗号自愈、`ast.literal_eval` 降级支持）。
  - 引入指数退避自动重试机制（默认最多重试 3 次，遇到格式错误附带纠错上下文重提）。

---

## 阶段三：批量请求优化与两套独立流水线开发 (已完成)
- [x] **Step 3.1: 64k Token 动态打包批量模式 (`templates/param_synthesis_batch_prompt.md`, `src/generator/llm_synthesizer.py`)**
  - 将单条提示词请求转化为数组结构提示词，单次请求大模型同时分析多个模板。
  - 保守 Token 估算算法动态打包，严格保证每个批次请求不超过 64k Tokens (`max_tokens_limit=64000`)。
  - 批量模式遇解析异常自动支持纠错重试与平滑单条降级兜底。
- [x] **Step 3.2: 正态分布仿真流水线脚本 (`run_normal_distribution.py`)**
  - 严格以 `--n_templates` 和 `--n_generated` 为两个必须入参，按离散高斯正态分布 $\mathcal{N}(\mu, \sigma^2)$ 分配行数。
  - 支持 `--mode single` (默认单个) 与 `--mode batch` / `--batch` (批量合并)。
- [x] **Step 3.3: 意图驱动流水线脚本 (`run_pipeline.py`)**
  - 专注于根据自然语言场景（`--query`）进行语义召回与工作负载组合生成，同步支持 `--batch` 批量模式。
- [x] **Step 3.4: 规范化输出与自洽校验**：自动生成 LogHub 标准结构化 CSV、原始 `.log` 文件以及实体级 `.json`。
- [x] **Step 3.5: 提示词工程留档**：支持 `--show-prompt` 留档至 `prompt/run-{timestamp}/` 并加入 `.gitignore`。

---

## 阶段四：评测体系与 Drain 标杆评测 (已完成)
- [x] **Step 4.1: 学术指标体系**：实现 GA、PA、Cluster Precision/Recall 与 FGA 计算。
- [x] **Step 4.2: Drain 原生算法集成**：基于固定深度树的经典解析器完整实现。
- [x] **Step 4.3: 评测报告自动生成**：生成清晰的终端可视化对齐与精度评估报告。

---

## 阶段五：多语言新库克隆与抽取（已完成）
- [x] **Step 5.1: 扩展 8 个新仓库克隆入库**：OpenRA (C#)、OpenXcom (C++)、Traffic Server (C++)、goproxy (Go)、colyseus (TS)、Redis (C)、gopeed (Go)、stalwart (Rust)。
- [x] **Step 5.2: 新增四种语言提取器**：`CFamilyLogExtractor`（C+C++ 统一）、`CSharpLogExtractor`、`TypeScriptLogExtractor`、`RustLogExtractor`，新增公共词法工具库 `common.py`（字符串/注释掩码、括号配对、花括号作用域扫描、printf/{}/插值模板转换）。
- [x] **Step 5.3: stalwart 专属 `trc` 体系适配**：从被提取仓库 `enums_impl.rs` 解析 as_str/description/level 映射表，还原真实日志行金标模板。
- [x] **Step 5.4: Go zerolog 链式适配**：`X.Info().Str(...).Msgf(...)` 归一提取，`fmt.Errorf` 等非日志调用剔除。
- [x] **Step 5.5: log_id 跨文件唯一化与全库重建**：log_id 附加相对文件路径消除同类同行碰撞，全量重建知识库（25,606 条），剔除旧库 `fmt.Errorf` 污染数据。
