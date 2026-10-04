"""
C/C++ 源码日志提取器 (CFamilyLogExtractor)
统一覆盖 C 与 C++ 生态的主流日志调用形态（redis、OpenXcom、Apache Traffic Server 等）：
1. printf 风格宏/函数：redis `serverLog(LL_WARNING, "fmt", ...)`、`RedisModule_Log`；
   TrafficServer `Warning/Error/Status/Note/Fatal/Alert/Emergency`、`Diag(TAG, ...)`、
   `Dbg(CTL, ...)`、`DbgPrint`、`Dbg_bw`、`SpecificDbg`、`SsnDbg`、`TSDebug/TSError`、
   `DiagsError(LEVEL, ...)` 与 `SiteThrottled*` 节流变体；
2. 流式链式日志：OpenXcom `Log(LOG_INFO) << "..." << expr << "..."` 智能归一化为金标模板；
3. C/C++ printf 动词 (%s, %d, %zu, %.*s, %m, %% 等) 严密转换为 <*> 通配符；
4. 基于花括号作用域扫描定位所属 class/struct 与函数/方法，提取函数级上下文与前置注释；
5. 自动化标注领域标签 (domain_tags)。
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
    c_printf_to_template_and_params,
    parse_c_string,
    ScopeScanner,
    locate_scope,
    get_expanded_context,
    extract_preceding_comments,
    infer_domain_tags,
   make_log_id,
)


@ExtractorRegistry.register
class CFamilyLogExtractor(BaseLogExtractor):
    """
    针对 C / C++ (含 redis serverLog、ATS Diags 体系、OpenXcom Logger 流式) 的静态日志提取器。
    遵循 BaseLogExtractor 抽象协议并自动注册至 ExtractorRegistry。
    """

    language = "cpp"
    supported_extensions = {".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hh", ".inl"}

    # 日志宏/函数表: 名称 -> (格式串下标, 固定级别, 级别实参类型)
    #   级别实参类型: "LL"=redis LL_* 常量, "DL"=ATS DL_* 常量, "RML"=RedisModule 日志级别
    MACRO_SPECS: Dict[str, Tuple[int, Optional[str], Optional[str]]] = {
        # --- redis ---
        "serverLog": (1, None, "LL"),
        "serverLogRaw": (1, None, "LL"),
        "serverLogFromHandler": (1, None, "LL"),
        "serverLogRawFromHandler": (1, None, "LL"),
        "RedisModule_Log": (2, None, "RML"),
        "RedisModule_LogIOError": (2, None, "RML"),
        # --- TrafficServer: DiagsError(LEVEL, fmt, ...) 系 ---
        "Status": (0, "INFO", None),
        "Note": (0, "INFO", None),
        "Warning": (0, "WARN", None),
        "Error": (0, "ERROR", None),
        "Fatal": (0, "ERROR", None),
        "Alert": (0, "ERROR", None),
        "Emergency": (0, "ERROR", None),
        "TSError": (0, "ERROR", None),
        "SiteThrottledStatus": (1, None, "DL"),
        "SiteThrottledNote": (1, None, "DL"),
        "SiteThrottledWarning": (1, None, "DL"),
        "SiteThrottledError": (1, None, "DL"),
        "SiteThrottledFatal": (1, None, "DL"),
        "SiteThrottledAlert": (1, None, "DL"),
        "SiteThrottledEmergency": (1, None, "DL"),
        "SiteThrottledDiagsError": (1, None, "DL"),
        "DiagsError": (1, None, "DL"),
        # --- TrafficServer: 调试输出系 (格式串在标签/控制对象之后) ---
        "Diag": (1, "DEBUG", None),
        "Dbg": (1, "DEBUG", None),
        "DbgPrint": (1, "DEBUG", None),
        "Dbg_bw": (1, "DEBUG", None),
        "SpecificDbg": (2, "DEBUG", None),
        "SsnDbg": (2, "DEBUG", None),
        "NH_Dbg": (1, "DEBUG", None),
        "CfgLoadDbg": (3, "DEBUG", None),
        "TSDebug": (1, "DEBUG", None),
    }

    # redis LL_* 级别常量映射
    LEVELS_LL = {
        "LL_DEBUG": "DEBUG", "LL_VERBOSE": "DEBUG", "LL_NOTICE": "INFO",
        "LL_WARNING": "WARN", "LL_NOTHING": "INFO", "LL_RAW": "INFO",
    }

    # ATS DL_* 级别常量映射
    LEVELS_DL = {
        "DL_Debug": "DEBUG", "DL_Status": "INFO", "DL_Note": "INFO",
        "DL_Warning": "WARN", "DL_Error": "ERROR", "DL_Fatal": "ERROR",
        "DL_Alert": "ERROR", "DL_Emergency": "ERROR",
    }

    # RedisModule_Log 级别常量/字符串映射
    LEVELS_RML = {
        "REDISMODULE_LOGLEVEL_DEBUG": "DEBUG", "REDISMODULE_LOGLEVEL_VERBOSE": "DEBUG",
        "REDISMODULE_LOGLEVEL_NOTICE": "INFO", "REDISMODULE_LOGLEVEL_WARNING": "WARN",
        '"debug"': "DEBUG", '"verbose"': "DEBUG", '"notice"': "INFO", '"warning"': "WARN",
    }

    # OpenXcom 流式日志级别枚举
    STREAM_LEVELS = {
        "LOG_FATAL": "ERROR", "LOG_ERROR": "ERROR", "LOG_WARNING": "WARN",
        "LOG_INFO": "INFO", "LOG_DEBUG": "DEBUG", "LOG_VERBOSE": "DEBUG",
    }

    # 流式链中的标准操纵符（非动态参数）
    STREAM_MANIPULATORS = {
        "std::endl", "std::flush", "std::ends", "std::hex", "std::dec", "std::oct",
        "endl", "flush", "ends", "hex", "dec", "oct",
    }

    # 调用点正则: 阻断成员调用 (.Error / ->Error / ::Error) 与宏定义行
    CALL_RE = re.compile(
        r'(?<![\w.:>])\b(' + "|".join(sorted(MACRO_SPECS.keys(), key=len, reverse=True)) + r')\s*\('
    )

    # 流式日志入口: Log(LOG_LEVEL) <<
    STREAM_RE = re.compile(r'(?<![\w.:>])\bLog\s*\(\s*(LOG_[A-Z]+)\s*\)\s*<<')

    # 流式链段切分
    STREAM_SPLIT_RE = re.compile(r'<<')

    def is_target_file(self, filename: str) -> bool:
        return os.path.splitext(filename)[1].lower() in self.supported_extensions

    def find_source_files(self) -> List[str]:
        """查找 C/C++ 源文件，跳过第三方库/构建产物/测试目录"""
        skip = set(self.skip_dirs) | {
            "deps", "extern", "node_modules", "tests", "test", "testing",
            "Catch2", "fastlz", "highway", "ls-hpack", "yamlcpp", "yaml-cpp",
            "systemtap", "obj",
        }
        matched = []
        for root, dirs, files in os.walk(self.repo_path):
            dirs[:] = [d for d in dirs if d not in skip]
            for f in files:
                if self.is_target_file(f):
                    matched.append(os.path.join(root, f))
        return matched

    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """解析单个 C/C++ 源文件，提取所有日志语句及函数级上下文。"""
        entries: List[LogEntry] = []
        code_lines = code.splitlines()
        masked = blank_strings_and_comments(code, "c_like")
        scanner = ScopeScanner("c_like")
        scopes = scanner.scan(masked)

        # 1. printf 风格宏/函数调用
        for match in self.CALL_RE.finditer(masked):
            macro = match.group(1)
            if self._is_preprocessor_line(masked, match.start()):
                continue
            open_paren = match.end() - 1
            close_paren = find_matching_paren(masked, open_paren)
            if close_paren == -1:
                continue

            args_str = code[open_paren + 1:close_paren]
            line_no = code[:match.start()].count("\n") + 1

            res = self._parse_macro_call(macro, args_str)
            if not res:
                continue
            template, raw_pattern, params, log_level = res
            template = template.strip()
            if not template or len(template) < 2:
                continue

            self._append_entry(
                entries, code_lines, scopes, rel_path, line_no,
                log_level, macro, template, raw_pattern, params,
            )

        # 2. 流式链式日志 (OpenXcom Log(LOG_LEVEL) << ...)
        for match in self.STREAM_RE.finditer(masked):
            level_token = match.group(1)
            line_no = code[:match.start()].count("\n") + 1
            chain_end = self._find_statement_end(masked, match.end())
            chain = code[match.end():chain_end]

            res = self._parse_stream_chain(chain)
            if not res:
                continue
            template, params = res
            template = template.strip()
            if not template or len(template) < 2:
                continue

            self._append_entry(
                entries, code_lines, scopes, rel_path, line_no,
                self.STREAM_LEVELS.get(level_token, "INFO"), "Log",
                template, template, params,
            )

        return entries

    # ------------------------------------------------------------------
    # printf 风格调用解析
    # ------------------------------------------------------------------

    def _parse_macro_call(self, macro: str, args_str: str) -> Optional[Tuple[str, str, List[str], str]]:
        """解析宏调用参数，返回 (模板, 原始格式串, 参数列表, 级别)"""
        args = split_args(args_str, "c_like")
        fmt_index, fixed_level, level_kind = self.MACRO_SPECS[macro]
        if len(args) <= fmt_index:
            return None

        fmt_str = parse_c_string(args[fmt_index])
        if fmt_str is None:
            return None

        log_level = fixed_level or self._resolve_level(level_kind, args)
        call_args = args[fmt_index + 1:]
        template, params = c_printf_to_template_and_params(fmt_str, call_args)
        return template, fmt_str, params, log_level

    def _resolve_level(self, level_kind: Optional[str], args: List[str]) -> str:
        """按级别常量类型解析日志级别"""
        if not level_kind or not args:
            return "INFO"
        head = args[0] + (" " + args[1] if len(args) > 1 else "")
        if level_kind == "LL":
            m = re.search(r'\bLL_[A-Z]+\b', head)
            return self.LEVELS_LL.get(m.group(0), "INFO") if m else "INFO"
        if level_kind == "DL":
            m = re.search(r'\bDL_[A-Za-z]+\b', head)
            return self.LEVELS_DL.get(m.group(0), "INFO") if m else "INFO"
        if level_kind == "RML":
            m = re.search(r'\bREDISMODULE_LOGLEVEL_[A-Z]+\b', head)
            if m:
                return self.LEVELS_RML.get(m.group(0), "INFO")
            for key, val in self.LEVELS_RML.items():
                if key in args[1] if len(args) > 1 else "":
                    return val
        return "INFO"

    @staticmethod
    def _is_preprocessor_line(masked: str, pos: int) -> bool:
        """判断匹配位置是否位于预处理指令行 (如 #define Warning(...))"""
        line_start = masked.rfind("\n", 0, pos) + 1
        head = masked[line_start:pos]
        return head.lstrip().startswith("#")

    # ------------------------------------------------------------------
    # 流式链式日志解析
    # ------------------------------------------------------------------

    def _find_statement_end(self, masked: str, pos: int) -> int:
        """寻找流式语句的结束分号 (跳过嵌套括号)"""
        depth = 0
        n = len(masked)
        i = pos
        while i < n:
            ch = masked[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == ";" and depth <= 0:
                return i
            elif ch == "{" and depth <= 0:
                return i
            i += 1
        return n

    def _parse_stream_chain(self, chain: str) -> Optional[Tuple[str, List[str]]]:
        """
        解析 `<< a << b << c` 流式链：
        字面量段并入模板文本，非字面量段转换为 <*> 并收集参数（标准操纵符忽略）。
        """
        parts: List[str] = []
        params: List[str] = []
        # 顶层 `<<` 切分（排除 <</>> 运算符误伤：要求两侧非 < >）
        segments = []
        current: List[str] = []
        depth = 0
        i = 0
        n = len(chain)
        while i < n:
            ch = chain[i]
            if ch in "([{":
                depth += 1
                current.append(ch)
            elif ch in ")]}":
                depth -= 1
                current.append(ch)
            elif ch == "<" and depth == 0 and i + 1 < n and chain[i + 1] == "<" \
                    and (i + 2 >= n or chain[i + 2] != "<") and (i == 0 or chain[i - 1] != "<"):
                segments.append("".join(current))
                current = []
                i += 2
                continue
            else:
                current.append(ch)
            i += 1
        segments.append("".join(current))

        for seg in segments:
            text = seg.strip()
            if not text:
                continue
            if text in self.STREAM_MANIPULATORS:
                continue
            literal = parse_c_string(text)
            if literal is not None:
                parts.append(literal)
            else:
                parts.append("<*>")
                params.append(re.sub(r'\s+', ' ', text))
        if not parts:
            return None
        # C++ 流式插入相邻字面量直接相连，通配符按原链顺序拼接
        template = "".join(parts)
        return template, params

    # ------------------------------------------------------------------
    # 条目组装与上下文
    # ------------------------------------------------------------------

    def _append_entry(
        self,
        entries: List[LogEntry],
        code_lines: List[str],
        scopes: List[Dict[str, Any]],
        rel_path: str,
        line_no: int,
        log_level: str,
        logger_name: str,
        template: str,
        raw_pattern: str,
        params: List[str],
    ) -> None:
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
            log_level=log_level,
            logger_name=logger_name,
            template=template,
            raw_pattern=raw_pattern,
            param_count=template.count("<*>"),
            parameters=params,
            code_context=context,
            docstring=docstring,
            domain_tags=infer_domain_tags(rel_path, class_name, template),
        ))
