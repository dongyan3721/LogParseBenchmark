# LogParseBenchmark: 全自动代码驱动的日志解析金标生成系统

本项目通过 **“源码 AST 语义分析 + 函数级上下文抽取 + 知识库混合检索 (RAG) + 持久化函数钩子自增益体系 + 真实日志对齐”** 的全流程，全自动构建高保真、可定制、带细粒度实体标注的新一代日志解析（Log Parsing）基准评测体系（Benchmark），并在经典日志解析标杆 **Drain** 上实现了端到端精度评测闭环。

---

## 1. 核心架构升级：持久化函数钩子自增益体系

系统摒弃了“每次生成日志都临时请求大模型”的高延迟与高成本模式，建立了**自增益式积累闭环**：
- **主线检索与生成流程**：
  1. **检索模板**：从知识库中召回满足用户意图的日志模板。
  2. **槽位钩子检查**：检查 SQLite `slot_hooks` 表中是否已持久化该模板的生成钩子：
     - **已存在**：直接调用本地函数钩子，**0 API 开销，毫秒级快速生成并交付**。每次调用均会产出崭新、合法、随机的动态实体值（非静态硬编码字符串）。
     - **未存在**：发起一次大模型请求，由 LLM 分析包含整段函数（≤ 5000 Token）的上下文，输出槽位函数钩子定义并**持久化存入数据库**。下一次遇到该模板时直接转为高速复用路径。

---

## 2. 运行环境配置 (Environment Settings)

- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **指定 Python 解释器**：`/opt/miniconda3/envs/torchdl/bin/python`（Python 3.13.9，Conda `torchdl` 环境）
- **大模型接口**：配置文件存放在 `.env`，内置 DeepSeek 模型配置与端点。
- **已安装核心库**：`javalang` (0.13.0)、`torch`、`transformers`、`sqlite3` (FTS5)。

---

## 3. 一键运行命令与演示 (CLI Usage)

```bash
# 1. 基础快速生成基准日志并执行 Drain 评测 (自动复用库中已有钩子，秒级交付)
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话处理" --count 50 --eval

# 2. 启用大模型进行全新模板钩子学习并开启 Prompt 存档
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话处理" --count 5 --use_llm --show-prompt --eval
```

---

## 4. 首次学习与二次复用实测对比

| 指标 | 第一次运行 (冷启动，无钩子) | 第二次运行 (热启动，复用持久化钩子) |
| :--- | :--- | :--- |
| **执行路径** | `[🧠 大模型学习新钩子并持久化入库]` | `[⚡ 命中持久化钩子缓存] (跳过大模型)` |
| **API 调用次数** | 按未绑定模板数调用 | **0 次 (零网络请求，零 Token 消耗)** |
| **总耗时** | 7.34 秒 | **0.00 秒** |
| **参数多样性** | 产生初次合法值 | **持续生成具有崭新随机哈希/端口/路径的值** |
| **真值自洽度** | 100% Exact Oracle Match | 100% Exact Oracle Match |

---

## 5. 交付文件清单 (Outputs)

- **标准结构化金标 CSV**：`output/<dataset>_structured.csv`（符合 LogHub 规范）
- **原始输入日志文本**：`output/<dataset>.log`
- **细粒度实体标注 JSON**：`output/<dataset>_detail.json`
- **Prompt 留档目录**：`prompt/run-{timestamp}/`（当指定 `--show-prompt` 且触发 LLM 学习时生成）
- **持久化钩子库**：存储于 `data/knowledge_base.db` 的 `slot_hooks` 表中。
