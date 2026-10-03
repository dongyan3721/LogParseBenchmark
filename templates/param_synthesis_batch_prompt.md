# Batch Parameter Slot Hook Synthesis Prompt Template

You are an expert distributed systems logging analyst and code generator.
Given the following batch of {item_count} logging statements and their code contexts from repository '{repo}', your task is to analyze the source code and define a reusable, dynamic **Parameter Slot Hook** for each `<*>` slot in each template.

---

## 1. 已有公共规则钩子库 (Available Rule Hook Catalog)
系统已内置以下常用参数生成规则。在提示词构建时由程序自动扫描规则库生成：

{available_rule_hooks}

---

## 2. 槽位钩子决策指引 (Hook Selection & Generation Directives)

对于批次中每个 Item 的每个 `<*>` 槽位，你拥有两种提供方式：

### 选项 A: 优先复用已有规则钩子 (`hook_id`) —— **强力推荐**
如果槽位能够使用上述“已有公共规则钩子库”中的某种规则生成（如 IP 地址、MAC 地址、UUID、端口号、会话 Session ID、事务 Zxid、ZNode 路径、文件路径、布尔值、耗时等），**必须直接选择对应的 `hook_id`**！不必也不要重新编写冗余的 Python 代码。

### 选项 B: 编写自定义 Python 生成代码 (`code`)
当且仅当现有规则库无法满足该槽位时（例如系统特有的状态枚举、特定类的对象字符串表达、特定鉴权表达式格式如 CIDR IP 范围、特定结构体参数等），请为该槽位编写一段独立合法的 Python 代码：
1. 代码中**必须定义 `def generate() -> str:` 函数**；
2. 函数必须动态返回符合真实生产环境语义的随机实体字符串；
3. 可以使用 `import random`、`import uuid`、`import time` 等 Python 标准库以实现每次调用产出高随机性、真实可信的数据；
4. **绝对禁止**生成类似 `id_123`, `val_456`, `foo_789` 等虚假占位字符串！

---

## 3. 待分析的日志模板批次 (Batch Items to Analyze - Total {item_count} Items)

{batch_items_section}

---

## 4. 输出规范 (Output Specification)
请直接输出一个合法的 JSON 数组，包含恰好 **{item_count}** 个对象，分别对应输入的每一个 Item（包含 `item_id` 与对应的槽位 `hooks` 数组）：

```json
[
  {
    "item_id": "{sample_item_id_1}",
    "hooks": [
      {
        "slot_index": 0,
        "type": "hook_id",
        "hook_id": "session_id"
      }
    ]
  },
  {
    "item_id": "{sample_item_id_2}",
    "hooks": [
      {
        "slot_index": 0,
        "type": "code",
        "code": "import random\ndef generate() -> str:\n    return random.choice(['READ', 'WRITE', 'ADMIN'])"
      }
    ]
  }
]
```

**重要约束**：
- 仅输出纯 JSON 数组，严禁包含任何前缀文字、后缀解释或 Markdown 格式包裹（如 ```json ）。
- 确保输出数组中每个对象的 `item_id` 与输入的 Item ID 一一对应，且内部 `hooks` 的数量与该 Item 的 `<*>` 占位符数量严格一致。
