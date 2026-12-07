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

## 3. Available rule hooks

{available_rule_hooks}

## 4. Choose a hook for each slot

Use a listed `hook_id` whenever it can generate values in the format required by the source expression. The catalog includes rules for network addresses, paths, identifiers, booleans and durations.

Only supply custom Python `code` when no listed rule fits, for example for a project-specific state enumeration, a CIDR range or the string representation of a structure. Define a standalone `def generate() -> str:` function. Each call must sample a plausible value in the format the logging statement would emit. You may use standard library modules such as `random`, `uuid` and `time`. Do not return dummy values such as `id_123`, `val_456` and `foo_789`.

## 5. Output format

Return a JSON array of exactly **{param_count}** objects, in ascending `slot_index` order from 0 to {param_count_minus_one}.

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

Return only the JSON array, without commentary or Markdown fences. Escape backslashes and newlines inside JSON strings.
