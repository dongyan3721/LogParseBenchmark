# Parameter Synthesis Prompt Template

You are a distributed systems and software logging expert.
Given the following logging statement, method context, and code information from repository '{repo}', synthesize realistic runtime parameter values for each `<*>` slot in the log template.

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

## 3. Synthesis Requirements
1. **Slot Count Alignment**: The template contains EXACTLY **{param_count}** `<*>` placeholder(s).
2. **Domain-Realistic Entities**: Generate values that realistically reflect software operational state in {repo} (e.g. valid IP addresses, legitimate ports like 2181/3888, actual ZNode hierarchical paths, 64-bit hex session IDs, zxid transaction counters, configuration keys, or realistic exception stack traces).
3. **Context Grounding**: Deeply ground the synthesized values in the provided method logic, variable types, conditional branches, and preceding comments.
4. **Strict Output Format**: Output ONLY a raw, valid JSON array of strings containing EXACTLY **{param_count}** elements. Do NOT output any markdown backticks, surrounding text, or explanation.

Example Output:
["/zookeeper/config", "1024"]
