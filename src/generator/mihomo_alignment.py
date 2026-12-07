"""Local source alignment pinned to a Mihomo release; no LLM or target inputs."""
from collections import Counter, defaultdict
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import sqlite3
import subprocess

from src.extractor.transfer_extractor import extract_file, SKIP
from src.generator.transfer_corpus import assemble, WORDS, MESSAGE

ENDPOINT = r'(?:\[[^\]\s]+\]|[^\s():]+):\d{1,5}'
SOURCE = r'(?:'+ENDPOINT+r'(?:\([^\r\n]*?\))?|mihomo)'
_AUTH = re.compile(r'''(?i)((?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|secret|authorization)["']?\s*[=:]\s*["']?)([^\s&;,"'}]+)''')
_BEARER = re.compile(r'(?i)((?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+')
_KEY = re.compile(r'\bsk-[A-Za-z0-9]{16,}\b')
_USERINFO = re.compile(r'(?<=://)[^/@\s]+:[^/@\s]+@')


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def slot_pattern(slot):
    expr, verb = slot['expression'], slot['verb'][-1]
    if 'NetWork.String()' in expr:
        return r'(?:TCP|UDP|ALL|INVALID)' if 'ToUpper' in expr else r'(?:tcp|udp|all|invalid)'
    if 'SourceDetail()' in expr:
        return SOURCE
    if 'RemoteAddress()' in expr or 'SourceAddress()' in expr or 'SourceAddrPort()' in expr:
        return ENDPOINT
    if 'RuleType().String()' in expr:
        return r'[A-Za-z][A-Za-z0-9_-]*'
    if verb in 'diu':
        return r' *[+-]?\d+'
    if verb in 'xX':
        return r'(?:0[xX])?[0-9a-fA-F]+'
    if verb == 't':
        return r'(?:true|false)'
    if verb == 'q':
        return r'"(?:[^"\\]|\\.)*"'
    return r'.*?'


def valid_endpoint(text, source=False):
    if source and text == 'mihomo':
        return True
    value = text.split('(', 1)[0] if source else text
    try:
        host, port = value.rsplit(':', 1)
        if not 0 <= int(port) <= 65535:
            return False
        if host.startswith('['):
            ipaddress.IPv6Address(host[1:-1])
        elif source:
            ipaddress.IPv4Address(host)
        return bool(host)
    except (ValueError, ipaddress.AddressValueError):
        return False


class SourceMatcher:
    def __init__(self, entries):
        self.index, self.patterns = defaultdict(set), defaultdict(list)
        for entry in entries:
            template = entry['template']
            if template.count('<*>') != len(entry['slots']):
                continue
            words = set(WORDS.findall(template.replace('<*>', '')))
            if not words:
                continue
            self.index[max(words, key=lambda w: (len(w), w))].add(template)
            pieces = template.split('<*>')
            pattern = re.escape(pieces[0])
            for slot, literal in zip(entry['slots'], pieces[1:]):
                pattern += '('+slot_pattern(slot)+')'+re.escape(literal)
            self.patterns[template].append((re.compile(pattern, re.DOTALL), entry))

    def match(self, message):
        candidates = set()
        for word in set(WORDS.findall(message)):
            candidates.update(self.index.get(word, ()))
        matches = {}
        for template in sorted(candidates):
            for pattern, entry in self.patterns[template]:
                found = pattern.fullmatch(message)
                if found is None:
                    continue
                values = list(found.groups())
                good = True
                for value, slot in zip(values, entry['slots']):
                    expr = slot['expression']
                    if 'SourceDetail()' in expr and not valid_endpoint(value, source=True):
                        good = False
                    elif any(x in expr for x in ('RemoteAddress()', 'SourceAddress()', 'SourceAddrPort()')) and not valid_endpoint(value):
                        good = False
                if good:
                    spans = tuple(found.span(i+1) for i in range(len(values)))
                    matches.setdefault((template, spans), (entry, values))
        if len(matches) != 1:
            return None, 'ambiguous' if matches else 'unmatched'
        return next(iter(matches.values())), 'matched'


def redact_value(value):
    changes = 0
    for pattern, replacement in ((_BEARER, r'\1REDACTED'), (_AUTH, r'\1REDACTED'),
                                 (_KEY, 'REDACTED'), (_USERINFO, 'redacted:redacted@')):
        value, n = pattern.subn(replacement, value)
        changes += n
    return value, changes


def pinned_catalog(repo, version):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()
    commit = git('rev-parse', 'HEAD')
    if commit != git('rev-parse', 'v'+version+'^{commit}'):
        raise ValueError('source checkout does not match requested release')
    entries, rejected = [], Counter()
    for path in sorted(repo.rglob('*.go')):
        rel = path.relative_to(repo)
        if any(p in SKIP for p in rel.parts) or path.name.endswith('_test.go'):
            continue
        found, bad = extract_file(path.read_text(encoding='utf-8', errors='replace'), rel.as_posix(), 'mihomo', 'go')
        for row in found:
            row.update(commit=commit, version=version)
        entries.extend(found)
        rejected.update(bad)
    return entries, {'version': version, 'commit': commit, 'url': git('remote', 'get-url', 'origin'),
                     'calls': len(entries), 'templates': len({e['template'] for e in entries}), 'rejected': dict(rejected)}


def snapshot_file(source, destination):
    before = source.stat()
    remaining, h = before.st_size, hashlib.sha256()
    with source.open('rb') as src, destination.open('xb') as dst:
        while remaining:
            data = src.read(min(8*1024*1024, remaining))
            if not data:
                raise ValueError('input truncated during snapshot')
            dst.write(data)
            h.update(data)
            remaining -= len(data)
    return {'source': str(source), 'bytes': before.st_size, 'mtime_ns': before.st_mtime_ns,
            'sha256': h.hexdigest(), 'snapshot': str(destination),
            'changed_during_copy': source.stat().st_mtime_ns != before.st_mtime_ns}


def run(repo, logs, output, version='1.19.13', limit=None):
    output.mkdir(parents=True, exist_ok=False)
    (output/'snapshots').mkdir()
    entries, source = pinned_catalog(repo, version)
    with (output/'source_catalog.jsonl').open('w', encoding='utf-8') as f:
        for row in entries:
            f.write(json.dumps(row, ensure_ascii=False)+'\n')
    matcher = SourceMatcher(entries)
    connection = sqlite3.connect(output/'alignment.sqlite')
    connection.execute('PRAGMA journal_mode=WAL')
    connection.execute('PRAGMA synchronous=NORMAL')
    connection.execute('CREATE TABLE records(id TEXT PRIMARY KEY, template TEXT, payload TEXT, frequency INTEGER)')
    totals, files, template_counts = Counter(), [], Counter()
    for path in sorted(logs.glob('*.log')):
        snap = snapshot_file(path, output/'snapshots'/path.name)
        counts = Counter()
        with Path(snap['snapshot']).open('rb') as fh:
            for lineno, raw in enumerate(fh, 1):
                if limit is not None and counts['lines'] >= limit:
                    break
                counts['lines'] += 1
                if not raw.endswith(b'\n'):
                    counts['incomplete_snapshot_tail'] += 1
                    continue
                try:
                    line = raw.decode('utf-8').rstrip('\r\n')
                    match = MESSAGE.search(line)
                    if not match:
                        counts['non_message'] += 1
                        continue
                    text = json.loads(match[1]) if match[1].startswith('"') else match[1]
                except (UnicodeDecodeError, ValueError):
                    counts['invalid_message'] += 1
                    continue
                counts['messages'] += 1
                if not isinstance(text, str) or not text.strip() or len(text)>1280 or any(c in text for c in '\n\r\t'):
                    counts['length_or_control_filter'] += 1
                    continue
                result, status = matcher.match(text)
                counts[status] += 1
                if result is None:
                    continue
                entry, captures = result
                redacted = [redact_value(v) for v in captures]
                message, spans = assemble(entry['template'], [r[0] for r in redacted])
                counts['credential_redactions'] += sum(r[1] for r in redacted)
                identity = sha(json.dumps([message, spans, entry['template']], ensure_ascii=False, separators=(',', ':')))
                row = {'log_id': identity, 'message': message, 'vars': spans, 'template': entry['template'],
                       'provenance': {'kind': 'source_aligned_real', 'repo': 'mihomo', 'version': version,
                                      'commit': source['commit'], 'file': entry['file'], 'line': entry['line'],
                                      'source_id': entry['id'], 'log_file': path.name, 'log_line': lineno,
                                      'snapshot_sha256': snap['sha256'], 'credential_redactions': sum(r[1] for r in redacted)},
                       'alignment': {'method': 'unique_source_format_and_typed_spans', 'llm_used': False}}
                connection.execute('INSERT INTO records VALUES(?,?,?,1) ON CONFLICT(id) DO UPDATE SET frequency=frequency+1',
                                   (identity, row['template'], json.dumps(row, ensure_ascii=False)))
                template_counts[entry['template']] += 1
                if counts['lines'] % 100000 == 0:
                    connection.commit()
                    print(path.name, counts['lines'], 'matched', counts['matched'], flush=True)
        connection.commit()
        snap['counts'] = dict(counts)
        files.append(snap)
        totals.update(counts)
        print('file complete', path.name, dict(counts), flush=True)
    unique = connection.execute('SELECT COUNT(*) FROM records').fetchone()[0]
    with (output/'aligned.jsonl').open('w', encoding='utf-8') as f:
        for payload, frequency in connection.execute('SELECT payload,frequency FROM records ORDER BY id'):
            row = json.loads(payload)
            row['alignment']['occurrences'] = frequency
            f.write(json.dumps(row, ensure_ascii=False)+'\n')
    connection.close()
    report = {'source': source, 'files': files, 'totals': dict(totals), 'unique_rows': unique,
              'matched_templates': len(template_counts), 'template_occurrences': dict(template_counts),
              'sampling': 'all accepted unique messages; no per-template cap',
              'private_logs_sent_to_external_services': False, 'target_annotations_used': False,
              'constraints': 'source-derived network/endpoint/port/detail and printf types; multiple surviving labelings abstain'}
    (output/'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report
