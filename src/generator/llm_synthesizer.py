"""
LLM 语义参数合成与持久化函数钩子引擎 (Persistent Hook Synthesizer)
架构逻辑：
1. 提示词扫描已注册公共规则钩子 (rule_hooks/ 目录)，注入到 Prompt 目录中，指示大模型优先复用 hook_id；
2. 大模型输出双轨制规格：公共规则 hook_id 或定制 Python code；
3. 持久化存储到 SQLite 数据库中；
4. 检索取值时进行双轨多层路由：若为 hook_id 则路由至 rule_hooks 模块执行，若为 code 则动态编译执行其 generate() 函数；
5. 彻底去除硬编码猜词推断 (id_{rand} 等)，确保生成的日志数据 100% 真实、合法、可信；
6. 严格保全所有直接失败证据：API 状态码、原始返回文本、JSON 解析异常、槽位数量不匹配等均清晰呈现；
7. 全链路高容错与多轮自动重试加固：支持 <think> 思考链剥离、非严格 JSON 容错提取，遇到解析失败时自动重试与纠错重提。
"""

import os
import json
import re
import ast
import time
import requests
from typing import List, Dict, Any, Optional, Tuple
from src.models import LogEntry
from src.generator.hooks import SlotHook
from src.generator.rule_manager import RuleHookManager
from src.storage.db import KnowledgeBaseDB


class LLMSynthesisError(RuntimeError):
    """
    大模型槽位钩子推理与生成异常
    完整保存并向上抛出直接失败证据链（HTTP 状态码、原始输出、解析异常、Prompt 等）
    """
    def __init__(
        self,
        template: str,
        reason: str,
        http_status: Optional[int] = None,
        raw_response: Optional[str] = None,
        raw_prompt: Optional[str] = None,
        cause: Optional[Exception] = None
    ):
        self.template = template
        self.reason = reason
        self.http_status = http_status
        self.raw_response = raw_response
        self.raw_prompt = raw_prompt
        self.cause = cause

        msg_lines = [
            f"\n{'=' * 65}",
            f"❌ 大模型槽位分析与钩子合成失败 (Direct Evidence of Failure)",
            f"{'=' * 65}",
            f"【目标模板】: {template}",
            f"【失败原因】: {reason}"
        ]
        if http_status:
            msg_lines.append(f"【HTTP 状态码】: {http_status}")
        if cause:
            msg_lines.append(f"【底层异常】: {type(cause).__name__}: {cause}")
        if raw_response:
            truncated = raw_response[:1000] + ("\n... [已截断，总长度 " + str(len(raw_response)) + " 字符]" if len(raw_response) > 1000 else "")
            msg_lines.append(f"【大模型原始返回文本】:\n{truncated}")
        msg_lines.append(f"{'=' * 65}\n")

        super().__init__("\n".join(msg_lines))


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
        timeout: int = 30,
        max_retries: int = 3
    ):
        self.db = db or KnowledgeBaseDB(db_path=db_path)
        self.timeout = timeout
        self.max_retries = max_retries
        self.template_path = template_path
        self.rule_manager = RuleHookManager.get_instance()
        self.api_key, self.end_point, self.model = self._load_env(env_path)
        self.is_configured = bool(self.api_key and self.end_point and self.model)
        self.prompt_template = self._load_prompt_template(template_path)

        # 记录本次运行中产生的所有 Prompt 详情 (供 --show-prompt 归档)
        self.recorded_prompts: List[Dict[str, Any]] = []

        if not self.is_configured:
            print("[!] 未检测到完整的大模型 API 配置，请在 .env 中设置 API_KEY, END_POINT, MODEL。")
        else:
            print(f"[+] 大模型合成引擎已就绪: 端点={self.end_point}, 模型={self.model}")
            print(f"[+] 公共规则钩子库已载入: 共发现 {len(self.rule_manager.list_hooks())} 个可用规则钩子")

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
        return """# Prompt Template\nRepository: {repo}\nClass: {class_name}.{method_name}() (Line {line_number})\nTemplate: {template}\nAvailable Hooks:\n{available_rule_hooks}\nContext:\n```{language}\n{code_context}\n```\nOutput a JSON array of {param_count} hook objects.\n"""

    def format_prompt(self, entry: LogEntry) -> str:
        """
        根据 LogEntry 实例与扫描到的规则钩子目录动态填充 Markdown 提示词模板
        重要：槽位数量必须严格以 template 中实际存在的 `<*>` 占位符数量为准！
        """
        lang = "java" if entry.file_path.endswith(".java") else ("go" if entry.file_path.endswith(".go") else "text")
        slot_count = entry.template.count("<*>")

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
            "{param_count}": str(slot_count),
            "{param_count_minus_one}": str(max(0, slot_count - 1)),
            "{available_rule_hooks}": self.rule_manager.render_prompt_catalog()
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
        3. 若无：请求大模型分析并生成钩子定义 (hook_id 或 code)，持久化存入数据库；
        4. 严禁静默吞掉任何异常，失败时提供完整的直接证据。
        """
        slot_count = entry.template.count("<*>")
        if slot_count <= 0:
            return []

        # 1. 尝试从数据库加载已持久化的钩子定义 (按 log_id 或按全局 template 复用)
        cached_data = self.db.get_slot_hooks(entry.log_id)
        if not cached_data:
            cached_data = self.db.get_slot_hooks_by_template(entry.template)

        if cached_data and len(cached_data) >= slot_count:
            try:
                # 若缓存数量大于当前所需槽位（如早期多存了 Throwable），安全截取前 slot_count 个
                matched_data = cached_data[:slot_count]
                hooks = [SlotHook.from_dict(d, rule_manager=self.rule_manager) for d in matched_data]
                display_types = [h.hook_id if h.hook_type == "hook_id" else "custom_code" for h in hooks]
                print(f"  [⚡ 命中持久化钩子缓存] {entry.template} -> {display_types} (0 API 开销)")
                return hooks
            except Exception as e:
                print(f"  [!] 解析持久化钩子异常: {e}，将重新交由大模型分析并提供完整证据。")

        # 2. 检查大模型开关与配置，若未满足直接抛出精确报错，严禁模糊归因
        if not use_llm:
            raise RuntimeError(
                f"\n{'=' * 65}\n"
                f"❌ 运行模式冲突: 模板未录入且已显式禁用大模型\n"
                f"{'=' * 65}\n"
                f"【模板内容】: {entry.template}\n"
                f"【所在代码】: {entry.class_name}.{entry.method_name}() (Line {entry.line_number})\n"
                f"【直接原因】: 该模板在 SQLite 知识库中尚无持久化钩子，但当前命令行传入了 --no_llm (或未启用大模型)。\n"
                f"根据最新架构规范，已彻底禁用虚假硬编码规则推断。\n"
                f"【解决办法】: 请移除 --no_llm 参数，系统将自动调用大模型学习一次并永久缓存。\n"
                f"{'=' * 65}\n"
            )

        if not self.is_configured:
            raise RuntimeError(
                f"\n{'=' * 65}\n"
                f"❌ 大模型配置缺失: 无法连接大模型进行学习\n"
                f"{'=' * 65}\n"
                f"【直接原因】: .env 文件中 API_KEY、END_POINT 或 MODEL 未正确配置。\n"
                f"当前读取结果: END_POINT={self.end_point or '空'}, MODEL={self.model or '空'}, API_KEY={'已配置' if self.api_key else '空'}\n"
                f"【解决办法】: 请检查根目录下的 .env 文件以保证大模型 API 可正常通信。\n"
                f"{'=' * 65}\n"
            )

        # 3. 走大模型分析路线，全面保全直接证据并自动重试
        prompt_text = self.format_prompt(entry)
        try:
            llm_hooks = self._call_llm_for_hooks(
                prompt_text,
                expected_count=slot_count,
                template_str=entry.template,
                max_retries=self.max_retries
            )

            # 持久化存储到 SQLite 数据库！
            self.db.save_slot_hooks(
                log_id=entry.log_id,
                template=entry.template,
                hooks=[h.to_dict() for h in llm_hooks]
            )
            display_types = [h.hook_id if h.hook_type == "hook_id" else "custom_code" for h in llm_hooks]
            print(f"  [🧠 大模型学习新钩子并持久化入库] {entry.template} -> {display_types}")

            if record_prompt:
                self.recorded_prompts.append({
                    "log_id": entry.log_id,
                    "class_name": entry.class_name,
                    "method_name": entry.method_name,
                    "line_number": entry.line_number,
                    "template": entry.template,
                    "param_count": slot_count,
                    "prompt_text": prompt_text,
                    "llm_used": True,
                    "llm_success": True,
                    "hooks": [h.to_dict() for h in llm_hooks]
                })

            return llm_hooks

        except Exception as e:
            # 记录失败审计
            if record_prompt:
                self.recorded_prompts.append({
                    "log_id": entry.log_id,
                    "class_name": entry.class_name,
                    "method_name": entry.method_name,
                    "line_number": entry.line_number,
                    "template": entry.template,
                    "param_count": slot_count,
                    "prompt_text": prompt_text,
                    "llm_used": True,
                    "llm_success": False,
                    "error": str(e)
                })
            # 绝不吞掉异常，向上原样抛出携带现场证据的错误！
            raise

    def synthesize_parameters(
        self,
        entry: LogEntry,
        use_llm: bool = True,
        record_prompt: bool = True
    ) -> List[Tuple[str, str]]:
        """
        根据持久化钩子生成具体的参数实例
        返回: [(参数值1, 类型或hook_id), (参数值2, 类型或hook_id), ...]
        """
        hooks = self.get_or_create_hooks(entry, use_llm=use_llm, record_prompt=record_prompt)
        results = []
        for h in hooks:
            val = h.generate()
            tag = h.hook_id if h.hook_type == "hook_id" else "custom_code"
            results.append((str(val), tag))
        return results

    def _call_llm_for_hooks(
        self,
        prompt_text: str,
        expected_count: int,
        template_str: str,
        max_retries: int = 3
    ) -> List[SlotHook]:
        """
        向大模型请求生成槽位函数钩子规范 (支持 hook_id 与 code 双轨)
        遇到网络波动、格式错误或解析异常时自动重试，重试耗尽后抛出携带全量证据的 LLMSynthesisError。
        """
        url = f"{self.end_point.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        last_error_reason = ""
        last_raw_response = ""
        last_http_status = None
        last_cause = None

        for attempt in range(1, max_retries + 1):
            messages = [
                {
                    "role": "system",
                    "content": (
                        "You are an expert system logging analyst and code generator. "
                        "Given source code context and available rule hook IDs, output a valid JSON array "
                        "of hook specifications. For standard entities, reuse an existing rule hook_id. "
                        "For domain-specific entities, provide Python code defining `def generate() -> str:`. "
                        "Output ONLY raw JSON array without markdown formatting."
                    )
                },
                {"role": "user", "content": prompt_text}
            ]

            # 若为重试且先前因格式问题失败，追加一条纠错提示
            if attempt > 1 and last_error_reason:
                messages.append({
                    "role": "assistant",
                    "content": last_raw_response[:500] if last_raw_response else "[]"
                })
                messages.append({
                    "role": "user",
                    "content": (
                        f"Your previous output failed with error: {last_error_reason}. "
                        f"Please re-generate strictly as a valid JSON array containing EXACTLY {expected_count} objects. "
                        f"Do NOT include markdown explanation or thinking tags."
                    )
                })

            payload = {
                "model": self.model,
                "messages": messages,
                "temperature": 0.2 if attempt == 1 else min(0.6, 0.2 + 0.15 * (attempt - 1)),
                "max_tokens": 2048
            }

            try:
                # 1. 网络请求与超时处理
                try:
                    resp = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
                except requests.exceptions.RequestException as re_err:
                    last_error_reason = f"网络请求失败或超时: {re_err}"
                    last_cause = re_err
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次大模型请求网络异常: {re_err}，等待 1.5s 后重试...]")
                        time.sleep(1.5 * attempt)
                        continue
                    break

                last_http_status = resp.status_code
                if resp.status_code != 200:
                    last_error_reason = f"大模型 API 返回异常状态码 HTTP {resp.status_code}"
                    last_raw_response = resp.text
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次大模型 API 返回 HTTP {resp.status_code}，等待 2s 后重试...]")
                        time.sleep(2.0 * attempt)
                        continue
                    break

                # 2. 提取响应内容
                try:
                    data = resp.json()
                    choice = data["choices"][0]["message"]
                    content = choice.get("content") or ""
                    if not content.strip() and "reasoning_content" in choice:
                        content = choice["reasoning_content"]
                    content = content.strip()
                except Exception as json_err:
                    last_error_reason = f"大模型响应格式不符合 OpenAI 协议: {json_err}"
                    last_raw_response = resp.text
                    last_cause = json_err
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次响应解析异常，正在重试...]")
                        time.sleep(1.0)
                        continue
                    break

                last_raw_response = content
                if not content:
                    last_error_reason = "大模型返回消息体内容为空 (Empty Response)"
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次大模型返回内容为空，正在重试...]")
                        time.sleep(1.0)
                        continue
                    break

                # 3. 高容错解析 JSON 列表
                parsed_list = self._extract_json_array(content)
                if parsed_list is None:
                    last_error_reason = "无法从大模型返回内容中解析出合法的 JSON 数组 (格式错误)"
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次大模型输出格式无法解析为 JSON，正在自动重试...]")
                        time.sleep(1.0)
                        continue
                    break

                # 4. 校验槽位数量与自愈处理
                actual_returned = len(parsed_list)
                if actual_returned > expected_count:
                    print(f"  [⚠️ 槽位多出自愈] 模板需要 {expected_count} 个槽位，大模型返回 {actual_returned} 个，截取前 {expected_count} 个")
                    parsed_list = parsed_list[:expected_count]
                elif actual_returned < expected_count:
                    last_error_reason = f"槽位数量不匹配: 模板需要 {expected_count} 个槽位，大模型仅返回了 {actual_returned} 项"
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次返回槽位数量不足 ({actual_returned} < {expected_count})，正在重试...]")
                        time.sleep(1.0)
                        continue
                    break

                # 5. 校验并试运行每一个钩子规格
                hooks = []
                spec_failed = False
                for i, item in enumerate(parsed_list):
                    try:
                        hook = self._parse_single_hook_spec(i, item)
                        if hook is None:
                            raise ValueError(f"无法识别的数据项格式: {item}")
                        hook.generate()  # 试运行一次检验代码执行
                        hooks.append(hook)
                    except Exception as spec_err:
                        last_error_reason = f"槽位 #{i} 钩子规格解析或试运行失败: {spec_err}"
                        last_cause = spec_err
                        spec_failed = True
                        break

                if spec_failed:
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次钩子规格执行失败: {last_error_reason}，正在重试...]")
                        time.sleep(1.0)
                        continue
                    break

                if len(hooks) == expected_count:
                    # 成功获取并通过验证！
                    return hooks

            except Exception as e:
                last_error_reason = f"未捕获的内部异常: {e}"
                last_cause = e
                if attempt < max_retries:
                    print(f"  [⚠️ 第 {attempt}/{max_retries} 次处理异常: {e}，正在重试...]")
                    time.sleep(1.0)
                    continue
                break

        # 所有重试均耗尽后，抛出携带全量证据的 LLMSynthesisError
        raise LLMSynthesisError(
            template=template_str,
            reason=f"在经历了 {max_retries} 次自动重试后仍未能成功生成钩子: {last_error_reason}",
            http_status=last_http_status,
            raw_response=last_raw_response,
            raw_prompt=prompt_text,
            cause=last_cause
        )

    def _parse_single_hook_spec(self, slot_index: int, item: Any) -> Optional[SlotHook]:
        """将大模型返回的单项数据解析为 SlotHook 实例"""
        alias_map = {
            "number": "integer",
            "node_id": "peer_id",
            "exception_message": "exception_msg"
        }

        if isinstance(item, dict):
            # 1. 显式 hook_id
            if item.get("type") == "hook_id" or "hook_id" in item:
                hid = item.get("hook_id") or item.get("value")
                if hid:
                    hid = alias_map.get(str(hid).strip().lower(), str(hid).strip())
                    if self.rule_manager.has_hook(hid):
                        return SlotHook(slot_index, "hook_id", hook_id=hid, rule_manager=self.rule_manager)

            # 2. 显式 code
            if item.get("type") == "code" or "code" in item:
                code_str = item.get("code") or item.get("value")
                if code_str:
                    return SlotHook(slot_index, "code", code=code_str, rule_manager=self.rule_manager)

            # 3. 兼容 hook_type 键
            if "hook_type" in item:
                ht = item["hook_type"].strip().lower()
                ht = alias_map.get(ht, ht)
                if self.rule_manager.has_hook(ht):
                    return SlotHook(slot_index, "hook_id", hook_id=ht, rule_manager=self.rule_manager)
                params = item.get("params", {})
                if "choices" in params:
                    code_snippet = f"import random\ndef generate() -> str:\n    return str(random.choice({params['choices']!r}))"
                    return SlotHook(slot_index, "code", code=code_snippet, rule_manager=self.rule_manager)

        elif isinstance(item, str):
            s = item.strip()
            # 检查是否为已有规则 ID
            mapped = alias_map.get(s.lower(), s)
            if self.rule_manager.has_hook(mapped):
                return SlotHook(slot_index, "hook_id", hook_id=mapped, rule_manager=self.rule_manager)
            elif "def generate" in s:
                return SlotHook(slot_index, "code", code=s, rule_manager=self.rule_manager)
            else:
                code_snippet = f"def generate() -> str:\n    return {s!r}"
                return SlotHook(slot_index, "code", code=code_snippet, rule_manager=self.rule_manager)

        return None

    @classmethod
    def _extract_json_array(cls, content: str) -> Optional[List[Any]]:
        """
        从字符串中高容错提取合法的 JSON 列表：
        1. 剥离 <think> 思考链标签 (避免思考链中的括号干扰)
        2. 提取 ```json 代码块
        3. 提取最外层 [ ... ]
        4. 尝试 strict=False 的非严格模式（支持字符串内非转义换行/制表符）
        5. 修复末尾多余逗号 (trailing commas)
        6. 降级尝试 ast.literal_eval 解析 Python 格式列表/字典
        """
        if not content:
            return None

        # 1. 过滤掉可能存在的深度思考标签
        cleaned = re.sub(r'<think>.*?</think>', '', content, flags=re.DOTALL).strip()
        if not cleaned:
            cleaned = content.strip()

        # 尝试直接解析
        res = cls._try_parse_json(cleaned)
        if res is not None:
            return res

        # 2. 匹配 Markdown ```json [ ... ] ``` 代码块
        code_blocks = re.findall(r'```(?:json)?\s*(\[.*?\])\s*```', cleaned, re.DOTALL)
        for block in code_blocks:
            res = cls._try_parse_json(block)
            if res is not None:
                return res

        # 3. 截取最外层 '[' 与 ']'
        start_idx = cleaned.find('[')
        end_idx = cleaned.rfind(']')
        if start_idx != -1 and end_idx > start_idx:
            raw_bracket = cleaned[start_idx:end_idx + 1]
            res = cls._try_parse_json(raw_bracket)
            if res is not None:
                return res

        return None

    @classmethod
    def _try_parse_json(cls, text: str) -> Optional[List[Any]]:
        """辅助方法：多重容错尝试解析 JSON 列表"""
        text = text.strip()
        if not text:
            return None

        # 尝试 1: strict=False 直接解析 (允许包含 raw newlines)
        try:
            parsed = json.loads(text, strict=False)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass

        # 尝试 2: 修复尾随逗号 (Trailing Commas)
        try:
            no_trailing = re.sub(r',\s*([\]\}])', r'\1', text)
            parsed = json.loads(no_trailing, strict=False)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass

        # 尝试 3: ast.literal_eval (兼容单引号、Python 风格字典列表)
        try:
            parsed = ast.literal_eval(text)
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
- **Synthesized Hooks**: `{item.get('hooks')}`

---

## Sent Prompt Content:

{item['prompt_text']}
"""
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content)

            saved_files.append(file_path)

            status = "SUCCESS" if item['llm_success'] else ("FAILED" if item['llm_used'] else "SKIPPED")
            index_lines.append(
                f"| {i} | `{item['log_id']}` | `{item['class_name']}.{item['method_name']}` | {item['line_number']} | {item['param_count']} | {status} | [{file_name}](./{file_name}) |"
            )

        index_path = os.path.join(run_dir, "index.md")
        with open(index_path, "w", encoding="utf-8") as f:
            f.write("\n".join(index_lines) + "\n")
        saved_files.append(index_path)

        return saved_files
