"""
规则钩子管理器 (Rule Hook Manager)
负责扫描 rule_hooks 目录，读取每个规则模块固定注释块中的 HOOK_ID 与 DESCRIPTION，
向大模型 Prompt 注入可用钩子目录，并在执行时根据 hook_id 动态分发路由。
"""

import os
import re
import importlib.util
from typing import Dict, Any, List, Optional, Callable


class RuleHookManager:
    """
    基于规则的 Slot 钩子扫描与路由管理器 (单例模式)
    """

    _instance: Optional["RuleHookManager"] = None

    def __init__(self, hooks_dir: Optional[str] = None):
        if hooks_dir is None:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            self.hooks_dir = os.path.join(base_dir, "rule_hooks")
        else:
            self.hooks_dir = os.path.abspath(hooks_dir)

        self._hooks: Dict[str, Callable[[], str]] = {}
        self._descriptions: Dict[str, str] = {}
        self._file_paths: Dict[str, str] = {}
        self.scan()

    @classmethod
    def get_instance(cls, hooks_dir: Optional[str] = None) -> "RuleHookManager":
        """获取或初始化全局单例"""
        if cls._instance is None:
            cls._instance = cls(hooks_dir=hooks_dir)
        return cls._instance

    def scan(self):
        """
        扫描 hooks_dir 目录下的所有 .py 文件，提取注释块中的 HOOK_ID 与 DESCRIPTION 并加载 generate 函数
        """
        self._hooks.clear()
        self._descriptions.clear()
        self._file_paths.clear()

        if not os.path.isdir(self.hooks_dir):
            return

        for filename in sorted(os.listdir(self.hooks_dir)):
            if not filename.endswith(".py") or filename.startswith("__"):
                continue

            file_path = os.path.join(self.hooks_dir, filename)
            meta = self._parse_header_comment(file_path)
            if not meta or "hook_id" not in meta:
                continue

            hook_id = meta["hook_id"]
            desc = meta.get("description", "No description available")

            # 动态加载模块中的 generate 函数
            func = self._load_generate_func(file_path, module_name=f"rule_hook_{hook_id}")
            if func:
                self._hooks[hook_id] = func
                self._descriptions[hook_id] = desc
                self._file_paths[hook_id] = file_path

    def _parse_header_comment(self, file_path: str) -> Optional[Dict[str, str]]:
        """从文件头注释解析 HOOK_ID 与 DESCRIPTION"""
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read(2048)  # 仅读取头部前 2KB

            # 匹配三引号注释块
            doc_match = re.search(r'"""(.*?)"""', content, re.DOTALL) or re.search(r"'''(.*?)'''", content, re.DOTALL)
            if not doc_match:
                return None

            doc_text = doc_match.group(1)
            hook_id_match = re.search(r'HOOK_ID:\s*([a-zA-Z0-9_-]+)', doc_text)
            desc_match = re.search(r'DESCRIPTION:\s*(.+)', doc_text)

            if hook_id_match:
                hook_id = hook_id_match.group(1).strip()
                desc = desc_match.group(1).strip() if desc_match else ""
                return {"hook_id": hook_id, "description": desc}
        except Exception as e:
            print(f"[!] 解析规则钩子文件头部异常 {file_path}: {e}")
        return None

    def _load_generate_func(self, file_path: str, module_name: str) -> Optional[Callable[[], str]]:
        """动态载入 Python 文件中的 generate() 函数"""
        try:
            spec = importlib.util.spec_from_file_location(module_name, file_path)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if hasattr(module, "generate") and callable(getattr(module, "generate")):
                    return getattr(module, "generate")
        except Exception as e:
            print(f"[!] 载入规则钩子模块失败 {file_path}: {e}")
        return None

    def has_hook(self, hook_id: str) -> bool:
        """检查是否存在指定 ID 的公共规则钩子"""
        return hook_id in self._hooks

    def get_hook(self, hook_id: str) -> Optional[Callable[[], str]]:
        """获取指定 ID 的规则钩子生成函数"""
        return self._hooks.get(hook_id)

    def execute_hook(self, hook_id: str) -> str:
        """直接路由执行公共规则钩子"""
        func = self._hooks.get(hook_id)
        if func:
            return str(func())
        raise ValueError(f"Unknown rule hook: '{hook_id}'")

    def list_hooks(self) -> List[Dict[str, str]]:
        """返回所有已注册钩子的列表"""
        return [
            {"id": hid, "description": self._descriptions.get(hid, "")}
            for hid in sorted(self._hooks.keys())
        ]

    def list_hook_ids(self) -> List[str]:
        """返回所有已注册钩子的 ID 列表"""
        return sorted(list(self._hooks.keys()))

    def render_prompt_catalog(self) -> str:
        """
        生成可直接嵌入大模型提示词的 Markdown 格式可用规则列表
        """
        lines = []
        for hid in sorted(self._hooks.keys()):
            desc = self._descriptions.get(hid, "No description available")
            lines.append(f"- `{hid}`: {desc}")
        return "\n".join(lines)
