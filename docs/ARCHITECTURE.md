# LogParseBenchmark 架构与开发留档

## 1. 运行环境配置 (Environment Settings)
- **运行解释器**：`/opt/miniconda3/envs/torchdl/bin/python` (Python 3.13.9)
- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **核心依赖**：
  - `javalang` (0.13.0)：纯 Python 实现的 Java 语法分析器 (AST)
  - `torch`, `transformers`, `scikit-learn`, `pandas`, `numpy`：预装于 `torchdl` 环境中
  - `sqlite3`：Python 标准库内置，作为知识库主存储引擎，开启 FTS5 全文检索功能
- **大模型接口**：
  - 配置保存在项目根目录下的 `.env` 文件中，通过标准环境变量或解析加载，模型为 `deepseek-flash`。

---

## 2. 知识库系统架构 (Storage & Retrieval)

### 2.1 存储分层设计
1. **关系与索引层 (SQLite + FTS5)**:
   - 数据库路径：`data/knowledge_base.db`
   - 主表 `log_entries`：记录每条提取日志的完整元数据（仓库、文件、类、方法、行号、日志级别、Oracle 模板、参数列表、代码上下文等）。
   - 虚表 `log_entries_fts`：基于 SQLite FTS5 的全文索引，支持对模板文本、方法名、代码注释进行高性能 BM25 词法检索。
2. **持久交换层 (JSON Lines)**:
   - 路径：`data/knowledge_base.jsonl`
   - 方便调试审查、跨机迁移与直接构建 Few-shot Prompt 上下文。

### 2.2 检索模式设计 (Hybrid Retrieval)
- **硬性约束过滤 (SQL Metadata Filter)**：按仓库名 (`repo`)、日志级别 (`log_level`)、参数数量过滤。
- **全文词法检索 (FTS5 BM25)**：根据用户场景关键词（如 `connection`, `leader election`, `timeout`）打分排序。
- **分布均衡抽样 (Workload Sampling)**：模拟实际运维日志长尾分布，按比例抽取稳态（INFO）、生命周期与故障（WARN/ERROR）日志。

---

## 3. 模块职责说明
- `src/models.py`：数据模型规范（`LogEntry` 数据类与序列化）。
- `src/storage/db.py`：SQLite 存储管理与 FTS5 索引维护。
- `src/extractor/java_extractor.py`：基于 `javalang` 的 Java AST 日志挖掘器。
- `src/retriever/searcher.py`：知识库分层混合检索器。
- `src/generator/`：基于规则与大模型的动态参数合成引擎。
- `src/benchmark/`：端到端评测集生成与真值对齐。
- `src/evaluator/`：Log Parser 评测体系（GA, PA, FGA, FPA 等）。
