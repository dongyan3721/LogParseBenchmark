"""
Python 源码日志提取器 (PythonLogExtractor)
基于 Python 内置 ast 语法树，静态提取 logging / loguru 等框架的日志调用，还原 Oracle 模板。
功能特性：
1. 识别 logging.getLogger 赋值、self.logger、模块级 logger 等主流日志器调用形态；
2. 支持 printf 风格 (%s/%d/%(name)s 等)、%% 运算符格式化、f-string、str.format() 与纯静态文本；
3. 函数内局部字符串常量传播 (Constant Folding)，自动还原 message = "..." 变量式日志模板；
4. 支持 logger.log(level, msg, ...) 显式级别调用与 TRACE_LOG_LEVEL 等常量级别解析；
5. 提取函数级上下文 (≤ 5000 Token)、docstring 与前置注释，并自动化标注领域标签。
"""

import os
import re
import ast
from typing import List, Optional, Tuple, Dict, Any
from src.models import LogEntry
from src.config import get_config
from src.extractor.base import BaseLogExtractor
from src.extractor.registry import ExtractorRegistry
from src.extractor.common import make_log_id


@ExtractorRegistry.register
class PythonLogExtractor(BaseLogExtractor):
    """
    针对 Python 语言 (logging / loguru 等) 的静态日志提取器。
    遵循 BaseLogExtractor 抽象协议并自动注册至 ExtractorRegistry。
    """

    language = "python"
    supported_extensions = {".py"}

    LOG_METHODS = {
        "debug": "DEBUG", "info": "INFO", "warning": "WARN", "warn": "WARN",
        "error": "ERROR", "critical": "ERROR", "exception": "ERROR", "fatal": "ERROR",
    }

    # 显式级别调用: logger.log(level, msg, ...)
    EXPLICIT_LEVEL_METHOD = "log"

    LOGGER_NAMES = {"logger", "log", "logging", "LOGGER", "LOG"}

    # Python printf 风格动词: %s, %d, %r, %-10s, %(name)s, %.2f, %% 等
    PY_FMT_RE = re.compile(r'%(\(\w+\))?[-#0 +]*(\d+|\*)?(\.(\d+|\*))?[diouxXeEfFgGcrsa%]')

    MAX_CONTEXT_TOKENS = 5000

    def __init__(self, repo_name: str, repo_path: str, max_context_tokens: Optional[int] = None):
        self.cfg = get_config()
        self.repo_name = repo_name
        self.repo_path = repo_path
        self.max_context_tokens = max_context_tokens if max_context_tokens is not None else self.cfg.get("extractor.max_context_tokens", 5000)
        self.skip_dirs = set(self.cfg.get("extractor.skip_dirs", ["vendor", "third_party", ".github", "build", "target"]))

    def is_target_file(self, filename: str) -> bool:
        """过滤测试文件与构建辅助脚本"""
        if not filename.endswith(".py"):
            return False
        if filename == "conftest.py" or filename.startswith("test_") or filename.endswith("_test.py"):
            return False
        return True

    def find_source_files(self) -> List[str]:
        """查找仓库内有效 Python 源文件，并跳过 tests/test 目录"""
        matched = []
        for root, dirs, files in os.walk(self.repo_path):
            dirs[:] = [d for d in dirs if d not in self.skip_dirs and d not in ("tests", "test", ".tox")]
            for f in files:
                if self.is_target_file(f):
                    matched.append(os.path.join(root, f))
        return matched

    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """
        解析单个 Python 源文件，提取所有日志语句及函数级上下文。
        """
        try:
            tree = ast.parse(code)
        except Exception:
            return self._fallback_regex_extract(code, rel_path)

        entries: List[LogEntry] = []
        code_lines = code.splitlines()

        module_env = self._collect_const_env(tree)
        logger_names = self._collect_logger_names(tree)
        parent_map = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        func_env_cache: Dict[int, Dict[str, str]] = {}

        entry_idx = 0
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue

            method = self._match_log_call(node, logger_names)
            if not method:
                continue

            line_no = getattr(node, "lineno", 0)
            func_node = self._enclosing_function(node, parent_map)
            class_name = self._enclosing_class_name(node, parent_map)
            method_name = func_node.name if isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)) else "unknown"

            # 该函数作用域内的字符串常量环境 (惰性构建并缓存)
            if func_node is not None and id(func_node) not in func_env_cache:
                func_env_cache[id(func_node)] = self._collect_const_env(func_node, base_env=module_env)
            env = func_env_cache.get(id(func_node), module_env) if func_node is not None else module_env

            # 解析日志级别与消息实参
            if method == self.EXPLICIT_LEVEL_METHOD:
                if len(node.args) < 2:
                    continue
                log_level = self._resolve_level(node.args[0], env)
                msg_expr = node.args[1]
                call_args = node.args[2:]
            else:
                log_level = self.LOG_METHODS[method]
                if not node.args:
                    continue
                msg_expr = node.args[0]
                call_args = node.args[1:]

            res = self._build_template(msg_expr, call_args, env)
            if not res:
                continue

            template, raw_pattern, params = res
            template = template.strip()
            if not template or len(template) < 2:
                continue

            entry_idx += 1
            context_snippet = self._get_expanded_context(code_lines, line_no, func_node)
            docstring = self._extract_docstring(func_node, class_name, code_lines, line_no)

            log_id = make_log_id(self.repo_name, class_name, line_no, entry_idx, rel_path)

            entry = LogEntry(
                log_id=log_id,
                repo=self.repo_name,
                file_path=rel_path,
                class_name=class_name,
                method_name=method_name,
                line_number=line_no,
                log_level=log_level,
                logger_name=self._receiver_name(node.func),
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

    # ------------------------------------------------------------------
    # 日志调用识别
    # ------------------------------------------------------------------

    def _match_log_call(self, node: ast.Call, logger_names: set) -> Optional[str]:
        """判断 Call 节点是否为日志调用，返回调用方法名 (如 info) 或 None"""
        func = node.func
        if not isinstance(func, ast.Attribute):
            return None
        method = func.attr
        if method not in self.LOG_METHODS and method != self.EXPLICIT_LEVEL_METHOD:
            return None
        return method if self._is_logger_receiver(func.value, logger_names) else None

    def _is_logger_receiver(self, value: ast.AST, logger_names: set) -> bool:
        """判断调用接收者是否为日志器 (logger / self.logger / logging.getLogger(...))"""
        if isinstance(value, ast.Name):
            return value.id in self.LOGGER_NAMES or value.id in logger_names or \
                value.id.endswith("logger") or value.id.endswith("Logger") or value.id.endswith("log")
        if isinstance(value, ast.Attribute):
            if value.attr in ("logger", "log", "LOGGER", "LOG", "logging"):
                return True
            return value.attr in logger_names
        if isinstance(value, ast.Call):
            # logging.getLogger(...) 链式直接调用
            return self._is_logger_receiver(value.func, logger_names)
        return False

    def _receiver_name(self, func: ast.AST) -> str:
        """还原日志器变量名字符串 (取调用接收者，如 logger / self.logger)"""
        recv = func.value if isinstance(func, ast.Attribute) else func
        if isinstance(recv, ast.Name):
            return recv.id
        if isinstance(recv, ast.Attribute):
            return f"{self._receiver_name(recv)}.{recv.attr}"
        return "logger"

    def _collect_logger_names(self, tree: ast.AST) -> set:
        """收集所有 logging.getLogger(...) / loguru 赋值目标变量名"""
        names = set()
        for node in ast.walk(tree):
            target = None
            value = None
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target, value = node.targets[0], node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                target, value = node.target, node.value
            if target is None or not isinstance(value, ast.Call):
                continue
            func = value.func
            is_factory = (
                (isinstance(func, ast.Attribute) and func.attr in ("getLogger", "get_logger", "New", "new"))
                or (isinstance(func, ast.Name) and func.id in ("getLogger", "get_logger"))
            )
            if not is_factory:
                continue
            if isinstance(target, ast.Name):
                names.add(target.id)
            elif isinstance(target, ast.Attribute):
                names.add(target.attr)
        return names

    # ------------------------------------------------------------------
    # 常量环境 (Constant Folding)
    # ------------------------------------------------------------------

    def _collect_const_env(self, node: ast.AST, base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """
        收集作用域内的纯字符串常量赋值 (按源码顺序，后者覆盖前者)，
        用于还原 message = "..." 变量式日志模板与 f-string 中的常量片段。
        """
        env: Dict[str, str] = dict(base_env or {})
        assigns = []
        for child in ast.walk(node):
            target = None
            value = None
            if isinstance(child, ast.Assign) and len(child.targets) == 1:
                target, value = child.targets[0], child.value
            elif isinstance(child, ast.AnnAssign) and child.value is not None:
                target, value = child.target, child.value
            if isinstance(target, ast.Name) and value is not None:
                assigns.append((getattr(child, "lineno", 0), target.id, value))
        # 按源码顺序折叠，后出现的赋值覆盖先前值
        for _, name, value in sorted(assigns, key=lambda x: x[0]):
            const = self._fold_to_str(value, env)
            if const is not None:
                env[name] = const
        return env

    def _fold_to_str(self, node: ast.AST, env: Dict[str, str]) -> Optional[str]:
        """尝试将表达式折叠为字符串常量，无法折叠时返回 None"""
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.Name):
            return env.get(node.id)
        if isinstance(node, ast.JoinedStr):
            parts = []
            for v in node.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    parts.append(v.value)
                elif isinstance(v, ast.FormattedValue):
                    folded = self._fold_to_str(v.value, env)
                    if folded is None:
                        return None
                    parts.append(folded)
                else:
                    return None
            return "".join(parts)
        return None

    # ------------------------------------------------------------------
    # 模板构建
    # ------------------------------------------------------------------

    def _build_template(
        self,
        msg_expr: ast.AST,
        call_args: List[ast.AST],
        env: Dict[str, str]
    ) -> Optional[Tuple[str, str, List[str]]]:
        """
        由消息表达式与附加实参构建 Oracle 模板。
        返回 (template, raw_pattern, parameters) 或 None。
        """
        args = [a for a in call_args if not (isinstance(a, ast.keyword))]
        params = [self._stringify(a) for a in args]

        # 1. 纯字符串常量 (含局部变量常量传播)
        folded = self._fold_to_str(msg_expr, env)
        if folded is not None:
            return self._template_from_literal(folded, params, folded)

        # 2. % 运算符格式化: "Error %s" % exc
        if isinstance(msg_expr, ast.BinOp) and isinstance(msg_expr.op, ast.Mod):
            left = self._fold_to_str(msg_expr.left, env)
            if left is not None:
                rhs = msg_expr.right
                if isinstance(rhs, ast.Tuple):
                    fmt_args = [self._stringify(e) for e in rhs.elts]
                else:
                    fmt_args = [self._stringify(rhs)]
                return self._template_from_literal(left, fmt_args, left)

        # 3. f-string: f"Uvicorn running on {host}:{port}"
        if isinstance(msg_expr, ast.JoinedStr):
            return self._template_from_joined(msg_expr, args, env)

        # 4. 字符串拼接: "prefix " + var + " suffix"
        if isinstance(msg_expr, ast.BinOp) and isinstance(msg_expr.op, ast.Add):
            return self._template_from_concat(msg_expr, env)

        # 5. str.format(): "Error {}" .format(exc)
        if isinstance(msg_expr, ast.Call) and isinstance(msg_expr.func, ast.Attribute) \
                and msg_expr.func.attr == "format":
            base = self._fold_to_str(msg_expr.func.value, env)
            if base is not None:
                template = self._brace_to_template(base)
                fmt_args = [self._stringify(a) for a in msg_expr.args] + \
                    [f"{kw.arg}={self._stringify(kw.value)}" for kw in msg_expr.keywords]
                return template, base, fmt_args

        return None

    def _template_from_literal(self, literal: str, params: List[str], raw: str) -> Tuple[str, str, List[str]]:
        """将 printf 风格格式串转换为 Oracle 模板，%% 还原为 %"""
        parts = []
        last_end = 0
        slot_count = 0
        for m in self.PY_FMT_RE.finditer(literal):
            token = m.group(0)
            parts.append(literal[last_end:m.start()])
            if token == "%%":
                parts.append("%")
            else:
                parts.append("<*>")
                slot_count += 1
            last_end = m.end()
        parts.append(literal[last_end:])
        template = "".join(parts)
        # 参数以模板实际槽位数为准截断/保留
        return template, raw, params[:slot_count] if slot_count else params[:0]

    def _template_from_joined(
        self,
        node: ast.JoinedStr,
        call_args: List[ast.AST],
        env: Dict[str, str]
    ) -> Optional[Tuple[str, str, List[str]]]:
        """f-string 模板化：动态片段变 <*>，可折叠常量片段内联，纯常量时按 printf 处理"""
        parts: List[str] = []
        params: List[str] = []
        all_const = True
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                folded = self._fold_to_str(v.value, env)
                if folded is not None:
                    parts.append(folded)
                else:
                    all_const = False
                    parts.append("<*>")
                    params.append(self._stringify(v.value))
            else:
                return None

        raw = ast.unparse(node) if hasattr(ast, "unparse") else "".join(parts)
        if all_const:
            return self._template_from_literal("".join(parts), [self._stringify(a) for a in call_args], raw)
        return "".join(parts), raw, params

    def _template_from_concat(self, node: ast.BinOp, env: Dict[str, str]) -> Optional[Tuple[str, str, List[str]]]:
        """字符串拼接模板化：字面量片段保留，动态片段变 <*>"""
        parts: List[str] = []
        params: List[str] = []

        def walk(n: ast.AST):
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
                walk(n.operandl)
                walk(n.operandr)
                return
            folded = self._fold_to_str(n, env)
            if folded is not None:
                parts.append(folded)
            else:
                parts.append("<*>")
                params.append(self._stringify(n))

        walk(node)
        raw = ast.unparse(node) if hasattr(ast, "unparse") else "".join(parts)
        return "".join(parts), raw, params

    def _brace_to_template(self, literal: str) -> str:
        """将 str.format 的 {} / {name} / {0} 占位符转换为 <*>"""
        return re.sub(r'\{\s*[a-zA-Z_0-9]*(?:\.[a-zA-Z_0-9]+)*\s*(?::[^}]*)?\}', '<*>', literal)

    # ------------------------------------------------------------------
    # 辅助解析
    # ------------------------------------------------------------------

    def _resolve_level(self, node: ast.AST, env: Dict[str, str]) -> str:
        """解析 logger.log(level, ...) 的级别实参"""
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return self._map_numeric_level(node.value)
        if isinstance(node, ast.Attribute):
            name = node.attr.upper()
        elif isinstance(node, ast.Name):
            name = node.id.upper()
            const = env.get(node.id)
            if const is not None:
                name = const.upper()
        else:
            name = ""
        if "SEVERE" in name or "CRITICAL" in name or "FATAL" in name or "ERROR" in name:
            return "ERROR"
        if "WARN" in name:
            return "WARN"
        if "INFO" in name:
            return "INFO"
        if "DEBUG" in name or "TRACE" in name or "FINE" in name or "NOTSET" in name:
            return "DEBUG"
        return "INFO"

    def _map_numeric_level(self, value: int) -> str:
        if value <= 5:
            return "DEBUG"
        if value <= 15:
            return "DEBUG"
        if value <= 25:
            return "INFO"
        if value <= 35:
            return "WARN"
        return "ERROR"

    def _enclosing_function(self, node: ast.AST, parent_map: dict) -> Optional[ast.AST]:
        cur = node
        while id(cur) in parent_map:
            cur = parent_map[id(cur)]
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return cur
        return None

    def _enclosing_class_name(self, node: ast.AST, parent_map: dict) -> str:
        cur = node
        while id(cur) in parent_map:
            cur = parent_map[id(cur)]
            if isinstance(cur, ast.ClassDef):
                return cur.name
        return "module"

    def _stringify(self, node: ast.AST) -> str:
        """将参数表达式字符串化 (供 LLM 与元数据使用)"""
        try:
            return ast.unparse(node)
        except Exception:
            return type(node).__name__

    def _get_expanded_context(
        self,
        lines: List[str],
        log_line_no: int,
        func_node: Optional[ast.AST]
    ) -> str:
        """提取完整函数上下文（≤ 5000 Token）"""
        if not lines or log_line_no <= 0:
            return ""

        f_start = getattr(func_node, "lineno", None) if func_node else None
        f_end = getattr(func_node, "end_lineno", None) if func_node else None
        if not f_start or not f_end:
            start = max(0, log_line_no - 20)
            end = min(len(lines), log_line_no + 20)
            return "\n".join(lines[start:end])

        func_code = "\n".join(lines[f_start - 1:f_end])
        approx_tokens = len(func_code) // 4
        if approx_tokens <= self.max_context_tokens:
            return func_code

        chars_budget = self.max_context_tokens * 4
        half_chars = chars_budget // 2
        log_idx = log_line_no - 1

        start_idx = log_idx
        accum_chars = 0
        while start_idx > f_start - 1 and accum_chars < half_chars:
            start_idx -= 1
            accum_chars += len(lines[start_idx]) + 1

        end_idx = log_idx
        accum_chars = 0
        while end_idx < f_end and accum_chars < half_chars:
            accum_chars += len(lines[end_idx]) + 1
            end_idx += 1

        sig_end = min(f_start + 3, f_end)
        signature = "\n".join(lines[f_start - 1:sig_end])
        body_slice = "\n".join(lines[start_idx:end_idx])
        return f"# [Enclosing Function Signature]\n{signature}\n# ... [Context Around Line {log_line_no}] ...\n{body_slice}"

    def _extract_docstring(
        self,
        func_node: Optional[ast.AST],
        class_name: str,
        lines: List[str],
        line_no: int
    ) -> str:
        """优先提取函数 docstring，其次提取调用行上方注释"""
        if func_node is not None:
            doc = ast.get_docstring(func_node)
            if doc:
                return " ".join(doc.split())[:500]
        comments = []
        idx = line_no - 2
        while idx >= 0 and len(comments) < 15:
            line = lines[idx].strip()
            if line.startswith("#"):
                comments.insert(0, line)
                idx -= 1
            else:
                break
        return " ".join(comments)

    def _infer_domain_tags(self, file_path: str, class_name: str, template: str) -> List[str]:
        tags = set()
        text = f"{file_path} {class_name} {template}".lower()
        keywords = {
            "network": ["connect", "disconnect", "socket", "port", "ip", "session", "channel", "http", "asgi", "ws", "endpoint", "listen"],
            "storage": ["disk", "volume", "snapshot", "file", "write", "read", "flush", "persist", "bucket", "object"],
            "consensus": ["leader", "election", "raft", "quorum", "lease", "lock"],
            "security": ["auth", "cert", "token", "permission", "ssl", "tls", "policy", "credential"],
            "lifecycle": ["startup", "shutdown", "init", "close", "start", "stop", "exit", "terminate", "reload", "restart", "boot"],
            "cluster": ["node", "cluster", "member", "peer", "topology", "worker", "process", "parent"],
            "container": ["pod", "container", "sandbox", "cgroup", "runtime"],
            "scheduling": ["schedule", "queue", "bind", "filter", "prioritize", "preempt"]
        }
        for category, kw_list in keywords.items():
            if any(kw in text for kw in kw_list):
                tags.add(category)
        return list(tags)

    def _fallback_regex_extract(self, code: str, rel_path: str) -> List[LogEntry]:
        """ast 解析失败时的正则降级提取"""
        entries = []
        pattern = re.compile(
            r'\b(logger|log|logging|LOGGER|LOG)\s*\.\s*'
            r'(debug|info|warning|warn|error|critical|exception|fatal|log)\s*\((.*?)\)',
            re.DOTALL
        )
        for i, match in enumerate(pattern.finditer(code)):
            method = match.group(2)
            raw_args = match.group(3).strip()
            str_match = re.search(r'[rfb]?"(.*?)"', raw_args)
            if not str_match:
                continue
            raw_str = str_match.group(1)
            tmpl = self.PY_FMT_RE.sub(lambda m: '%' if m.group(0) == '%%' else '<*>', raw_str)
            if not tmpl.strip():
                continue
            line_no = code[:match.start()].count("\n") + 1
            entries.append(LogEntry(
                log_id=f"{self.repo_name}_fallback_L{line_no}_{i}",
                repo=self.repo_name,
                file_path=rel_path,
                class_name="FallbackModule",
                method_name="fallback",
                line_number=line_no,
                log_level=self.LOG_METHODS.get(method, "INFO"),
                logger_name=match.group(1),
                template=tmpl,
                raw_pattern=raw_str,
                param_count=tmpl.count("<*>"),
                parameters=[],
                code_context=raw_args[:200],
                docstring="",
                domain_tags=self._infer_domain_tags(rel_path, "", tmpl)
            ))
        return entries
