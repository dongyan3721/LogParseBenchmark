# LogParseBenchmark: 代码驱动的工业级日志解析金标生成系统

**LogParseBenchmark** 是一个面向学术界与工业界的新一代日志解析（Log Parsing）基准数据集自动化生成系统。系统突破了传统人工标注数据量小、缺乏源代码真实语义支持、跨系统长尾分布失真的局限，通过 **“多语言源码语法挖掘 + 函数级上下文构建 + 知识库全文/语义检索 + 规则钩子与大模型双轨合成 + 持久化缓存自增益 + 离散高斯正态分布长尾仿真 + 100% 数学自洽校验 + 生产级 Alembic 版本迁移”**，实现了高保真、零漂移的 LogHub 规范金标数据集端到端生成，并在经典日志解析标杆 **Drain** 上实现了闭环精度评测。

---

## 目录
- [一、 核心支柱一：源码语法挖掘与全量多语言知识库](#一-核心支柱一源码语法挖掘与全量多语言知识库)
- [二、 核心支柱二：LLM 语义槽位钩子合成与持久化集成](#二-核心支柱二llm-语义槽位钩子合成与持久化集成)
- [三、 核心支柱三：高保真长尾仿真与 100% 自洽真值对齐](#三-核心支柱三高保真长尾仿真与-100-自洽真值对齐)
- [四、 架构精妙设计与工程细节](#四-架构精妙设计与工程细节)
- [五、 扩展开发指南 (Extensibility Guide)](#五-扩展开发指南-extensibility-guide)
  - [5.1 源码日志提取器扩展规范 (BaseLogExtractor)](#51-源码日志提取器扩展规范-baselogextractor)
  - [5.2 常用规则 Hook 配置规范 (rule_hooks)](#52-常用规则-hook-配置规范-rule_hooks)
  - [5.3 智能参数推断与 0 API 开销缓存跳过原理](#53-智能参数推断与-0-api-开销缓存跳过原理)
  - [5.4 数据库版本化演进与 Alembic 迁移管理规范](#54-数据库版本化演进与-alembic-迁移管理规范)
  - [5.4 数据库版本化演进与 Alembic 迁移管理规范](#54-数据库版本化演进与-alembic-迁移管理规范)
- [六、 全局配置规范 (config.yml 与 .env)](#六-全局配置规范-configyml-与-env)
- [七、 快速开始与使用指南 (CLI Usage)](#七-快速开始与使用指南-cli-usage)
  - [7.1 源代码日志挖掘与知识库构建](#71-源代码日志挖掘与知识库构建)
  - [7.2 正态分布模板与行数长尾仿真流水线](#72-正态分布模板与行数长尾仿真流水线)
  - [7.3 自然语言意图驱动生成流水线](#73-自然语言意图驱动生成流水线)
  - [7.4 数据库版本管理与迁移 (Alembic CLI)](#74-数据库版本管理与迁移-alembic-cli)
- [八、 交付物产出清单](#八-交付物产出清单)

---

## 一、 核心支柱一：源码语法挖掘与全量多语言知识库

系统通过对主流分布式与云原生开源系统源代码进行深度语法遍历与结构化提炼，从源头确保日志模板为权威真实客观真值（Oracle Template）：

1. **多语言生态日志语法挖掘**：
   - **Java / Scala 体系**：基于 `javalang` 语法树精确提取 SLF4J、Log4j 等框架调用，自动解析字符串拼接、占位符通配化，并提取所属类名与方法节点。已收录 **ZooKeeper** (2,307 条)、**Kafka** (5,417 条)、**Minecraft** (268 条)。
   - **Go 语言体系**：支持 Kubernetes `klog`（`Infof`, `InfoS`, `ErrorS`, `V().Infof`）、`logrus`、`zap`、标准库 `log`/`fmt` 等主流日志框架，将 Go 动词格式串（`%s`, `%d`, `%v`, `%+v`, `%#v`, `%q`, `%w` 等）严密转义并对齐为 `<*>` 通配符，并支持 **zerolog** 链式 `X.Info().Str(...).Msgf(...)` 结构；标准库 `fmt.Errorf`、`Dialog` 等非日志构造函数已精确剔除。已收录 **MinIO** (343 条)、**Kubernetes** (6,858 条)、**Docker** (2,025 条)、**goproxy** (157 条)、**gopeed** (70 条)。
   - **C / C++ 体系**：基于花括号作用域扫描的 C/C++ 统一提取器，覆盖 redis `serverLog(LL_WARNING, "fmt", ...)`、Traffic Server Diags 体系（`Dbg(CTL, ...)`、`Dbg_bw` 的 `{}` 占位风格、`Warning/Error/Status/Note/Fatal/Alert`、`TSError`、`SiteThrottled*`）、**NGINX** 日志宏族（`ngx_log_error` / `ngx_log_debug0-8`，含 nginx 私有格式符 `%V` 单参与 `%*s` 双参消费规则）、**PostgreSQL** `ereport/elog` 复合参数体系（`(errcode(...), errmsg("fmt", ...), errdetail(...))`）、OpenXcom 流式 Logger（`Log(LOG_INFO) << ...`），printf 动词（`%s`、`%d`、`%zu`、`%.*s`、`%m`、`%%` 等）严密对齐。已收录 **Redis** (919 条)、**Apache Traffic Server** (5,372 条)、**NGINX** (3,488 条)、**PostgreSQL** (12,122 条)、**OpenXcom** (219 条)。
   - **C# 体系**：覆盖 OpenRA 统一 `Log.Write(channel, $"...")` 入口，支持插值串、顶层 `+` 拼接与 `string.Format` 三种消息形态，按通道（debug/sync/exception 等）映射日志级别。已收录 **OpenRA** (210 条)。
   - **TypeScript / JavaScript 体系**：覆盖 `logger.*` 与 `console.*` 两大族系，按 Node 控制台语义将模板字符串 `${expr}`、相邻字符串实参收拢归一为金标模板。已收录 **colyseus** (207 条)。
   - **Rust 体系**：御 Stalwart 专属 `trc` crate 结构化事件体系（`trc::event!`、`.into_err()` 错误事件构造链），自动解析仓库内 `enums_impl.rs` 的 `as_str/description/level` 三组映射表，还原真实文本日志行 `description (event.id) key=<*>` 形式金标模板；同时兼容通用 `tracing`/`log` 宏。已收录 **Stalwart** (1,128 条)。
   - **Python 体系**：基于 `ast` 语法树提取 logging / loguru / structlog 调用，支持 printf 风格、`%` 格式化、f-string、`.format()` 与常量传播。已收录 **Apache Airflow** (6,761 条)、**uvicorn** (106 条)。
   - **Web 应用框架体系**：覆盖 Spring Boot 内置 `logback` / `commons-logging` 配置与启动期日志、**RuoYi**（Java + Vue 中后台管理框架）业务日志（涵盖用户、角色、菜单、定时任务等 CRUD 与鉴权异常语义，中文业务日志对下游模型理解业务域日志价值独特）。已收录 **Spring Boot** (467 条)、**RuoYi** (125 条)。
   - **分布式 KV 存储体系**：覆盖 etcd 的 zap 结构化日志（Raft 选主、lease、watch、MVCC、集群成员变更）。已收录 **etcd** (480 条)。
   - **搜索引擎体系**：覆盖 Elasticsearch / Lucene 的分片分配、段合并、索引写入、查询 DSL 与集群健康日志（Java）。已收录 **Elasticsearch** (13,485 条）。
   - **全库规模**：当前 SQLite 知识库已全量收录 **64,000+ 条真实日志条目**，涵盖网络连接、分布式一致性、持久化存储、调度准入、安全鉴权、关系型数据库、全文检索、Web 服务器、邮件网关、网页游戏同步、数据编排与中后台业务管理等多领域。
2. **函数级上下文深度扩充 (Enclosing Method Context)**：
   - 提取日志调用所在的完整方法体（以 `5000 Token` 为预算上限）；
   - 超长函数智能截取以日志打印行为中心的滑动窗口，并严格保留函数签名作为头部背景；
   - 自动提取前置 JavaDoc / GoDoc 注释，为大模型理解参数真实含义提供代码级证据。
3. **双轨数据表设计与 FTS5 全文检索 (Dual-Index Storage Engine)**：
   - 底层采用 SQLite 关系主表管理日志元数据与持久化规则，结合 **FTS5 虚表**（采用 `porter unicode61` 分词器）实现毫秒级 BM25 关键词检索；
   - 每次全量写入或更新条目时原子同步主表与虚表，确保跨多系统混合检索的极速响应。

---

## 二、 核心支柱二：LLM 语义槽位钩子合成与持久化集成

针对模板中的变量槽位 `<*>`，系统摒弃了所有虚假的硬编码猜词推断（如 `id_{rand}`, `val_{rand}`），引入大模型语义推理与持久化函数钩子机制：

1. **规则复用与定制代码双轨路由 (Dual-Track Synthesis)**：
   - **公共规则钩子复用 (`hook_id`)**：对于 IP、UUID、端口、会话 ID、时间戳、文件路径等标准实体，大模型直接复用内置的高性能 Python 规则，执行开销极低。
   - **领域特定定制代码 (`code`)**：对于特定枚举值、复杂协议头、状态机变更等领域特有槽位，大模型编写独立的 Python `def generate() -> str:` 代码段，由系统在沙箱中动态隔离编译执行。
2. **64k Token 动态分块批量模式与单条模式**：
   - **单个模式 (`--mode single`)**：适合单条调优、查看逐条 Prompt 细节。
   - **批量合并模式 (`--batch` / `--mode batch`)**：将未收录的模板按保守 Token 估算动态打包，单个 Prompt 聚合多个模板（上限 64k tokens），大幅减少 HTTP 往返与排队延迟。
3. **DeepSeek 极速与确定性协议调优**：
   - 针对 DeepSeek 系列模型默认开启思维链导致输出延时与格式波动的问题，系统统一注入 `"thinking": {"type": "disabled"}`、`"temperature": 0` 以及 `"response_format": {"type": "json_object"}`，彻底消除思考链文本干扰，单批次请求响应速度稳定在 **2~5 秒**。
4. **两套独立基准生成流水线**：
   - **正态分布长尾仿真流水线 (`run_normal_distribution.py`)**：根据必填参数 `--n_templates` 和 `--n_generated`，按离散高斯正态分布 $\mathcal{N}(\mu, \sigma^2)$ 分配各模板生成行数，高度还原真实生产运维日志中“少数核心模板高频涌现、多数长尾模板偶发出现”的分布特征。
   - **意图驱动流水线 (`run_pipeline.py`)**：根据自然语言场景（如“分布式选举与会话管理”）智能召回，并按生产运维工作负载比例（70% 稳态正常 / 15% 预警 / 15% 异常）进行多源均衡组装。
5. **闭环 Drain 标杆评测与学术指标体系**：
   - 内置 Drain 固定深度树解析器执行流式评测，一键输出学术界公认指标：**GA (Group Accuracy)**、**PA (Parsing Accuracy)**、**Cluster Precision**、**Cluster Recall** 与 **FGA (F1 of Group Accuracy)**。

---

## 三、 核心支柱三：高保真长尾仿真与 100% 自洽真值对齐

基准数据集的真实性不仅取决于参数是否合理，更取决于日志形态与模板还原的数学准确性：

```
+-----------------------------------------------------------------------------------+
|                            基准数据自洽性对齐保障流程                              |
+-----------------------------------------------------------------------------------+
  Oracle 模板:   "Creating socket connection to <*> from <*>"
                        |                       |
                  Slot 0 (Hook)           Slot 1 (Hook)
                  -> "192.168.1.10:2181"  -> "10.0.0.5:54321"
                        |                       |
  Content 生成:  "Creating socket connection to 192.168.1.10:2181 from 10.0.0.5:54321"
  Span 记录:     [Span 0: 30..49], [Span 1: 55..69]
                        |
  自洽逆向检验:  从右向左逆向将 [Span 1] 与 [Span 0] 严格替换为 <*>
  还原结果:      "Creating socket connection to <*> from <*>"
  比对判定:      restored == event_template ? (100% Exact Oracle Match)
+-----------------------------------------------------------------------------------+
```

1. **精确字符 Span 逆向替换自洽验证 (Exact Oracle Match)**：
   - 在将参数填充进 `<*>` 占位符生成 `Content` 时，对每一个参数在字符串中的精确起止偏移 `[start, end)` 进行全量记录；
   - 导出前执行数学逆向校验：按索引**从右向左逆序**用 `<*>` 替换对应 Span 区间，若还原结果与权威 Oracle 模板存在任何单个字符差异即判定失败，彻底杜绝变量偏移偏差与模板漂移。
2. **离散正态分布与零和余数平衡算法 (Zero-Sum Residue Balancing)**：
   - 用户指定总行数 $G$ 与模板数 $T$ 后，单模板期望均值 $\mu = G / T$；
   - 基于离散高斯分布采样行数，强制截断保底每模板至少 1 行（$\ge 1$）；
   - 引入零和余数平衡修正器：动态计算采样离散总和与目标总行数的差值 $\Delta = G - \sum c_i$，通过受控随机增减微调，**严格保证全量生成总行数不多不少精确等于指定行数**。
3. **多开源系统原生日志 Header 动态形态映射 (Header Morphing)**：
   - 告别千篇一律的伪造日志格式，系统根据模板来源仓库（`entry.repo`）自动切换真实 Header 结构：
     - **ZooKeeper (Log4j)**：`2026-10-02 10:15:32,451 [myid:1] - INFO [main:ZooKeeperServer@182] - Content`
     - **Kafka (Log4j)**：`[2026-10-02 10:15:32,451] INFO [main] (KafkaServer:182) - Content`
     - **Kubernetes (klog)**：`I1002 10:15:32.451 1234 component.go:182] Content`（标准 klog 缩写时间戳与 PID 映射）
     - **MinIO (Console/Logger)**：`2026-10-02 10:15:32 [INFO] (component:182) Content`
   - 时间戳以 10~500 毫秒步长递增仿真，高度复刻真实生产日志的时间流。

---

## 四、 架构精妙设计与工程细节

为了让代码具备极高可读性、高扩展性与工业级鲁棒性，系统沉淀了诸多设计模式与底层优化：

| 架构设计要点 | 所在模块 / 机制 | 设计目的与业务价值 |
| :--- | :--- | :--- |
| **面向对象提取器协议与注册表** | `BaseLogExtractor`<br>`ExtractorRegistry` | 采用模板方法模式与注册表模式。提取入口对具体语言零硬编码，新增语言只需继承基类并加装饰器即可自动被调度。 |
| **保守 Token 估算与动态装箱** | `LLMParamSynthesizer`<br>`estimate_tokens` | 按代码/技术字符安全上限 `len(text) // 3 + 1` 估算，自适应装箱控制单批次不超过 64k Tokens，兼顾吞吐量与防超限。 |
| **批次失败平滑单条降级兜底** | `LLMParamSynthesizer`<br>`get_or_create_hooks_batch` | 批次大模型请求若遇网络中断或格式异常，在自动重试耗尽后**无缝平滑降级为单条逐个请求**，确保基准生成流水线绝不崩溃。 |
| **多级容错 JSON 自愈解析器** | `_extract_json_array`<br>`_try_parse_json` | 剥离 `<think>` 标签、提取 ```json 代码块、最外层括号切片、支持未转义换行 (`strict=False`)、外层键解包 (`hooks`, `items`, `slots`) 与 `ast.literal_eval` 降级。 |
| **指数退避带上下文纠错重试** | `_call_llm_for_hooks`<br>`_call_llm_for_hooks_batch` | 请求失败时捕获异常原因，重试时将上轮错误反馈注入 Prompt，大模型能感知前一次失败原因从而精准自我纠错。 |
| **生产发布级数据库版本管理** | `Alembic` + `SQLAlchemy`<br>`KnowledgeBaseDB._init_db` | 引入工业级 Alembic 管理 SQLite 数据库生命周期。开启动态连接串绑定、SQLite 批量迁移与自动升级检查，消除表结构升级事故。 |
| **分层配置隔离体系** | `config.yml`<br>`src/config.py` | 敏感凭据（API_KEY 等）严格留在 `.env`，所有超参（Token 限制、温度、超时、树深等）集中在 `config.yml`，支持点分语法查询。 |
| **生产运维工作负载比例均衡** | `LogRetriever`<br>`_balance_workload` | 真实重现生产运维特征：70% 稳态正常 (INFO/DEBUG/TRACE)、15% 预警 (WARN)、15% 故障异常 (ERROR)，避免评测集被单一级别主导。 |

---

## 五、 扩展开发指南 (Extensibility Guide)

### 5.1 源码日志提取器扩展规范 (BaseLogExtractor)

系统采用面向对象的**协议基类 (Base Class Protocol)** 与 **注册表模式 (Registry Pattern)**，完全实现开闭原则（Open-Closed Principle）。

```
                   BaseLogExtractor (抽象基类)
                 /                  \
   JavaLogExtractor                  GoLogExtractor       [新增提取器: 如 PythonLogExtractor]
        |                                 |                             |
        +---------------------------------+-----------------------------+
                                          |
                              ExtractorRegistry (自动注册中心)
                                          |
                         run_extract.py (自动探测 & 即插即用调度)
```

#### 快速新增一个语言提取器
以新增 **Python 语言日志提取器** 为例，只需继承 `BaseLogExtractor` 并标注 `@ExtractorRegistry.register`：

```python
# src/extractor/python_extractor.py
import ast
from typing import List
from src.models import LogEntry
from src.extractor.base import BaseLogExtractor
from src.extractor.registry import ExtractorRegistry

@ExtractorRegistry.register
class PythonLogExtractor(BaseLogExtractor):
    """
    针对 Python logging / loguru 框架的源码日志提取器
    """
    language = "python"
    supported_extensions = {".py"}

    def is_target_file(self, filename: str) -> bool:
        """可在此处过滤测试文件或构建脚本"""
        return filename.endswith(".py") and not filename.startswith("test_")

    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """
        核心方法：解析源码文本，返回 LogEntry 列表
        基类 BaseLogExtractor 会自动处理文件定位、异常捕获和统计汇总！
        """
        entries = []
        try:
            tree = ast.parse(code)
        except Exception:
            return entries

        # 在此处进行 AST 遍历或正则匹配，提取模板、参数与函数上下文
        # 组装 LogEntry 并追加至 entries:
        # entry = LogEntry(
        #     log_id=f"{self.repo_name}_{class_name}_L{line_no}",
        #     repo=self.repo_name,
        #     file_path=rel_path,
        #     class_name=class_name,
        #     method_name=func_name,
        #     line_number=line_no,
        #     log_level="INFO",
        #     logger_name="logging",
        #     template="User <*> logged in from <*> ",
        #     param_count=2,
        #     parameters=["user_id", "ip_addr"],
        #     code_context=func_code_snippet,
        #     docstring=docstring,
        #     domain_tags=["security", "auth"]
        # )
        return entries
```

在 [`src/extractor/__init__.py`](../src/extractor/__init__.py) 中引入该类后：
- `ExtractorRegistry` 会自动发现 `.py` 后缀；
- 执行 `python run_extract.py --repo your_python_repo` 时，系统将**全自动识别并分发该提取器**，无需在提取主逻辑中编写任何 `if/else`！

#### 公共多语言解析工具库 (`src/extractor/common.py`)

`common.py` 为所有具体语言提取器提供共享的底层解析能力，新增提取器时可直接复用，避免各自重复造轮子：

| 能力 | 函数 / 类 | 说明 |
|---|---|---|
| 字符串/注释掩码 | `blank_strings_and_comments(code, language)` | 将字符串字面量与注释整体空白化（`1:1` 对齐原文偏移）。搜索在掩码上做正则（杜绝注释/字符串伪日志调用），需要真实字面量时用同偏移回读原文 |
| 实参拆分 | `split_args(args_str)` | 引号/括号/插值孔直感知的顶层逗号拆分 |
| 括号配对 | `find_matching_paren(text, open_pos)` | 字符串感知的括号闭合定位 |
| printf 模板化 | `c_printf_to_template_and_params(fmt, args)` | `%s/%d/%zu/%.*s/%m/%%` 等动词严转义为 `<*>`，并按 C 调用约定折叠 `*` 宽度/精度实参，保证槽位与实参严格对齐 |
| {} 模板化 | `rust_format_to_template(fmt)` | Rust `{}/{:.2}/{0}/{name}` 格式位转为 `<*>` |
| 字面量解析 | `parse_c_string` / `parse_js_string` / `parse_template_literal` / `parse_csharp_interpolated` | 依次支持 C 字面量、TS 单引号串、模板串 `${expr}`、C# 插值串 `{expr:format}` |
| 作用域扫描 | `ScopeScanner(language).scan(masked)` + `locate_scope(scopes, line)` | 基于花括号配对定位日志所属 `class/struct`、函数/方法（含 `Class::method` 限定名拆分） |
| 函数级上下文 | `get_expanded_context(lines, line, scope, max_tokens)` / `extract_preceding_comments(...)` | 5000 Token 预算内的完整函数窗口与前置 GoDoc/JavaDoc 注释 |
| 领域标签 | `infer_domain_tags(file_path, class_name, template)` | 基于关键词列自动化推断 domain_tags |
| 条目 ID | `make_log_id(repo, class_name, line_no, idx, rel_path)` | 跨文件唯一且确定性的主键（附加相对路径消歧，重复抽取幂等覆盖） |

```python
# 在提取器的 extract_from_code 中使用示例
from src.extractor.common import (
    blank_strings_and_comments, ScopeScanner, locate_scope,
    get_expanded_context, make_log_id,
)

masked = blank_strings_and_comments(code, "cpp")          # 搜索用
scopes = ScopeScanner("cpp").scan(masked)
rel_path = os.path.relpath(file_path, self.repo_path)
log_id = make_log_id(self.repo_name, class_name, line_no, idx, rel_path)
```

---

### 5.2 常用规则 Hook 配置规范 (rule_hooks)

公共规则钩子位于 `src/generator/rule_hooks/` 目录下，每个文件代表一个独立的实体生成规则。

#### 编写规范：
每个规则文件必须在文件头部提供固定格式的文档注释：
```python
# src/generator/rule_hooks/custom_token.py
"""
HOOK_ID: custom_token
DESCRIPTION: 生成合法的分布式系统临时授权 Token 字符串，例如 'auth_tok_8f9a2b'
"""
import random
import string

def generate() -> str:
    rand_suffix = "".join(random.choices(string.hexdigits.lower()[:16], k=6))
    return f"auth_tok_{rand_suffix}"
```

#### 自动化热注入机制：
- **热扫描**：系统启动时，`RuleHookManager` 自动扫描该目录，解析每个规则的 `HOOK_ID` 与 `DESCRIPTION`；
- **提示词目录自动生成**：生成大模型 Prompt 时，该目录所有可用 Hook 及其说明会自动渲染至 Prompt 中，强力指引大模型优先复用，杜绝重复造轮子。

---

### 5.3 智能参数推断与 0 API 开销缓存跳过原理

为了在大规模生成与多次基准评测中消除高昂的网络开销与模型费用，系统设计了**多层分级缓存跳过机制**：

```
                    待生成日志条目 (LogEntry)
                               |
                   [第 1 层: log_id 精确查库]
                               |
                      命中？ ----是----> [直接反序列化钩子] ----+
                               |                               |
                              否                               |
                               |                               |
                 [第 2 层: 模板级规范跨条目复用]                 |
                               |                               |
                      命中？ ----是----> [直接复用钩子定义] ----+
                               |                               |
                              否                               |
                               |                               |
                 [第 3 层: 触发 LLM 推理生成]                   |
                               |                               |
                       (写入 SQLite slot_hooks)                |
                               |                               |
                               +-------------------------------+
                                               |
                                     [执行 generate() 函数]
                                               |
                                     [产出真实金标数据]
```

#### 原理解析：
1. **第一层：`log_id` 物理绑定命中**
   每个日志条目在入库时拥有全局唯一 `log_id`（如 `kubernetes_main_L182_1`）。当针对该条目生成基准时，优先按 `log_id` 查询 SQLite `slot_hooks` 表。若已持久化，直接加载执行，**模型 API 调用次数 = 0**。
2. **第二层：全局模板（Canonical Template）跨语句泛化复用**
   大型分布式系统在多个模块常调用相同形式的通用日志模板（例如 `Failed to connect to host <*>`）。即使 `log_id` 不同，只要底层 `template` 一致且槽位数齐全，系统自动泛化命中，**模型 API 调用次数 = 0**。
3. **第三层：大模型按需单次学习与永久持久化**
   仅当该模板全库首次遭遇时，系统才会组织代码上下文发起大模型批量/单条请求，将推断出的规则规范连同所属开源项目（`repo`）原子写入 SQLite `slot_hooks` 表。
4. **自增益累积效应**：
   随着基准生成的推进，知识库中持久化规则越来越多（目前已积累 379+ 个），全库命中率快速收敛至 100%，系统完全蜕变为**零网络延迟、零大模型成本的纯离线极速运行模式**（生成上万行日志仅需毫秒级）。

---

### 5.4 数据库版本化演进与 Alembic 迁移管理规范

为了让系统达到生产发布级工程质量，项目引入了官方标准的数据库版本迁移框架 **Alembic**（基于 SQLAlchemy）。

#### 1. 核心架构与动态集成
- **单一可信配置源**：`alembic/env.py` 动态加载 `src/config.py` 中的 `storage.db_path`，自动桥接 `config.yml`，绝不硬编码 SQLite 连接串；
- **SQLite 批处理迁移支持**：开启 `render_as_batch=True`，彻底解决 SQLite 原生不支持复杂 `ALTER TABLE`（如修改列类型、删除主键约束）的痛点，支持无损重构；
- **启动自动升级检查**：在 `KnowledgeBaseDB._init_db()` 中无缝嵌入了 Alembic 编程式自动迁移生命周期，每次应用启动时自动检测并升级到 `head` 版本；
- **全版本历史溯源**：在数据库内通过 `alembic_version` 表严格记录当前 Schema 版本号，杜绝多开发者协同与多环境部署时的表结构冲突。

#### 2. 当前基线版本 (Baseline Migration)
- 当前基线版本为 `e67b195d0912 (initial_schema)`，完整固化了：
  - 核心主表 `log_entries` 及关系索引 (`idx_log_repo`, `idx_log_level`, `idx_log_params`)；
  - 槽位持久化表 `slot_hooks`（含 `repo` 来源标识列与双向索引）；
  - FTS5 全文检索引擎虚表 `log_entries_fts`。

---

### 5.4 数据库版本化演进与 Alembic 迁移管理规范

为了让系统达到生产发布级工程质量，项目引入了官方标准的数据库版本迁移框架 **Alembic**（基于 SQLAlchemy）。

#### 1. 核心架构与动态集成
- **单一可信配置源**： 动态加载  中的 ，自动桥接 ，绝不硬编码 SQLite 连接串；
- **SQLite 批处理迁移支持**：开启 ，彻底解决 SQLite 原生不支持复杂 （如修改列类型、删除主键约束）的痛点，支持无损重构；
- **启动自动升级检查**：在  中无缝嵌入了 Alembic 编程式自动迁移生命周期，每次应用启动时自动检测并升级到  版本；
- **全版本历史溯源**：在数据库内通过  表严格记录当前 Schema 版本号，杜绝多开发者协同与多环境部署时的表结构冲突。

#### 2. 当前基线版本 (Baseline Migration)
- 当前基线版本为 ，完整固化了：
  - 核心主表  及关系索引 (, , )；
  - 槽位持久化表 （含  来源标识列与双向索引）；
  - FTS5 全文检索引擎虚表 。

---

## 六、 全局配置规范 (config.yml 与 .env)

系统贯彻**敏感信息与常规配置分离**原则：
- **`.env`**（已加入 `.gitignore`）：仅保存大模型 API Key 等安全敏感凭据；
- **`config.yml`**：统一声明非敏感超参、Token 预算、算法阈值与存储路径。

```yaml
# 大模型参数合成引擎配置
llm:
  temperature: 0                    # 解码温度 (设为 0，启用确定性输出)
  timeout_seconds: 45               # 请求超时时间 (秒)
  max_retries: 3                    # 失败自动重试最大次数
  single_max_tokens: 2048           # 单条模式生成 Token 上限
  batch_max_tokens: 4096            # 批量合并模式生成 Token 上限
  batch_prompt_token_limit: 64000   # 批量打包单个 Prompt Token 预算上限 (64k)
  thinking:
    type: "disabled"                # 禁用思维链/思考模式
  response_format:
    type: "json_object"             # 约束为合法 JSON 对象
  prompt_templates:
    single: "templates/param_synthesis_prompt.md"
    batch: "templates/param_synthesis_batch_prompt.md"

# 数据与知识库持久化存储配置
storage:
  db_path: "data/knowledge_base.db"
  jsonl_path: "data/knowledge_base.jsonl"
  output_dir: "output"
  prompt_dir: "prompt"

# 源码日志提取器配置 (Java/Go/Python/C/C++/C#/TS/Rust)
extractor:
  max_context_tokens: 5000          # 提取方法函数体上下文的最大 Token 预算
  skip_dirs:
    - "vendor"
    - "third_party"
    - ".github"
    - "build"
    - "target"
    - ".git"
    - "node_modules"
    - "deps"
    - "extern"

# 基准评测集生成引擎配置
benchmark:
  default_count: 50                 # 默认生成条数
  normal_distribution:
    sigma_ratio: 0.3                # 正态分布离散标准差系数 (sigma = mu * sigma_ratio)
  workload_balance:
    info_ratio: 0.70                # 稳态正常日志 (INFO, DEBUG, TRACE)
    warn_ratio: 0.15                # 告警预警日志 (WARN)
    error_ratio: 0.15               # 异常故障日志 (ERROR)

# 标杆解析器评测配置 (Baseline Evaluator)
evaluator:
  drain:
    depth: 4                        # 固定树深 (Depth)
    similarity_threshold: 0.5       # 模板相似度阈值 (Similarity Threshold)
```

---

## 七、 快速开始与使用指南 (CLI Usage)

### 7.1 源代码日志挖掘与知识库构建
```bash
# 自动探测并提取单个仓库 (支持 zookeeper, kafka, minio, kubernetes 等)
/opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo minio

# 全量提取 repos 目录下的所有开源仓库并导出全量 JSONL
/opt/miniconda3/envs/torchdl/bin/python run_extract.py --all
```

#### 仓库克隆与版本号登记 (scripts/clone_repo.sh)
所有外部仓库统一经该脚本克隆，克隆时自动采集 commit / tag / branch 并写入 `repos/REGISTRY.tsv`；抽取时同步登记到数据库 `repo_versions` 表，保证每批日志都可追溯到具体源码版本，避免后续维护时新旧版本数据混杂。

```bash
# 克隆并登记版本号 (--depth 1 浅克隆，克隆后剥离 .git 以节省磁盘)
bash scripts/clone_repo.sh postgresql https://github.com/postgres/postgres

# 查看已登记的版本信息
sqlite3 -header -column data/knowledge_base.db "SELECT * FROM repo_versions;"
```

#### 分软件统计 SQL 维护脚本 (scripts/sql/)
面向知识库运营的只读查询集，覆盖模板规模、槽位分布、钩子覆盖率与数据体检：

| 脚本 | 用途 |
| :--- | :--- |
| `01_repo_overview.sql` | 分软件总览：模板总数/唯一模板数/槽位数/0 槽数/已钩子/待钩子/覆盖率 |
| `02_repo_slot_hook_detail.sql` | 分软件 × 槽位数 的钩子覆盖明细，定位哪些槽位数未覆盖 |
| `03_repo_hook_quality.sql` | 钩子质量审计：槽位错位、悬空钩子、0 槽挂钩、空钩子、钩子类型分布 |
| `04_pending_templates.sql` | 待补钩子清单（预估 LLM 请求量），配合 `--unset` 抽样 |
| `05_maintenance_queries.sql` | 日常维护：版本追溯、重复模板检测、log_id 冲突、脏模板定位 |

```bash
# 全部脚本均以只读查询组成，可直接投喂 sqlite3 CLI
sqlite3 -header -column data/knowledge_base.db < scripts/sql/01_repo_overview.sql
sqlite3 -header -column data/knowledge_base.db < scripts/sql/04_pending_templates.sql
```

#### 脏模板清理脚本 (scripts/clean_dirty_templates.py)
提取器缺陷（如 Java 字符串拼接分支漏做 `{} → <*>` 归一）会在库中沉淀"占位符未通配化"的脏模板，破坏"槽位数以模板实际 `<*>` 为准"的生成契约。该脚本用于预检与清理：

```bash
# 1) 预检 (默认 dry-run，只打印统计与样本，不动数据库)
/opt/miniconda3/envs/torchdl/bin/python scripts/clean_dirty_templates.py

# 2) 正式清理 (执行前自动整库备份至 data/backups/)
/opt/miniconda3/envs/torchdl/bin/python scripts/clean_dirty_templates.py --apply

# 3) 仅清理指定仓库
/opt/miniconda3/envs/torchdl/bin/python scripts/clean_dirty_templates.py --repo kafka --apply

# 4) 连同低置信残片一并清理 (ASCII-art / 无可读字符残片)
/opt/miniconda3/envs/torchdl/bin/python scripts/clean_dirty_templates.py --apply --include-low-confidence
```

识别规则分两档：高置信（`{}`、`%s`、`{0}`、`${}` 等未归一占位符，默认清理）与低置信（无可读字符残片，需显式开启）。清理时同步删除对应 `slot_hooks`，使模板回归"槽位未覆盖"状态，等待重新抽取或大模型填充。

### 7.2 正态分布模板与行数长尾仿真流水线
```bash
# 常用基准生成: 随机抽选 15 个模板，按正态分布生成 60 行日志，启用 64k 批量模式并执行 Drain 评测
/opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 15 --n_generated 60 --batch --eval

# 纯离线极速模式: 仅复用数据库中已积累的持久化钩子 (0 大模型开销，毫秒级响应)
/opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --n_templates 8 --n_generated 40 --no_llm --eval

# 指定单一仓库进行正态分布生成 (默认在全库所有开源项目中多源混合抽样)
/opt/miniconda3/envs/torchdl/bin/python run_normal_distribution.py --repo kafka --n_templates 10 --n_generated 50 --batch --eval
```

  - [7.4 数据库版本管理与迁移 (Alembic CLI)](#74-数据库版本管理与迁移-alembic-cli)

### 7.3 自然语言意图驱动生成流水线
```bash
# 基于自然语言场景意图从全库检索并组装金标评测集
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "分布式选举与会话管理" --count 50 --batch --eval

# 开启 Prompt 详细留档 (保存至 prompt/run-intent-{timestamp}/ 目录供复盘)
/opt/miniconda3/envs/torchdl/bin/python run_pipeline.py --query "ZNode权限与配额管理" --count 30 --batch --show-prompt --eval
```

### 7.4 数据库版本管理与迁移 (Alembic CLI)
```bash
# 查看当前数据库所在的迁移版本
/opt/miniconda3/envs/torchdl/bin/python -m alembic current

# 查看数据库版本演变全量历史
/opt/miniconda3/envs/torchdl/bin/python -m alembic history

# 升级数据库至最新版本 (自动执行所有未执行的 upgrade 脚本)
/opt/miniconda3/envs/torchdl/bin/python -m alembic upgrade head

# 创建新的数据库迁移版本 (当修改表结构、增加字段或新建索引时)
/opt/miniconda3/envs/torchdl/bin/python -m alembic revision -m "add_new_feature_table"
```

---


### 7.4 数据库版本管理与迁移 (Alembic CLI)
e67b195d0912 (head)
<base> -> e67b195d0912 (head), initial_schema
Generating /Users/santa_antilles/Desktop/LogParseBenchmark/alembic/versions/8fc64565b6ba_add_new_feature_table.py ...  done

---

## 八、 交付物产出清单

每次基准生成均会在 `output/` 目录下导出以下标准交付物：

| 文件名称 | 格式规范 | 内容与用途说明 |
| :--- | :--- | :--- |
| **`<dataset>_structured.csv`** | LogHub 标准结构化 CSV | 包含 `LineId`, `Date`, `Time`, `Level`, `Component`, `Content`, `EventId`, `EventTemplate`, `ParameterList`，可直接用于学术界主流解析器评测 |
| **`<dataset>.log`** | 纯文本原始日志 | 贴合开源系统原生 Header 规范渲染的完整无标注原始输入日志行 |
| **`<dataset>_detail.json`** | 细粒度 Span 实体 JSON | 记录每个日志变量在 Content 中的精确字符起止区间 `[start, end)`、变量真实值与绑定的 Hook 类型 |
| **`data/knowledge_base.db`** | SQLite 关系数据库 | 持久化存储主表 `log_entries`、全文索引虚表 `log_entries_fts` 及项目级持久化槽位规则表 `slot_hooks`，受 `Alembic` 版本控制 |
| **`data/knowledge_base.jsonl`** | JSON Lines | 全库 29,982 条日志原型及其 5000 Token 代码上下文的离线备份导出 |
