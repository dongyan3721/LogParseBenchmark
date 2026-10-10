"""
Go 源码日志提取器 (GoLogExtractor)
针对 Go 语言生态（Kubernetes klog、logrus、zap、标准库 log/fmt 等）的静态日志调用提取器。
功能特性：
1. 自动定位 Go 函数/方法定义（包含 Receiver 结构体识别）；
2. 提取 klog.Infof、klog.InfoS、logrus、logger、fmt 等主流 Go 日志调用；
3. 将 Go 语言标准动词格式串 (%s, %d, %v, %+v, %#v, %q, %w 等) 智能转换为标准 Oracle 模板通配符 (<*>)；
4. 提取方法级函数签名、注释与完整上下文（≤ 5000 Token 截断控制）；
5. 针对云原生/分布式系统自动化标注领域标签 (domain_tags)。
"""

import os
import re
from typing import List, Optional, Tuple, Dict, Any
from src.models import LogEntry
from src.config import get_config
from src.extractor.base import BaseLogExtractor
from src.extractor.registry import ExtractorRegistry
from src.extractor.common import make_log_id


@ExtractorRegistry.register
class GoLogExtractor(BaseLogExtractor):
    """
    针对 Go 语言（klog, logrus, zap, fmt, log 等）的静态日志提取器。
    遵循 BaseLogExtractor 抽象协议并自动注册至 ExtractorRegistry。
    """

    language = "go"
    supported_extensions = {".go"}

    def is_target_file(self, filename: str) -> bool:
        return filename.endswith(".go") and not filename.endswith("_test.go")

    LOG_LEVELS = {
        "infof": "INFO", "info": "INFO", "infos": "INFO",
        "warningf": "WARN", "warnf": "WARN", "warning": "WARN", "warn": "WARN",
        "errorf": "ERROR", "error": "ERROR", "errors": "ERROR",
        "fatalf": "ERROR", "fatal": "ERROR",
        "debugf": "DEBUG", "debug": "DEBUG", "trace": "DEBUG", "tracef": "DEBUG",
        "printf": "INFO", "println": "INFO"
    }

    LOGGER_NAMES = {
        "klog", "logrus", "logger", "log", "glog", "zap", "console", "fmt"
    }

    # 全部受支持的日志方法名 (长名在前避免 Info 前缀击穿 Infof)
    LOG_METHOD_NAMES = {
        "Infof", "Info", "InfoS", "Warningf", "Warning", "Warnf", "Warn",
        "Errorf", "ErrorS", "Error", "Fatalf", "Fatal", "Debugf", "Debug",
        "Tracef", "Trace", "Printf", "Println",
    }

    # 非日志语义的错误构造调用 (如 fmt.Errorf 仅构造 error，不落日志)
    NON_LOG_METHODS_BY_BASE = {
        "fmt": {"Error", "Errorf", "Fatal", "Fatalf"},
    }

    # Go 格式化动词匹配正则: 支持 %s, %10d, %0.2f, %v, %+v, %#v, %q, %w, %T, %% 等
    GO_FMT_RE = re.compile(r'%(?:\[\d+\])?[-+# 0]*\d*(?:\.\d+)?[a-zA-Z%]')

    # 匹配任意方法调用点 (随后按方法名与链式基座过滤)
    METHOD_CALL_RE = re.compile(r'\.\s*([A-Za-z_]\w*)\s*\(', re.MULTILINE)

    # 匹配函数或方法签名
    FUNC_PATTERN = re.compile(
        r'^\s*func\s+(?:\(\s*(?:(?:\w+)\s+)?\*?(\w+)\s*\)\s+)?(\w+)\s*\(',
        re.MULTILINE
    )

    # 日志入口变量赋值采集: entry := log.G(ctx) / logrus.WithField(...) 等
    ENTRY_ASSIGN_RE = re.compile(
        r'\b(\w+)\s*:?=\s*(?:log\.G\s*\(|logrus\.(?:NewEntry|WithField|WithFields|WithError|WithContext|StandardLogger)\s*\('
        r'|klog\.New\s*\(|zap\.New\s*\(|console\.New\s*\()'
    )

    MAX_CONTEXT_TOKENS = 5000

    def __init__(self, repo_name: str, repo_path: str, max_context_tokens: Optional[int] = None):
        self.cfg = get_config()
        self.repo_name = repo_name
        self.repo_path = repo_path
        self.max_context_tokens = max_context_tokens if max_context_tokens is not None else self.cfg.get("extractor.max_context_tokens", 5000)
        self.skip_dirs = set(self.cfg.get("extractor.skip_dirs", ["vendor", "third_party", ".github", "build", "target"]))

    def extract_repo(self) -> List[LogEntry]:
        """
        全量扫描仓库下的所有有效 .go 文件（排除 _test.go, vendor, third_party）并提取日志。
        """
        all_entries: List[LogEntry] = []
        go_files = self._find_go_files()
        print(f"[{self.repo_name}] 发现 {len(go_files)} 个 Go 源文件，开始解析日志语句...")

        parsed_count = 0
        skipped_count = 0

        for file_path in go_files:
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
        解析单个 Go 源文件文本，提取所有日志语句及函数级上下文。
        """
        entries: List[LogEntry] = []
        code_lines = code.splitlines()

        # 1. 预先解析文件内所有函数/方法的起止区间与所属类/方法名
        func_ranges = self._index_functions(code_lines)

        # 2. 收集日志入口变量 (entry := log.G(ctx) 等)，支持变量式链式调用
        entry_names = set(self.ENTRY_ASSIGN_RE.findall(code))

        # 3. 扫描所有日志调用位置 (含 logrus.WithField(...).Infof 等链式形态)
        for match in self.METHOD_CALL_RE.finditer(code):
            method = match.group(1)
            if method not in self.LOG_METHOD_NAMES:
                continue
            dot_pos = match.start()

            # 向左回溯链式调用，定位基础日志器限定名
            logger_qualifier = self._resolve_chain_base(code, dot_pos, entry_names)
            if not logger_qualifier:
                continue

            # 过滤非日志语义调用 (如 fmt.Errorf 仅构造错误对象)
            if method in self.NON_LOG_METHODS_BY_BASE.get(logger_qualifier, set()):
                continue

            start_pos = dot_pos
            call_open_paren = match.end() - 1

            # 寻找对应的闭合括号 ')'
            close_paren = self._find_matching_paren(code, call_open_paren)
            if close_paren == -1:
                continue

            args_str = code[call_open_paren + 1:close_paren].strip()
            line_no = code[:start_pos].count("\n") + 1

            # 解析参数列表与 Oracle 模板
            res = self._parse_go_arguments(method, args_str)
            if not res and not args_str:
                # zerolog 链式风格: X.Info().Str("k", v).Msgf("...", ...)
                res = self._parse_zerolog_chain(code, close_paren, method)
            if not res:
                continue

            template, raw_pattern, params = res
            template = template.strip()
            if not template or len(template) < 2:
                continue

            # 定位所在的函数/方法
            class_name, method_name, func_bounds = self._locate_enclosing_func(line_no, func_ranges, rel_path)

            # 提取扩展代码上下文与注释
            context_snippet = self._get_expanded_context(code_lines, line_no, func_bounds)
            docstring = self._extract_comments(code_lines, line_no, func_bounds)

            log_level = self.LOG_LEVELS.get(method.lower(), "INFO")
            log_id = make_log_id(self.repo_name, class_name, line_no, len(entries) + 1, rel_path)

            entry = LogEntry(
                log_id=log_id,
                repo=self.repo_name,
                file_path=rel_path,
                class_name=class_name,
                method_name=method_name,
                line_number=line_no,
                log_level=log_level,
                logger_name=logger_qualifier,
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

    # zerolog 链式日志级别方法(空参起点)
    ZEROLOG_LEVEL_METHODS = {
        "Debug", "Info", "Warn", "Warning", "Error", "Fatal", "Trace", "Panic"
    }

    def _parse_zerolog_chain(self, code: str, close_paren: int, level_method: str) -> Optional[Tuple[str, str, List[str]]]:
        """
        解析 zerolog 链式调用：X.Info().Str("k", v).Err(err).Msgf("fmt %s", x)
        模板从末端 .Msg(...)/.Msgf(...) 处提取，级别由 level_method 决定。
        """
        if level_method not in self.ZEROLOG_LEVEL_METHODS:
            return None
        i = close_paren + 1
        n = len(code)
        while i < n:
            while i < n and code[i] in " \t\r\n":
                i += 1
            if i >= n or code[i] != ".":
                return None
            m = re.match(r'\.\s*(\w+)\s*\(', code[i:])
            if not m:
                return None
            seg_name = m.group(1)
            seg_open = i + m.end() - 1
            seg_close = self._find_matching_paren(code, seg_open)
            if seg_close == -1:
                return None
            if seg_name in ("Msg", "Msgf"):
                seg_args = code[seg_open + 1:seg_close].strip()
                args = self._split_arguments(seg_args)
                if not args:
                    return None
                if seg_name == "Msgf":
                    fmt_str = self._extract_string_literal(args[0])
                    if fmt_str is None:
                        return None
                    template, p_count = self._go_fmt_to_template(fmt_str)
                    return template, fmt_str, args[1:1 + p_count]
                else:
                    literal = self._extract_string_literal(args[0])
                    if literal is None:
                        return None
                    if len(args) > 1:
                        return literal + " " + " ".join("<*>" for _ in args[1:]), literal, args[1:]
                    return literal, literal, []
            i = seg_close + 1
        return None

    def _parse_go_arguments(self, method: str, args_str: str) -> Optional[Tuple[str, str, List[str]]]:
        """
        解析 Go 日志调用的参数。
        支持：
        - 格式化字符串类 (Infof, Errorf, Printf, etc.)
        - 结构化键值类 (InfoS, ErrorS)
        - 纯文本消息类 (Info, Error, Warning, etc.)
        """
        method_lower = method.lower()
        args = self._split_arguments(args_str)
        if not args:
            return None

        # 1. 结构化日志 (klog.InfoS, klog.ErrorS)
        if method_lower == "infos":
            # InfoS("message text", "key1", val1, "key2", val2)
            msg_str = self._extract_string_literal(args[0])
            if msg_str is None:
                return None
            params = []
            tmpl_parts = [msg_str]
            i = 1
            while i < len(args):
                k = self._extract_string_literal(args[i]) or args[i]
                if i + 1 < len(args):
                    tmpl_parts.append(f"{k}=<*>")
                    params.append(args[i+1])
                    i += 2
                else:
                    tmpl_parts.append(f"{k}=<*>")
                    params.append("unknown")
                    i += 1
            template = " ".join(tmpl_parts)
            return template, msg_str, params

        if method_lower == "errors":
            # ErrorS(err, "message text", "key1", val1, ...)
            if len(args) < 2:
                return None
            err_expr = args[0]
            msg_str = self._extract_string_literal(args[1])
            if msg_str is None:
                return None
            params = [err_expr]
            tmpl_parts = [f"{msg_str}: <*>"]
            i = 2
            while i < len(args):
                k = self._extract_string_literal(args[i]) or args[i]
                if i + 1 < len(args):
                    tmpl_parts.append(f"{k}=<*>")
                    params.append(args[i+1])
                    i += 2
                else:
                    tmpl_parts.append(f"{k}=<*>")
                    params.append("unknown")
                    i += 1
            template = " ".join(tmpl_parts)
            return template, msg_str, params

        # 2. 格式化日志 (Infof, Errorf, Warningf, Printf, etc.)
        # 注: Go 的格式化函数对 raw string 同样做动词替换，故不做引号风格区分
        if method_lower.endswith("f"):
            fmt_str = self._extract_string_literal(args[0])
            if fmt_str is not None:
                template, p_count = self._go_fmt_to_template(fmt_str)
                params = args[1:1 + p_count]
                return template, fmt_str, params
            # 2.1 拼接形态的格式化串 (如 Debugf(prefix + " no entity (%s)", a, b))
            if "+" in args[0] and ('"' in args[0] or "`" in args[0]):
                res = self._parse_concat_expression(args[0])
                if res:
                    template, raw, concat_params = res
                    fmt_slots = template.count("<*>") - len(concat_params)
                    if fmt_slots > 0:
                        concat_params = concat_params + args[1:1 + fmt_slots]
                    return template, raw, concat_params

        # 3. 纯静态或普通传参日志 (Info, Error, Warn, Fatal)
        first_str = self._extract_string_literal(args[0])
        if first_str is not None:
            # 3.1 变参格式化风格 (如 minio logger.Info("... %s", v)): 消息串含动词且带额外实参
            if len(args) > 1 and self.GO_FMT_RE.search(first_str):
                template, p_count = self._go_fmt_to_template(first_str)
                if p_count > 0:
                    return template, first_str, args[1:1 + p_count]
            if len(args) == 1:
                return first_str, first_str, []
            else:
                # 类似 log.Println("prefix:", a, b)
                tmpl = first_str + " " + " ".join(["<*>"] * (len(args) - 1))
                return tmpl, first_str, args[1:]

        # 4. 字符串拼接 (例如 "foo " + var + " bar")
        if "+" in args[0] and '"' in args[0]:
            res = self._parse_concat_expression(args[0])
            if res:
                template, raw, concat_params = res
                # 拼接形态中的格式化动词需由调用级实参补齐 (如 Debugf(prefix+" (%s)", a))
                fmt_slots = template.count("<*>") - len(concat_params)
                if fmt_slots > 0:
                    concat_params = concat_params + args[1:1 + fmt_slots]
                return template, raw, concat_params

        return None

    def _go_fmt_to_template(self, fmt_str: str) -> Tuple[str, int]:
        """将 Go 的 % 动词转换为 <*>，同时保留 %% 为 %"""
        parts = []
        last_end = 0
        params_count = 0
        for m in self.GO_FMT_RE.finditer(fmt_str):
            token = m.group(0)
            parts.append(fmt_str[last_end:m.start()])
            if token == '%%':
                parts.append('%')
            else:
                parts.append('<*>')
                params_count += 1
            last_end = m.end()
        parts.append(fmt_str[last_end:])
        template = "".join(parts).rstrip("\n\r")
        return template, params_count

    def _parse_concat_expression(self, expr: str) -> Optional[Tuple[str, str, List[str]]]:
        """
        解析包含 + 的字符串拼接表达式。
        拼接形态同样可能是格式化串 (如 console.Debugf(prefix + " no entity (%s)\\n", a, b))，
        故对每个字面量段单独做 printf 动词归一化，动态段保持 <*> 顺序不变。
        """
        parts = expr.split("+")
        tmpl_parts = []
        params = []
        for p in parts:
            p_s = p.strip()
            s_val = self._extract_string_literal(p_s)
            if s_val is not None:
                # 字面量段内部可能含 printf 动词, 逐段归一化 (对应实参由调用方回填)
                seg_tmpl, _seg_count = self._go_fmt_to_template(s_val)
                tmpl_parts.append(seg_tmpl)
            else:
                tmpl_parts.append("<*>")
                params.append(p_s)
        return "".join(tmpl_parts), expr, params

    def _extract_string_literal(self, token: str) -> Optional[str]:
        """提取 Go 双引号或反引号字符串字面量"""
        token = token.strip()
        if (token.startswith('"') and token.endswith('"')) or (token.startswith('`') and token.endswith('`')):
            return token[1:-1]
        return None

    @staticmethod
    def _is_raw_string(token: str) -> bool:
        """
        判断是否为 Go 反引号原始字符串 (raw string literal)。
        注意：Go 的格式化函数 (Printf/Infof 等) 对 raw string 同样做动词替换，
        引号风格不影响格式化语义，故此方法仅用于非格式化分支的字面量判定。
        """
        token = token.strip()
        return len(token) >= 2 and token.startswith('`') and token.endswith('`')

    def _split_arguments(self, args_str: str) -> List[str]:
        """语法敏感的参数列表拆分（考虑字符串与括号嵌套）"""
        args = []
        current = []
        paren_depth = 0
        in_double_quote = False
        in_backtick = False
        i = 0
        while i < len(args_str):
            ch = args_str[i]
            if in_double_quote:
                current.append(ch)
                if ch == '\\' and i + 1 < len(args_str):
                    current.append(args_str[i+1])
                    i += 1
                elif ch == '"':
                    in_double_quote = False
            elif in_backtick:
                current.append(ch)
                if ch == '`':
                    in_backtick = False
            else:
                if ch == '"':
                    in_double_quote = True
                    current.append(ch)
                elif ch == '`':
                    in_backtick = True
                    current.append(ch)
                elif ch in '([{':
                    paren_depth += 1
                    current.append(ch)
                elif ch in ')]}':
                    paren_depth -= 1
                    current.append(ch)
                elif ch == ',' and paren_depth == 0:
                    arg = "".join(current).strip()
                    if arg:
                        args.append(arg)
                    current = []
                else:
                    current.append(ch)
            i += 1

        last_arg = "".join(current).strip()
        if last_arg:
            args.append(last_arg)
        return args

    def _find_matching_paren(self, text: str, open_pos: int) -> int:
        """寻找开括号配对的闭括号位置"""
        depth = 0
        in_double_quote = False
        in_backtick = False
        i = open_pos
        while i < len(text):
            ch = text[i]
            if in_double_quote:
                if ch == '\\' and i + 1 < len(text):
                    i += 1
                elif ch == '"':
                    in_double_quote = False
            elif in_backtick:
                if ch == '`':
                    in_backtick = False
            else:
                if ch == '"':
                    in_double_quote = True
                elif ch == '`':
                    in_backtick = True
                elif ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0:
                        return i
            i += 1
        return -1

    def _find_matching_paren_left(self, text: str, close_pos: int) -> int:
        """寻找闭括号配对的开括号位置 (从右向左，字符串感知)"""
        depth = 0
        in_double_quote = False
        in_backtick = False
        i = close_pos
        while i >= 0:
            ch = text[i]
            if in_double_quote:
                if ch == '"':
                    in_double_quote = False
            elif in_backtick:
                if ch == '`':
                    in_backtick = False
            else:
                if ch == '"':
                    in_double_quote = True
                elif ch == '`':
                    in_backtick = True
                elif ch == ')':
                    depth += 1
                elif ch == '(':
                    depth -= 1
                    if depth == 0:
                        return i
            i -= 1
        return -1

    def _resolve_chain_base(self, code: str, dot_pos: int, entry_names: set) -> Optional[str]:
        """
        从方法调用点向左回溯链式调用 (log.G(ctx).WithError(err).Debugf 等)，
        返回基础日志器限定名 (如 log / logrus / entry 变量名)；无法识别时返回 None。
        """
        pos = dot_pos
        while pos > 0:
            j = pos - 1
            while j >= 0 and code[j] in " \t\n\r":
                j -= 1

            # 链式段: .Name(...) 整体回溯至该段起点
            if j >= 0 and code[j] == ')':
                open_pos = self._find_matching_paren_left(code, j)
                if open_pos == -1:
                    return None
                seg = re.search(r'\.\s*([A-Za-z_]\w*)\s*$', code[:open_pos])
                if not seg:
                    return None
                pos = seg.start()
                continue

            # 链条基座标识符
            base = re.search(r'([A-Za-z_]\w*)\s*$', code[:pos])
            if not base:
                return None
            name = base.group(1)
            if name in self.LOGGER_NAMES or name in entry_names:
                return name
            if name.endswith(("logger", "Logger", "log", "Log", "entry", "Entry")):
                return name
            return None
        return None

    def _index_functions(self, lines: List[str]) -> List[Dict[str, Any]]:
        """为源文件中的全部函数/方法建立起止行号索引"""
        results = []
        for i, line in enumerate(lines, 1):
            m = self.FUNC_PATTERN.search(line)
            if m:
                receiver = m.group(1) or ""
                func_name = m.group(2) or "unknown"
                # 计算函数结束行
                end_line = self._find_func_end(lines, i)
                results.append({
                    "start": i,
                    "end": end_line,
                    "receiver": receiver,
                    "name": func_name
                })
        return results

    def _find_func_end(self, lines: List[str], start_line: int) -> int:
        """使用大括号匹配确定函数结束行"""
        depth = 0
        found_brace = False
        for idx in range(start_line - 1, len(lines)):
            line = lines[idx]
            for ch in line:
                if ch == '{':
                    depth += 1
                    found_brace = True
                elif ch == '}':
                    depth -= 1
                    if found_brace and depth == 0:
                        return idx + 1
        return min(len(lines), start_line + 50)

    def _locate_enclosing_func(
        self,
        line_no: int,
        func_ranges: List[Dict[str, Any]],
        rel_path: str
    ) -> Tuple[str, str, Optional[Dict[str, Any]]]:
        """确定给定行号属于哪个结构体接收者与函数"""
        file_stem = os.path.splitext(os.path.basename(rel_path))[0]
        for fn in func_ranges:
            if fn["start"] <= line_no <= fn["end"]:
                class_name = fn["receiver"] if fn["receiver"] else file_stem
                return class_name, fn["name"], fn

        return file_stem, "unknown", None

    def _get_expanded_context(
        self,
        lines: List[str],
        log_line_no: int,
        func_bounds: Optional[Dict[str, Any]]
    ) -> str:
        """提取完整函数上下文（≤ 5000 Token）"""
        if not lines or log_line_no <= 0:
            return ""

        if not func_bounds:
            start = max(0, log_line_no - 20)
            end = min(len(lines), log_line_no + 20)
            return "\n".join(lines[start:end])

        f_start = func_bounds["start"]
        f_end = func_bounds["end"]
        func_code = "\n".join(lines[f_start - 1:f_end])

        approx_tokens = len(func_code) // 4
        if approx_tokens <= self.max_context_tokens:
            return func_code

        # 超长时截取上下窗口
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
        return f"// [Enclosing Go Function Signature]\n{signature}\n// ... [Context Around Line {log_line_no}] ...\n{body_slice}"

    def _extract_comments(
        self,
        lines: List[str],
        line_no: int,
        func_bounds: Optional[Dict[str, Any]]
    ) -> str:
        """提取方法前方的 GoDoc 注释"""
        target_line = func_bounds["start"] if func_bounds else line_no
        comments = []
        idx = target_line - 2
        while idx >= 0 and len(comments) < 15:
            line = lines[idx].strip()
            if line.startswith("//") or line.startswith("/*") or line.startswith("*"):
                comments.insert(0, line)
                idx -= 1
            else:
                break
        return " ".join(comments)

    def _infer_domain_tags(self, file_path: str, class_name: str, template: str) -> List[str]:
        tags = set()
        text = f"{file_path} {class_name} {template}".lower()
        keywords = {
            "network": ["connect", "disconnect", "socket", "port", "ip", "session", "channel", "http", "grpc", "endpoint"],
            "storage": ["disk", "volume", "snapshot", "pv", "pvc", "mount", "unmount", "bucket", "object", "tier", "heal"],
            "consensus": ["leader", "election", "etcd", "raft", "quorum", "lease", "lock"],
            "security": ["auth", "cert", "token", "rbac", "permission", "ssl", "tls", "policy", "credential"],
            "lifecycle": ["startup", "shutdown", "init", "close", "start", "stop", "exit", "terminate"],
            "cluster": ["node", "cluster", "member", "peer", "topology", "status"],
            "container": ["pod", "container", "sandbox", "cgroup", "kubelet", "runtime"],
            "scheduling": ["schedule", "queue", "bind", "filter", "prioritize", "preempt"]
        }
        for category, kw_list in keywords.items():
            if any(kw in text for kw in kw_list):
                tags.add(category)
        return list(tags)

    def _find_go_files(self) -> List[str]:
        """寻找仓库内所有的有效 .go 文件"""
        go_files = []
        for root, dirs, files in os.walk(self.repo_path):
            # 过滤不需要解析的目录
            if "vendor" in dirs:
                dirs.remove("vendor")
            if "third_party" in dirs:
                dirs.remove("third_party")
            if ".github" in dirs:
                dirs.remove(".github")

            for file in files:
                if file.endswith(".go") and not file.endswith("_test.go"):
                    go_files.append(os.path.join(root, file))
        return go_files
