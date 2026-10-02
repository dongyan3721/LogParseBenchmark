"""
LLM 语义参数合成器模块 (模板固化与 Prompt 导出增强版)
通过加载 templates/param_synthesis_prompt.md 模板文件构建动态提示词，
调用 .env 配置的 DeepSeek 大模型合成高保真参数，并支持 --show-prompt 导出全量 Prompt 留档。
"""

import os
import json
import re
import requests
from typing import List, Dict, Any, Optional, Tuple
from src.models import LogEntry
from src.generator.param_hooks import SystemParamHooks


class LLMParamSynthesizer:
    """
    负责驱动 LLM 分析代码上下文，为日志模板槽位合成上下文相关的具体参数。
    """

    def __init__(
        self,
        env_path: str = ".env",
        template_path: str = "templates/param_synthesis_prompt.md",
        timeout: int = 30
    ):
        self.timeout = timeout
        self.template_path = template_path
        self.api_key, self.end_point, self.model = self._load_env(env_path)
        self.is_configured = bool(self.api_key and self.end_point and self.model)
        self.prompt_template = self._load_prompt_template(template_path)

        # 记录本次运行中产生的所有 Prompt 详情
        self.recorded_prompts: List[Dict[str, Any]] = []

        if not self.is_configured:
            print("[!] 未检测到完整的大模型 API 配置，合成引擎将自动运行在【纯规则仿真模式】。")
        else:
            print(f"[+] 大模型合成引擎已就绪: 端点={self.end_point}, 模型={self.model}")

    def _load_env(self, env_path: str) -> Tuple[str, str, str]:
        """解析 .env 配置文件"""
        api_key = ""
        end_point = ""
        model = ""
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if k == "API_KEY":
                        api_key = v
                    elif k == "END_POINT":
                        end_point = v
                    elif k == "MODEL":
                        model = v
        return api_key, end_point, model

    def _load_prompt_template(self, template_path: str) -> str:
        """加载固化的 Markdown 提示词模板"""
        if os.path.exists(template_path):
            with open(template_path, "r", encoding="utf-8") as f:
                return f.read()
        print(f"[!] 警告: 未找到提示词模板文件 {template_path}，使用内置默认模板。")
        return """# Prompt Template
Repository: {repo}
Class: {class_name}.{method_name}() (Line {line_number})
Log Level: {log_level}
Template: {template}
Arguments: {parameters}
Context:
```{language}
{code_context}
```
Output a JSON array of {param_count} strings.
"""

    def format_prompt(self, entry: LogEntry) -> str:
        """
        根据 LogEntry 实例填充 Markdown 提示词模板
        """
        # 判断编程语言类型以展示代码高亮
        lang = "java" if entry.file_path.endswith(".java") else ("go" if entry.file_path.endswith(".go") else "text")

        prompt = self.prompt_template.format(
            repo=entry.repo,
            class_name=entry.class_name,
            method_name=entry.method_name,
            line_number=entry.line_number,
            log_level=entry.log_level,
            template=entry.template,
            parameters=json.dumps(entry.parameters, ensure_ascii=False),
            docstring=entry.docstring or "无注释 (No preceding comments)",
            language=lang,
            code_context=entry.code_context or "// No additional code context available",
            param_count=entry.param_count
        )
        return prompt

    def synthesize_parameters(
        self,
        entry: LogEntry,
        use_llm: bool = True,
        record_prompt: bool = True
    ) -> List[Tuple[str, str]]:
        """
        为给定的 LogEntry 中的所有 <*> 占位符生成对应的值和类型标签。
        返回格式: [(参数值1, 类型1), (参数值2, 类型2), ...]
        """
        if entry.param_count <= 0:
            return []

        # 格式化生成 Markdown Prompt
        prompt_text = self.format_prompt(entry)

        llm_success = False
        llm_values: Optional[List[str]] = None

        # 优先使用大模型进行上下文理解与语义合成
        if use_llm and self.is_configured:
            try:
                llm_values = self._call_llm_for_params(prompt_text, entry.param_count)
                if llm_values and len(llm_values) == entry.param_count:
                    print(f"  [LLM 语义合成成功] {entry.template} -> {llm_values}")
                    llm_success = True
                elif llm_values:
                    print(f"  [LLM 数量不符] 预期 {entry.param_count} 个，实际返回 {len(llm_values)} 个，启动规则降级。")
            except Exception as e:
                print(f"  [LLM 请求异常] {e}，启动规则降级。")

        # 记录本次 prompt 及生成结果
        if record_prompt:
            self.recorded_prompts.append({
                "log_id": entry.log_id,
                "class_name": entry.class_name,
                "method_name": entry.method_name,
                "line_number": entry.line_number,
                "template": entry.template,
                "param_count": entry.param_count,
                "prompt_text": prompt_text,
                "llm_used": use_llm and self.is_configured,
                "llm_success": llm_success,
                "generated_values": llm_values
            })

        if llm_success and llm_values:
            return [(val, "LLM_SYNTHESIZED") for val in llm_values]

        # 降级逻辑：利用 SystemParamHooks 根据参数名与上下文推断
        fallback_params = []
        for i in range(entry.param_count):
            var_name = entry.parameters[i] if i < len(entry.parameters) else f"param_{i}"
            val, tag = SystemParamHooks.infer_and_generate(var_name, entry.code_context)
            fallback_params.append((str(val), tag))
        return fallback_params

    def _call_llm_for_params(self, prompt_text: str, expected_count: int) -> Optional[List[str]]:
        """向大模型发起提示请求，抽取或合成具体参数"""
        url = f"{self.end_point.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "You are a software systems parameter generator. Always respond with a raw JSON array of strings."},
                {"role": "user", "content": prompt_text}
            ],
            "temperature": 0.2,
            "max_tokens": 2048
        }

        resp = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
        if resp.status_code == 200:
            data = resp.json()["choices"][0]["message"]
            content = data.get("content") or ""
            if not content.strip() and "reasoning_content" in data:
                content = data["reasoning_content"]

            content = content.strip()
            # 1. 尝试直接解析
            try:
                parsed = json.loads(content)
                if isinstance(parsed, list):
                    return [str(item) for item in parsed]
            except Exception:
                pass

            # 2. 尝试从 markdown 代码块中提取
            code_block = re.search(r'```(?:json)?\s*(\[.*?\])\s*```', content, re.DOTALL)
            if code_block:
                try:
                    parsed = json.loads(code_block.group(1))
                    if isinstance(parsed, list):
                        return [str(item) for item in parsed]
                except Exception:
                    pass

            # 3. 寻找首尾中括号截取
            start_idx = content.find('[')
            end_idx = content.rfind(']')
            if start_idx != -1 and end_idx > start_idx:
                raw_json = content[start_idx:end_idx + 1]
                try:
                    parsed = json.loads(raw_json)
                    if isinstance(parsed, list):
                        return [str(item) for item in parsed]
                except Exception:
                    import ast
                    try:
                        parsed = ast.literal_eval(raw_json)
                        if isinstance(parsed, list):
                            return [str(item) for item in parsed]
                    except Exception:
                        pass
        else:
            print(f"  [API 错误] HTTP {resp.status_code}: {resp.text[:200]}")
        return None

    def save_recorded_prompts(self, run_dir: str) -> List[str]:
        """
        将本次运行记录的全部 Prompt 保存至指定目录，每个 Prompt 单独存为一个 Markdown 文件，
        并生成索引汇总文件 index.md。
        """
        os.makedirs(run_dir, exist_ok=True)
        saved_files = []

        index_lines = [
            f"# Run Prompts Summary",
            f"Total Prompts Recorded: {len(self.recorded_prompts)}\n",
            "| # | Log ID | Class.Method | Line | Param Count | LLM Status | Prompt File |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |"
        ]

        for i, item in enumerate(self.recorded_prompts, 1):
            file_name = f"prompt_{i:03d}_{item['class_name']}_{item['method_name']}_L{item['line_number']}.md"
            file_path = os.path.join(run_dir, file_name)

            content = f"""# Prompt #{i} - {item['log_id']}
- **Location**: `{item['class_name']}.{item['method_name']}()` (Line {item['line_number']})
- **Template**: `{item['template']}`
- **Param Count**: {item['param_count']}
- **LLM Enabled**: {item['llm_used']}
- **LLM Succeeded**: {item['llm_success']}
- **Generated Result**: `{item['generated_values']}`

---

## Sent Prompt Content:

{item['prompt_text']}
"""
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content)

            saved_files.append(file_path)

            status = "SUCCESS" if item['llm_success'] else ("FAILED" if item['llm_used'] else "RULE_ONLY")
            index_lines.append(
                f"| {i} | `{item['log_id']}` | `{item['class_name']}.{item['method_name']}` | {item['line_number']} | {item['param_count']} | {status} | [{file_name}](./{file_name}) |"
            )

        # 写入 index.md
        index_path = os.path.join(run_dir, "index.md")
        with open(index_path, "w", encoding="utf-8") as f:
            f.write("\n".join(index_lines) + "\n")
        saved_files.append(index_path)

        return saved_files
