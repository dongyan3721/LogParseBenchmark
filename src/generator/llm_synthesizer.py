"""
LLM 语义参数合成器模块
通过加载 .env 中的大模型接口配置（DeepSeek），结合代码上下文与方法注释，
分析日志语义并为各个 <*> 槽位合成最真实的系统实体参数。支持与规则钩子无缝双模降级。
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

    def __init__(self, env_path: str = ".env", timeout: int = 30):
        self.timeout = timeout
        self.api_key, self.end_point, self.model = self._load_env(env_path)
        self.is_configured = bool(self.api_key and self.end_point and self.model)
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

    def synthesize_parameters(self, entry: LogEntry, use_llm: bool = True) -> List[Tuple[str, str]]:
        """
        为给定的 LogEntry 中的所有 <*> 占位符生成对应的值和类型标签。
        返回格式: [(参数值1, 类型1), (参数值2, 类型2), ...]
        """
        if entry.param_count <= 0:
            return []

        # 优先使用大模型进行上下文理解与语义合成
        if use_llm and self.is_configured:
            try:
                llm_values = self._call_llm_for_params(entry)
                if llm_values and len(llm_values) == entry.param_count:
                    print(f"  [LLM 语义合成成功] {entry.template} -> {llm_values}")
                    return [(val, "LLM_SYNTHESIZED") for val in llm_values]
                elif llm_values:
                    print(f"  [LLM 数量不符] 预期 {entry.param_count} 个，实际返回 {len(llm_values)} 个，启动规则降级。")
            except Exception as e:
                print(f"  [LLM 请求异常] {e}，启动规则降级。")

        # 降级逻辑：利用 SystemParamHooks 根据参数名与上下文推断
        fallback_params = []
        for i in range(entry.param_count):
            var_name = entry.parameters[i] if i < len(entry.parameters) else f"param_{i}"
            val, tag = SystemParamHooks.infer_and_generate(var_name, entry.code_context)
            fallback_params.append((str(val), tag))
        return fallback_params

    def _call_llm_for_params(self, entry: LogEntry) -> Optional[List[str]]:
        """向大模型发起提示请求，抽取或合成具体参数"""
        prompt = f"""You are a distributed systems and software logging expert.
Given the following log statement and code context from repository '{entry.repo}', generate realistic runtime parameter values for each `<*>` slot in the log template.

Source Location: {entry.class_name}.{entry.method_name}() (Line {entry.line_number})
Log Level: {entry.log_level}
Oracle Template: {entry.template}
Source Argument Expressions: {entry.parameters}
Code Context:
```java
{entry.code_context}
```
Documentation / Comments: {entry.docstring or "None"}

Requirements:
1. The template contains EXACTLY {entry.param_count} `<*>` placeholder(s).
2. Generate a valid JSON array of strings with EXACTLY {entry.param_count} element(s), representing realistic runtime values (e.g. valid IP:port, actual ZNode path, session ID, zxid, latency in ms, configuration values).
3. Do not include markdown explanation, code blocks, or extra text. Output ONLY the JSON array.
Example: ["/zookeeper/config", "1024"]
"""

        url = f"{self.end_point.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "You are a software systems parameter generator. Always respond with a raw JSON array of strings."},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.2,
            "max_tokens": 1024
        }

        resp = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
        if resp.status_code == 200:
            data = resp.json()["choices"][0]["message"]
            content = data.get("content") or ""
            # 若 content 为空，尝试从 reasoning_content 提取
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
