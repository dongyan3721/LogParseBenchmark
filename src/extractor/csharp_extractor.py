"""
C# 源码日志提取器 (CSharpLogExtractor)
覆盖 OpenRA 等 C# 项目消费的框架统一日志入口
`Log.Write(channel, message)`：
1. 插值串 $"..."：{expr} / {expr:format} 插值孔归一为 <*>；
2. 字符串拼接 "a " + ex + b：串联段拼入模板，动态段标记为 <*>；
3. string.Format("fmt {0}", a)：格式化占位转换为 <*>；
4. 普通字面量直接作为模板（regex 模板/异常对象入参因无静态文本被过滤）；
5. 按通道分级（debug/sync/exception/perf 等），提取函数级上下文与前置注释。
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
    parse_csharp_interpolated,
    ScopeScanner,
    locate_scope,
    get_expanded_context,
    extract_preceding_comments,
    infer_domain_tags,
   make_log_id,
)


@ExtractorRegistry.register
class CSharpLogExtractor(BaseLogExtractor):
    """
    针对 C# (OpenRA Log.Write 等) 的静态日志提取器。
    遵循 BaseLogExtractor 抽象协议并自动注册至 ExtractorRegistry。
    """

    language = "csharp"
    supported_extensions = {".cs"}

    CALL_RE = re.compile(r'(?<![\w.>])Log\s*\.\s*Write\s*\(')

    # 通道级别映射（未命中时默认 INFO）
    CHANNEL_LEVELS = {
        "debug": "DEBUG",
        "sync": "TRACE",
        "traitreport": "DEBUG",
        "exception": "ERROR",
        "install": "INFO",
        "server": "INFO",
        "client": "INFO",
        "graphics": "INFO",
        "sound": "INFO",
        "nat": "INFO",
        "perf": "INFO",
        "geoip": "INFO",
        "lua": "INFO",
        "utility": "INFO",
        "assetbrowser": "INFO",
    }

    def is_target_file(self, filename: str) -> bool:
        return filename.endswith(".cs")

    def find_source_files(self) -> List[str]:
        """查找 C# 源文件，跳过测试工程与生成代码"""
        skip = set(self.skip_dirs) | {"tests", "test", "__tests__"}
        matched = []
        for root, dirs, files in os.walk(self.repo_path):
            dirs[:] = [d for d in dirs if d not in skip and not d.endswith(".Test")]
            for f in files:
                if self.is_target_file(f):
                    # OpenRA.Test / *.Test 目录下的单元测试单独剔除
                    parts = set(os.path.normpath(root).split(os.sep))
                    if "OpenRA.Test" in parts or "Tests" in parts:
                        continue
                    matched.append(os.path.join(root, f))
        return matched

    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """解析单个 C# 源文件，提取 Log.Write 调用与函数级上下文。"""
        entries: List[LogEntry] = []
        code_lines = code.splitlines()
        masked = blank_strings_and_comments(code, "csharp")
        scanner = ScopeScanner("csharp")
        scopes = scanner.scan(masked)

        for match in self.CALL_RE.finditer(masked):
            open_paren = match.end() - 1
            close_paren = find_matching_paren(masked, open_paren)
            if close_paren == -1:
                continue

            args_str = code[open_paren + 1:close_paren]
            line_no = code[:match.start()].count("\n") + 1

            res = self._parse_call(args_str)
            if not res:
                continue
            channel, template, params = res
            template = template.strip()
            if not template or len(template) < 2:
                continue
            if not any(ch.isalnum() for ch in template):
                continue

            class_name, method_name, func_scope = locate_scope(scopes, line_no)
            if not class_name:
                class_name = os.path.splitext(os.path.basename(rel_path))[0]
            if not method_name:
                method_name = "unknown"

            context = get_expanded_context(code_lines, line_no, func_scope, self.max_context_tokens)
            docstring = extract_preceding_comments(code_lines, line_no, func_scope)
            log_id = make_log_id(self.repo_name, class_name, line_no, len(entries) + 1, rel_path)

            entries.append(LogEntry(
                log_id=log_id,
                repo=self.repo_name,
                file_path=rel_path,
                class_name=class_name,
                method_name=method_name,
                line_number=line_no,
                log_level=self.CHANNEL_LEVELS.get(channel.lower(), "INFO"),
                logger_name=channel,
                template=template,
                raw_pattern=template,
                param_count=template.count("<*>"),
                parameters=params,
                code_context=context,
                docstring=docstring,
                domain_tags=infer_domain_tags(rel_path, class_name, template),
            ))

        return entries

    # ------------------------------------------------------------------
    # 调用实参解析
    # ------------------------------------------------------------------

    def _parse_call(self, args_str: str) -> Optional[Tuple[str, str, List[str]]]:
        """解析 Log.Write(channel, message) 实参"""
        args = split_args(args_str, "c_like")
        if len(args) < 2:
            return None

        channel_arg = args[0].strip()
        channel_match = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', channel_arg)
        if channel_match:
            channel = channel_match.group(1)
        elif re.fullmatch(r'[A-Za-z_]\w*(\.\w+)*', channel_arg):
            # channel 为变量（如 name），尽量使用字段名做标签
            channel = channel_arg
        else:
            return None

        message = self._parse_message(args[1].strip())
        if message is None:
            return None
        template, params = message
        return channel, template, params

    def _parse_message(self, expr: str) -> Optional[Tuple[str, List[str]]]:
        """解析消息表达式为 (模板, 参数列表)"""
        expr = expr.strip()

        # string.Format(...) 格式化风格
        if expr.startswith("string.Format(") or expr.startswith("String.Format("):
            return self._parse_string_format(expr)

        # 简单字面量
        literal = self._parse_literal(expr)
        if literal is not None:
            return literal

        # 顶层 + 拼接
        if self._has_top_level_plus(expr):
            return self._parse_concat(expr)

        return None

    def _parse_literal(self, expr: str) -> Optional[Tuple[str, List[str]]]:
        """支持 "..." / @"..." / $"..." / $@"..." / @$"..." 等字面量"""
        m = re.fullmatch(r'([$@]{0,2})"((?:[^"\\]|\\.|"")*)"', expr, re.DOTALL)
        if not m:
            return None
        interpolated = "$" in m.group(1)
        verbatim = "@" in m.group(1)
        body = m.group(2)
        if interpolated:
            return parse_csharp_interpolated(body)
        if verbatim:
            body = body.replace('""', '"')
        return body, []

    def _parse_concat(self, expr: str) -> Optional[Tuple[str, List[str]]]:
        """拆解顶层 + 串联的消息段"""
        parts: List[str] = []
        params: List[str] = []
        has_text = False
        for seg in self._split_top(expr, "+"):
            seg = seg.strip()
            lit = self._parse_literal(seg)
            if lit is None:
                parts.append("<*>")
                params.append(seg)
                continue
            parts.append(lit[0])
            params.extend(lit[1])
            if lit[0].strip(" <*>'\"`"):
                has_text = True
        if not has_text or not parts:
            return None
        return "".join(parts), params

    def _parse_string_format(self, expr: str) -> Optional[Tuple[str, List[str]]]:
        """解析 string.Format("{0} ...", a, b) 调用"""
        open_paren = expr.index("(")
        close_paren = find_matching_paren(expr, open_paren)
        if close_paren == -1:
            return None
        args = split_args(expr[open_paren + 1:close_paren], "c_like")
        if not args:
            return None
        # 允许 string.Format(CultureInfo.InvariantCulture, "...", ...)
        fmt_arg = args[0]
        rest = args[1:]
        m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', fmt_arg, re.DOTALL)
        if not m:
            if args and args[0].endswith(",") or len(args) >= 2:
                # 退化到常见形态: string.Format(CultureInfo.InvariantCulture, "fmt", ...)
                direct = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', args[1], re.DOTALL) if len(args) >= 2 else None
                if not direct:
                    return None
                fmt, rest = args[1][1:-1], args[2:]
            else:
                return None
        else:
            fmt = m.group(1)

        # 参数名存在性校验有序 {0}/{1} 槽位
        parts: List[str] = []
        params: List[str] = []
        idx = 0
        for p in re.split(r'(\{[^}]+\})', fmt):
            hm = re.fullmatch(r'\{(\d+)(?::[^}]+)?\}', p)
            if p and not hm:
                parts.append(p)
            elif hm:
                parts.append("<*>")
                if idx < len(rest):
                    params.append(rest[idx])
                    idx += 1
                else:
                    params.append("unknown")
        template = "".join(parts).rstrip("\n\r")
        return template, params

    @staticmethod
    def _split_top(expr: str, sep: str) -> List[str]:
        """按顶层分隔符切分（引号/括号感知）"""
        parts: List[str] = []
        current: List[str] = []
        depth = 0
        in_str = False
        verbatim = False
        i = 0
        while i < len(expr):
            ch = expr[i]
            if in_str:
                current.append(ch)
                if verbatim:
                    if ch == '"':
                        if i + 1 < len(expr) and expr[i + 1] == '"':
                            current.append(expr[i + 1])
                            i += 1
                        else:
                            in_str = False
                            verbatim = False
                else:
                    if ch == "\\":
                        if i + 1 < len(expr):
                            current.append(expr[i + 1])
                            i += 1
                    elif ch == '"':
                        in_str = False
            else:
                if ch == '"':
                    in_str = True
                    current.append(ch)
                    if i > 0 and expr[i - 1] == "@":
                        verbatim = True
                elif ch == "$" and i + 1 < len(expr) and expr[i + 1] in ('"', "@"):
                    current.append(ch)
                    i += 1
                    if expr[i] == "@":
                        current.append(expr[i])
                        i += 1
                        verbatim = True
                    in_str = True
                    current.append(expr[i])
                elif ch in "([{":
                    depth += 1
                    current.append(ch)
                elif ch in ")]}":
                    depth -= 1
                    current.append(ch)
                elif ch == sep and depth == 0:
                    parts.append("".join(current))
                    current = []
                else:
                    current.append(ch)
            i += 1
        parts.append("".join(current))
        return [p.strip() for p in parts if p.strip()]

    @staticmethod
    def _has_top_level_plus(expr: str) -> bool:
        depth = 0
        in_str = False
        i = 0
        while i < len(expr):
            ch = expr[i]
            if in_str:
                if ch == "\\":
                    i += 1
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    depth -= 1
                elif ch == "+" and depth == 0:
                    return True
            i += 1
        return False
