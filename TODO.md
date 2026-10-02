# LogParseBenchmark 闭环 Demo 开发全流程待办清单 (TODO.md)

本项目已实现从“用户高层查询”到“源码知识库检索”，再到“LLM/启发式参数合成与金标对齐”，最终在“标准日志解析器（Drain）上完成精度评测”的全自动端到端闭环体系。

---

## 阶段一：源码 AST 挖掘与知识库构建 (已完成)
- [x] **Step 1.1: 运行环境与依赖验证**
  - 绑定 Conda 环境 `/opt/miniconda3/envs/torchdl/bin/python`。
  - 验证 `.env` 大模型配置并测试 `javalang` 语法解析库。
- [x] **Step 1.2: 知识库数据模型与存储层实现**
  - 编写 `src/models.py` 定义 `LogEntry` 结构体。
  - 编写 `src/storage/db.py` 实现 SQLite 关系存储与 FTS5 全文索引。
- [x] **Step 1.3: Java AST 日志挖掘器与全量解析**
  - 编写 `src/extractor/java_extractor.py`，覆盖 SLF4J `{}` 占位符与 `+` 拼接模式。
  - 扫描全量 ZooKeeper 仓库（947 个文件），提取并入库 2,293 条日志。
- [x] **Step 1.4: 分层混合检索器开发**
  - 编写 `src/retriever/searcher.py`，支持 FTS5 关键词检索与生产工作负载仿真（INFO/WARN/ERROR 比例）抽样。

---

## 阶段二：动态参数合成与真实日志生成引擎 (模块 2 - 已完成)
- [x] **Step 2.1: 基础系统参数 Mock 钩子 (`src/generator/param_hooks.py`)**
  - 实现了基于模式推断与规则的通用系统级参数生成器：
    - 网络类：IPv4/IPv6、Port、Socket 地址、URL
    - 标识符类：UUID、Session ID、Transaction ID (zxid)、PID
    - 基础数据类：时间戳、数字（延时/字节数/端口）、文件绝对路径
    - 状态类：布尔值、状态枚举字符串、异常类名
- [x] **Step 2.2: LLM 语义上下文参数合成器 (`src/generator/llm_synthesizer.py`)**
  - 封装读取 `.env` 中 DeepSeek 模型的请求客户端。
  - 设计结构化 Prompt：输入日志模板、代码上下文片段、方法注释及参数名，指导 LLM 生成贴合语义的合法实体值。
  - 实现双模容错机制：当大模型离线或未启用时，自动平滑降级至规则钩子。
- [x] **Step 2.3: 真实日志装配与金标对齐器 (`src/generator/aligner.py`)**
  - 结合生成的参数与原始模板，组装完整的日志消息内容（Content）。
  - 模拟真实日志框架 Header：生成符合标准 Log4j 格式的完整日志行。
  - 记录每个变量槽位的精确字符偏移量（Span Offset）、实体类型及 `<*>` 权威 Oracle 模板，实现 100% 数学自洽对齐。

---

## 阶段三：金标数据集生成与标准化输出 (模块 3 - 已完成)
- [x] **Step 3.1: 数据集构建引擎 (`src/benchmark/builder.py`)**
  - 串联“检索 -> 参数合成 -> 日志对齐”全链路。
  - 接收高层输入，自动执行工作负载分层平衡抽样与生成。
- [x] **Step 3.2: LogHub 标准格式导出与数据校验**
  - 输出兼容学术界最通用的 LogHub CSV 格式（`LineId`, `Date`, `Time`, `Level`, `Component`, `Content`, `EventId`, `EventTemplate`, `ParameterList`）。
  - 自动输出原始日志 `.log` 文件与实体级标注 `.json` 文件。
  - 内置自洽性校验机制：对生成的日志行重新反掩码，100% 精确匹配权威模板。

---

## 阶段四：评测体系与经典解析器闭环验证 (模块 4 - 已完成)
- [x] **Step 4.1: 日志解析标准指标体系实现 (`src/evaluator/metrics.py`)**
  - 严格按照学术标准实现评价函数：
    - Group Accuracy (GA): 事件分组准确率
    - Parsing Accuracy (PA): 逐条解析精准率
    - Cluster Precision / Cluster Recall / FGA: 聚类指标
- [x] **Step 4.2: 经典解析器 Baseline 集成 (`src/evaluator/drain_parser.py`)**
  - 纯 Python 完整实现经典工业界/学术界标杆算法 **Drain**（基于固定深度树）。
- [x] **Step 4.3: 评测比对与评估报告生成器 (`src/evaluator/runner.py`)**
  - 自动加载基准 CSV，驱动 Drain 解析并与自动生成的权威 Oracle 比对，输出格式化评测报告。

---

## 阶段五：统一调度 CLI 与交互式演示入口 (模块 5 - 已完成)
- [x] **Step 5.1: 编写主入口脚本 `run_pipeline.py`**
  - 提供单命令一键式闭环：
    ```bash
    /opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话处理" --count 50 --eval
    ```
- [x] **Step 5.2: 全流程冒烟测试与复盘文档更新**
  - 端到端测试成功，耗时 < 0.05 秒，自洽性校验 100% 通过。
  - 更新项目主说明 `README.md` 与阶段留档。
