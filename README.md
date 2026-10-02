# LogParseBenchmark: 全自动代码驱动的日志解析金标生成系统

本项目旨在通过 **“源码 AST 语义分析 + 知识库分层混合检索 (RAG) + LLM 语义参数合成”** 的全流程，全自动构建高保真、可定制、带细粒度实体标注的新一代日志解析（Log Parsing）基准评测体系（Benchmark）。

---

## 1. 运行环境配置记录 (Environment Settings)

为了便于实验复盘与环境一致性，项目运行配置已统一固化：
- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **指定 Python 解释器**：`/opt/miniconda3/envs/torchdl/bin/python`（Python 3.13.9，Conda `torchdl` 环境）
- **大模型接口**：配置文件存放在 `.env`，内置 DeepSeek 模型配置与端点。
- **已安装的核心开发库**：
  - `javalang` (0.13.0)：Java 源码抽象语法树（AST）静态解析器
  - `torch`, `transformers`, `scikit-learn`, `pandas`, `numpy`：预装于 `torchdl` 中
  - `sqlite3`（内置 FTS5 全文索引模块）：本地轻量关系与全文数据库

---

## 2. 工程目录结构 (Architecture)

```text
LogParseBenchmark/
├── README.md               # 项目主说明与复盘手册
├── .env                    # LLM API 配置文件
├── docs/
│   └── ARCHITECTURE.md     # 详细架构与存储检索技术规范
├── reference/              # 参考学术论文 (LPB-Gen, TOSEM 2026 等)
├── repos/                  # 已拉取的开源目标代码仓库
│   ├── zookeeper/          # Apache ZooKeeper (Java, SLF4J)
│   ├── kafka/              # Apache Kafka (Java/Scala)
│   ├── minio/              # MinIO (Go)
│   └── kubernetes/         # Kubernetes (Go)
├── data/                   # 知识库持久化产物
│   ├── knowledge_base.db   # SQLite 关系库 + FTS5 全文索引表
│   └── knowledge_base.jsonl# 全量 JSONL 导出格式
├── src/
│   ├── models.py           # 核心数据模型 (LogEntry)
│   ├── storage/            # 存储引擎层 (SQLite, FTS5 索引维护)
│   │   └── db.py
│   ├── extractor/          # AST 源码日志解析器
│   │   └── java_extractor.py
│   ├── retriever/          # 知识库分层混合检索器
│   │   └── searcher.py
│   ├── generator/          # 参数合成引擎 (待开发)
│   ├── benchmark/          # 金标生成与真值对齐 (待开发)
│   └── evaluator/          # 解析器评测框架 (待开发)
└── run_extract.py          # 知识库提取与批量入库入口
```

---

## 3. 知识库存储与检索体系实现

### 3.1 存储设计 (SQLite + FTS5 + JSONL)
- **主表 `log_entries`**：保存日志条目的唯一标识 (`log_id`)、所属仓库、文件路径、类名、方法名、行号、日志级别、Oracle 模板（带 `<*>` 占位符）、参数表达式列表、代码上下文片段、JavaDoc 注释及领域标签。
- **虚表 `log_entries_fts`**：利用 SQLite FTS5 实现高效的 BM25 全文检索，支持对模板、方法名、注释的近实时全文查询。
- **持久化备份 `knowledge_base.jsonl`**：每条日志以单行 JSON 存储，支持跨平台快速导入及作为 Few-shot Prompt 的样例池。

### 3.2 检索模式 (Hybrid RAG)
1. **关键词 FTS5 检索**：输入具体技术词汇（如 `election`, `session`, `snapshot`），按 BM25 相关性返回候选日志。
2. **工作负载感知仿真抽样 (Workload-Aware Sampling)**：模拟实际运维中正常日志与异常日志的长尾倾斜分布，按可控比例（默认 70% INFO / 15% WARN / 15% ERROR）抽取组合，消除均匀平铺产生的分布偏差。

---

## 4. 阶段成果：ZooKeeper 全量解析实测

执行命令：
```bash
/opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo zookeeper
```

**运行结果指标**：
- **扫描源文件**：947 个 `.java` 文件
- **解析耗时**：2.82 秒（纯 Python AST 解析）
- **入库耗时**：0.02 秒
- **提取有效日志总数**：2,293 条
- **日志级别分布**：
  - `INFO`: 1,140 条 (49.7%)
  - `WARN`: 456 条 (19.9%)
  - `ERROR`: 350 条 (15.3%)
  - `DEBUG`: 316 条 (13.8%)
  - `TRACE`: 31 条 (1.4%)
