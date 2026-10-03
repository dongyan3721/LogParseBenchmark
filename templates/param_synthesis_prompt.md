# Parameter Slot Hook Synthesis Prompt Template

You are a distributed systems and software logging expert.
Given the following logging statement, method context, and code information from repository '{repo}', analyze the source code and define a reusable, dynamic **Function Hook** specification for each `<*>` slot so that the system can generate realistic test values repeatedly.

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

## 3. Supported Hook Types & Specifications
Map each of the {param_count} `<*>` slots to the most appropriate generator hook specification:

- `{"slot_index": 0, "hook_type": "ipv4", "params": {}}` -> Generates IPv4 addresses.
- `{"slot_index": 0, "hook_type": "port", "params": {"choices": [3888, 2888, 2181]}}` -> Generates valid port numbers.
- `{"slot_index": 0, "hook_type": "socket_addr", "params": {"port": 2181}}` -> Generates `/IP:Port` socket strings.
- `{"slot_index": 0, "hook_type": "session_id", "params": {}}` -> Generates 64-bit hex session IDs (e.g. 0x10000a23b400001).
- `{"slot_index": 0, "hook_type": "zxid", "params": {}}` -> Generates ZooKeeper transaction IDs (e.g. 0x100000001).
- `{"slot_index": 0, "hook_type": "node_id", "params": {"max_peers": 5}}` -> Generates cluster peer IDs (1, 2, 3).
- `{"slot_index": 0, "hook_type": "znode_path", "params": {"prefix": "/path"}}` -> Generates ZNode hierarchical paths.
- `{"slot_index": 0, "hook_type": "file_path", "params": {"dir": "...", "name": "snapshot"}}` -> Generates snapshot or log file paths.
- `{"slot_index": 0, "hook_type": "object_instance", "params": {"class_name": "Full.Class.Name"}}` -> Generates object references (e.g. `Class@1a2b3c4d`).
- `{"slot_index": 0, "hook_type": "enum_choice", "params": {"choices": ["OptionA", "OptionB"]}}` -> Randomly chooses from discrete state/enum options.
- `{"slot_index": 0, "hook_type": "duration_ms", "params": {"choices": [1000, 3000, 5000]}}` -> Generates timeout or latency in ms.
- `{"slot_index": 0, "hook_type": "boolean", "params": {}}` -> Generates true / false.
- `{"slot_index": 0, "hook_type": "number", "params": {"min": 1, "max": 1024}}` -> Generates counts or buffer sizes.
- `{"slot_index": 0, "hook_type": "exception_message", "params": {"class_name": "java.io.IOException", "message": "Connection refused"}}` -> Generates exception error strings.

---

## 4. Synthesis Output Requirement
1. The template contains EXACTLY **{param_count}** `<*>` placeholder(s).
2. Output a valid JSON array containing EXACTLY **{param_count}** Hook specification objects, one for each `<*>` slot in ascending slot_index (0 to {param_count_minus_one}).
3. Ground each hook deeply in the provided method logic, variable types, and domain conventions.
4. Output ONLY the raw JSON array. Do NOT output any markdown backticks, surrounding text, or explanation.
