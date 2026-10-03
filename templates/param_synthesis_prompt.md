# Parameter Slot Hook Synthesis Prompt Template

You are a distributed systems and software logging expert.
Given the following logging statement, enclosing method context, and code information from repository '{repo}', your task is to analyze the source code and define a reusable, dynamic **Parameter Slot Hook** for each of the {param_count} `<*>` slots.

---

## 1. Logging Metadata & Location
- **Repository**: {repo}
- **Source Location**: {class_name}.{method_name}() (Line {line_number})
- **Log Level**: {log_level}
- **Oracle Template**: `{template}`
- **Extracted Argument Expressions**: `{parameters}`
- **Documentation / Preceding Comments**:
{docstring}

---

## 2. Enclosing Method & Source Code Context
```{language}
{code_context}
```

---

## 3. 已有公共规则钩子库 (Available Rule Hook Catalog)
系统已内置以下常用参数生成规则。在提示词构建时由程序自动扫描规则库生成：

{available_rule_hooks}

---

## 4. 槽位钩子决策指引 (Hook Selection & Generation Directives)

对于模板中的每个 `<*>` 槽位，你拥有两种提供方式：

### 选项 A: 优先复用已有规则钩子 (`hook_id`) —— **强力推荐**
如果槽位能够使用上述“已有公共规则钩子库”中的某种规则生成（如 IP 地址、MAC 地址、UUID、端口号、会话 Session ID、事务 Zxid、ZNode 路径、文件路径、布尔值、耗时等），**必须直接选择对应的 `hook_id`**！不必也不要重新编写冗余的 Python 代码。

### 选项 B: 编写自定义 Python 生成代码 (`code`)
当且仅当现有规则库无法满足该槽位时（例如系统特有的状态枚举、特定类的对象字符串表达、特定鉴权表达式格式如 CIDR IP 范围、特定结构体参数等），请为该槽位编写一段独立合法的 Python 代码：
1. 代码中**必须定义 `def generate() -> str:` 函数**；
2. 函数必须动态返回符合真实生产环境语义的随机实体字符串；
3. 可以使用 `import random`、`import uuid`、`import time` 等 Python 标准库以实现每次调用产出高随机性、真实可信的数据；
4. **绝对禁止**生成类似 `id_123`, `val_456`, `foo_789` 等虚假占位字符串！

---

## 5. 输出规范 (Output Specification)
请直接输出一个合法的 JSON 数组，包含恰好 **{param_count}** 个对象，按 `slot_index` 递增排列 (0 到 {param_count_minus_one})：

```json
[
  {
    "slot_index": 0,
    "type": "hook_id",
    "hook_id": "session_id"
  },
  {
    "slot_index": 1,
    "type": "code",
    "code": "import random\ndef generate() -> str:\n    return random.choice(['192.168.1.0/24', '10.0.0.1/32'])"
  }
]
```

**重要约束**：
- 仅输出纯 JSON 数组，严禁包含任何前缀文字、后缀解释或 Markdown 格式包裹（如 ```json ）。
- 确保 JSON 格式合法无误，字符串中的反斜杠与换行符已正确转义。
