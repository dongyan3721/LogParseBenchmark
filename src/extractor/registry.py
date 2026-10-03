"""
日志提取器注册中心与工厂调度器 (ExtractorRegistry)
基于注册表模式 (Registry Pattern) 实现日志提取器的解耦管理与自发现调度。
"""

import os
from typing import Dict, List, Type, Optional, Set
from src.extractor.base import BaseLogExtractor


class ExtractorRegistry:
    """
    日志提取器注册中心
    支持通过装饰器 @ExtractorRegistry.register 自动注册新增的语言提取器。
    """
    _extractors_by_lang: Dict[str, Type[BaseLogExtractor]] = {}
    _extractors_by_ext: Dict[str, Type[BaseLogExtractor]] = {}

    @classmethod
    def register(cls, extractor_cls: Type[BaseLogExtractor]) -> Type[BaseLogExtractor]:
        """注册提取器类"""
        lang = extractor_cls.language.lower()
        cls._extractors_by_lang[lang] = extractor_cls

        for ext in extractor_cls.supported_extensions:
            cls._extractors_by_ext[ext.lower()] = extractor_cls
        return extractor_cls

    @classmethod
    def get_by_language(cls, language: str) -> Optional[Type[BaseLogExtractor]]:
        """按语言名称获取提取器类"""
        return cls._extractors_by_lang.get(language.lower())

    @classmethod
    def get_by_extension(cls, extension: str) -> Optional[Type[BaseLogExtractor]]:
        """按文件后缀 (如 .java, .go) 获取对应的提取器类"""
        ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
        return cls._extractors_by_ext.get(ext)

    @classmethod
    def get_extractors_for_repo(cls, repo_path: str) -> List[Type[BaseLogExtractor]]:
        """
        智能探测指定代码仓库包含哪些语言的文件，并返回对应所有提取器类列表。
        完全对外部调用者屏蔽内部各种语言判断分支。
        """
        if not os.path.exists(repo_path):
            return []

        matched_classes: Set[Type[BaseLogExtractor]] = set()
        skip_dirs = {"vendor", "third_party", ".github", "build", "target"}

        for root, dirs, files in os.walk(repo_path):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                if ext in cls._extractors_by_ext:
                    matched_classes.add(cls._extractors_by_ext[ext])

            # 若已覆盖所有已注册提取器，提前退出遍历
            if len(matched_classes) == len(set(cls._extractors_by_ext.values())):
                break

        return sorted(list(matched_classes), key=lambda x: x.language)

    @classmethod
    def list_supported_languages(cls) -> List[str]:
        """返回已注册支持的语言列表"""
        return sorted(list(cls._extractors_by_lang.keys()))
