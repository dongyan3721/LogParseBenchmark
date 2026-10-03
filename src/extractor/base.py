"""
源码日志提取器抽象基类与接口协议 (BaseLogExtractor)
定义所有语言日志提取器的标准协议与模板方法生命周期。
"""

import os
from abc import ABC, abstractmethod
from typing import List, Optional, Set
from src.models import LogEntry
from src.config import get_config


class BaseLogExtractor(ABC):
    """
    源码日志提取器抽象基类 (接口协议)
    所有具体语言（Java, Go, Python, C++, Rust 等）的日志提取器均需遵循此规范。
    """

    # 子类需声明其支持的源码文件扩展名集合 (例如 {".java"} 或 {".go"})
    supported_extensions: Set[str] = set()

    # 语言标识符 (例如 "java", "go", "python")
    language: str = "generic"

    def __init__(self, repo_name: str, repo_path: str, max_context_tokens: Optional[int] = None):
        self.cfg = get_config()
        self.repo_name = repo_name
        self.repo_path = repo_path
        self.max_context_tokens = (
            max_context_tokens
            if max_context_tokens is not None
            else self.cfg.get("extractor.max_context_tokens", 5000)
        )
        self.skip_dirs = set(self.cfg.get("extractor.skip_dirs", ["vendor", "third_party", ".github", "build", "target"]))

    def supports_file(self, file_path: str) -> bool:
        """检查提取器是否支持解析特定文件"""
        ext = os.path.splitext(file_path)[1].lower()
        return ext in self.supported_extensions

    def is_target_file(self, filename: str) -> bool:
        """判断单个文件名是否为有效源码目标（子类可重写以过滤测试文件等）"""
        ext = os.path.splitext(filename)[1].lower()
        return ext in self.supported_extensions

    def find_source_files(self) -> List[str]:
        """按配置规则与后缀自动查找仓库下的有效源码文件"""
        matched_files = []
        for root, dirs, files in os.walk(self.repo_path):
            dirs[:] = [d for d in dirs if d not in self.skip_dirs]
            for f in files:
                if self.is_target_file(f):
                    matched_files.append(os.path.join(root, f))
        return matched_files

    @abstractmethod
    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """
        核心抽象方法：解析单个源码文件文本，提取 LogEntry 实体列表。
        每个 LogEntry 必须包含：log_id, repo, template, param_count, parameters,
        code_context, docstring, domain_tags 等标准字段。
        """
        pass

    def extract_repo(self) -> List[LogEntry]:
        """
        模板方法 (Template Method):
        统一负责文件定位、批量读取、异常捕获、统计日志输出与汇总组装。
        """
        all_entries: List[LogEntry] = []
        source_files = self.find_source_files()
        print(f"[{self.repo_name}][{self.language}] 发现 {len(source_files)} 个源文件，开始解析日志语句...")

        parsed_count = 0
        skipped_count = 0

        for file_path in source_files:
            rel_path = os.path.relpath(file_path, self.repo_path)
            try:
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                entries = self.extract_from_code(content, rel_path)
                all_entries.extend(entries)
                parsed_count += 1
            except Exception:
                skipped_count += 1

        print(f"[{self.repo_name}][{self.language}] 解析完成: 成功处理 {parsed_count} 个文件，跳过 {skipped_count} 个文件，共提取到 {len(all_entries)} 条日志。")
        return all_entries
