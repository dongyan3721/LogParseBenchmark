"""
LLM 语义参数合成与持久化函数钩子引擎 (Persistent Hook Synthesizer)
主线生成机制：
1. 检索模板后，优先检查数据库中是否已持久化该模板各个槽位的函数钩子 (SlotHook)。
2. 若已存在钩子：直接执行钩子函数，按需求数量快速生成并交付，跳过大模型；
3. 若无满足的钩子：走大模型分析路线，由 LLM 分析代码上下文生成持久化函数钩子定义，
   存入 SQLite 知识库；下一次调用直接复用钩子，实现真正的知识积累闭环。
"""

import os
import json
import re
import requests
from typing import List, Dict, Any, Optional, Tuple
from src.models import LogEntry
from src.generator.hooks import SlotHook, HookRegistry
from src.storage.db import KnowledgeBaseDB


class LLMParamSynthesizer:
    """
    持久化函数钩子合成与调度器
    """

    def __init__(
        self,
        db: Optional[KnowledgeBaseDB] = None,
        db_path: str = "data/knowledge_base.db",
        env_path: str = ".env",
        template_path: str = "templates/param_synthesis_prompt.md",
        timeout: int = 30
    ):
        self.db = db or KnowledgeBaseDB(db_path=db_path)
        self.timeout = timeout
        self.template_path = template_path
        self.api_key, self.end_point, self.model = self._load_env(env_path)
        self.is_configured = bool(self.api_key and self.end_point and self.model)
        self.prompt_template = self._load_prompt_template(template_path)

        # 记录本次运行中产生的所有 Prompt 详情 (供 --show-prompt 归档)
        self.recorded_prompts: List[Dict[str, Any]] = []

        if not self.is_configured:
            print("[!] 未检测到完整的大模型 API 配置，缺省钩子将自动基于规则推断并持久化。")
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
        return """# Prompt Template\nRepository: {repo}\nClass: {class_name}.{method_name}() (Line {line_number})\nTemplate: {template}\nContext:\n```{language}\n{code_context}\n```\nOutput a JSON array of {param_count} hook objects.\n"""

    def format_prompt(self, entry: LogEntry) -> str:
        """根据 LogEntry 实例安全替换 Markdown 提示词模板中的参数"""
        lang = "java" if entry.file_path.endswith(".java") else ("go" if entry.file_path.endswith(".go") else "text")

        replacements = {
            "{repo}": entry.repo,
            "{class_name}": entry.class_name,
            "{method_name}": entry.method_name,
            "{line_number}": str(entry.line_number),
            "{log_level}": entry.log_level,
            "{template}": entry.template,
            "{parameters}": json.dumps(entry.parameters, ensure_ascii=False),
            "{docstring}": entry.docstring or "无注释 (No preceding comments)",
            "{language}": lang,
            "{code_context}": entry.code_context or "// No additional code context available",
            "{param_count}": str(entry.param_count),
            "{param_count_minus_one}": str(max(0, entry.param_count - 1))
        }

        prompt = self.prompt_template
        for placeholder, value in replacements.items():
            prompt = prompt.replace(placeholder, value)
        return prompt

    def get_or_create_hooks(
        self,
        entry: LogEntry,
        use_llm: bool = True,
        record_prompt: bool = True
    ) -> List[SlotHook]:
        """
        核心主线逻辑：
        1. 检查 SQLite 中该条目是否已有持久化函数钩子；
        2. 若有：直接从数据库反序列化钩子实例返回（零大模型开销）；
        3. 若无：请求大模型分析并生成钩子定义，持久化存入数据库，供后续所有调用永久复用。
        """
        if entry.param_count <= 0:
            return []

        # 1. 尝试从数据库加载已持久化的钩子定义 (按 log_id 或按全局 template 复用)
        cached_data = self.db.get_slot_hooks(entry.log_id)
        if not cached_data:
            cached_data = self.db.get_slot_hooks_by_template(entry.template)

        if cached_data and len(cached_data) == entry.param_count:
            hooks = [SlotHook.from_dict(d) for d in cached_data]
            print(f"  [⚡ 命中持久化钩子缓存] {entry.template} -> {[h.hook_type for h in hooks]} (跳过大模型)")
            return hooks

        # 2. 数据库中不存在满足的钩子：走大模型分析路线
        prompt_text = self.format_prompt(entry)
        llm_hooks: Optional[List[SlotHook]] = None
        llm_success = False

        if use_llm and self.is_configured:
            try:
                llm_hooks = self._call_llm_for_hooks(prompt_text, entry.param_count)
                if llm_hooks and len(llm_hooks) == entry.param_count:
                    llm_success = True
                    # 持久化存储到 SQLite 数据库！
                    self.db.save_slot_hooks(
                        log_id=entry.log_id,
                        template=entry.template,
                        hooks=[h.to_dict() for h in llm_hooks]
                    )
                    print(f"  [🧠 大模型学习新钩子并持久化入库] {entry.template} -> {[h.hook_type for h in llm_hooks]}")
            except Exception as e:
                print(f"  [LLM 钩子生成异常] {e}，将启动规则推断。")

        # 若开启 prompt 记录，存入审计队列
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
                "hooks": [h.to_dict() for h in llm_hooks] if llm_hooks else None
            })

        if llm_success and llm_hooks:
            return llm_hooks

        # 3. 兜底与初始化：基于上下文与变量名的规则推断，并同样将其持久化，避免二次推断
        fallback_hooks = []
        for i in range(entry.param_count):
            var_name = entry.parameters[i] if i < len(entry.parameters) else f"param_{i}"
            hook = HookRegistry.infer_default_hook(var_name, entry.code_context)
            hook.slot_index = i
            fallback_hooks.append(hook)

        # 将推断出的钩子同样持久化入库
        self.db.save_slot_hooks(
            log_id=entry.log_id,
            template=entry.template,
            hooks=[h.to_dict() for h in fallback_hooks]
        )
        print(f"  [⚙️ 规则推断新钩子并持久化入库] {entry.template} -> {[h.hook_type for h in fallback_hooks]}")
        return fallback_hooks

    def synthesize_parameters(
        self,
        entry: LogEntry,
        use_llm: bool = True,
        record_prompt: bool = True
    ) -> List[Tuple[str, str]]:
        """
        根据持久化钩子生成具体的参数实例
        返回: [(参数值1, 类型1), (参数值2, 类型2), ...]
        """
        hooks = self.get_or_create_hooks(entry, use_llm=use_llm, record_prompt=record_prompt)
        results = []
        for h in hooks:
            val = h.generate()
            results.append((str(val), h.hook_type))
        return results

    def _call_llm_for_hooks(self, prompt_text: str, expected_count: int) -> Optional[List[SlotHook]]:
        """向大模型请求生成槽位函数钩子规范"""
        url = f"{self.end_point.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "You are a software systems parameter generator. Always respond with a raw JSON array of hook specification objects."},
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
            parsed_list = self._extract_json_array(content)
            if parsed_list and len(parsed_list) == expected_count:
                hooks = []
                for i, item in enumerate(parsed_list):
                    if isinstance(item, dict) and "hook_type" in item:
                        hook = SlotHook(
                            slot_index=item.get("slot_index", i),
                            hook_type=item["hook_type"],
                            params=item.get("params", {})
                        )
                        hooks.append(hook)
                    elif isinstance(item, str):
                        # 若模型偶尔直接输出具体值，将其封装为确定性 enum 钩子
                        hooks.append(SlotHook(slot_index=i, hook_type="enum_choice", params={"choices": [item]}))
                if len(hooks) == expected_count:
                    return hooks
        else:
            print(f"  [API 错误] HTTP {resp.status_code}: {resp.text[:200]}")
        return None

    @staticmethod
    def _extract_json_array(content: str) -> Optional[List[Any]]:
        """从字符串中提取合法的 JSON 列表"""
        try:
            parsed = json.loads(content)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass

        code_block = re.search(r'```(?:json)?\s*(\[.*?\])\s*```', content, re.DOTALL)
        if code_block:
            try:
                parsed = json.loads(code_block.group(1))
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                pass

        start_idx = content.find('[')
        end_idx = content.rfind(']')
        if start_idx != -1 and end_idx > start_idx:
            raw_json = content[start_idx:end_idx + 1]
            try:
                parsed = json.loads(raw_json)
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                pass
        return None

    def save_recorded_prompts(self, run_dir: str) -> List[str]:
        """将本次运行记录的全部 Prompt 保存至指定目录留档"""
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
- **Synthesized Hooks**: `{item['hooks']}`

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

        index_path = os.path.join(run_dir, "index.md")
        with open(index_path, "w", encoding="utf-8") as f:
            f.write("\n".join(index_lines) + "\n")
        saved_files.append(index_path)

        return saved_files
