# LogParseBenchmark: 全自动代码驱动的日志解析金标生成系统

本项目通过 **“源码 AST 语义分析 + 函数级上下文抽取 + 知识库混合检索 (RAG) + LLM 语义参数合成 + 真实日志对齐”** 的全流程，全自动构建高保真、可定制、带细粒度实体标注的新一代日志解析（Log Parsing）基准评测体系（Benchmark），并在经典日志解析标杆 **Drain** 上实现了端到端精度评测闭环。

---

## 1. 运行环境配置 (Environment Settings)

- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **指定 Python 解释器**：`/opt/miniconda3/envs/torchdl/bin/python`（Python 3.13.9，Conda `torchdl` 环境）
- **大模型接口**：配置文件存放在 `.env`，内置 DeepSeek 模型配置与端点。
- **已安装核心库**：`javalang` (0.13.0)、`torch`、`transformers`、`sqlite3` (FTS5)。

---

## 2. 核心架构与优化特性

```text
 ┌──────────────────────┐
 │ 用户自然语言场景意图   │ (例如: "分布式选举与会话处理")
 └──────────┬───────────┘
            │
            ▼
 ┌──────────────────────┐
 │ 模块 1: 知识库混合检索 │ (SQLite FTS5 BM25 + 工作负载 70% INFO / 15% WARN / 15% ERROR 比例抽样)
 └──────────┬───────────┘
            │
            ▼
 ┌──────────────────────┐
 │ 模块 2: 参数合成引擎  │ (templates/param_synthesis_prompt.md + 函数级代码上下文 ≤5000 Token)
 └──────────┬───────────┘
            │
            ▼
 ┌──────────────────────┐
 │ 模块 3: 金标装配导出  │ (组装 Header、计算精确变量 Span，输出 LogHub 标准 CSV / Log / JSON)
 └──────────┬───────────┘
            │
            ▼
 ┌──────────────────────┐
 │ 模块 4: Drain 解析评测│ (执行经典 Drain 算法，计算 GA、PA、Cluster Precision、FGA 等指标)
 └──────────────────────┘
```

### 关键特性
1. **固化 Prompt 模板**：所有送给大模型的指令统一抽离至 [templates/param_synthesis_prompt.md](templates/param_synthesis_prompt.md)，格式化动态填充。
2. **Prompt 自动留档 (`--show-prompt`)**：开启后将运行中产生的所有 Prompt 自动落盘至 `prompt/run-{timestamp}/` 目录，含独立详情文件及 `index.md` 索引表（已加入 `.gitignore`）。
3. **函数级上下文扩充**：提取日志语句所在函数的完整代码（≤ 5000 Token 全取；超长时保留函数签名并截取上下各 2500 Token 窗口）。

---

## 3. 一键运行命令与演示 (CLI Usage)

```bash
# 1. 基础快速生成 50 条基准日志并执行 Drain 评测
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话处理" --count 50 --eval

# 2. 启用 DeepSeek 大模型深度上下文语义合成，并开启 Prompt 留档
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话处理" --count 10 --use_llm --show-prompt --eval
```

---

## 4. 交付文件清单 (Outputs)

- **标准结构化金标 CSV**：`output/<dataset>_structured.csv`（符合 LogHub 规范）
- **原始输入日志文本**：`output/<dataset>.log`
- **细粒度实体标注 JSON**：`output/<dataset>_detail.json`
- **Prompt 留档目录**：`prompt/run-{timestamp}/`（当指定 `--show-prompt` 时生成）
