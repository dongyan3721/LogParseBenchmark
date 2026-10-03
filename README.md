# LogParseBenchmark: 全自动代码驱动的日志解析金标生成系统

本项目通过 **“源码 AST 语义分析 + 函数级上下文抽取 + 知识库混合检索 (RAG) + 基于规则钩子与大模型定制代码的双轨自增益生成 + 64k Token 批量请求优化 + 真实日志对齐”** 的全流程，构建高保真、可定制、带细粒度实体标注的新一代日志解析（Log Parsing）基准评测体系（Benchmark），并在经典日志解析标杆 **Drain** 上实现了端到端精度评测闭环。

---

## 1. 核心架构与大模型请求双轨驱动模式

系统支持两种请求驱动模式，既保持向后兼容，又显著优化大规模生成时的网络与 API 额外开销：

| 模式 | 参数开关 | 运行机制 | 适用场景 |
| :--- | :--- | :--- | :--- |
| **单个模式 (Single)** | `--mode single`<br>*(系统默认)* | 逐个模板串行发起大模型分析请求并独立持久化 | 调试单条日志、验证特定代码上下文 |
| **批量模式 (Batch)** | `--mode batch` 或<br>`--batch` | 将所有待分析模板按 **64k Token 上限** (`--max_tokens 64000`) 动态打包为数组 Prompt，单次批量完成分析入库 | 生产基准生成、大幅降低网络 I/O 与请求延迟 |

---

## 2. 槽位生成核心：公共规则复用与定制代码双轨路由

系统彻底移除了所有硬编码猜词推断（严禁生成 `id_xxx`, `aclExpr_xxx` 等虚假占位字符串）：

1. **公共规则钩子目录 (`src/generator/rule_hooks/`)**：
   - 包含 `ipv4`, `mac_address`, `uuid`, `port`, `socket_addr`, `session_id`, `zxid`, `znode_path`, `file_path`, `duration_ms`, `boolean`, `integer`, `exception_msg`, `peer_id` 等高频实体生成规则。
   - 每个模块包含固定注释块 `HOOK_ID` 与 `DESCRIPTION`，支持任意扩展。
2. **程序化扫描与提示词自动注入 (`RuleHookManager`)**：
   - 每次合成 Prompt 时，程序自动扫描该目录，将所有可用规则的身份与功能注入提示词。
3. **大模型决策与数据库存储**：
   - **优先复用**：若槽位属于已有规则类型，直接输出 `hook_id`，不生成冗余代码；
   - **定制代码**：特定领域复杂逻辑输出包含 `def generate() -> str:` 的独立 Python `code`；
   - 均持久化存入 SQLite `slot_hooks` 表。
4. **取值多层路由分发**：
   - 若为 `hook_id`：多路由一层至 `rule_hooks` 模块执行；
   - 若为 `code`：动态隔离编译执行自定义代码。

---

## 3. 两套独立的业务流水线启动脚本

| 流水线脚本 | 业务定位与驱动方式 | 核心入参规范 |
| :--- | :--- | :--- |
| **`run_normal_distribution.py`** | **正态分布模板与行数仿真生成**：从库中随机抽选若干模板，按高斯正态分布分配行数（均值附近多、两端少），模拟真实长尾工作负载 | **`--n_templates <模板数>` (必填)**<br>**`--n_generated <总行数>` (必填)**<br>可选 `--batch` / `--mode batch` |
| **`run_pipeline.py`** | **意图检索驱动基准生成**：按自然语言场景从知识库进行 FTS5 全文召回，并执行稳态/告警/异常工作负载均衡组合 | `--query <场景意图>`<br>`--count <生成行数>`<br>可选 `--batch` / `--mode batch` |

---

## 4. 一键运行命令与演示 (CLI Usage)

### 4.1 正态分布模板与行数仿真模式
```bash
# 默认单条模式: 随机抽取 8 个模板，按正态分布生成 40 行日志并执行 Drain 评测
/opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 8 --n_generated 40 --eval

# 批量合并请求模式: 抽取 15 个模板，合并为 64k Token 批次一次性请求大模型入库
/opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 15 --n_generated 60 --batch --eval

# 开启 Prompt 详细留档
/opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 10 --n_generated 50 --batch --show-prompt --eval
```

### 4.2 自然语言意图检索驱动模式
```bash
# 基于意图检索生成 50 条相关日志并评测 (支持 --batch)
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话管理" --count 50 --batch --eval
```

---

## 5. 交付文件清单 (Outputs)

- **标准结构化金标 CSV**：`output/<dataset>_structured.csv`（符合 LogHub 规范）
- **原始输入日志文本**：`output/<dataset>.log`
- **细粒度实体标注 JSON**：`output/<dataset>_detail.json`
- **Prompt 留档目录**：`prompt/run-{timestamp}/`（当指定 `--show-prompt` 时生成，已加入 `.gitignore`）
- **持久化钩子库**：存储于 `data/knowledge_base.db` 的 `slot_hooks` 表中。
