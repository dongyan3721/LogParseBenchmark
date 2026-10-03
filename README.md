# LogParseBenchmark: 全自动代码驱动的日志解析金标生成系统

本项目通过 **“源码 AST 语义分析 + 函数级上下文抽取 + 知识库混合检索 (RAG) + 持久化函数钩子自增益体系 + 正态分布仿真生成 + 真实日志对齐”** 的全流程，全自动构建高保真、可定制、带细粒度实体标注的新一代日志解析（Log Parsing）基准评测体系（Benchmark），并在经典日志解析标杆 **Drain** 上实现了端到端精度评测闭环。

---

## 1. 两套独立的业务流水线启动脚本

根据不同的使用场景，项目严格拆分为了两个互不干扰的独立入口脚本：

| 流水线脚本 | 业务定位与驱动方式 | 核心入参规范 |
| :--- | :--- | :--- |
| **`run_pipeline.py`** | **意图检索驱动基准生成**：按自然语言场景从知识库进行 FTS5 全文召回，并执行稳态/告警/异常工作负载均衡组合 | `--query <场景意图>`<br>`--count <生成行数>` |
| **`run_normal_distribution.py`** | **正态分布模板与行数仿真生成**：从库中随机抽选若干模板，按高斯正态分布分配行数（均值附近多、两端少），模拟生产长尾工作负载 | **`--n_templates <模板数>` (必填)**<br>**`--n_generated <总行数>` (必填)** |

---

## 2. 运行环境配置 (Environment Settings)

- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **指定 Python 解释器**：`/opt/miniconda3/envs/torchdl/bin/python`（Python 3.13.9，Conda `torchdl` 环境）
- **大模型接口**：配置文件存放在 `.env`，内置 DeepSeek 模型配置与端点。
- **已安装核心库**：`javalang` (0.13.0)、`numpy`、`torch`、`transformers`、`sqlite3` (FTS5)。

---

## 3. 一键运行命令与演示 (CLI Usage)

### 3.1 独立流水线 A：正态分布模板与行数仿真模式
```bash
# 随机抽取 8 个模板，按正态分布生成 40 行日志并执行 Drain 评测 (两个必须入参)
/opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 8 --n_generated 40 --eval

# 开启大模型自动入库与 Prompt 归档
/opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 10 --n_generated 50 --use_llm --show-prompt --eval
```

### 3.2 独立流水线 B：自然语言意图检索驱动模式
```bash
# 基于意图检索生成 50 条相关日志并评测
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话管理" --count 50 --eval

# 针对特定模块生成基准并开启大模型
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "ZNode权限与配额管理" --count 30 --use_llm --show-prompt --eval
```

---

## 4. 持久化函数钩子自增益机制 (Persistent Slot Hooks)

无论通过哪套流水线，底层均统一走自增益累积路线：
1. **优先查库**：检查 SQLite `slot_hooks` 表是否已有该模板的生成钩子；
2. **命中缓存 (0 API 消耗)**：直接调用本地函数钩子，**毫秒级极速交付**，每次调用均产出崭新、合法的随机实体值；
3. **缺失学习**：发起大模型请求，由 LLM 分析内联函数代码（≤ 5000 Token），输出槽位函数钩子定义并**持久化入库**，下一次遇到自动转为高速复用路径。

---

## 5. 交付文件清单 (Outputs)

- **标准结构化金标 CSV**：`output/<dataset>_structured.csv`（符合 LogHub 规范）
- **原始输入日志文本**：`output/<dataset>.log`
- **细粒度实体标注 JSON**：`output/<dataset>_detail.json`
- **Prompt 留档目录**：`prompt/run-{timestamp}/`（当指定 `--show-prompt` 时生成，已加入 `.gitignore`）
- **持久化钩子库**：存储于 `data/knowledge_base.db` 的 `slot_hooks` 表中。
