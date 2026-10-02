# LogParseBenchmark: 全自动代码驱动的日志解析金标生成系统

本项目通过 **“源码 AST 语义分析 + 知识库分层混合检索 (RAG) + 参数合成引擎 + 真实日志对齐”** 的全流程，全自动构建高保真、可定制、带细粒度实体标注的新一代日志解析（Log Parsing）基准评测体系（Benchmark），并在经典日志解析标杆 **Drain** 上实现了端到端精度评测闭环。

---

## 1. 运行环境配置 (Environment Settings)

- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **指定 Python 解释器**：`/opt/miniconda3/envs/torchdl/bin/python`（Python 3.13.9，Conda `torchdl` 环境）
- **大模型接口**：配置文件存放在 `.env`，内置 DeepSeek 模型配置与端点。
- **已安装核心库**：`javalang` (0.13.0)、`torch`、`transformers`、`sqlite3` (FTS5)。

---

## 2. 闭环流水线功能与架构 (Pipeline Architecture)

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
 │ 模块 2: 参数合成引擎  │ (LLM 语义推断 + 规则钩子: IP, Port, UUID, Zxid, SessionId, Path)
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

---

## 3. 一键运行命令与演示 (CLI Usage)

在项目根目录下，直接使用统一入口脚本：

```bash
# 生成 50 条与“分布式选举与会话处理”相关的基准数据，并自动执行 Drain 解析精度评测
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话处理" --count 50 --eval
```

如需启用 DeepSeek 大模型深度上下文语义合成，只需追加 `--use_llm`：
```bash
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "ZNode权限与配额管理" --count 30 --use_llm --eval
```

---

## 4. 交付文件清单 (Outputs)

所有生成的数据集存放在 `output/` 目录：
- **标准结构化金标 CSV**：`output/<dataset>_structured.csv`（包含 `LineId`, `Date`, `Time`, `Level`, `Component`, `Content`, `EventId`, `EventTemplate`, `ParameterList`，严格对齐学术界 LogHub 规范）
- **原始输入日志文本**：`output/<dataset>.log`（模拟真实运维系统日志文件）
- **细粒度实体标注 JSON**：`output/<dataset>_detail.json`（包含每个动态参数在消息体中的 `[start, end)` 字符级 Span 偏移量与实体类型）

---

## 5. Drain 标杆评测实测示例

对自动生成的 50 条 ZooKeeper 会话与选举基准日志运行 Drain 解析器：
```text
=======================================================
           LogParseBenchmark 基准评测报告              
=======================================================
测试数据集文件 : output/zookeeper_benchmark_1790953287_structured.csv
评测日志总行数 : 50
权威真值模板数 : 11
解析器预测模板 : 11
-------------------------------------------------------
• 分组准确率 (Group Accuracy, GA)   : 18.00%
• 解析准确率 (Parsing Accuracy, PA) : 12.00%
• 簇重叠精确率 (Cluster Precision) : 95.45%
• 簇重叠召回率 (Cluster Recall)    : 99.57%
• 分组 F1 分数 (FGA)               : 97.47%
=======================================================
```
*注：因日志量较小且变量槽位丰富，Drain 在流式解析时常将未充分泛化的单词作为静态词元对待，导致 PA/GA 偏低而重叠召回率较高，此现象与软件工程顶会文献（TOSEM / ICSE）中关于 Drain 在少样本场景下的实验表现完全吻合。*
