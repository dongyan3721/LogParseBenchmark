"""
Java 源码 AST 日志提取器 (增强版)
基于 javalang 语法解析器，静态遍历扫描 Java 代码仓库，提取 SLF4J / Log4j 日志调用、
自动还原静态 Oracle 模板（带 <*> 通配符）、抽取参数表达式。
增强功能：
1. 提取内联该打印语句的完整函数本身（≤ 5000 Token 时全量获取）；
2. 当函数体超过 5000 Token 时，截取打印语句上下各约 2500 Token 并保留函数签名作为关键上下文；
3. 支持提取方法级 JavaDoc 注释以增强 LLM 语义理解。
"""

import os
import re
from typing import List, Optional, Tuple, Dict, Any
import javalang
from src.models import LogEntry
from src.config import get_config
from src.extractor.base import BaseLogExtractor
from src.extractor.registry import ExtractorRegistry
from src.extractor.common import make_log_id


@ExtractorRegistry.register
class JavaLogExtractor(BaseLogExtractor):
    """
    针对 Java 语言（SLF4J / Log4j 等主流框架）的静态日志提取器。
    遵循 BaseLogExtractor 抽象协议并自动注册至 ExtractorRegistry。
    """

    language = "java"
    supported_extensions = {".java"}

    LOG_LEVELS = {"info", "debug", "warn", "error", "trace", "severe", "warning",
                  "fine", "finer", "finest", "config", "log"}
    LOGGER_QUALIFIERS = {"log", "logger", "LOG", "LOGGER", "s_logger"}

    # 方法名 -> 标准日志级别 (兼容 SLF4J/Log4j 与 java.util.logging 风格)
    MEMBER_LEVEL_MAP = {
        "info": "INFO", "debug": "DEBUG", "warn": "WARN", "warning": "WARN",
        "error": "ERROR", "severe": "ERROR", "trace": "TRACE",
        "fine": "DEBUG", "finer": "DEBUG", "finest": "DEBUG", "config": "INFO",
    }

    # java.util.logging.Level.XXX -> 标准日志级别
    JUL_LEVEL_MAP = {
        "SEVERE": "ERROR", "WARNING": "WARN", "INFO": "INFO", "CONFIG": "INFO",
        "FINE": "DEBUG", "FINER": "DEBUG", "FINEST": "DEBUG", "OFF": "ERROR",
    }

    def __init__(self, repo_name: str, repo_path: str, max_context_tokens: Optional[int] = None):
        self.cfg = get_config()
        self.repo_name = repo_name
        self.repo_path = repo_path
        self.max_context_tokens = max_context_tokens if max_context_tokens is not None else self.cfg.get("extractor.max_context_tokens", 5000)

    def extract_repo(self) -> List[LogEntry]:
        """
        全量扫描仓库下的所有 .java 文件并提取所有日志条目。
        """
        all_entries: List[LogEntry] = []
        java_files = self._find_java_files()
        print(f"[{self.repo_name}] 发现 {len(java_files)} 个 Java 源文件，开始进行 AST 解析...")

        parsed_count = 0
        skipped_count = 0

        for file_path in java_files:
            rel_path = os.path.relpath(file_path, self.repo_path)
            try:
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                entries = self.extract_from_code(content, rel_path)
                all_entries.extend(entries)
                parsed_count += 1
            except Exception:
                skipped_count += 1

        print(f"[{self.repo_name}] 解析完成: 成功处理 {parsed_count} 个文件，跳过 {skipped_count} 个文件，共提取到 {len(all_entries)} 条日志。")
        return all_entries

    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """
        解析单个 Java 源文件文本，提取所有日志语句及函数级扩展上下文。
        """
        entries: List[LogEntry] = []
        try:
            tree = javalang.parse.parse(code)
        except Exception:
            return self._fallback_regex_extract(code, rel_path)

        code_lines = code.splitlines()

        entry_idx = 0
        for path, node in tree.filter(javalang.tree.MethodInvocation):
            if not node.member or node.member.lower() not in self.LOG_LEVELS:
                continue

            qualifier = node.qualifier or ""
            if qualifier and qualifier not in self.LOGGER_QUALIFIERS and not qualifier.endswith("LOG") and not qualifier.endswith("Logger") and not qualifier.endswith("logger"):
                continue

            # JUL 显式级别调用 logger.log(Level.SEVERE, "msg", ...)：首参为级别
            parse_arguments = node.arguments
            if node.member.lower() == "log":
                if not node.arguments or len(node.arguments) < 2:
                    continue
                log_level = self._map_java_level(node.arguments[0])
                parse_arguments = node.arguments[1:]
            else:
                log_level = self.MEMBER_LEVEL_MAP.get(node.member.lower(), node.member.upper())

            res = self._parse_arguments(parse_arguments)
            if not res:
                continue

            template, raw_pattern, params = res
            if not template.strip():
                continue

            entry_idx += 1
            line_no = node.position.line if node.position else 0

            # 提取所属类名与方法节点
            class_name = self._get_enclosing_class(path)
            method_node = self._get_enclosing_method_node(path)
            method_name = method_node.name if method_node else "unknown"

            # 提取扩充后的上下文：包含函数本身（5000 Token 上限）
            context_snippet = self._get_expanded_context(code_lines, line_no, method_node)

            # 提取注释（优先方法级 JavaDoc，退而求其次打印行前注释）
            docstring = self._extract_comments(code_lines, line_no, method_node)

            log_id = make_log_id(self.repo_name, class_name, line_no, entry_idx, rel_path)

            entry = LogEntry(
                log_id=log_id,
                repo=self.repo_name,
                file_path=rel_path,
                class_name=class_name,
                method_name=method_name,
                line_number=line_no,
                log_level=log_level,
                logger_name=qualifier or "this",
                template=template,
                raw_pattern=raw_pattern,
                param_count=template.count("<*>"),
                parameters=params,
                code_context=context_snippet,
                docstring=docstring,
                domain_tags=self._infer_domain_tags(rel_path, class_name, template)
            )
            entries.append(entry)

        return entries

    def _get_expanded_context(
        self,
        lines: List[str],
        log_line_no: int,
        method_node: Optional[Any]
    ) -> str:
        """
        获取扩充后的代码上下文：
        - 若函数总 Token <= 5000，获取整个函数体；
        - 若函数总 Token > 5000，获取打印语句上下各约 2500 Token 范围，并保留函数签名头。
        """
        if not lines or log_line_no <= 0:
            return ""

        if not method_node or not method_node.position:
            # 不在常规方法内（如静态初始化块），截取打印语句上下行
            start = max(0, log_line_no - 20)
            end = min(len(lines), log_line_no + 20)
            return "\n".join(lines[start:end])

        m_start = method_node.position.line
        m_start, m_end = self._extract_method_bounds(lines, m_start)

        method_lines = lines[m_start - 1 : m_end]
        method_code = "\n".join(method_lines)

        # 估算 Token 数量 (代码中约 4 字符对应 1 Token)
        approx_tokens = len(method_code) // 4
        if approx_tokens <= self.max_context_tokens:
            # 函数行数适中，直接返回完整函数代码
            return method_code

        # 函数超长（> 5000 Token），以打印语句为中心截取上下各 2500 Token
        chars_budget = self.max_context_tokens * 4
        half_chars = chars_budget // 2

        log_idx = log_line_no - 1
        start_idx = log_idx
        accum_chars = 0
        while start_idx > m_start - 1 and accum_chars < half_chars:
            start_idx -= 1
            accum_chars += len(lines[start_idx]) + 1

        end_idx = log_idx
        accum_chars = 0
        while end_idx < m_end and accum_chars < half_chars:
            accum_chars += len(lines[end_idx]) + 1
            end_idx += 1

        # 提取函数签名作为头部背景
        sig_end = min(m_start + 3, m_end)
        signature = "\n".join(lines[m_start - 1 : sig_end])
        body_slice = "\n".join(lines[start_idx : end_idx])

        return f"// [Enclosing Method Signature]\n{signature}\n// ... [Context Window Around Log Line {log_line_no}] ...\n{body_slice}"

    def _extract_method_bounds(self, lines: List[str], start_line: int) -> Tuple[int, int]:
        """
        利用大括号配对算法定位 Java 方法体的准确起止行号 (1-indexed)。
        """
        idx = max(0, start_line - 1)
        depth = 0
        found_brace = False
        in_block_comment = False

        for i in range(idx, len(lines)):
            line = lines[i]
            j = 0
            in_string = False
            in_char = False
            while j < len(line):
                ch = line[j]
                if not in_string and not in_char:
                    if not in_block_comment and j + 1 < len(line) and line[j:j+2] == '//':
                        break
                    if not in_block_comment and j + 1 < len(line) and line[j:j+2] == '/*':
                        in_block_comment = True
                        j += 2
                        continue
                    if in_block_comment:
                        if j + 1 < len(line) and line[j:j+2] == '*/':
                            in_block_comment = False
                            j += 2
                        else:
                            j += 1
                        continue

                if in_block_comment:
                    j += 1
                    continue

                if ch == '"' and not in_char and (j == 0 or line[j-1] != '\\'):
                    in_string = not in_string
                elif ch == "'" and not in_string and (j == 0 or line[j-1] != '\\'):
                    in_char = not in_char
                elif not in_string and not in_char:
                    if ch == '{':
                        depth += 1
                        found_brace = True
                    elif ch == '}':
                        depth -= 1
                        if found_brace and depth == 0:
                            return start_line, i + 1
                j += 1

        # 若未找到配对大括号，安全兜底截取
        return start_line, min(len(lines), start_line + 40)

    def _map_java_level(self, node: Any) -> str:
        """将 java.util.logging.Level.XXX 级别表达式映射为标准日志级别"""
        if isinstance(node, javalang.tree.MemberReference):
            return self.JUL_LEVEL_MAP.get((node.member or "").upper(), "INFO")
        return "INFO"

    def _get_enclosing_class(self, path: List[Any]) -> str:
        for p in reversed(path):
            if isinstance(p, (javalang.tree.ClassDeclaration, javalang.tree.InterfaceDeclaration)):
                return p.name
        return "UnknownClass"

    def _get_enclosing_method_node(self, path: List[Any]) -> Optional[Any]:
        for p in reversed(path):
            if isinstance(p, (javalang.tree.MethodDeclaration, javalang.tree.ConstructorDeclaration)):
                return p
        return None

    def _extract_comments(self, lines: List[str], line_no: int, method_node: Optional[Any]) -> str:
        """优先提取方法前部的 JavaDoc 注释，若无则提取打印行上方的单行注释"""
        comments = []
        target_line = method_node.position.line if (method_node and method_node.position) else line_no

        idx = target_line - 2
        while idx >= 0 and len(comments) < 15:
            line = lines[idx].strip()
            if line.startswith("//") or line.startswith("*") or line.startswith("/*") or line.startswith("*/"):
                comments.insert(0, line)
                idx -= 1
            else:
                break
        return " ".join(comments)

    def _normalize_placeholders(self, raw: str) -> Tuple[str, int]:
        """
        归一化 Java 生态中并存的多种占位符风格为 <*> 通配符，返回 (模板, 槽位数)。

        支持三类占位符共存（按出现位置逐个扫描，先匹配优先）：
        1. {}            SLF4J / Logback / Log4j2 的默认风格
        2. %s %d %.2f ...  String.format / LogMessage.format 的 printf 风格
                        （JDK 9+ String.formatted、Spring 的占位符亦属此类）
        3. {0} {1}        java.text.MessageFormat 风格 (JDK System.Logger 等)
        """
        parts: List[str] = []
        count = 0
        last = 0
        i = 0
        n = len(raw)

        while i < n:
            # 跳过 {{ }} 转义
            if raw[i] == "{" and i + 1 < n and raw[i + 1] == "{":
                i += 2
                continue
            if raw[i] == "}" and i + 1 < n and raw[i + 1] == "}":
                i += 2
                continue

            # {} 空花括号 (SLF4J)
            if raw[i] == "{" and i + 1 < n and raw[i + 1] == "}":
                parts.append(raw[last:i])
                parts.append("<*>")
                count += 1
                i += 2
                last = i
                continue

            # {0} {1,name} 索引风格 (MessageFormat)
            m = re.match(r'\{\d+(?:,[^}]*)?\}', raw[i:])
            if m:
                parts.append(raw[last:i])
                parts.append("<*>")
                count += 1
                i += m.end()
                last = i
                continue

            # printf 动词 (String.format): %s %d %.2f %-10s %08x %n 等
            if raw[i] == "%":
                m = re.match(r'%(?:%|[-+ 0#]*\d*(?:\.\d+)?(?:hh?|ll?|[Lj])?[a-zA-Z])', raw[i:])
                if not m:
                    i += 1
                    continue
                token = m.group(0)
                if token == "%%":
                    # %% 是转义字面百分号：跳过，其后文本由收尾阶段统一拼接
                    i += m.end()
                    continue
                # 排除 "50% of" 这类百分号后紧跟普通单词的误判：
                # 若 % 前后无空格分隔且后接字母，视为文案中的百分号
                prev_ch = raw[i - 1] if i > 0 else ""
                if (prev_ch.isalnum() and token[-1].isalpha()
                        and token[-1] not in "diouxXeEfFgGaAcspn"):
                    i += m.end()
                    continue
                parts.append(raw[last:i])
                parts.append("<*>")
                count += 1
                i += m.end()
                last = i
                continue

            i += 1

        parts.append(raw[last:])
        return "".join(parts).rstrip("\n\r"), count

    def _parse_arguments(self, arguments: Optional[List[Any]]) -> Optional[Tuple[str, str, List[str]]]:
        """解析日志调用的实参列表"""
        if not arguments:
            return None

        first = arguments[0]
        extra_args = arguments[1:]

        if isinstance(first, javalang.tree.MemberReference) and extra_args and isinstance(extra_args[0], javalang.tree.Literal):
            first = extra_args[0]
            extra_args = extra_args[1:]

        # 静态工厂方法形态: LogMessage.format("fmt %s", args...) / MessageFormat.format(...)
        # 这类包装把真正的格式串与实参包在内层调用中, 需下钻取其实参再统一处理
        if isinstance(first, javalang.tree.MethodInvocation):
            inner_args = list(first.arguments) if first.arguments else []
            if inner_args and isinstance(inner_args[0], javalang.tree.Literal) \
                    and isinstance(inner_args[0].value, str) \
                    and inner_args[0].value.startswith('"'):
                first = inner_args[0]
                extra_args = inner_args[1:]

        if isinstance(first, javalang.tree.Literal) and isinstance(first.value, str) and first.value.startswith('"'):
            raw = first.value[1:-1]
            template, placeholder_count = self._normalize_placeholders(raw)

            param_exprs = [self._stringify_node(a) for a in extra_args[:placeholder_count]]
            if len(extra_args) > placeholder_count:
                last_arg = self._stringify_node(extra_args[-1])
                if "e" in last_arg.lower() or "exception" in last_arg.lower():
                    param_exprs.append(f"Throwable:{last_arg}")

            return template, raw, param_exprs

        if isinstance(first, javalang.tree.BinaryOperation) and first.operator == "+":
            # 拼接形态: 字面量段中的占位符同样需归一为 <*>，并按总数对齐后续实参
            template_parts = []
            concat_params = []
            self._flatten_concat(first, template_parts, concat_params)
            literal_text = "".join(template_parts)
            template, placeholder_count = self._normalize_placeholders(literal_text)

            # 先取拼接表达式内的动态段，再按 {} 数量补齐调用级实参
            param_exprs = concat_params + [
                self._stringify_node(a) for a in extra_args[:max(0, placeholder_count - len(concat_params))]
            ]
            if len(extra_args) > placeholder_count:
                last_arg = self._stringify_node(extra_args[-1])
                if "e" in last_arg.lower() or "exception" in last_arg.lower():
                    param_exprs.append(f"Throwable:{last_arg}")

            raw = literal_text
            return template, raw, param_exprs

        return None

    def _flatten_concat(self, expr: Any, template_parts: List[str], param_exprs: List[str]):
        if isinstance(expr, javalang.tree.BinaryOperation) and expr.operator == "+":
            self._flatten_concat(expr.operandl, template_parts, param_exprs)
            self._flatten_concat(expr.operandr, template_parts, param_exprs)
        elif isinstance(expr, javalang.tree.Literal) and isinstance(expr.value, str) and expr.value.startswith('"'):
            template_parts.append(expr.value[1:-1])
        else:
            template_parts.append("<*>")
            param_exprs.append(self._stringify_node(expr))

    def _stringify_node(self, node: Any) -> str:
        if node is None:
            return ""
        if isinstance(node, javalang.tree.Literal):
            return str(node.value)
        if isinstance(node, javalang.tree.MemberReference):
            return (f"{node.qualifier}." if node.qualifier else "") + (node.member or "")
        if isinstance(node, javalang.tree.MethodInvocation):
            args_str = ", ".join(self._stringify_node(a) for a in (node.arguments or []))
            prefix = f"{node.qualifier}." if node.qualifier else ""
            return f"{prefix}{node.member}({args_str})"
        if isinstance(node, javalang.tree.BinaryOperation):
            return f"{self._stringify_node(node.operandl)} {node.operator} {self._stringify_node(node.operandr)}"
        return type(node).__name__

    def _infer_domain_tags(self, file_path: str, class_name: str, template: str) -> List[str]:
        tags = set()
        text = f"{file_path} {class_name} {template}".lower()
        keywords = {
            "network": ["connect", "disconnect", "socket", "port", "ip", "session", "channel"],
            "storage": ["snapshot", "txn", "transaction", "log", "wal", "flush", "commit", "disk"],
            "consensus": ["leader", "follower", "election", "vote", "quorum", "epoch", "znode"],
            "security": ["acl", "auth", "sasl", "kerberos", "permission", "ssl", "tls"],
            "lifecycle": ["startup", "shutdown", "init", "close", "start", "stop"]
        }
        for category, kw_list in keywords.items():
            if any(kw in text for kw in kw_list):
                tags.add(category)
        return list(tags)

    def _fallback_regex_extract(self, code: str, rel_path: str) -> List[LogEntry]:
        """
        javalang 语法树解析失败时的正则降级路径 (如 Java 8+ lambda / 新式泛型推断语法)。
        相比 AST 路径做两点补强：
        1. 括号配对而非贪婪匹配，支持 LogMessage.format(...) 等嵌套包装调用；
        2. 复用 _normalize_placeholders，使 %s / {0} / {} 三类占位符同样归一为 <*>
           并按槽位数对齐调用级实参。
        """
        entries: List[LogEntry] = []
        code_lines = code.splitlines()
        call_re = re.compile(
            r'\b(LOG|logger|log|LOGGER)\s*\.\s*'
            r'(info|debug|warn|error|trace|severe|warning|fine|log)\s*\('
        )
        entry_idx = 0

        for match in call_re.finditer(code):
            method = match.group(2).lower()
            open_paren = match.end() - 1
            close_paren = self._match_paren(code, open_paren)
            if close_paren == -1:
                continue
            raw_args = code[open_paren + 1:close_paren]

            # 提取首个字符串字面量作为格式串 (自动跳过 LogMessage.format( 等包装前缀)
            str_match = re.search(r'"((?:[^"\\]|\\.)*)"', raw_args)
            if not str_match:
                continue
            raw_str = str_match.group(1)
            template, slots = self._normalize_placeholders(raw_str)
            if not template.strip() or slots == 0:
                # 无槽位的静态日志仍保留，但参数列表为空
                if len(template.strip()) < 2:
                    continue

            # 按槽位数从格式串之后的实参中截取参数表达式
            tail = raw_args[str_match.end():]
            params = []
            for piece in self._split_toplevel_args(tail):
                piece = piece.strip()
                # 剔除包装调用残留的外层括号 (如 LogMessage.format("...", v) 的尾括号)
                piece = piece.strip("()").strip()
                if piece:
                    params.append(piece)
            params = params[:slots] if slots > 0 else []

            level = self.MEMBER_LEVEL_MAP.get(method, "INFO")
            line_no = code[:match.start()].count("\n") + 1
            class_name = os.path.splitext(os.path.basename(rel_path))[0]
            entry_idx += 1

            entries.append(LogEntry(
                log_id=make_log_id(self.repo_name, class_name, line_no, entry_idx, rel_path),
                repo=self.repo_name,
                file_path=rel_path,
                class_name=class_name,
                method_name="fallback",
                line_number=line_no,
                log_level=level,
                logger_name=match.group(1),
                template=template,
                raw_pattern=raw_str,
                param_count=template.count("<*>"),
                parameters=params,
                code_context=self._get_expanded_context(code_lines, line_no, None),
                docstring=self._extract_comments(code_lines, line_no, None),
                domain_tags=self._infer_domain_tags(rel_path, class_name, template)
            ))
        return entries

    @staticmethod
    def _match_paren(code: str, open_pos: int) -> int:
        """字符串感知的括号配对"""
        depth = 0
        i = open_pos
        n = len(code)
        while i < n:
            ch = code[i]
            if ch == '"':
                j = i + 1
                while j < n:
                    if code[j] == "\\":
                        j += 2
                    elif code[j] == '"':
                        j += 1
                        break
                    else:
                        j += 1
                i = j
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return i
            i += 1
        return -1

    @staticmethod
    def _split_toplevel_args(tail: str) -> List[str]:
        """按顶层逗号切分实参 (跳过字符串与嵌套括号)"""
        out: List[str] = []
        current: List[str] = []
        depth = 0
        i = 0
        n = len(tail)
        while i < n:
            ch = tail[i]
            if ch == '"':
                j = i + 1
                while j < n:
                    if tail[j] == "\\":
                        j += 2
                    elif tail[j] == '"':
                        j += 1
                        break
                    else:
                        j += 1
                current.append(tail[i:j])
                i = j
                continue
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 0:
                out.append("".join(current))
                current = []
                i += 1
                continue
            current.append(ch)
            i += 1
        if current:
            out.append("".join(current))
        return [a.strip() for a in out if a.strip()]

    def _find_java_files(self) -> List[str]:
        java_files = []
        for root, _, files in os.walk(self.repo_path):
            for file in files:
                if file.endswith(".java"):
                    java_files.append(os.path.join(root, file))
        return java_files
