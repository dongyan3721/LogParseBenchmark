# LogParseBenchmark 闭环 Demo 开发全流程待办清单 (TODO.md)

本项目旨在实现从“用户高层查询”到“源码知识库检索”，再到“LLM参数合成与金标对齐”，最终在“标准日志解析器（Drain）上完成精度评测”的全自动端到端闭环体系。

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

## 阶段二：动态参数合成与真实日志生成引擎 (模块 2)
- [ ] **Step 2.1: 基础系统参数 Mock 钩子 (`src/generator/param_hooks.py`)**
  - 实现基于规则与 Faker 的通用系统级参数生成器：
    - 网络类：IPv4/IPv6、Port、Socket 地址、URL
    - 标识符类：UUID、Session ID、Transaction ID (zxid)、PID
    - 基础数据类：时间戳、数字（延时/字节数/端口）、文件绝对路径
    - 状态类：布尔值、状态枚举字符串
- [ ] **Step 2.2: LLM 语义上下文参数合成器 (`src/generator/llm_synthesizer.py`)**
  - 封装读取 `.env` 中 DeepSeek 模型的异步/同步请求客户端。
  - 设计结构化 Prompt：输入日志模板、代码上下文片段、方法注释及参数名，指导 LLM 生成贴合分布式系统语义的合法实体值（如具体的 ZNode 路径、合法的主机配置项、真实异常描述）。
  - 实现双模容错机制：当大模型不可用或针对纯标准类型时，平滑降级至规则钩子。
- [ ] **Step 2.3: 真实日志装配与金标对齐器 (`src/generator/aligner.py`)**
  - 结合生成的参数与原始模板，组装完整的日志消息内容（Content）。
  - 模拟真实日志框架 Header：生成包含标准格式（`YYYY-MM-DD HH:mm:ss,SSS [thread] LEVEL logger - Content`）的原始日志行。
  - 生成精准真值元数据：记录每个变量槽位的精确字符偏移量（Span Offset）、实体类型及 `<*>` 权威 Oracle 模板。

---

## 阶段三：金标数据集生成与标准化输出 (模块 3)
- [ ] **Step 3.1: 数据集构建引擎 (`src/benchmark/builder.py`)**
  - 串联“检索 -> 参数合成 -> 日志对齐”全链路。
  - 接收高层输入（如：场景主题、样本数量、工作负载分布偏好），输出结构化数据集。
- [ ] **Step 3.2: LogHub 标准格式导出与数据校验**
  - 输出兼容学术界最通用的 LogHub CSV 格式：
    - 列定义：`LineId`, `Time`, `Level`, `Component`, `Content`, `EventId`, `EventTemplate`, `ParameterList`
  - 编写一致性校验逻辑：自动化检验 `Content` 经过通配提取后是否 100% 严格还原 `EventTemplate`。

---

## 阶段四：评测体系与经典解析器闭环验证 (模块 4)
- [ ] **Step 4.1: 日志解析标准指标体系实现 (`src/evaluator/metrics.py`)**
  - 严格按照学术标准实现评价函数：
    - **Group Accuracy (GA)**：事件模板分组精准度
    - **Parsing Accuracy (PA)**：单条日志逐词元解析精准度
    - **FGA / FPA**：模板级与日志级 F1 分数
    - **Slot Filling Precision/Recall**：变量识别与槽位抽取准确率
- [ ] **Step 4.2: 经典解析器 Baseline 集成 (`src/evaluator/drain_parser.py`)**
  - 完整实现工业界与学术界标杆解析算法 **Drain**（基于固定深度树的在线流式解析器）。
  - 支持直接加载生成的基准数据集并输出解析后模板。
- [ ] **Step 4.3: 评测比对与评估报告生成器 (`src/evaluator/runner.py`)**
  - 将 Drain 的解析输出与我们自动生成的权威 Oracle 金标进行对齐计算。
  - 输出终端可视化表格与可读的评测总结报告。

---

## 阶段五：统一调度 CLI 与交互式演示入口 (模块 5)
- [ ] **Step 5.1: 编写主入口脚本 `run_pipeline.py`**
  - 提供一键闭环运行命令，支持如下参数：
    - `--query`：指定生成场景（例如："分布式选举与会话异常"）
    - `--repo`：指定数据来源系统（默认 zookeeper）
    - `--count`：生成日志样本量（例如 50 或 200 行）
    - `--eval`：是否在生成后立即运行 Drain 进行准确率评测
- [ ] **Step 5.2: 全流程冒烟测试与最终复盘文档更新**
  - 执行端到端完整测试，生成一份示例基准数据集及 Drain 评测报告。
  - 更新 `README.md` 与开发留档，记录端到端执行结果与指标表现。

---

## 质量与规范守则 (Development Rules)
1. **代码规范**：所有新增 Python 文件必须包含清晰的模块与函数**中文注释**。
2. **环境一致性**：所有开发、测试与运行命令严格采用 `/opt/miniconda3/envs/torchdl/bin/python`。
3. **可复现性**：生成的日志集、对齐数据及评测结果必须能持久化保存至 `output/` 目录供随时复核。
