"""
多语言源码解析公共工具库 (Common Lexing & Parsing Utilities)
为 C / C++ / C# / TypeScript / Rust 等语言提取器提供统一的底层解析能力：
1. 字符串/注释感知的 1:1 原文掩码 (blank_strings_and_comments)，搜索用掩码、取文本用原文；
2. 语法敏感的参数列表拆分与括号配对 (split_args / find_matching_paren)；
3. 金标模板转换 (printf 动词、Rust {} 格式化、C# 插值串、TS 模板串 → <*>)；
4. 花括号作用域扫描 (ScopeScanner)：定位日志调用所在的类/结构体与函数/方法并提供函数级上下文；
5. 领域标签推断 (infer_domain_tags)。
"""

import re
from typing import List, Optional, Tuple, Dict, Any

# ==============================================================================
# 一、字符串/注释掩码：将字符串字面量与注释内容替换为空格（1:1 对齐原文偏移）
# ==============================================================================

def blank_strings_and_comments(code: str, language: str = "c_like") -> str:
    """
    将源码中的字符串字面量、字符字面量与注释整体替换为空格（含引号），
    保证返回文本与原文逐字符偏移 1:1 对齐：
    - 在掩码文本上执行正则搜索可彻底排除注释/字符串中的伪日志调用；
    - 需要提取字面量文本时，用同一偏移切回原文即可。
    """
    out = list(code)
    n = len(code)
    i = 0

    def blank(start: int, end: int):
        for j in range(start, min(end, n)):
            if out[j] != "\n":
                out[j] = " "

    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""

        # 行注释
        if ch == "/" and nxt == "/":
            j = code.find("\n", i)
            j = n if j == -1 else j
            blank(i, j)
            i = j
            continue

        # 块注释 (Rust 支持嵌套)
        if ch == "/" and nxt == "*":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if language == "rust" and code[j] == "/" and j + 1 < n and code[j + 1] == "*":
                    depth += 1
                    j += 2
                elif code[j] == "*" and j + 1 < n and code[j + 1] == "/":
                    depth -= 1
                    j += 2
                else:
                    j += 1
            blank(i, j)
            i = j
            continue

        # Rust 原始字符串/字节字符串 r"..." / r#"..."# / br#"..."# / b"..."
        if language == "rust" and (ch == "r" or ch == "b") and not (i > 0 and (code[i - 1].isalnum() or code[i - 1] == "_")):
            j = i
            if code[j] == "b":
                j += 1
            if j < n and code[j] == "r":
                hashes = 0
                k = j + 1
                while k < n and code[k] == "#":
                    hashes += 1
                    k += 1
                if k < n and code[k] == '"':
                    closer = '"' + "#" * hashes
                    end = code.find(closer, k + 1)
                    end = n if end == -1 else end + len(closer)
                    blank(i, end)
                    i = end
                    continue
            elif j < n and code[j] == '"':
                k = j + 1
                while k < n:
                    if code[k] == "\\":
                        k += 2
                    elif code[k] == '"':
                        k += 1
                        break
                    else:
                        k += 1
                blank(i, k)
                i = k
                continue

        # C++ 原始字符串 R"delim(...)delim"
        if language in ("c_like",) and ch == "R" and i + 1 < n and code[i + 1] == '"' and not (i > 0 and (code[i - 1].isalnum() or code[i - 1] == "_")):
            p = i + 2
            q = code.find("(", p)
            if q != -1:
                delim = code[p:q]
                closer = ")" + delim + '"'
                end = code.find(closer, q + 1)
                end = n if end == -1 else end + len(closer)
                blank(i, end)
                i = end
                continue

        # Go raw strings have no interpolation or escapes.
        if language == "go" and ch == "`":
            end = code.find("`", i + 1)
            end = n if end < 0 else end + 1
            blank(i, end)
            i = end
            continue

        # C# 插值/逐字字符串: $@"" / @$"" / $"" / @""
        if language == "csharp" and ch in ("$", "@") and i + 1 < n:
            j = i
            interpolated = False
            verbatim = False
            if code[j] == "$":
                interpolated = True
                j += 1
            if j < n and code[j] == "@":
                verbatim = True
                j += 1
            if j < n and code[j] == "$" and not interpolated:
                interpolated = True
                j += 1
            if j < n and code[j] == '"':
                if interpolated:
                    end = _blank_interpolated(code, out, j)
                else:
                    end = _blank_verbatim(code, out, j)
                blank(i, j)
                i = end
                continue

        # TS 模板字符串（含 ${} 插值孔整体掩蔽）
        if language == "typescript" and ch == "`":
            end = _blank_interpolated(code, out, i, backtick=True)
            i = end
            continue

        # TS 正则字面量启发式识别（避免正则内的引号破坏字符串状态）
        if language == "typescript" and ch == "/" and nxt not in ("/", "*"):
            if _is_regex_start(code, i):
                j = i + 1
                in_class = False
                while j < n:
                    cj = code[j]
                    if cj == "\\":
                        j += 2
                        continue
                    if cj == "[":
                        in_class = True
                    elif cj == "]":
                        in_class = False
                    elif cj == "/" and not in_class:
                        j += 1
                        break
                    elif cj == "\n":
                        break
                    j += 1
                while j < n and code[j].isalpha():
                    j += 1
                blank(i, j)
                i = j
                continue

        # 普通双引号字符串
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
            blank(i, j)
            i = j
            continue

        # 字符字面量 / Rust 生命周期
        if ch == "'":
            if language == "rust":
                # 'a' / '\'' 为字符字面量；'ident 为生命周期
                nxt1 = code[i + 1] if i + 1 < n else ""
                nxt2 = code[i + 2] if i + 2 < n else ""
                if nxt1 == "\\":
                    j = code.find("'", i + 2)
                    j = n if j == -1 else j + 1
                    blank(i, j)
                    i = j
                    continue
                elif nxt2 == "'":
                    blank(i, i + 3)
                    i += 3
                    continue
                else:
                    i += 1
                    continue
            else:
                j = i + 1
                while j < n:
                    if code[j] == "\\":
                        j += 2
                    elif code[j] == "'":
                        j += 1
                        break
                    else:
                        j += 1
                blank(i, j)
                i = j
                continue

        i += 1

    return "".join(out)


def _blank_interpolated(code: str, out: list, quote_pos: int, backtick: bool = False) -> int:
    """掩蔽模板字符串/插值字符串全文（含 ${} 插值孔内部代码），返回结束位置之后。"""
    n = len(code)
    closer = "`" if backtick else '"'
    i = quote_pos + 1
    while i < n:
        ch = code[i]
        if ch == "\\":
            i += 2
            continue
        if not backtick and ch == "{":
            if i + 1 < n and code[i + 1] == "{":
                i += 2
                continue
            i = _blank_hole(code, out, i)
            continue
        if not backtick and ch == "}":
            if i + 1 < n and code[i + 1] == "}":
                i += 2
                continue
            i += 1
            continue
        if backtick and ch == "$" and i + 1 < n and code[i + 1] == "{":
            i = _blank_hole(code, out, i + 1)
            continue
        if ch == closer:
            for j in range(quote_pos, i + 1):
                if out[j] != "\n":
                    out[j] = " "
            return i + 1
        i += 1
    for j in range(quote_pos, n):
        if out[j] != "\n":
            out[j] = " "
    return n


def _blank_hole(code: str, out: list, brace_pos: int) -> int:
    """掩蔽插值孔 {...} 或 ${...} 内部的全部字符（含嵌套字符串/花括号），返回闭合 } 之后位置。"""
    n = len(code)
    i = brace_pos
    depth = 0
    while i < n:
        ch = code[i]
        if ch == "{":
            depth += 1
            i += 1
            continue
        if ch == "}":
            depth -= 1
            i += 1
            if depth == 0:
                break
            continue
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
        if ch == "`":
            j = code.find("`", i + 1)
            j = n if j == -1 else j + 1
            i = j
            continue
        if ch == "'":
            j = i + 1
            while j < n:
                if code[j] == "\\":
                    j += 2
                elif code[j] == "'":
                    j += 1
                    break
                else:
                    j += 1
            i = j
            continue
        i += 1
    for j in range(brace_pos, i):
        if out[j] != "\n":
            out[j] = " "
    return i


def _blank_verbatim(code: str, out: list, quote_pos: int) -> int:
    """掩蔽 C# 逐字字符串 @\"...\"（\"\" 为转义引号）。"""
    n = len(code)
    i = quote_pos + 1
    while i < n:
        if code[i] == '"':
            if i + 1 < n and code[i + 1] == '"':
                i += 2
                continue
            i += 1
            break
        i += 1
    for j in range(quote_pos, i):
        if out[j] != "\n":
            out[j] = " "
    return i


_REGEX_PREV_CHARS = set("(,=:[!&|?{};+-*%~^<>")


def _is_regex_start(code: str, pos: int) -> bool:
    """TypeScript 正则字面量起点启发式判定。"""
    j = pos - 1
    while j >= 0 and code[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    prev = code[j]
    if prev in _REGEX_PREV_CHARS:
        return True
    if prev.isalpha() or prev == "_":
        k = j
        while k >= 0 and (code[k].isalnum() or code[k] == "_"):
            k -= 1
        word = code[k + 1:j + 1]
        return word in ("return", "typeof", "instanceof", "in", "of", "do", "else", "case", "new", "delete", "void", "await", "yield")
    return False


# ==============================================================================
# 二、参数拆分与括号配对（语法敏感：字符串/字符/注释安全）
# ==============================================================================

def split_args(args_str: str, language: str = "c_like") -> List[str]:
    """按顶层逗号拆分实参列表，正确跳过字符串、字符、括号嵌套与 C# 插值孔。"""
    args: List[str] = []
    current: List[str] = []
    depth = 0
    n = len(args_str)
    i = 0
    while i < n:
        ch = args_str[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if args_str[j] == "\\":
                    j += 2
                elif args_str[j] == '"':
                    j += 1
                    break
                else:
                    j += 1
            current.append(args_str[i:j])
            i = j
            continue
        if ch == "`":
            j = args_str.find("`", i + 1)
            j = n if j == -1 else j + 1
            current.append(args_str[i:j])
            i = j
            continue
        if ch == "'":
            j = i + 1
            while j < n:
                if args_str[j] == "\\":
                    j += 2
                elif args_str[j] == "'":
                    j += 1
                    break
                else:
                    j += 1
            current.append(args_str[i:j])
            i = j
            continue
        if ch in "([{":
            depth += 1
            current.append(ch)
        elif ch in ")]}":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            arg = "".join(current).strip()
            if arg:
                args.append(arg)
            current = []
        else:
            current.append(ch)
        i += 1

    last = "".join(current).strip()
    if last:
        args.append(last)
    return args


def find_matching_paren(text: str, open_pos: int) -> int:
    """从开括号位置寻找配对闭括号（字符串/字符感知），未配对返回 -1。"""
    depth = 0
    n = len(text)
    i = open_pos
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                elif text[j] == '"':
                    j += 1
                    break
                else:
                    j += 1
            i = j
            continue
        if ch == "`":
            j = text.find("`", i + 1)
            i = n if j == -1 else j + 1
            continue
        if ch == "'":
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                elif text[j] == "'":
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


# ==============================================================================
# 三、金标模板转换
# ==============================================================================

# C/C++ printf 动词: %s %d %5.2f %08x %zu %lld %.*s %p %m %% 等
C_FMT_RE = re.compile(r'%(?:\*)?(?:\.\*)?(?:\.\d+)?(?:[-+ #0]*\d*(?:\.\d+)?)?[hlLzjt]*[diouxXeEfFgGaAcspnm%]')

# Rust 格式化槽位: {} {:.2} {0} {name} {{ }}
RUST_FMT_RE = re.compile(r'\{\{|\}\}|\{[^{}]*\}')


def c_printf_to_template(fmt: str) -> Tuple[str, int]:
    """将 C/C++ printf 风格动词转换为 <*> 通配符，返回 (模板, 参数数目)。"""
    parts: List[str] = []
    last = 0
    count = 0
    for m in C_FMT_RE.finditer(fmt):
        token = m.group(0)
        parts.append(fmt[last:m.start()])
        if token == "%%":
            parts.append("%")
        else:
            parts.append("<*>")
            count += 1
        last = m.end()
    parts.append(fmt[last:])
    return "".join(parts).rstrip("\n\r"), count


def c_printf_to_template_and_params(fmt: str, args: List[str]) -> Tuple[str, List[str]]:
    """
    将 printf 格式串转换为金标模板并按 C 调用约定对齐实参：
    - %m (glibc errno 文案) 不消耗实参，槽位参数记为 strerror(errno)；
    - 宽度/精度中的 * 各消耗一个实参（如 %.*s 消耗长度与字符串两个实参，
      模板仅保留一个 <*> 槽位，长度实参被折叠丢弃以保证槽位与参数严格对齐）；
    - %%  还原为字面 %。
    """
    parts: List[str] = []
    params: List[str] = []
    last = 0
    ai = 0
    for m in C_FMT_RE.finditer(fmt):
        token = m.group(0)
        parts.append(fmt[last:m.start()])
        if token == "%%":
            parts.append("%")
        else:
            parts.append("<*>")
            if token.endswith("m"):
                params.append("strerror(errno)")
            else:
                ai += token.count("*")
                if ai < len(args):
                    params.append(args[ai])
                    ai += 1
                else:
                    params.append("unknown")
        last = m.end()
    parts.append(fmt[last:])
    return "".join(parts).rstrip("\n\r"), params


def brace_format_to_template_and_params(fmt: str, args: List[str]) -> Tuple[str, List[str]]:
    """
    将 {} 风格占位符格式串 (如 swoc::bwprint、Rust format!、Python .format)
    转换为 <*> 通配符，并按出现顺序对齐实参。
    约定：{{ }} 为转义花括号，不计为槽位。
    """
    parts: List[str] = []
    params: List[str] = []
    i = 0
    n = len(fmt)
    while i < n:
        ch = fmt[i]
        if ch == "{":
            if i + 1 < n and fmt[i + 1] == "{":
                parts.append("{")
                i += 2
                continue
            depth = 0
            j = i
            while j < n:
                if fmt[j] == "{":
                    depth += 1
                elif fmt[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            parts.append("<*>")
            params.append(args[len(params)] if len(params) < len(args) else "unknown")
            i = j + 1
            continue
        if ch == "}" and i + 1 < n and fmt[i + 1] == "}":
            parts.append("}")
            i += 2
            continue
        parts.append(ch)
        i += 1
    return "".join(parts).rstrip("\n\r"), params


def rust_format_to_template(fmt: str) -> Tuple[str, int]:
    """将 Rust {} 风格格式化槽位转换为 <*>，返回 (模板, 参数数目)。"""
    parts: List[str] = []
    last = 0
    count = 0
    for m in RUST_FMT_RE.finditer(fmt):
        token = m.group(0)
        parts.append(fmt[last:m.start()])
        if token in ("{{", "}}"):
            parts.append(token[0])
        else:
            parts.append("<*>")
            count += 1
        last = m.end()
    parts.append(fmt[last:])
    return "".join(parts).rstrip("\n\r"), count


_C_ADJ_STRING_RE = re.compile(r'\s*(?:L|u8|u|U)?\"(?:[^\"\\]|\\.)*\"')


def parse_c_string(token: str) -> Optional[str]:
    """
    提取 C 系字符串字面量内容（不做转义还原）。
    支持相邻字面量拼接 (C 翻译阶段合并)，如 "a %s " "b %d"。
    """
    token = token.strip()
    if not token.startswith('"') and not re.match(r'^(L|u8|u|U)"', token):
        return None
    parts = []
    pos = 0
    while pos < len(token):
        m = _C_ADJ_STRING_RE.match(token, pos)
        if not m:
            return None
        seg = m.group(0).strip()
        # 剥离可选前缀与首尾引号
        if seg[0] in "LuU" or seg.startswith("u8"):
            seg = seg[seg.index('"'):]
        parts.append(seg[1:-1])
        pos = m.end()
        if pos < len(token) and not token[pos:].strip():
            break
        if pos >= len(token):
            break
    return "".join(parts) if parts else None


def parse_js_string(token: str) -> Optional[str]:
    """提取 TS/JS 单/双引号字符串字面量内容。"""
    token = token.strip()
    if len(token) >= 2 and token[0] in ("'", '"') and token[-1] == token[0]:
        return token[1:-1]
    return None


def parse_template_literal(content: str) -> Tuple[str, List[str]]:
    """
    解析 TS 模板字符串内容 (不含反引号)：
    ${expr} 插值孔转换为 <*> 并收集参数表达式，`{{`/`}}` 无需处理。
    """
    parts: List[str] = []
    params: List[str] = []
    i = 0
    n = len(content)
    while i < n:
        if content[i] == "$" and i + 1 < n and content[i + 1] == "{":
            depth = 0
            j = i + 1
            while j < n:
                if content[j] == "{":
                    depth += 1
                elif content[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            expr = content[i + 2:j].strip()
            parts.append("<*>")
            params.append(expr)
            i = j + 1
        else:
            parts.append(content[i])
            i += 1
    return "".join(parts).rstrip("\n\r"), params


def parse_csharp_interpolated(content: str) -> Tuple[str, List[str]]:
    """
    解析 C# 插值字符串内容 (不含引号)：
    {expr} / {expr:format} 插值孔转换为 <*>，{{ }} 转义还原为字面花括号。
    """
    parts: List[str] = []
    params: List[str] = []
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if ch == "{":
            if i + 1 < n and content[i + 1] == "{":
                parts.append("{")
                i += 2
                continue
            depth = 0
            j = i
            while j < n:
                if content[j] == "{":
                    depth += 1
                elif content[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            expr = content[i + 1:j].strip()
            # 剥离对齐/格式说明段 (:format)
            if ":" in expr:
                expr = expr.split(":", 1)[0].strip()
            parts.append("<*>")
            params.append(expr)
            i = j + 1
            continue
        if ch == "}":
            if i + 1 < n and content[i + 1] == "}":
                parts.append("}")
                i += 2
                continue
            i += 1
            continue
        parts.append(ch)
        i += 1
    return "".join(parts).rstrip("\n\r"), params


def snake_case(name: str) -> str:
    """将 CamelCase 标识符转换为 snake_case (trc 结构化键名渲染约定)。"""
    out = re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()
    return out


# ==============================================================================
# 四、花括号作用域扫描：定位类/结构体与函数/方法区间
# ==============================================================================

class Scope:
    """源码作用域实体 (类型作用域或函数作用域)"""

    __slots__ = ("kind", "name", "start", "end", "header")

    def __init__(self, kind: str, name: str, start: int, end: int = 0, header: str = ""):
        self.kind = kind          # 'type' | 'function' | 'block'
        self.name = name
        self.start = start        # 起始行 (1-based)
        self.end = end            # 结束行 (1-based, 未闭合时为文件末行)
        self.header = header

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "name": self.name, "start": self.start, "end": self.end}


# 控制流关键字（非函数作用域）
_CONTROL_KEYWORDS = {
    "if", "else", "for", "foreach", "while", "switch", "catch", "do", "try",
    "finally", "lock", "using", "unsafe", "match", "loop", "when", "guard",
}


def _arrow_name(pre: str) -> str:
    """从箭头函数前缀中提取绑定名 (const foo = / onEvent: / foo = 等)"""
    stripped = re.sub(r'\([^)]*\)|\{[^}]*\}|\[[^\]]*\]|<[^<>]*>', ' ', pre)
    words = re.findall(r'[A-Za-z_$][\w$]*', stripped)
    if not words:
        return "lambda"
    if words[0] in ("const", "let", "var", "async", "export"):
        if len(words) >= 2:
            return words[1]
    return words[-1]

_C_LIKE_TYPE_RE = re.compile(r'\b(class|struct|union|namespace|enum)\s+(\w+)')
_C_LIKE_FUNC_RE = re.compile(r'\b(\w+)\s*\([^;()]*\)\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?(?:final\s*)?(?:->\s*[\w:<>,\s\*&\[\]]+)?$')

_CSHARP_TYPE_RE = re.compile(r'\b(class|struct|record|interface|enum|namespace)\s+(\w+)')
_CSHARP_FUNC_RE = re.compile(r'\b(\w+)\s*(?:<[^<>]*>)?\s*\(')

_TS_TYPE_RE = re.compile(r'\b(class|interface|enum|namespace|module)\s+(\w+)')
_TS_FUNC_RE = re.compile(r'\bfunction\s*\*?\s*(\w+)?')
_TS_METHOD_RE = re.compile(r'\b(\w+)\s*(?:<[^<>]*>)?\s*\(')

_RUST_TYPE_RE = re.compile(r'\b(struct|enum|trait|mod|union)\s+(\w+)')
_RUST_FN_RE = re.compile(r'\bfn\s+(\w+)')
_RUST_IMPL_RE = re.compile(r'\bimpl\b')


class ScopeScanner:
    """基于花括号配对的作用域扫描器 (字符串/注释已掩蔽后使用)。"""

    def __init__(self, language: str):
        self.language = language

    def scan(self, masked: str) -> List[Scope]:
        scopes: List[Scope] = []
        stack: List[Scope] = []
        stmt_chars: List[str] = []
        line = 1
        for ch in masked:
            if ch == "\n":
                line += 1
                stmt_chars.append(ch)
                continue
            if ch == "{":
                header = "".join(stmt_chars)
                scope = self._classify(header, line)
                stack.append(scope)
                scopes.append(scope)
                stmt_chars = []
                continue
            if ch == "}":
                if stack:
                    scope = stack.pop()
                    scope.end = line
                stmt_chars = []
                continue
            if ch == ";":
                stmt_chars = []
                continue
            stmt_chars.append(ch)

        for scope in stack:
            scope.end = line
        scopes.sort(key=lambda s: s.start)
        return scopes

    def _classify(self, header: str, line: int) -> Scope:
        tail = header[-400:]
        lang = self.language

        if lang in ("c_like",):
            m = _C_LIKE_TYPE_RE.search(tail)
            if m and "(" not in tail[m.end():]:
                return Scope("type", m.group(2), line, header=tail)
            m = _C_LIKE_FUNC_RE.search(tail)
            if m and m.group(1) not in _CONTROL_KEYWORDS:
                name = m.group(1)
                qm = re.search(r'(\w+)\s*(?:<[^>]*>)?\s*::\s*~?' + re.escape(name) + r'\s*\(', tail)
                if qm:
                    name = f"{qm.group(1)}::{name}"
                return Scope("function", name, line, header=tail)
            return Scope("block", "", line, header=tail)

        if lang == "csharp":
            m = _CSHARP_TYPE_RE.search(tail)
            if m:
                return Scope("type", m.group(2), line, header=tail)
            if "=>" in tail:
                return Scope("function", _arrow_name(tail.split("=>")[0]), line, header=tail)
            m = _CSHARP_FUNC_RE.search(tail)
            if m and m.group(1) not in _CONTROL_KEYWORDS:
                return Scope("function", m.group(1), line, header=tail)
            return Scope("block", "", line, header=tail)

        if lang == "typescript":
            m = _TS_TYPE_RE.search(tail)
            if m:
                return Scope("type", m.group(2), line, header=tail)
            m = _TS_FUNC_RE.search(tail)
            if m:
                return Scope("function", m.group(1) or "anonymous", line, header=tail)
            if "=>" in tail:
                return Scope("function", _arrow_name(tail.split("=>")[0]), line, header=tail)
            m = _TS_METHOD_RE.search(tail)
            if m and m.group(1) not in _CONTROL_KEYWORDS:
                return Scope("function", m.group(1), line, header=tail)
            return Scope("block", "", line, header=tail)

        # rust
        m = _RUST_FN_RE.search(tail)
        if m:
            return Scope("function", m.group(1), line, header=tail)
        m = _RUST_TYPE_RE.search(tail)
        if m:
            return Scope("type", m.group(2), line, header=tail)
        if _RUST_IMPL_RE.search(tail):
            im = re.search(r'\bimpl(?:<[^>]*>)?\s+(?:[\w:]+::)*(\w+)', tail)
            return Scope("type", im.group(1) if im else "Impl", line, header=tail)
        return Scope("block", "", line, header=tail)


def locate_scope(scopes: List[Scope], line_no: int) -> Tuple[str, str, Optional[Scope]]:
    """
    定位日志调用所在作用域：
    返回 (class_name, method_name, enclosing_function_scope)。
    支持 C++ 类限定函数名 (如 AIModule::think) 自动拆分出类名。
    """
    func_scope: Optional[Scope] = None
    type_scope: Optional[Scope] = None
    for sc in scopes:
        if sc.start <= line_no <= sc.end:
            if sc.kind == "function":
                func_scope = sc
            elif sc.kind == "type":
                type_scope = sc
    class_name = type_scope.name if type_scope else ""
    method_name = func_scope.name if func_scope else ""
    if "::" in method_name:
        qualifier, method_name = method_name.rsplit("::", 1)
        class_name = qualifier
    return class_name, method_name, func_scope


# ==============================================================================
# 五、上下文与注释提取
# ==============================================================================

def get_expanded_context(
    lines: List[str],
    log_line_no: int,
    func_bounds: Optional[Scope],
    max_context_tokens: int = 5000,
) -> str:
    """
    提取完整函数上下文（≤ max_context_tokens Token 预算）。
    超长函数截取以日志打印行为中心的滑动窗口，并保留函数签名作为头部背景。
    """
    if not lines or log_line_no <= 0:
        return ""

    if not func_bounds:
        start = max(0, log_line_no - 20)
        end = min(len(lines), log_line_no + 20)
        return "\n".join(lines[start:end])

    f_start = func_bounds.start
    f_end = min(func_bounds.end, len(lines))
    func_code = "\n".join(lines[f_start - 1:f_end])

    approx_tokens = len(func_code) // 4
    if approx_tokens <= max_context_tokens:
        return func_code

    chars_budget = max_context_tokens * 4
    half_chars = chars_budget // 2
    log_idx = log_line_no - 1

    start_idx = log_idx
    accum = 0
    while start_idx > f_start - 1 and accum < half_chars:
        start_idx -= 1
        accum += len(lines[start_idx]) + 1

    end_idx = log_idx
    accum = 0
    while end_idx < f_end and accum < half_chars:
        accum += len(lines[end_idx]) + 1
        end_idx += 1

    sig_end = min(f_start + 3, f_end)
    signature = "\n".join(lines[f_start - 1:sig_end])
    body_slice = "\n".join(lines[start_idx:end_idx])
    return f"// [Enclosing Function Signature]\n{signature}\n// ... [Context Around Line {log_line_no}] ...\n{body_slice}"


def extract_preceding_comments(
    lines: List[str],
    line_no: int,
    func_bounds: Optional[Scope],
    max_lines: int = 15,
) -> str:
    """提取函数/日志语句前方的注释块 (JavaDoc / GoDoc / /// 文档注释等)。"""
    target_line = func_bounds.start if func_bounds else line_no
    comments: List[str] = []
    idx = target_line - 2
    while idx >= 0 and len(comments) < max_lines:
        line = lines[idx].strip()
        if line.startswith("//") or line.startswith("/*") or line.startswith("*"):
            comments.insert(0, line)
            idx -= 1
        else:
            break
    return " ".join(comments)


# ==============================================================================
# 六、领域标签推断
# ==============================================================================

_DOMAIN_KEYWORDS = {
    "network": ["connect", "disconnect", "socket", "port", "ip", "session", "channel", "http", "grpc", "endpoint", "proxy", "tunnel", "packet", "tcp", "udp", "websocket"],
    "storage": ["disk", "volume", "snapshot", "pv", "pvc", "mount", "unmount", "bucket", "object", "tier", "heal", "rdb", "aof", "persist", "checkpoint", "flush", "replica"],
    "consensus": ["leader", "election", "etcd", "raft", "quorum", "lease", "lock", "vote", "term"],
    "security": ["auth", "cert", "token", "rbac", "permission", "ssl", "tls", "policy", "credential", "encrypt", "signature", "acl", "login"],
    "lifecycle": ["startup", "shutdown", "init", "close", "start", "stop", "exit", "terminate", "reload", "restart"],
    "cluster": ["node", "cluster", "member", "peer", "topology", "status", "failover", "shard"],
    "container": ["pod", "container", "sandbox", "cgroup", "kubelet", "runtime"],
    "scheduling": ["schedule", "queue", "bind", "filter", "prioritize", "preempt"],
    "cache": ["cache", "evict", "expire", "ttl", "hit", "miss", "lru"],
    "protocol": ["smtp", "imap", "pop3", "jmap", "sieve", "dns", "spf", "dkim", "dmarc", "tls", "quic", "mime"],
    "game": ["actor", "unit", "battle", "mission", "mod", "map", "sprite", "voxel", "lobby", "player", "tick", "render"],
    "email": ["mail", "message", "mailbox", "delivery", "queue", "recipient", "sender", "spool"],
}


def infer_domain_tags(file_path: str, class_name: str, template: str) -> List[str]:
    """基于路径/类名/模板文本关键词自动化标注领域标签。"""
    tags = set()
    text = f"{file_path} {class_name} {template}".lower()
    for category, kw_list in _DOMAIN_KEYWORDS.items():
        if any(kw in text for kw in kw_list):
            tags.add(category)
    return list(tags)


# ==============================================================================
# 七、日志条目 ID 生成（跨文件唯一化：附加项目内相对路径）
# ==============================================================================

def make_log_id(repo: str, class_name: str, line_no: int, idx: int, rel_path: str) -> str:
    """
    生成跨文件唯一且确定性的 log_id：
    旧格式 {repo}_{class}_L{line}_{idx} 在多文件中 class/line/idx 相同时会冲突，
    附加相对路径后可跨文件消歧；同一输入重跑生成同一 ID，保证幂等覆盖更新。
    """
    safe_path = re.sub(r'[^A-Za-z0-9_.-]+', '_', rel_path)
    return f"{repo}_{class_name}_L{line_no}_{idx}_{safe_path}"
