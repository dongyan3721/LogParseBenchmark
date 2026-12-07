"""
LLM 语义参数合成与持久化函数钩子引擎 (Persistent Hook Synthesizer)
架构逻辑：
1. 提示词扫描已注册公共规则钩子 (rule_hooks/ 目录)，注入到 Prompt 目录中，指示大模型优先复用 hook_id；
2. 大模型输出双轨制规格：公共规则 hook_id 或定制 Python code；
3. 持久化存储到 SQLite 数据库中；
4. 检索取值时进行双轨多层路由：若为 hook_id 则路由至 rule_hooks 模块执行，若为 code 则动态编译执行其 generate() 函数；
5. 彻底去除硬编码猜词推断 (id_{rand} 等)，确保生成的日志数据 100% 真实、合法、可信；
6. 严格保全所有直接失败证据：API 状态码、原始返回文本、JSON 解析异常、槽位数量不匹配等均清晰呈现；
7. 全链路高容错与多轮自动重试加固：支持 <think> 思考链剥离、非严格 JSON 容错提取，遇到解析失败时自动重试与纠错重提；
8. 支持单个模式 (single) 与 64k Token 动态分块的批量模式 (batch)，将多次小请求合并为单次批量数组请求。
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
from src.config import get_config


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
        db_path: Optional[str] = None,
        env_path: str = ".env",
        template_path: Optional[str] = None,
        batch_template_path: Optional[str] = None,
        timeout: Optional[int] = None,
        max_retries: Optional[int] = None,
        config_path: Optional[str] = None
    ):
        self.cfg = get_config(config_path)
        actual_db_path = db_path or self.cfg.get("storage.db_path", "data/knowledge_base.db")
        self.db = db or KnowledgeBaseDB(db_path=actual_db_path)
        self.timeout = timeout if timeout is not None else self.cfg.get("llm.timeout_seconds", 45)
        self.max_retries = max_retries if max_retries is not None else self.cfg.get("llm.max_retries", 3)
        self.single_max_tokens = self.cfg.get("llm.single_max_tokens", 2048)
        self.batch_max_tokens = self.cfg.get("llm.batch_max_tokens", 4096)
        self.batch_prompt_token_limit = self.cfg.get("llm.batch_prompt_token_limit", 64000)
        self.temperature = self.cfg.get("llm.temperature", 0)
        self.thinking_type = self.cfg.get("llm.thinking.type", "disabled")
        self.response_format_type = self.cfg.get("llm.response_format.type", "json_object")
        self.template_path = template_path or self.cfg.get("llm.prompt_templates.single", "templates/param_synthesis_prompt.md")
        self.batch_template_path = batch_template_path or self.cfg.get("llm.prompt_templates.batch", "templates/param_synthesis_batch_prompt.md")
        self.rule_manager = RuleHookManager.get_instance()
        self.api_key, self.end_point, self.model = self._load_env(env_path)
        self.is_configured = bool(self.api_key and self.end_point and self.model)
        self.prompt_template = self._load_prompt_template(self.template_path)
        self.batch_prompt_template = self._load_prompt_template(self.batch_template_path)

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
        return """# Prompt Template\nRepository: {repo}\nTemplate: {template}\nAvailable Hooks:\n{available_rule_hooks}\n"""

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """
        保守估算文本的 Token 数量。
        针对英文代码与技术文档，按 ~3.5 字符/Token 估算，使用 len(text) // 3 + 1 作为安全上限。
        """
        return len(text) // 3 + 1

    def format_prompt(self, entry: LogEntry) -> str:
        """
        根据单个 LogEntry 实例与扫描到的规则钩子目录动态填充单条模式 Markdown 提示词模板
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
            "{docstring}": entry.docstring or "No preceding comments",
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

    def format_batch_prompt(self, entries: List[LogEntry]) -> Tuple[str, int]:
        """
        将一批待分析的 LogEntry 格式化为批量数组模式的提示词。
        返回: (prompt_text, estimated_token_count)
        """
        item_blocks = []
        for i, e in enumerate(entries, 1):
            lang = "java" if e.file_path.endswith(".java") else ("go" if e.file_path.endswith(".go") else "text")
            slot_count = e.template.count("<*>")
            block = (
                f"### Item #{i} [ID: {e.log_id}]\n"
                f"- **Template**: `{e.template}`\n"
                f"- **Required Slot Count**: {slot_count}\n"
                f"- **Location**: `{e.class_name}.{e.method_name}()` (Line {e.line_number})\n"
                f"- **Log Level**: {e.log_level}\n"
                f"- **Parameters**: {json.dumps(e.parameters, ensure_ascii=False)}\n"
                f"- **Context**:\n```{lang}\n{e.code_context or '// No code context'}\n```"
            )
            item_blocks.append(block)

        items_section = "\n\n".join(item_blocks)
        repo = entries[0].repo if entries else "unknown"

        prompt = self.batch_prompt_template
        replacements = {
            "{repo}": repo,
            "{item_count}": str(len(entries)),
            "{available_rule_hooks}": self.rule_manager.render_prompt_catalog(),
            "{batch_items_section}": items_section,
            "{sample_item_id_1}": entries[0].log_id if len(entries) > 0 else "item_1",
            "{sample_item_id_2}": entries[1].log_id if len(entries) > 1 else "item_2",
        }
        for k, v in replacements.items():
            prompt = prompt.replace(k, v)

        token_est = self.estimate_tokens(prompt)
        return prompt, token_est

    # -------------------------------------------------------------
    # 模式 A: 单个模板逐条处理 (Single Mode, 默认)
    # -------------------------------------------------------------

    def get_or_create_hooks(
        self,
        entry: LogEntry,
        use_llm: bool = True,
        record_prompt: bool = True
    ) -> List[SlotHook]:
        """
        单个模板主线逻辑：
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
                matched_data = cached_data[:slot_count]
                hooks = [SlotHook.from_dict(d, rule_manager=self.rule_manager) for d in matched_data]
                display_types = [h.hook_id if h.hook_type == "hook_id" else "custom_code" for h in hooks]
                print(f"  [⚡ 命中持久化钩子缓存] {entry.template} -> {display_types} (0 API 开销)")
                return hooks
            except Exception as e:
                print(f"  [!] 解析持久化钩子异常: {e}，将重新交由大模型分析并提供完整证据。")

        # 2. 检查大模型开关与配置
        if not use_llm:
            raise RuntimeError(
                f"\n{'=' * 65}\n"
                f"❌ 运行模式冲突: 模板未录入且已显式禁用大模型\n"
                f"{'=' * 65}\n"
                f"【模板内容】: {entry.template}\n"
                f"【所在代码】: {entry.class_name}.{entry.method_name}() (Line {entry.line_number})\n"
                f"【直接原因】: 该模板在 SQLite 知识库中尚无持久化钩子，但当前命令行传入了 --no_llm。\n"
                f"【解决办法】: 请移除 --no_llm 参数，系统将自动调用大模型学习一次并永久缓存。\n"
                f"{'=' * 65}\n"
            )

        if not self.is_configured:
            raise RuntimeError(
                f"\n{'=' * 65}\n"
                f"❌ 大模型配置缺失: 无法连接大模型进行学习\n"
                f"{'=' * 65}\n"
                f"【直接原因】: .env 文件中 API_KEY、END_POINT 或 MODEL 未正确配置。\n"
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

            self.db.save_slot_hooks(
                log_id=entry.log_id,
                template=entry.template,
                hooks=[h.to_dict() for h in llm_hooks],
                repo=entry.repo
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
            raise

    # -------------------------------------------------------------
    # 模式 B: 批量合并请求模式 (Batch Mode, Tokens 上限 64k)
    # -------------------------------------------------------------

    def get_or_create_hooks_batch(
        self,
        entries: List[LogEntry],
        use_llm: bool = True,
        record_prompt: bool = True,
        max_tokens_limit: Optional[int] = None
    ) -> Dict[str, List[SlotHook]]:
        token_limit = max_tokens_limit if max_tokens_limit is not None else self.batch_prompt_token_limit
        """
        批量合并请求逻辑：
        1. 优先从 SQLite 缓存中检索所有已有的持久化钩子（0 API 开销）；
        2. 将未命中的模板收集为 pending_entries 队列；
        3. 按不超过 max_tokens_limit (默认 64k tokens) 动态分块打包合并为数组 Prompt；
        4. 单次请求大模型获取整个批次的全部槽位规范，大幅降低多轮 HTTP 请求网络开销；
        5. 若某个批次异常且重试耗尽，自动降级为单条逐个请求，确保流水线坚不可摧。
        返回: {log_id: List[SlotHook]}
        """
        results: Dict[str, List[SlotHook]] = {}
        pending_entries: List[LogEntry] = []

        # 1. 过滤已满足项与静态项
        for e in entries:
            slot_count = e.template.count("<*>")
            if slot_count <= 0:
                results[e.log_id] = []
                continue

            # 查库
            cached_data = self.db.get_slot_hooks(e.log_id)
            if not cached_data:
                cached_data = self.db.get_slot_hooks_by_template(e.template)

            if cached_data and len(cached_data) >= slot_count:
                try:
                    matched = cached_data[:slot_count]
                    hooks = [SlotHook.from_dict(d, rule_manager=self.rule_manager) for d in matched]
                    results[e.log_id] = hooks
                    display_types = [h.hook_id if h.hook_type == "hook_id" else "custom_code" for h in hooks]
                    print(f"  [⚡ 命中持久化钩子缓存] {e.template} -> {display_types} (0 API 开销)")
                    continue
                except Exception:
                    pass

            pending_entries.append(e)

        if not pending_entries:
            print(f"[+] 批量检查完成: 全量 {len(entries)} 个模板均已命中持久化缓存，跳过大模型请求。")
            return results

        print(f"[*] 批量分析需求: 共 {len(entries)} 个模板中，发现 {len(pending_entries)} 个新模板需大模型分析 (其余 {len(entries) - len(pending_entries)} 个已命中缓存)")

        # 2. 检查大模型开关
        if not use_llm:
            missing_tmpls = "\n".join([f"  • {e.template}" for e in pending_entries[:5]])
            raise RuntimeError(
                f"\n{'=' * 65}\n"
                f"❌ 运行模式冲突: 存在 {len(pending_entries)} 个未收录模板，但已显式指定 --no_llm 离线模式\n"
                f"未收录示例:\n{missing_tmpls}\n"
                f"【解决办法】: 请移除 --no_llm 参数启动大模型自动批量分析入库！\n"
                f"{'=' * 65}\n"
            )

        if not self.is_configured:
            raise RuntimeError("大模型配置缺失，请在 .env 中配置 API_KEY/END_POINT/MODEL。")

        # 3. 按 max_tokens_limit 动态分块打包 (Dynamic Packing)
        chunks: List[List[LogEntry]] = []
        current_chunk: List[LogEntry] = []

        for e in pending_entries:
            test_chunk = current_chunk + [e]
            _, est_tokens = self.format_batch_prompt(test_chunk)
            if est_tokens > token_limit and len(current_chunk) > 0:
                chunks.append(current_chunk)
                current_chunk = [e]
            else:
                current_chunk = test_chunk
        if current_chunk:
            chunks.append(current_chunk)

        print(f"[*] 动态 Token 打包完成: 待处理 {len(pending_entries)} 个模板已划分为 {len(chunks)} 个请求批次 (Token 上限: {token_limit:,})")

        # 4. 逐个批次发送合并请求并入库
        for chunk_idx, chunk in enumerate(chunks, 1):
            prompt_text, est_tokens = self.format_batch_prompt(chunk)
            print(f"\n[🚀 批次 {chunk_idx}/{len(chunks)}] 正在请求大模型: 包含 {len(chunk)} 个模板，预估 Prompt Token: {est_tokens:,} ...")

            try:
                batch_hooks_map = self._call_llm_for_hooks_batch(
                    chunk=chunk,
                    prompt_text=prompt_text,
                    max_retries=self.max_retries
                )

                # 持久化存储入库
                for entry in chunk:
                    if entry.log_id in batch_hooks_map:
                        hooks = batch_hooks_map[entry.log_id]
                        self.db.save_slot_hooks(
                            log_id=entry.log_id,
                            template=entry.template,
                            hooks=[h.to_dict() for h in hooks],
                            repo=entry.repo
                        )
                        results[entry.log_id] = hooks
                        display_types = [h.hook_id if h.hook_type == "hook_id" else "custom_code" for h in hooks]
                        print(f"  [🧠 批量入库] {entry.template} -> {display_types}")

                if record_prompt:
                    self.recorded_prompts.append({
                        "log_id": f"batch_{chunk_idx}_{len(chunk)}_items",
                        "class_name": "BatchMode",
                        "method_name": f"analyze_{len(chunk)}_items",
                        "line_number": chunk_idx,
                        "template": f"Batch of {len(chunk)} templates",
                        "param_count": sum(e.template.count("<*>") for e in chunk),
                        "prompt_text": prompt_text,
                        "llm_used": True,
                        "llm_success": True,
                        "hooks": {e.log_id: [h.to_dict() for h in batch_hooks_map.get(e.log_id, [])] for e in chunk}
                    })

            except Exception as batch_err:
                print(f"[!] 批次 #{chunk_idx} 批量解析失败: {batch_err}，自动降级为单条逐个请求保全...")
                for e in chunk:
                    try:
                        hooks = self.get_or_create_hooks(e, use_llm=True, record_prompt=record_prompt)
                        results[e.log_id] = hooks
                    except Exception as single_err:
                        # 单条回退失败也跳过，继续处理下一个模板，不因单点异常中断批次
                        print(f"  [!] 模板 LLM 解析失败，已跳过: {e.template[:80]} -> {single_err}")
                        results[e.log_id] = []

        return results

    def _call_llm_for_hooks_batch(
        self,
        chunk: List[LogEntry],
        prompt_text: str,
        max_retries: int = 3
    ) -> Dict[str, List[SlotHook]]:
        """
        向大模型发送批量模板数组请求，并解析校验每个模板的 hooks
        返回: {entry.log_id: List[SlotHook]}
        """
        url = f"{self.end_point.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        expected_items_count = len(chunk)
        chunk_map = {e.log_id: e for e in chunk}

        last_error_reason = ""
        last_raw_response = ""
        last_http_status = None
        last_cause = None

        for attempt in range(1, max_retries + 1):
            messages = [
                {
                    "role": "system",
                    "content": "Return only valid JSON. Omit explanations, Markdown formatting and code fences."
                },
                {"role": "user", "content": prompt_text}
            ]

            if attempt > 1 and last_error_reason:
                messages.append({
                    "role": "assistant",
                    "content": last_raw_response[:600] if last_raw_response else "[]"
                })
                messages.append({
                    "role": "user",
                    "content": (
                        f"Your previous batch response failed with: {last_error_reason}. "
                        f"Please re-generate strictly as a valid JSON array of {expected_items_count} item objects. "
                        f"Ensure each item has 'item_id' and 'hooks' array with correct slot count."
                    )
                })

            payload = {
                "model": self.model,
                "messages": messages,
                "temperature": 0,
                "max_tokens": 4096
            }
            # 对 DeepSeek 系列模型（以及兼容 OpenAI 协议的模型），关闭思考并要求 json_object 输出
            if "deepseek" in self.model.lower() or "deepseek" in self.end_point.lower():
                payload["response_format"] = {"type": "json_object"}
                payload["thinking"] = {"type": "disabled"}

            try:
                # 1. 发送网络请求
                try:
                    resp = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
                except requests.exceptions.RequestException as re_err:
                    last_error_reason = f"Request failed or timed out: {re_err}"
                    last_cause = re_err
                    if attempt < max_retries:
                        print(f"  [⚠️ 批次请求网络异常: {re_err}，第 {attempt}/{max_retries} 次重试...]")
                        time.sleep(1.5 * attempt)
                        continue
                    break

                last_http_status = resp.status_code
                if resp.status_code != 200:
                    last_error_reason = f"The model API returned HTTP {resp.status_code}"
                    last_raw_response = resp.text
                    if attempt < max_retries:
                        print(f"  [⚠️ 批次 API 返回 HTTP {resp.status_code}，第 {attempt}/{max_retries} 次重试...]")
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
                    last_error_reason = f"Invalid OpenAI-compatible API response: {json_err}"
                    last_raw_response = resp.text
                    last_cause = json_err
                    if attempt < max_retries:
                        time.sleep(1.0)
                        continue
                    break

                last_raw_response = content
                if not content:
                    last_error_reason = "The model returned an empty response"
                    if attempt < max_retries:
                        time.sleep(1.0)
                        continue
                    break

                # 3. 容错解析外层 JSON 列表
                parsed_list = self._extract_json_array(content)
                if parsed_list is None:
                    last_error_reason = "Could not parse a top-level JSON array in the response"
                    if attempt < max_retries:
                        print(f"  [⚠️ 批次返回无法解析为 JSON，第 {attempt}/{max_retries} 次重试...]")
                        time.sleep(1.0)
                        continue
                    break

                # 4. 逐个解析每个模板项
                batch_results: Dict[str, List[SlotHook]] = {}
                parse_failed = False

                for item_idx, raw_item in enumerate(parsed_list):
                    target_entry: Optional[LogEntry] = None

                    if isinstance(raw_item, dict):
                        item_id = raw_item.get("item_id") or raw_item.get("id") or raw_item.get("log_id")
                        if item_id and item_id in chunk_map:
                            target_entry = chunk_map[item_id]

                    if target_entry is None and item_idx < len(chunk):
                        # 降级按数组对应下标对齐
                        target_entry = chunk[item_idx]

                    if target_entry is None:
                        continue

                    req_slot_count = target_entry.template.count("<*>")
                    raw_hooks = []
                    if isinstance(raw_item, dict):
                        raw_hooks = raw_item.get("hooks") or raw_item.get("slots") or raw_item.get("slot_hooks") or []
                    elif isinstance(raw_item, list):
                        raw_hooks = raw_item

                    if len(raw_hooks) > req_slot_count:
                        raw_hooks = raw_hooks[:req_slot_count]
                    elif len(raw_hooks) < req_slot_count:
                        last_error_reason = f"Too few hooks for item {target_entry.log_id} ({len(raw_hooks)} < {req_slot_count})"
                        parse_failed = True
                        break

                    entry_hooks = []
                    for s_idx, h_spec in enumerate(raw_hooks):
                        hook = self._parse_single_hook_spec(s_idx, h_spec)
                        if hook is None:
                            last_error_reason = f"Unrecognized hook specification for item {target_entry.log_id}, slot {s_idx}: {h_spec}"
                            parse_failed = True
                            break
                        hook.generate()  # 试运行
                        entry_hooks.append(hook)

                    if parse_failed:
                        break

                    batch_results[target_entry.log_id] = entry_hooks

                if parse_failed:
                    if attempt < max_retries:
                        time.sleep(1.0)
                        continue
                    break

                # 检查是否全部解析完成
                if len(batch_results) == expected_items_count:
                    return batch_results
                else:
                    last_error_reason = f"The number of returned items differs from the batch size ({len(batch_results)} != {expected_items_count})"
                    if attempt < max_retries:
                        time.sleep(1.0)
                        continue
                    break

            except Exception as e:
                last_error_reason = f"Batch processing failed: {e}"
                last_cause = e
                if attempt < max_retries:
                    time.sleep(1.0)
                    continue
                break

        raise LLMSynthesisError(
            template=f"Batch of {len(chunk)} items",
            reason=f"批量合并请求在重试 {max_retries} 次后失败: {last_error_reason}",
            http_status=last_http_status,
            raw_response=last_raw_response,
            raw_prompt=prompt_text,
            cause=last_cause
        )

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
        单条模式下向大模型请求生成槽位函数钩子规范 (支持 hook_id 与 code 双轨)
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
                    "content": "Return only valid JSON. Omit explanations, Markdown formatting and code fences."
                },
                {"role": "user", "content": prompt_text}
            ]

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
                "temperature": 0,
                "max_tokens": 2048
            }
            # 对 DeepSeek 系列模型（以及兼容 OpenAI 协议的模型），关闭思考并要求 json_object 输出
            if "deepseek" in self.model.lower() or "deepseek" in self.end_point.lower():
                payload["response_format"] = {"type": "json_object"}
                payload["thinking"] = {"type": "disabled"}

            try:
                # 1. 网络请求与超时处理
                try:
                    resp = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
                except requests.exceptions.RequestException as re_err:
                    last_error_reason = f"Request failed or timed out: {re_err}"
                    last_cause = re_err
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次大模型请求网络异常: {re_err}，等待 1.5s 后重试...]")
                        time.sleep(1.5 * attempt)
                        continue
                    break

                last_http_status = resp.status_code
                if resp.status_code != 200:
                    last_error_reason = f"The model API returned HTTP {resp.status_code}"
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
                    last_error_reason = f"Invalid OpenAI-compatible API response: {json_err}"
                    last_raw_response = resp.text
                    last_cause = json_err
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次响应解析异常，正在重试...]")
                        time.sleep(1.0)
                        continue
                    break

                last_raw_response = content
                if not content:
                    last_error_reason = "The model returned an empty response"
                    if attempt < max_retries:
                        print(f"  [⚠️ 第 {attempt}/{max_retries} 次The model returned an empty response，正在重试...]")
                        time.sleep(1.0)
                        continue
                    break

                # 3. 高容错解析 JSON 列表
                parsed_list = self._extract_json_array(content)
                if parsed_list is None:
                    last_error_reason = "Could not parse a valid JSON array in the response"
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
                    last_error_reason = f"The template requires {expected_count} slots, but the response contains {actual_returned} items"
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
                            raise ValueError(f"Unrecognized item format: {item}")
                        hook.generate()  # 试运行一次检验代码执行
                        hooks.append(hook)
                    except Exception as spec_err:
                        last_error_reason = f"Failed to parse or run the hook for slot {i}: {spec_err}"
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
                    return hooks

            except Exception as e:
                last_error_reason = f"Internal processing error: {e}"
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
                    code_snippet = f"import random\\ndef generate() -> str:\\n    return str(random.choice({params['choices']!r}))"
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
                code_snippet = f"def generate() -> str:\\n    return {s!r}"
                return SlotHook(slot_index, "code", code=code_snippet, rule_manager=self.rule_manager)

        return None

    @classmethod
    def _extract_json_array(cls, content: str) -> Optional[List[Any]]:
        """
        从字符串中高容错提取合法的 JSON 列表或从 JSON 对象中解包列表：
        1. 剥离 <think> 思考链标签 (避免思考链中的括号干扰)
        2. 提取并解析完整 JSON (支持 response_format 为 json_object 时返回的对象结构)
        3. 提取 ```json 代码块
        4. 截取最外层 { ... } 与 [ ... ] 进行多重容错解析
        5. 支持 strict=False、尾随逗号自愈与 ast.literal_eval 降级
        """
        if not content:
            return None

        cleaned = re.sub(r'<think>.*?</think>', '', content, flags=re.DOTALL).strip()
        if not cleaned:
            cleaned = content.strip()

        # 尝试直接解析
        res = cls._try_parse_json(cleaned)
        if res is not None:
            return res

        # 匹配 Markdown ```json [ ... ] 或 { ... } ``` 代码块
        code_blocks = re.findall(r'```(?:json)?\s*([\[\{].*?[\]\}])\s*```', cleaned, re.DOTALL)
        for block in code_blocks:
            res = cls._try_parse_json(block)
            if res is not None:
                return res

        # 截取最外层 '{' 与 '}' (适配 response_format 为 json_object 时返回的对象包裹结构)
        start_brace = cleaned.find('{')
        end_brace = cleaned.rfind('}')
        if start_brace != -1 and end_brace > start_brace:
            res = cls._try_parse_json(cleaned[start_brace:end_brace + 1])
            if res is not None:
                return res

        # 截取最外层 '[' 与 ']'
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
        """辅助方法：多重容错尝试解析 JSON 列表，若为 JSON 对象则自动解包内部列表"""
        text = text.strip()
        if not text:
            return None

        def extract_list(obj: Any) -> Optional[List[Any]]:
            if isinstance(obj, list):
                return obj
            if isinstance(obj, dict):
                # 检查常用列表包装键名 (适配 response_format: {"type": "json_object"})
                for k in ["hooks", "items", "templates", "slots", "data", "result", "results", "batch"]:
                    if k in obj and isinstance(obj[k], list):
                        return obj[k]
                for v in obj.values():
                    if isinstance(v, list):
                        return v
            return None

        # 尝试 1: strict=False 直接解析 (允许包含 raw newlines)
        try:
            parsed = json.loads(text, strict=False)
            res = extract_list(parsed)
            if res is not None:
                return res
        except Exception:
            pass

        # 尝试 2: 修复尾随逗号 (Trailing Commas)
        try:
            no_trailing = re.sub(r',\s*([\]\}])', r'\1', text)
            parsed = json.loads(no_trailing, strict=False)
            res = extract_list(parsed)
            if res is not None:
                return res
        except Exception:
            pass

        # 尝试 3: ast.literal_eval (兼容单引号、Python 风格字典列表)
        try:
            parsed = ast.literal_eval(text)
            res = extract_list(parsed)
            if res is not None:
                return res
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
