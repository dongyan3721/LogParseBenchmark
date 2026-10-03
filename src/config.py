"""
全局配置管理器 (Configuration Manager)
统一读取并解析根目录下的 config.yml，向各个功能子系统分发非敏感超参和配置路径。
支持路径点分查询 (如 get("llm.max_tokens", default=2048)) 与热加载回退保障。
"""

import os
import yaml
from typing import Any, Dict, Optional

# 获取项目根目录绝对路径
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_PATH = os.path.join(ROOT_DIR, "config.yml")


class AppConfig:
    """
    单例配置管理类，管理系统非敏感配置项
    """
    _instance: Optional["AppConfig"] = None

    def __init__(self, config_path: str = DEFAULT_CONFIG_PATH):
        self.config_path = config_path
        self._config: Dict[str, Any] = self._load_config(config_path)

    @classmethod
    def get_instance(cls, config_path: Optional[str] = None) -> "AppConfig":
        if cls._instance is None:
            cls._instance = cls(config_path or DEFAULT_CONFIG_PATH)
        return cls._instance

    def _load_config(self, path: str) -> Dict[str, Any]:
        """读取 YAML 配置文件"""
        if not os.path.exists(path):
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                return data or {}
        except Exception as e:
            print(f"[!] 读取配置文件 {path} 异常: {e}，将采用默认硬编码回退配置")
            return {}

    def get(self, key_path: str, default: Any = None) -> Any:
        """
        根据点分路径获取配置项，例如：
        config.get("llm.batch_prompt_token_limit", 64000)
        config.get("storage.db_path", "data/knowledge_base.db")
        """
        keys = key_path.split(".")
        val = self._config
        for k in keys:
            if isinstance(val, dict) and k in val:
                val = val[k]
            else:
                return default
        return val

    @property
    def raw_config(self) -> Dict[str, Any]:
        return self._config


def get_config(config_path: Optional[str] = None) -> AppConfig:
    """获取全局配置实例"""
    return AppConfig.get_instance(config_path)
