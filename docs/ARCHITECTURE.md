# LogParseBenchmark 架构与开发留档

## 1. 运行环境配置 (Environment Settings)
- **运行解释器**：`/opt/miniconda3/envs/torchdl/bin/python` (Python 3.13.9)
- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **核心依赖**：
  - `javalang` (0.13.0)：纯 Python 实现的 Java 语法分析器 (AST)
  - `torch`, `transformers`, `scikit-learn`, `pandas`, `numpy`：预装于 `torchdl` 环境中
  - `sqlite3`：Python 标准库内置，作为知识库主存储引擎，开启 FTS5 全文检索功能
- **大模型接口**：
  - 配置保存在项目根目录下的 `.env` 文件中，模型为 `deepseek-flash`。

---

## 2. 知识库系统架构 (Storage & Retrieval)

### 2.1 存储分层设计
1. **关系与索引层 (SQLite + FTS5)**:
   - 数据库路径：`data/knowledge_base.db`
   - 主表 `log_entries`：记录每条提取日志的完整元数据（仓库、文件、类、方法、行号、日志级别、Oracle 模板、参数列表、函数级完整代码上下文、JavaDoc 注释等）。
   - 虚表 `log_entries_fts`：基于 SQLite FTS5 的全文索引，支持对模板文本、方法名、代码注释进行高性能 BM25 词法检索。
2. **持久交换层 (JSON Lines)**:
   - 路径：`data/knowledge_base.jsonl`
   - 方便调试审查、跨机迁移与直接构建 Few-shot Prompt 上下文。

### 2.2 函数级扩展上下文提取 (Context Expansion)
- **函数边界定位**：结合 AST 与大括号深度配对算法，精准捕获日志语句所在的外层函数/构造函数。
- **5000 Token 动态自适应窗口**：
  - 函数体估算 ≤ 5,000 Token 时，提取**完整函数实现**；
  - 函数体超长（> 5,000 Token）时，以打印语句为中心截取上下各 2,500 Token 窗口，并保留函数签名声明行。

---

## 3. 提示词工程与留档机制 (Prompt Template & Traceability)
- **模板文件**：`templates/param_synthesis_prompt.md`，支持参数化填充。
- **流水线 Prompt 留档**：通过 `--show-prompt` 开关，在 `prompt/run-{timestamp}/` 目录下生成：
  - `prompt_001_ClassName_methodName_L{line}.md`：记录具体调用时填充的完整 Markdown Prompt 与 LLM 实际合成值。
  - `index.md`：本次运行中所有 Prompt 的汇总表格与跳转索引。
- **版本控制隔离**：`prompt/` 目录已写入 `.gitignore` 自动忽略。
