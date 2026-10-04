"""
TypeScript 源码日志提取器 (TypeScriptLogExtractor)
覆盖 TypeScript/JavaScript 常见日志调用形态（colyseus、Node 服务等）：
1. 框架日志器 `logger.info/warn/error/debug/trace(...)`（colyseus core 的 Logger 适配器）；
2. 控制台输出 `console.log/info/warn/error/debug(...)`；
3. 智能归一化：首参模板字符串拆出内插孔 `<*>`，后续字符串实参并入模板，
   非字面量实参标记为动态参数槽位，整体贴合浏览器/Node 控制台语义。
"""

import os
import re
from typing import List, Optional, Tuple, Dict, Any
from src.models import LogEntry
from src.config import get_config
from src.extractor.base import BaseLogExtractor
from src.extractor.registry import ExtractorRegistry
from src.extractor.common import (
    blank_strings_and_comments,
    split_args,
    find_matching_paren,
    parse_js_string,
    parse_template_literal,
    ScopeScanner,
    locate_scope,
    get_expanded_context,
    extract_preceding_comments,
    infer_domain_tags,
   make_log_id,
)


@ExtractorRegistry.register
class TypeScriptLogExtractor(BaseLogExtractor):
    """
    针对 TypeScript / JavaScript (logger / console 等) 的静态日志提取器。
    遵循 BaseLogExtractor 抽象协议并自动注册至 ExtractorRegistry。
    """

    language = "typescript"
    supported_extensions = {".ts", ".tsx", ".mts", ".cts"}

    # 日志方法 -> 规范级别
    LOG_LEVELS = {
        "log": "INFO", "info": "INFO", "warn": "WARN", "warning": "WARN",
        "error": "ERROR", "debug": "DEBUG", "trace": "TRACE", "fatal": "ERROR",
    }

    # 可信接收者关键词
    LOGGER_SEGMENTS = {"logger", "log", "console", "debug", "LOGGER", "Logger"}

    # 捕获链式接收者 . 方法( 调用点
    CALL_RE = re.compile(
        r'(?<![\w$])((?:[A-Za-z_$][\w$]*)(?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*\.\s*'
        r'(log|info|warn|warning|error|debug|trace|fatal)\s*\('
    )

    def is_target_file(self, filename: str) -> bool:
        ext = os.path.splitext(filename)[1].lower()
        if ext not in self.supported_extensions:
            return False
        lowered = filename.lower()
        # 排除测试与规格定义
        if lowered.endswith((".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx",
                             ".test.mts", ".spec.mts", ".test.js", ".spec.js")):
            return False
        return True

    def find_source_files(self) -> List[str]:
        skip = set(self.skip_dirs) | {"node_modules", "dist", "tests", "test", "__tests__"}
        matched = []
        for root, dirs, files in os.walk(self.repo_path):
            dirs[:] = [d for d in dirs if d not in skip]
            for f in files:
                if self.is_target_file(f):
                    matched.append(os.path.join(root, f))
        return matched

    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """解析单个 TS 源文件，提取 logger/console 日志语句及函数级上下文。"""
        entries: List[LogEntry] = []
        code_lines = code.splitlines()
        masked = blank_strings_and_comments(code, "typescript")
        scanner = ScopeScanner("typescript")
        scopes = scanner.scan(masked)

        for match in self.CALL_RE.finditer(masked):
            receiver = match.group(1)
            method = match.group(2)
            if not self._is_logger_receiver(receiver):
                continue

            open_paren = match.end() - 1
            close_paren = find_matching_paren(masked, open_paren)
            if close_paren == -1:
                continue

            args_str = code[open_paren + 1:close_paren]
            line_no = code[:match.start()].count("\n") + 1

            res = self._parse_console_args(args_str)
            if not res:
                continue
            template, params = res
            template = template.strip()
            if not template or len(template) < 2:
                continue
            # 跳过整段都是占位符/符号的无语义模板 (如 "<*> <*> → <*>")
            if not any(ch.isalnum() for ch in template):
                continue

            class_name, method_name, func_scope = locate_scope(scopes, line_no)
            if not class_name:
                class_name = os.path.splitext(os.path.basename(rel_path))[0]
            if not method_name:
                method_name = "unknown"

            context = get_expanded_context(code_lines, line_no, func_scope, self.max_context_tokens)
            docstring = extract_preceding_comments(code_lines, line_no, func_scope)
            logger_name = receiver.split(".")[-1].strip()
            log_id = make_log_id(self.repo_name, class_name, line_no, len(entries) + 1, rel_path)

            entries.append(LogEntry(
                log_id=log_id,
                repo=self.repo_name,
                file_path=rel_path,
                class_name=class_name,
                method_name=method_name,
                line_number=line_no,
                log_level=self.LOG_LEVELS.get(method.lower(), "INFO"),
                logger_name=logger_name,
                template=template,
                raw_pattern=template,
                param_count=template.count("<*>"),
                parameters=params,
                code_context=context,
                docstring=docstring,
                domain_tags=infer_domain_tags(rel_path, class_name, template),
            ))

        return entries

    def _is_logger_receiver(self, receiver: str) -> bool:
        """过滤可信的日志器接收者 (logger.* / this.logger.* / console.*)"""
        segments = [s.strip() for s in receiver.split(".")]
        for seg in segments:
            if seg in self.LOGGER_SEGMENTS:
                return True
        last = segments[-1]
        return last.endswith("Logger") or last.endswith("logger")

    def _parse_console_args(self, args_str: str) -> Optional[Tuple[str, List[str]]]:
        """
        按控制台语义解析实参：
        - 首参模板字符串：内插孔转 <*>；
        - 后续字符串字面量：并入模板文本；
        - 非字面量实参：<*> 动态参数。
        """
        args = split_args(args_str, "c_like")
        if not args:
            return None

        segments: List[str] = []
        params: List[str] = []
        has_text = False

        for i, arg in enumerate(args):
            arg = arg.strip()
            literal = parse_js_string(arg)
            if literal is not None:
                segments.append(literal)
                has_text = True
                continue
            if arg.startswith("`") and arg.endswith("`") and len(arg) >= 2:
                text, tparams = parse_template_literal(arg[1:-1])
                segments.append(text)
                params.extend(tparams)
                if text.strip(" <*>'\"`"):
                    has_text = True
                continue
            # 非字面量实参
            segments.append("<*>")
            params.append(arg)

        if not has_text:
            return None
        return " ".join(segments), params
