# LogParseBenchmark 闭环开发待办清单 (TODO.md)

已全面实现从“源码 AST 抽取”、“持久化函数钩子自增益积累”、“两套独立基准生成流水线（意图驱动与正态分布随机仿真）”、“动态参数合成与真值对齐”，到“Drain 解析标杆评测”的全流程闭环。

---

## 阶段一：源码 AST 挖掘与知识库构建 (已完成)
- [x] **Step 1.1: 运行环境与依赖验证**：绑定 Conda `torchdl` 环境与 `javalang` 解析器。
- [x] **Step 1.2: 知识库数据模型与存储层实现**：SQLite 关系主表、FTS5 全文索引虚表与 JSONL 同步。
- [x] **Step 1.3: 函数级上下文深度扩充**：利用大括号深度配对提取日志所在整个方法体（≤ 5000 Token）。
- [x] **Step 1.4: 全量扫描入库**：扫描 ZooKeeper 947 个源文件，入库 2,293 条日志与丰富上下文。

---

## 阶段二：持久化函数钩子生成与日志对齐引擎 (已完成)
- [x] **Step 2.1: 槽位函数钩子注册表 (`src/generator/hooks.py`)**
  - 定义 `SlotHook` 与 `HookRegistry`，支持 IP、端口、UUID、会话号、Zxid、路径、异常、对象引用及状态枚举等丰富类型的动态生成函数。
- [x] **Step 2.2: 数据库持久化钩子支持 (`src/storage/db.py`)**
  - 新增 `slot_hooks` 持久化表与索引，支持按 `log_id` 与 `template` 存取已学习的钩子规范。
  - 新增 `sample_random_entries(n_templates, repo)` 随机抽样接口。
- [x] **Step 2.3: 自增益调度引擎 (`src/generator/llm_synthesizer.py`)**
  - **核心主线**：优先查库复用已有钩子（0 API 成本，毫秒级响应）；未命中时调用 DeepSeek 学习新钩子并持久化入库，下次调用自动走复用路径。
- [x] **Step 2.4: 真实日志装配与 Span 级对齐 (`src/generator/aligner.py`)**
  - 自动渲染 Header 并计算精准的字符偏移 Span，100% 数学自洽对齐。

---

## 阶段三：两套独立的流水线脚本开发与解耦 (已完成)
- [x] **Step 3.1: 意图驱动流水线脚本 (`run_pipeline.py`)**
  - 专注于根据自然语言场景（`--query`）进行语义召回与工作负载组合生成。
- [x] **Step 3.2: 正态分布仿真流水线脚本 (`run_normal_distribution.py`)**
  - 专注于长尾工作负载仿真，严格以 `--n_templates` 和 `--n_generated` 为两个必须入参。
  - 基于离散高斯正态分布 $\mathcal{N}(\mu, \sigma^2)$ 分配行数，保证各模板行数在均值附近波动且总和严格为 `n_generated`。
- [x] **Step 3.3: 规范化输出与自洽校验**：自动生成 LogHub 标准结构化 CSV、原始 `.log` 文件以及实体级 `.json`。
- [x] **Step 3.4: 提示词工程留档**：固化 `templates/param_synthesis_prompt.md`，支持 `--show-prompt` 留档至 `prompt/run-{timestamp}/` 并加入 `.gitignore`。

---

## 阶段四：评测体系与 Drain 标杆评测 (已完成)
- [x] **Step 4.1: 学术指标体系**：实现 GA、PA、Cluster Precision/Recall 与 FGA 计算。
- [x] **Step 4.2: Drain 原生算法集成**：基于固定深度树的经典解析器完整实现。
- [x] **Step 4.3: 评测报告自动生成**：生成清晰的终端可视化对齐与精度评估报告。
