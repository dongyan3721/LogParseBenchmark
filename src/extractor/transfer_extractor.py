"""Conservative source-format extraction for non-target transfer training.

Only explicit logging calls with literal format strings are accepted. Unsupported
formatting is rejected, never padded with invented parameters. No target corpus
is an input. These are source-format contracts, not claims about benchmark labels.
"""
from __future__ import annotations

import ast
from collections import Counter
import hashlib
from pathlib import Path
import re
import subprocess

from .common import blank_strings_and_comments, find_matching_paren, split_args, parse_c_string, C_FMT_RE

DONORS = {'mihomo': 'go', 'adguardhome': 'go', 'dropbear': 'c', 'mosquitto': 'c', 'ipmitool': 'c'}
GO_FMT = re.compile(r'%[-+# 0]*\d*(?:\.\d+)?[vTtbcdoOxXUeEfFgGspq%]')
GO_CALL = re.compile(r'(?<![\w.])(?:log|logger)\.(?:Infof?|Infoln|Warn(?:f|ln)?|Warningf?|Errorf?|Errorln|Debugf?|Debugln|Printf|Fatalf?|Fatalln)\s*\(')
C_CALL = re.compile(r'(?<![\w.>])(?:dropbear_log|log__printf|lprintf)\s*\(')
SKIP = {'.git', 'vendor', 'third_party', 'tests', 'test', 'fuzz', 'fuzzing', 'node_modules', 'examples'}
_ESCAPE = re.compile(r'\\(x[0-9a-fA-F]+|[0-7]{1,3}|[abfnrtv\\\'"?]|\r?\n)')
_ESCAPES = dict(zip('abfnrtv\\\'"?', '\a\b\f\n\r\t\v\\\'"?'))


def decode_c(text):
    def sub(m):
        token = m[1]
        if token.startswith('x'):
            return chr(int(token[1:], 16))
        if token[0].isdigit():
            return chr(int(token, 8))
        if '\n' in token:
            return ''
        return _ESCAPES[token]
    return _ESCAPE.sub(sub, text)


def literal(token, language):
    token = token.strip()
    if language == 'go':
        if re.fullmatch(r'`[^`]*`', token, re.DOTALL):
            return token[1:-1].replace('\r', '')
        if not re.fullmatch(r'"(?:[^"\\]|\\.)*"', token, re.DOTALL):
            return None
        try:
            result = ast.literal_eval(token)
            return result if isinstance(result, str) else None
        except (SyntaxError, ValueError):
            return None
    raw = parse_c_string(token)
    return decode_c(raw) if raw is not None else None


def format_literal(value, verb):
    if verb.endswith('q'):
        import json
        return json.dumps(value, ensure_ascii=False)
    if verb[-1] in 'sv':
        return value
    raise ValueError('unsupported constant argument formatting')


def scalar_literal(token):
    token = token.strip()
    if token in ('true', 'false'):
        return token == 'true'
    if re.fullmatch(r'[+-]?(?:0[xX][0-9a-fA-F]+|\d+)[uUlL]*', token):
        number = re.sub(r'[uUlL]+$', '', token)
        return int(number, 16 if 'x' in number.lower() else 10)
    if re.fullmatch(r'[+-]?\d+\.\d+(?:[eE][+-]?\d+)?', token):
        return float(token)
    return None


def format_scalar(value, verb):
    if verb[-1] in ('v', 't'):
        return str(value).lower() if isinstance(value, bool) else str(value)
    if verb[-1] == 'b':
        return format(value, 'b')
    if verb[-1] == 'O':
        return '0o'+format(value, 'o')
    if verb[-1] == 'U':
        return f'U+{value:04X}'
    normalized = re.sub(r'[hlLzjt]', '', verb[:-1])+verb[-1]
    if normalized[-1] not in 'diuoxXeEfFgGc':
        raise ValueError('unsupported scalar formatting')
    try:
        return normalized % value
    except (TypeError, ValueError):
        raise ValueError('unsupported scalar formatting') from None


def parse_format(fmt, arguments, language):
    pattern = GO_FMT if language == 'go' else C_FMT_RE
    parts, slots, pos, ai = [], [], 0, 0
    for match in pattern.finditer(fmt):
        if '%' in fmt[pos:match.start()]:
            raise ValueError('unsupported format verb')
        parts.append(fmt[pos:match.start()])
        verb = match[0]
        if verb == '%%':
            parts.append('%')
        else:
            if verb[-1] in 'naA':
                raise ValueError('unsupported printf output verb')
            if verb.endswith('m'):
                expr = 'strerror(errno)'
            else:
                ai += verb.count('*')
                if ai >= len(arguments):
                    raise ValueError('missing format argument')
                expr = arguments[ai]
                ai += 1
            constant = literal(expr, language)
            scalar = scalar_literal(expr)
            if constant is not None:
                parts.append(format_literal(constant, verb))
            elif scalar is not None:
                parts.append(format_scalar(scalar, verb))
            else:
                parts.append('<*>')
                slots.append({'expression': expr, 'verb': verb})
        pos = match.end()
    if '%' in fmt[pos:] or ai != len(arguments):
        raise ValueError('unsupported format or extra arguments')
    parts.append(fmt[pos:])
    template = ''.join(parts).rstrip('\r\n')
    if '<*><*>' in template:
        raise ValueError('adjacent slot boundaries are unidentifiable')
    return template, slots


def extract_file(code, rel_path, repo, language):
    masked = blank_strings_and_comments(code, 'go' if language == 'go' else 'c_like')
    calls = GO_CALL if language == 'go' else C_CALL
    entries, rejected = [], Counter()
    for match in calls.finditer(masked):
        start = match.end() - 1
        end = find_matching_paren(code, start)
        if end < 0:
            rejected['unclosed_call'] += 1
            continue
        if masked[masked.rfind('\n', 0, match.start()) + 1:match.start()].lstrip().startswith('#'):
            rejected['preprocessor'] += 1
            continue
        args = split_args(code[start + 1:end])
        index = 0 if language == 'go' else 2 if 'log__printf' in match[0] else 1
        if len(args) <= index:
            continue
        fmt = literal(args[index], language)
        if fmt is None:
            rejected['nonliteral_format'] += 1
            continue
        try:
            template, slots = parse_format(fmt, args[index + 1:], language)
        except ValueError:
            rejected['unsupported_format'] += 1
            continue
        if not template.strip() or len(template) > 1000 or '\n' in template or '\r' in template or len(slots) > 16:
            rejected['length_or_multiline'] += 1
            continue
        if not re.search(r'[A-Za-z]{3}', template.replace('<*>', '')):
            rejected['no_static_evidence'] += 1
            continue
        line = code.count('\n', 0, match.start()) + 1
        identity = hashlib.sha256(f'{repo}\0{rel_path}\0{line}\0{template}'.encode()).hexdigest()
        entries.append({'id': identity, 'repo': repo, 'file': rel_path, 'line': line,
                        'template': template, 'raw_pattern': fmt, 'slots': slots,
                        'call': match[0].rstrip('(').strip(),
                        'context': code[max(0, match.start()-350):min(len(code), end+350)]})
    return entries, rejected


def mine_repositories(root):
    entries, manifest = [], {}
    for repo, language in DONORS.items():
        path = root / repo
        if not path.is_dir():
            raise ValueError(f'missing explicitly allowed donor: {repo}')
        def git(*args):
            return subprocess.check_output(['git', '-C', str(path), *args], text=True).strip()
        info = {'commit': git('rev-parse', 'HEAD'), 'url': git('remote', 'get-url', 'origin')}
        rejected, count = Counter(), 0
        suffix = '.go' if language == 'go' else '.c'
        for file in sorted(path.rglob('*'+suffix)):
            rel = file.relative_to(path)
            if any(part in SKIP for part in rel.parts) or file.name.endswith('_test.go'):
                continue
            found, bad = extract_file(file.read_text(encoding='utf-8', errors='replace'), rel.as_posix(), repo, language)
            for entry in found:
                entry['commit'] = info['commit']
                entry['url'] = info['url']
            entries.extend(found)
            rejected.update(bad)
            count += len(found)
        manifest[repo] = dict(info, extracted_calls=count, rejected=dict(rejected))
    return entries, manifest
