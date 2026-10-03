# LogParseBenchmark 架构与开发留档

## 1. 运行环境配置 (Environment Settings)
- **运行解释器**：`/opt/miniconda3/envs/torchdl/bin/python` (Python 3.13.9)
- **工作目录**：`/Users/santa_antilles/Desktop/LogParseBenchmark`
- **核心依赖**：
  - `javalang` (0.13.0)：Java 源码抽象语法树 (AST) 解析器
  - `numpy`, `pandas`, `torch`, `transformers`, `scikit-learn`：预装于 `torchdl` 环境中
  - `sqlite3`：Python 标准库内置，包含 FTS5 全文索引模块与持久化表
- **大模型接口**：
  - 配置保存在根目录下的 `.env` 文件中，模型为 `deepseek-flash`。

---

## 2. 槽位函数钩子生成与双轨多层路由架构 (Dual-Track Slot Hook Engine)

系统彻底移除了早期的硬编码猜词推断（如 `id_{rand}`, `aclExpr_{rand}` 等虚假 mock），重构为“公共规则复用 + 定制代码生成”的双轨自增益体系：

### 2.1 公共规则钩子库 (`src/generator/rule_hooks/`)
- 目录下每个独立的 `.py` 文件代表一个通用实体生成规则（如 `ipv4.py`, `mac_address.py`, `uuid.py`, `port.py`, `session_id.py`, `zxid.py`, `znode_path.py` 等）。
- **固定文件头注释规范**：
  ```python
  """
  HOOK_ID: <见名知意唯一标识符>
  DESCRIPTION: <生成实体的自然语言功能描述与示例>
  """
  ```
- **自动扫描与提示词注入 (`RuleHookManager`)**：
  系统在构建提示词时动态扫描该目录，提取所有可用规则的 `HOOK_ID` 与 `DESCRIPTION`，直接渲染到 Prompt 的“已有公共规则钩子库”章节中。

### 2.2 大模型双轨输出与存储决策
提示词明确指引大模型：
1. **优先复用原则 (`hook_id`)**：若槽位属于已知通用实体（IP/MAC/UUID/端口/Session/Zxid/路径等），直接指定对应的 `hook_id`，避免重复生成代码；
2. **自定义代码原则 (`code`)**：当现有规则库无法满足时（如特定鉴权 CIDR 掩码、特定业务枚举、特定结构体描述等），由大模型编写包含 `def generate() -> str:` 的独立合法 Python 代码。
3. **数据库存储**：SQLite `slot_hooks` 表统一存储序列化的钩子规格（支持 `type="hook_id"` 与 `type="code"`）。

### 2.3 取值多层路由分发机制
从数据库读取钩子后，执行两层路由生成：
- **`hook_id` 路由**：多路由一层至 `RuleHookManager.execute_hook(hook_id)`，调用对应公共模块的 `generate()`；
- **`code` 路由**：动态隔离编译执行自定义代码块中的 `generate()` 函数。

---

## 3. 大模型请求驱动模式：单个 (Single) 与 64k 批量 (Batch) 双轨支持

为了大幅削减网络 I/O 延迟与 API 调用额外开销，系统原生支持**单个逐条处理**与**批量合并请求**两种模式：

### 3.1 默认模式：单个模板逐条处理 (`--mode single`)
- **运行特征**：流水线按顺序对每个未收录模板单独发起一次 LLM 请求；
- **兼容性**：完全向后兼容原有逻辑，执行逻辑直观轻量。

### 3.2 高效模式：64k Token 动态分块批量请求 (`--mode batch` 或 `--batch`)
- **运行特征**：
  1. 预检待处理的模板列表，已收录项直接走 0 开销本地缓存；
  2. 待学习的新模板集合按照 **64k Token 上限** (`--max_tokens 64000`) 进行动态打包（Dynamic Chunking）；
  3. 将单条提示词转化为包含多个 Item 的数组提示词 (`templates/param_synthesis_batch_prompt.md`)；
  4. 单次请求大模型返回对应全部 Item 的槽位规范数组，一次性写入数据库；
  5. 若遇到解析异常自动携带纠错提示进行重试（最多 3 次）；若批次最终失败则自动平滑降级为单条处理，兼具极高速度与鲁棒性。

---

## 4. 两套独立的业务流水线启动脚本

### 4.1 脚本 A：正态分布仿真流水线 (`run_normal_distribution.py`)
- **适用场景**：模拟生产非均匀长尾工作负载，严格由两个必须参数驱动：
  - `--n_templates`：随机从知识库抽取的模板数量；
  - `--n_generated`：拟生成的总日志行数（满足高斯正态分布 $\mathcal{N}(\mu, \sigma^2)$，总和严格等于目标数）。
- **调用方式**：
  ```bash
  # 默认单个模式
  /opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 8 --n_generated 40 --eval

  # 批量合并请求模式 (64k Token 上限)
  /opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 15 --n_generated 60 --batch --eval
  ```

### 4.2 脚本 B：意图驱动检索流水线 (`run_pipeline.py`)
- **适用场景**：用户给定宏观运维场景意图，在知识库中进行 FTS5 全文召回并按 70% 稳态 / 15% 告警 / 15% 异常组合。
- **调用方式**：
  ```bash
  /opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话管理" --count 50 --batch --eval
  ```
