"""
持久化函数钩子核心数据模型 (Persistent Slot Hook Engine)
支持双轨路由机制：
1. 引用公共规则钩子 (type='hook_id'): 路由至 rule_hooks 目录由对应模块执行 generate()；
2. 自定义代码钩子 (type='code'): 包含独立合法的 Python 代码，动态编译并执行内部的 generate() 函数。
完全剔除硬编码猜词启发式规则 (如 id_{rand}, val_{rand} 等虚假生成)，确保下游训练数据真实可信。
"""

import random
import uuid
import time
import re
from typing import Dict, Any, Optional
from src.generator.rule_manager import RuleHookManager


class CodeHook:
    """
    针对大模型生成的定制 Python 代码钩子执行器
    执行隔离编译并提取内部的 generate() -> str 函数
    """

    def __init__(self, code: str):
        self.code = code.strip()
        self._func = None
        self._compile()

    def _compile(self):
        # 预先注入常用的标准库模块至执行命名空间
        scope = {
            "random": random,
            "uuid": uuid,
            "time": time,
            "re": re,
        }
        try:
            exec(self.code, scope, scope)
            if "generate" in scope and callable(scope["generate"]):
                self._func = scope["generate"]
            else:
                raise ValueError("The custom Python hook must define a callable generate() function.")
        except Exception as e:
            raise ValueError(f"Failed to compile the custom Python hook: {e}\nCode:\n{self.code}")

    def generate(self) -> str:
        if self._func is None:
            self._compile()
        val = self._func()
        return str(val)


class SlotHook:
    """
    单个参数占位槽位 (<*>) 绑定的生成钩子。
    支持：
    - type="hook_id": 路由到 rule_hooks/ 公共规则库中的对应钩子
    - type="code": 动态编译执行大模型针对该槽位编写的专属 Python 逻辑代码
    """

    def __init__(
        self,
        slot_index: int,
        hook_type: str,  # "hook_id" 或 "code"
        hook_id: Optional[str] = None,
        code: Optional[str] = None,
        rule_manager: Optional[RuleHookManager] = None
    ):
        self.slot_index = slot_index
        self.hook_type = hook_type.lower()
        self.hook_id = hook_id
        self.code = code
        self.rule_manager = rule_manager or RuleHookManager.get_instance()
        self._code_executor: Optional[CodeHook] = None

        if self.hook_type == "code" and self.code:
            self._code_executor = CodeHook(self.code)

    def generate(self) -> str:
        """
        根据类型执行实体值生成
        若为 hook_id 则多路由一层到 rule_hooks 模块；若为 code 则执行专属生成代码
        """
        if self.hook_type == "hook_id":
            if not self.hook_id:
                raise ValueError(f"Slot {self.slot_index} requires a hook_id value.")
            return self.rule_manager.execute_hook(self.hook_id)
        elif self.hook_type == "code":
            if self._code_executor is None:
                if not self.code:
                    raise ValueError(f"Slot {self.slot_index} requires Python code.")
                self._code_executor = CodeHook(self.code)
            return self._code_executor.generate()
        else:
            raise ValueError(f"Unknown hook type: '{self.hook_type}' (expected 'hook_id' or 'code')")

    def to_dict(self) -> Dict[str, Any]:
        """序列化为 JSON 字典以便存入 SQLite"""
        d = {
            "slot_index": self.slot_index,
            "type": self.hook_type,
        }
        if self.hook_type == "hook_id":
            d["hook_id"] = self.hook_id
        elif self.hook_type == "code":
            d["code"] = self.code
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any], rule_manager: Optional[RuleHookManager] = None) -> "SlotHook":
        """
        从数据库 JSON 数据还原 SlotHook 实例。
        包含双轨多层路由判断，并向前兼容早期生成的旧版本字段。
        """
        mgr = rule_manager or RuleHookManager.get_instance()
        slot_index = data.get("slot_index", 0)

        # 1. 显式 type 字段判断
        t = data.get("type", "").lower()
        if t == "hook_id" or "hook_id" in data:
            hid = data.get("hook_id") or data.get("value")
            return cls(slot_index=slot_index, hook_type="hook_id", hook_id=hid, rule_manager=mgr)
        elif t == "code" or "code" in data:
            code_str = data.get("code") or data.get("value")
            return cls(slot_index=slot_index, hook_type="code", code=code_str, rule_manager=mgr)

        # 2. 向前兼容旧版字段 (hook_type)
        old_ht = data.get("hook_type", "").lower()
        # 别名映射处理
        alias_map = {
            "node_id": "peer_id",
            "number": "integer",
            "exception_message": "exception_msg"
        }
        mapped_id = alias_map.get(old_ht, old_ht)

        if mgr.has_hook(mapped_id):
            return cls(slot_index=slot_index, hook_type="hook_id", hook_id=mapped_id, rule_manager=mgr)

        if "def generate" in old_ht:
            return cls(slot_index=slot_index, hook_type="code", code=old_ht, rule_manager=mgr)

        # 若是旧版 enum_choice 或 object_instance
        params = data.get("params", {})
        if old_ht == "enum_choice" and "choices" in params:
            choices = params["choices"]
            code_snippet = f"import random\ndef generate() -> str:\n    return random.choice({choices!r})"
            return cls(slot_index=slot_index, hook_type="code", code=code_snippet, rule_manager=mgr)

        if old_ht == "object_instance":
            class_name = params.get("class_name", "java.lang.Object")
            code_snippet = (
                f"import random\ndef generate() -> str:\n"
                f"    hex_hash = f'{{random.randint(0x10000000, 0xFFFFFFFF):08x}}'\n"
                f"    return f'{class_name}@{{hex_hash}}'"
            )
            return cls(slot_index=slot_index, hook_type="code", code=code_snippet, rule_manager=mgr)

        raise ValueError(f"无法识别的槽位钩子持久化定义: {data}")
