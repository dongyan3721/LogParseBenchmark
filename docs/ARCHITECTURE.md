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

## 2. 独立流水线分工与调用说明 (Dual Independent Pipelines)

系统严格解耦了两套不同业务逻辑的启动脚本：

### 2.1 脚本 A：意图驱动检索流水线 (`run_pipeline.py`)
- **适用场景**：用户给定宏观领域/运维意图（如“分布式选举与会话管理”、“ZNode配额限制”），系统在知识库中进行 FTS5 关键词检索，并按生产运维比例（70% 稳态 / 15% 告警 / 15% 异常）进行组合构建。
- **调用方式**：
  ```bash
  /opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话管理" --count 50 --eval
  ```

### 2.2 脚本 B：正态分布仿真流水线 (`run_normal_distribution.py`)
- **适用场景**：用于评测解析器在典型长尾工作负载（非均匀分布）下的性能表现。
- **两个必须入参**：
  - `--n_templates`：随机从知识库中筛选的模板条数 (必填)；
  - `--n_generated`：准备生成的总日志行数 (必填)；
- **核心算法**：
  - 均值 $\mu = \text{n\_generated} / \text{n\_templates}$，标准差 $\sigma = \max(1.0, \mu \times 0.3)$；
  - 采样离散高斯正态分布 $\mathcal{N}(\mu, \sigma^2)$，确保大多数模板生成的行数紧密聚拢在均值附近，少数模板偏多，少数模板偏少，且全量模板行数之和严格等于 $\text{n\_generated}$。
- **调用方式**：
  ```bash
  /opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 8 --n_generated 40 --eval
  ```

---

## 3. 持久化函数钩子自增益体系 (Persistent Slot Hook Engine)
无论通过哪套流水线，底层均统一走自增益累积路线：
1. **优先查库**：检查 SQLite `slot_hooks` 表是否已有该模板的生成钩子。
2. **已存在**：直接调用本地函数钩子，**0 API 开销，毫秒级快速生成并交付**。每次调用产出崭新、随机的动态实体值。
3. **未存在**：发起大模型请求，由 LLM 分析内联函数代码（≤ 5000 Token），输出槽位函数钩子定义并**持久化入库**，下一次遇到自动转为高速复用路径。
