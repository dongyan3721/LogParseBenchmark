# Batch Parameter Slot Hook Synthesis Prompt Template

You are an expert distributed systems logging analyst and code generator.
Given the following batch of {item_count} logging statements and their code contexts from repository '{repo}', your task is to analyze the source code and define a reusable, dynamic **Parameter Slot Hook** for each `<*>` slot in each template.

---

## 1. Available rule hooks

{available_rule_hooks}

## 2. Choose a hook for each slot

Use a listed `hook_id` whenever it can generate values in the format required by the source expression. The catalog includes rules for network addresses, paths, identifiers, booleans and durations.

Only supply custom Python `code` when no listed rule fits, for example for a project-specific state enumeration, a CIDR range or the string representation of a structure. Define a standalone `def generate() -> str:` function. Each call must sample a plausible value in the format the logging statement would emit. You may use standard library modules such as `random`, `uuid` and `time`. Do not return dummy values such as `id_123`, `val_456` and `foo_789`.

## 3. Logging statements ({item_count} items)

{batch_items_section}

## 4. Output format

Return a JSON array of exactly **{item_count}** objects, one per input item. Copy each input `item_id` exactly. Its `hooks` array must contain one entry per `<*>` slot in template order.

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

Return only the JSON array, without commentary or Markdown fences. Escape backslashes and newlines inside JSON strings.
