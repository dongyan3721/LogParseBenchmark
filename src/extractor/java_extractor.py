"""
Java 源码 AST 日志提取器
基于 javalang 语法解析器，静态遍历扫描 Java 代码仓库，提取 SLF4J / Log4j 日志调用、
自动还原静态 Oracle 模板（带 <*> 通配符）、抽取参数表达式及上下文信息。
"""

import os
import re
from typing import List, Optional, Tuple, Dict, Any
import javalang
from src.models import LogEntry


class JavaLogExtractor:
    """
    针对 Java 语言（SLF4J / Log4j 等主流框架）的静态日志提取器。
    """

    LOG_LEVELS = {"info", "debug", "warn", "error", "trace"}
    LOGGER_QUALIFIERS = {"log", "logger", "LOG", "LOGGER", "s_logger"}

    def __init__(self, repo_name: str, repo_path: str):
        self.repo_name = repo_name
        self.repo_path = repo_path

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
            # 过滤测试代码或生成代码以保证核心基准的代表性（可选）
            # 这里保留全部以保证召回率
            try:
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                entries = self.extract_from_code(content, rel_path)
                all_entries.extend(entries)
                parsed_count += 1
            except Exception as e:
                # 个别文件语法可能包含非常规方言或语法错误，记录并安全跳过
                skipped_count += 1

        print(f"[{self.repo_name}] 解析完成: 成功处理 {parsed_count} 个文件，跳过 {skipped_count} 个文件，共提取到 {len(all_entries)} 条日志。")
        return all_entries

    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """
        解析单个 Java 源文件文本，提取所有日志语句。
        """
        entries: List[LogEntry] = []
        try:
            tree = javalang.parse.parse(code)
        except Exception:
            # 若 javalang 解析语法树失败，降级为轻量词法/正则提取
            return self._fallback_regex_extract(code, rel_path)

        code_lines = code.splitlines()

        # 遍历所有方法调用节点
        entry_idx = 0
        for path, node in tree.filter(javalang.tree.MethodInvocation):
            if not node.member or node.member.lower() not in self.LOG_LEVELS:
                continue

            # 校验调用对象（如 LOG.info 或直接在继承 Logger 的类中调用 info）
            qualifier = node.qualifier or ""
            # 如果存在前缀且不在常见 logger 命名中，进一步过滤掉非日志函数（如 list.add, string.replace）
            if qualifier and qualifier not in self.LOGGER_QUALIFIERS and not qualifier.endswith("LOG") and not qualifier.endswith("Logger"):
                continue

            res = self._parse_arguments(node.arguments)
            if not res:
                continue

            template, raw_pattern, params = res
            if not template.strip():
                continue

            entry_idx += 1
            line_no = node.position.line if node.position else 0

            # 提取所属类名与方法名
            class_name = self._get_enclosing_class(path)
            method_name = self._get_enclosing_method(path)

            # 提取上下文代码段（前后 5 行）
            context_snippet = self._get_code_context(code_lines, line_no)

            log_id = f"{self.repo_name}_{class_name}_L{line_no}_{entry_idx}"

            entry = LogEntry(
                log_id=log_id,
                repo=self.repo_name,
                file_path=rel_path,
                class_name=class_name,
                method_name=method_name,
                line_number=line_no,
                log_level=node.member.upper(),
                logger_name=qualifier or "this",
                template=template,
                raw_pattern=raw_pattern,
                param_count=len(params),
                parameters=params,
                code_context=context_snippet,
                docstring=self._extract_docstring(code_lines, line_no),
                domain_tags=self._infer_domain_tags(rel_path, class_name, template)
            )
            entries.append(entry)

        return entries

    def _parse_arguments(self, arguments: Optional[List[Any]]) -> Optional[Tuple[str, str, List[str]]]:
        """
        解析日志调用的实参列表，区分 SLF4J 占位符、字符串拼接以及多参数情形。
        返回：(Oracle模板, 原始Pattern, 参数表达式列表)
        """
        if not arguments:
            return None

        first = arguments[0]
        extra_args = arguments[1:]

        # 处理首参数为 SLF4J Marker 的情况：如 LOG.info(Marker, "format {}", arg)
        if isinstance(first, javalang.tree.MemberReference) and extra_args and isinstance(extra_args[0], javalang.tree.Literal):
            first = extra_args[0]
            extra_args = extra_args[1:]

        # 模式 1: 首参数为字符串字面量（SLF4J 经典占位符 {} 模式）
        if isinstance(first, javalang.tree.Literal) and isinstance(first.value, str) and first.value.startswith('"'):
            raw = first.value[1:-1]
            # 统计 {} 占位符数量
            placeholder_count = raw.count("{}")
            template = raw.replace("{}", "<*>")

            # 提取对应的实参表达式
            param_exprs = [self._stringify_node(a) for a in extra_args[:placeholder_count]]
            # 若 extra_args 数量多于占位符，且最后一个是异常 Throwable，可记录
            if len(extra_args) > placeholder_count:
                last_arg = self._stringify_node(extra_args[-1])
                if "e" in last_arg.lower() or "exception" in last_arg.lower():
                    param_exprs.append(f"Throwable:{last_arg}")

            return template, raw, param_exprs

        # 模式 2: 字符串通过 '+' 符号进行拼接（如 "Peer " + id + " connected"）
        if isinstance(first, javalang.tree.BinaryOperation) and first.operator == "+":
            template_parts = []
            param_exprs = []
            self._flatten_concat(first, template_parts, param_exprs)
            template = "".join(template_parts)
            return template, "", param_exprs

        return None

    def _flatten_concat(self, expr: Any, template_parts: List[str], param_exprs: List[str]):
        """递归平铺 Java 字符串加法表达式树"""
        if isinstance(expr, javalang.tree.BinaryOperation) and expr.operator == "+":
            self._flatten_concat(expr.operandl, template_parts, param_exprs)
            self._flatten_concat(expr.operandr, template_parts, param_exprs)
        elif isinstance(expr, javalang.tree.Literal) and isinstance(expr.value, str) and expr.value.startswith('"'):
            template_parts.append(expr.value[1:-1])
        else:
            template_parts.append("<*>")
            param_exprs.append(self._stringify_node(expr))

    def _stringify_node(self, node: Any) -> str:
        """将 AST 节点转换为可读的代码表达字符串"""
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

    def _get_enclosing_class(self, path: List[Any]) -> str:
        for p in reversed(path):
            if isinstance(p, (javalang.tree.ClassDeclaration, javalang.tree.InterfaceDeclaration)):
                return p.name
        return "UnknownClass"

    def _get_enclosing_method(self, path: List[Any]) -> str:
        for p in reversed(path):
            if isinstance(p, (javalang.tree.MethodDeclaration, javalang.tree.ConstructorDeclaration)):
                return p.name
        return "unknown"

    def _get_code_context(self, lines: List[str], line_no: int, window: int = 4) -> str:
        """截取日志调用处前后数行的代码片段作为上下文"""
        if line_no <= 0 or not lines:
            return ""
        start = max(0, line_no - window - 1)
        end = min(len(lines), line_no + window)
        return "\n".join(lines[start:end])

    def _extract_docstring(self, lines: List[str], line_no: int) -> str:
        """尝试查找打印语句上方最近的注释"""
        if line_no <= 1 or not lines:
            return ""
        comments = []
        idx = line_no - 2  # 前一行 (0-indexed)
        while idx >= 0:
            line = lines[idx].strip()
            if line.startswith("//") or line.startswith("*") or line.startswith("/*"):
                comments.insert(0, line)
                idx -= 1
            else:
                break
        return " ".join(comments)

    def _infer_domain_tags(self, file_path: str, class_name: str, template: str) -> List[str]:
        """根据路径、类名及模板提取领域标签（用于 RAG 粗筛）"""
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
        """备用正则提取器：当某些复杂或高版本 Java 文件使 AST 失败时兜底"""
        entries = []
        pattern = re.compile(r'(LOG|logger|log)\.(info|debug|warn|error|trace)\s*\((.*?)\);', re.DOTALL)
        for i, match in enumerate(pattern.finditer(code)):
            level = match.group(2).upper()
            raw_args = match.group(3).strip()
            # 简单抽取出第一个字符串
            str_match = re.search(r'"(.*?)"', raw_args)
            if str_match:
                raw_str = str_match.group(1)
                tmpl = raw_str.replace("{}", "<*>")
                line_no = code[:match.start()].count("\n") + 1
                entries.append(LogEntry(
                    log_id=f"{self.repo_name}_fallback_L{line_no}_{i}",
                    repo=self.repo_name,
                    file_path=rel_path,
                    class_name="FallbackClass",
                    method_name="fallback",
                    line_number=line_no,
                    log_level=level,
                    logger_name=match.group(1),
                    template=tmpl,
                    raw_pattern=raw_str,
                    param_count=tmpl.count("<*>"),
                    parameters=[],
                    code_context=raw_args[:100],
                    docstring="",
                    domain_tags=self._infer_domain_tags(rel_path, "", tmpl)
                ))
        return entries

    def _find_java_files(self) -> List[str]:
        """查找指定仓库下所有 .java 文件"""
        java_files = []
        for root, _, files in os.walk(self.repo_path):
            for file in files:
                if file.endswith(".java"):
                    java_files.append(os.path.join(root, file))
        return java_files
