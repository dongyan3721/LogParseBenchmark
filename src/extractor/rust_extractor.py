"""
Rust 源码日志提取器 (RustLogExtractor)
覆盖 Rust 生态两大日志体系：
1. Stalwart 结构化事件体系 (trc crate)：
   - `trc::event!(Network(trc::NetworkEvent::Closed), SpanId = x, ...)` 事件宏调用；
   - `trc::JmapEvent::NotFound.into_err().reason(err).document_id(id)` 错误事件构造链；
   自动加载仓库内 `enums_impl.rs` 的 `as_str/description/level` 映射表，
   还原真实文本日志行格式 `description (event.id) key=<*> ...` 作为金标模板；
2. 通用 tracing / log 风格格式化宏：`info!("fmt {}", a)`、`tracing::warn!`、`log::error!` 等，
   支持 target/字段前置子句与 Rust {} 格式化槽位转换。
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
    rust_format_to_template,
    parse_c_string,
    ScopeScanner,
    locate_scope,
    get_expanded_context,
    extract_preceding_comments,
    infer_domain_tags,
    snake_case,
   make_log_id,
)


@ExtractorRegistry.register
class RustLogExtractor(BaseLogExtractor):
    """
    针对 Rust (trc 结构化事件 / tracing / log) 的静态日志提取器。
    遵循 BaseLogExtractor 抽象协议并自动注册至 ExtractorRegistry。
    """

    language = "rust"
    supported_extensions = {".rs"}

    # trc::event! 事件宏入口
    EVENT_MACRO_RE = re.compile(r'(?:\btrc::)?\bevent!\s*\(')

    # trc::error! 错误入口
    TRC_ERROR_RE = re.compile(r'\btrc::error!\s*\(')

    # 错误事件构造链: XxxEvent::Variant.into_err()
    INTO_ERR_RE = re.compile(
        r'(?:\btrc::)?\b(\w+)Event::(\w+)\s*\.\s*into_err\s*\(\s*\)'
    )

    # 事件宏首个实参: Group(trc::GroupEvent::Variant)
    EVENT_HEAD_RE = re.compile(
        r'^\s*(?:trc::)?(?:EventType::)?(\w+)\s*\(\s*(?:trc::)?(\w+)::(\w+)'
    )

    # 通用 tracing/log 格式化宏
    FMT_MACRO_RE = re.compile(
        r'\b(?:(?:tracing|log)::)?(info|warn|error|debug|trace)!\s*\('
    )

    # 结构化字段/ctx 构造器: .reason(x) / .document_id(id) 等单实参方法
    BUILDER_RE = re.compile(r'\.\s*(\w+)\s*\(')

    # 领域事件构造器黑名单 (非 ctx 字段)
    BUILDER_SKIP = {
        "into_err", "into", "to_string", "to_owned", "as_ref", "clone",
        "unwrap", "expect", "map", "ok", "err", "and_then", "or_else",
    }

    FMT_LEVELS = {
        "info": "INFO", "warn": "WARN", "error": "ERROR",
        "debug": "DEBUG", "trace": "TRACE",
    }

    # 结构化事件缺省级别推断关键字
    ERROR_HINTS = ("error", "failed", "failure", "invalid", "corrupt", "denied", "reject", "timeout", "missing", "unsupported")
    WARN_HINTS = ("warn", "throttle", "retry", "deprecat", "limit", "refused", "unauthorized", "expired")

    def __init__(self, repo_name: str, repo_path: str, max_context_tokens: Optional[int] = None):
        self.cfg = get_config()
        self.repo_name = repo_name
        self.repo_path = repo_path
        self.max_context_tokens = max_context_tokens if max_context_tokens is not None else self.cfg.get("extractor.max_context_tokens", 5000)
        self.skip_dirs = set(self.cfg.get("extractor.skip_dirs", ["vendor", "third_party", ".github", "build", "target"]))
        # 延迟加载 trc 事件语义映射表 (id / description / level)
        self._id_map: Dict[Tuple[str, str], str] = {}
        self._desc_map: Dict[Tuple[str, str], str] = {}
        self._level_map: Dict[Tuple[str, str], str] = {}
        self._semantics_loaded = False

    def is_target_file(self, filename: str) -> bool:
        return filename.endswith(".rs")

    def find_source_files(self) -> List[str]:
        """查找 Rust 源文件，跳过构建产物/集成测试/基准目录"""
        skip = set(self.skip_dirs) | {"target", "tests", "benches", "node_modules", "vendor"}
        matched = []
        for root, dirs, files in os.walk(self.repo_path):
            dirs[:] = [d for d in dirs if d not in skip]
            for f in files:
                if self.is_target_file(f):
                    matched.append(os.path.join(root, f))
        return matched

    # ------------------------------------------------------------------
    # trc 事件语义表加载 (源自被提取仓库的 enums_impl.rs)
    # ------------------------------------------------------------------

    def _load_semantics(self) -> None:
        if self._semantics_loaded:
            return
        self._semantics_loaded = True
        for root, dirs, files in os.walk(self.repo_path):
            dirs[:] = [d for d in dirs if d not in self.skip_dirs]
            if "enums_impl.rs" in files:
                path = os.path.join(root, "enums_impl.rs")
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                    self._parse_semantics(content)
                    return
                except Exception:
                    return

    def _parse_semantics(self, content: str) -> None:
        """解析 EventType 的 as_str/description/message/level 四组映射"""
        blocks = re.split(r'\n\s*pub fn ', content)
        for block in blocks:
            m = re.match(r'(\w+)', block)
            if not m:
                continue
            fn_name = m.group(1)
            if fn_name == "level":
                for gm in re.finditer(
                    r'EventType::(\w+)\(\w+::(\w+)\)\s*=>\s*Level::(\w+)', block
                ):
                    self._level_map[(gm.group(1), gm.group(2))] = gm.group(3).upper()
            elif fn_name == "as_str":
                for gm in re.finditer(
                    r'EventType::(\w+)\(\w+::(\w+)\)\s*=>\s*(?:\{\s*)?"([^"]*)"', block
                ):
                    self._id_map[(gm.group(1), gm.group(2))] = gm.group(3)
            elif fn_name in ("description", "message"):
                # description 为文本日志行的权威消息；message 仅作缺失时兜底
                for gm in re.finditer(
                    r'EventType::(\w+)\(\w+::(\w+)\)\s*=>\s*(?:\{\s*)?"([^"]*)"', block
                ):
                    key = (gm.group(1), gm.group(2))
                    if fn_name == "description" or key not in self._desc_map:
                        self._desc_map[key] = gm.group(3)

    # ------------------------------------------------------------------
    # 主解析流程
    # ------------------------------------------------------------------

    def extract_from_code(self, code: str, rel_path: str) -> List[LogEntry]:
        """解析单个 Rust 源文件，提取 trc 事件与 tracing/log 风格日志语句。"""
        self._load_semantics()
        entries: List[LogEntry] = []
        code_lines = code.splitlines()
        masked = blank_strings_and_comments(code, "rust")
        scanner = ScopeScanner("rust")
        scopes = scanner.scan(masked)

        claimed: List[Tuple[int, int]] = []

        # 1. trc::event!(Group(Event::Variant), Key = value, ...)
        for match in self.EVENT_MACRO_RE.finditer(masked):
            open_paren = match.end() - 1
            close_paren = find_matching_paren(masked, open_paren)
            if close_paren == -1:
                continue
            args_str = code[open_paren + 1:close_paren]
            line_no = code[:match.start()].count("\n") + 1
            res = self._parse_event_macro(args_str)
            if not res:
                continue
            template, raw_pattern, params, log_level = res
            self._append_entry(entries, code_lines, scopes, rel_path, line_no,
                               log_level, "trc", template, raw_pattern, params)
            claimed.append((match.start(), close_paren))

        # 2. trc::error! / 通用格式化宏入口
        for match in self.TRC_ERROR_RE.finditer(masked):
            if self._inside_claimed(match.start(), claimed):
                continue
            open_paren = match.end() - 1
            close_paren = find_matching_paren(masked, open_paren)
            if close_paren == -1:
                continue
            args_str = code[open_paren + 1:close_paren]
            line_no = code[:match.start()].count("\n") + 1
            res = self._parse_error_macro(args_str)
            if not res:
                continue
            template, raw_pattern, params, log_level = res
            self._append_entry(entries, code_lines, scopes, rel_path, line_no,
                               log_level, "trc", template, raw_pattern, params)
            claimed.append((match.start(), close_paren))

        # 3. 错误事件构造链 XxxEvent::Variant.into_err().reason(...)
        for match in self.INTO_ERR_RE.finditer(masked):
            if self._inside_claimed(match.start(), claimed):
                continue
            group, variant = match.group(1), match.group(2)
            chain_end = self._scan_builder_chain(masked, match.end())
            line_no = code[:match.start()].count("\n") + 1
            builders = self._parse_builders(code[match.end():chain_end])
            template, raw_pattern, params, log_level = self._build_event_template(
                group, variant, builders, error_site=True
            )
            if not template:
                continue
            self._append_entry(entries, code_lines, scopes, rel_path, line_no,
                               log_level, "trc", template, raw_pattern, params)

        # 4. 通用 tracing/log 格式化宏 (info!/warn!/error!/debug!/trace!)
        for match in self.FMT_MACRO_RE.finditer(masked):
            if self._inside_claimed(match.start(), claimed):
                continue
            open_paren = match.end() - 1
            close_paren = find_matching_paren(masked, open_paren)
            if close_paren == -1:
                continue
            args_str = code[open_paren + 1:close_paren]
            line_no = code[:match.start()].count("\n") + 1
            res = self._parse_fmt_macro(match.group(1), args_str)
            if not res:
                continue
            template, raw_pattern, params, log_level = res
            self._append_entry(entries, code_lines, scopes, rel_path, line_no,
                               log_level, match.group(1), template, raw_pattern, params)

        return entries

    # ------------------------------------------------------------------
    # 各类入口解析
    # ------------------------------------------------------------------

    def _parse_event_macro(self, args_str: str) -> Optional[Tuple[str, str, List[str], str]]:
        """解析 trc::event!(Group(Event::Variant), Key = value, ...)"""
        args = split_args(args_str, "rust")
        if not args:
            return None
        head = self.EVENT_HEAD_RE.match(args[0])
        if not head:
            return None
        group, _event_enum, variant = head.group(1), head.group(2), head.group(3)

        builders: List[Tuple[str, str]] = []
        for arg in args[1:]:
            if "=" in arg:
                key, value = arg.split("=", 1)
                key = key.strip()
                if re.fullmatch(r'[A-Za-z_]\w*', key):
                    builders.append((key, value.strip()))
        return self._build_event_template(group, variant, builders, error_site=False)

    def _parse_error_macro(self, args_str: str) -> Optional[Tuple[str, str, List[str], str]]:
        """
        解析 trc::error!(expr)：仅当表达式自身携带可解析的事件类型时抽取，
        否则交由错误构造链入口 (INTO_ERR_RE) 覆盖，避免重复与空模板。
        """
        em = re.search(r'(?:\btrc::)?\b(\w+)Event::(\w+)', args_str)
        if not em:
            return None
        group, variant = em.group(1), em.group(2)
        # 丢弃至事件类型的构造噪音后扫描 ctx 构造器
        builders = self._parse_builders(args_str[em.end():])
        return self._build_event_template(group, variant, builders, error_site=True)

    def _parse_fmt_macro(self, macro: str, args_str: str) -> Optional[Tuple[str, str, List[str], str]]:
        """解析 tracing/log 风格格式化宏 (支持 target:/字段前置子句)"""
        args = split_args(args_str, "rust")
        if not args:
            return None
        fmt_index = 0
        for i, arg in enumerate(args):
            if parse_c_string(arg) is not None:
                fmt_index = i
                break
        else:
            return None
        fmt_str = parse_c_string(args[fmt_index])
        if fmt_str is None:
            return None
        template, n_slots = rust_format_to_template(fmt_str)
        if not template:
            return None
        params = args[fmt_index + 1:]
        return template, fmt_str, params, self.FMT_LEVELS.get(macro, "INFO")

    def _build_event_template(
        self,
        group: str,
        variant: str,
        builders: List[Tuple[str, str]],
        error_site: bool,
    ) -> Tuple[str, str, List[str], str]:
        """按 trc 文本日志行渲染格式组装金标模板: description (event.id) key=<*>"""
        key = (group, variant)
        self._load_semantics()
        event_id = self._id_map.get(key) or f"{snake_case(group)}.{snake_case(variant)}"
        desc = self._desc_map.get(key, "")
        base = f"{desc} ({event_id})" if desc else event_id

        parts = [base]
        params: List[str] = []
        for name, value in builders:
            if name in self.BUILDER_SKIP:
                continue
            parts.append(f"{snake_case(name)}=<*>")
            params.append(value)

        level = self._level_map.get(key)
        if not level:
            # enums_impl.rs 的 level() 未显式标注的事件默认 Level::Debug
            level = "DEBUG"
        return " ".join(parts), event_id, params, level

    # ------------------------------------------------------------------
    # 构造链扫描
    # ------------------------------------------------------------------

    def _scan_builder_chain(self, masked: str, pos: int) -> int:
        """自 .into_err() 之后向右扫描 .builder(...) 链式调用，返回链终点"""
        n = len(masked)
        i = pos
        while i < n:
            j = i
            while j < n and masked[j] in " \t\r\n":
                j += 1
            if j >= n or masked[j] != ".":
                break
            m = self.BUILDER_RE.match(masked, j)
            if not m:
                break
            open_paren = m.end() - 1
            close_paren = find_matching_paren(masked, open_paren)
            if close_paren == -1:
                break
            i = close_paren + 1
        return i

    def _parse_builders(self, chain_text: str) -> List[Tuple[str, str]]:
        """解析链式 ctx 构造器的 (键名, 值表达式) 列表"""
        builders: List[Tuple[str, str]] = []
        for m in self.BUILDER_RE.finditer(chain_text):
            name = m.group(1)
            if name in self.BUILDER_SKIP:
                continue
            open_paren = m.end() - 1
            close_paren = find_matching_paren(chain_text, open_paren)
            if close_paren == -1:
                continue
            arg = chain_text[open_paren + 1:close_paren].strip()
            if not arg:
                continue
            builders.append((name, arg))
        return builders

    @staticmethod
    def _inside_claimed(pos: int, claimed: List[Tuple[int, int]]) -> bool:
        return any(start <= pos <= end for start, end in claimed)

    # ------------------------------------------------------------------
    # 条目组装
    # ------------------------------------------------------------------

    def _append_entry(
        self,
        entries: List[LogEntry],
        code_lines: List[str],
        scopes: List[Any],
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
