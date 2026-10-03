# LogParseBenchmark 架构与开发留档

## 1. 运行环境配置 (Environment Settings)
- **运行解释器**：`/opt/miniconda3/envs/torchdl/bin/python` (Python 3.13.9)
- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **核心依赖**：
  - `javalang` (0.13.0)：Java 源码抽象语法树 (AST) 解析器
  - `torch`, `transformers`, `scikit-learn`, `pandas`, `numpy`：预装于 `torchdl` 环境中
  - `sqlite3`：Python 标准库内置，包含 FTS5 全文索引模块与持久化表
- **大模型接口**：
  - 配置保存在根目录下的 `.env` 文件中，模型为 `deepseek-flash`。

---

## 2. 核心架构：持久化函数钩子与自增益知识闭环

### 2.1 主线运行逻辑 (Progressive Accumulation Pipeline)
系统设计摒弃了“每次生成日志都临时请求大模型”的高延迟与高成本模式，建立了**自增益式积累闭环**：

```text
               ┌───────────────────────────────┐
               │ 1. 用户输入意图 / 检索候选模板  │
               └──────────────┬────────────────┘
                              │
               ┌──────────────▼────────────────┐
               │ 2. 检查 SQLite slot_hooks 表  │
               │    该模板槽位是否已绑定生成钩子? │
               └───────┬───────────────┬───────┘
                       │ 是            │ 否
        ┌──────────────┘               └──────────────┐
        ▼                                             ▼
【⚡ 命中持久化钩子缓存】                     【🧠 大模型分析并生成槽位钩子】
• 0 API 消耗，毫秒级响应                       • 传入函数级源码上下文 (≤5000 Token)
• 动态调用 HookRegistry 实例                  • 输出 SlotHook 规格并写入 SQLite 库
• 每次生成崭新、随机、合法的实体值             • 下次调用自动转为左侧【命中缓存】路线
        │                                             │
        └──────────────────────┬──────────────────────┘
                               │
               ┌───────────────▼───────────────┐
               │ 3. LogAligner 组装日志与真值   │
               │    计算 Span，导出 LogHub CSV │
               └───────────────┬───────────────┘
                               │
               ┌───────────────▼───────────────┐
               │ 4. Drain 标杆解析器评测交付   │
               └───────────────────────────────┘
```

### 2.2 钩子技术规范 (`src/generator/hooks.py`)
- **`SlotHook` 模型**：定义单个 `<*>` 占位槽的 `(slot_index, hook_type, params)`。
- **支持的钩子类型**：
  - `ipv4`, `port`, `socket_addr`：网络实体生成
  - `session_id`, `zxid`, `node_id`, `uuid`：分布式唯一标识符生成
  - `znode_path`, `file_path`：层次路径与快照文件路径生成
  - `object_instance`：模拟 Java 运行时内存对象引用（如 `Class@1a2b3c4d`）
  - `enum_choice`：从离散枚举或状态空间中进行采样（如 `Data`, `Children`, `LOOKING`）
  - `exception_message`：结合异常类名与文件路径生成真实堆栈信息
  - `duration_ms`, `boolean`, `number`：数值、状态与时间参数

### 2.3 知识库存储增强 (`src/storage/db.py`)
- **表 `slot_hooks`**：
  ```sql
  CREATE TABLE IF NOT EXISTS slot_hooks (
      log_id TEXT PRIMARY KEY,
      template TEXT NOT NULL,
      hooks_json TEXT NOT NULL,
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
  );
  CREATE INDEX IF NOT EXISTS idx_slot_hooks_template ON slot_hooks(template);
  ```
  同时支持按 `log_id` 精确查询，以及按 `template` 进行全局同构日志复用。

---

## 3. 提示词工程与留档机制
- **模板文件**：`templates/param_synthesis_prompt.md`，指示大模型输出可持久化的 SlotHook 规格 JSON。
- **流水线 Prompt 留档**：通过 `--show-prompt` 开关，在 `prompt/run-{timestamp}/` 目录下生成：
  - `prompt_001_ClassName_methodName_L{line}.md`：记录具体调用时填充的完整 Markdown Prompt 与 LLM 实际生成的钩子规格。
  - `index.md`：本次运行中所有 Prompt 的汇总表格与跳转索引。
- **版本控制隔离**：`prompt/` 目录已写入 `.gitignore` 自动忽略。
