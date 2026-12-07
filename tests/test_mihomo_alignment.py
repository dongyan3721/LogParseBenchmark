import hashlib

from src.extractor.transfer_extractor import extract_file
from src.generator.mihomo_alignment import SourceMatcher, redact_value, snapshot_file
from src.generator.transfer_corpus import assemble


def entry(code):
    return extract_file(code, 'tunnel/tunnel.go', 'mihomo', 'go')[0]


def test_typed_source_details_disambiguate_broad_success_template():
    entries = entry('''
log.Infoln("[%s] %s --> %s using %s", strings.ToUpper(metadata.NetWork.String()), metadata.SourceDetail(), metadata.RemoteAddress(), metadata.SpecialProxy)
log.Infoln("[%s] %s --> %s match %s using %s", strings.ToUpper(metadata.NetWork.String()), metadata.SourceDetail(), metadata.RemoteAddress(), rule.RuleType().String(), chain)
''')
    text = '[TCP] 192.0.2.1:1234(worker, uid=42) --> node.example:443 match DomainSuffix using route west'
    match, status = SourceMatcher(entries).match(text)
    assert status == 'matched'
    record, values = match
    assert record['template'] == '[<*>] <*> --> <*> match <*> using <*>'
    assert values == ['TCP', '192.0.2.1:1234(worker, uid=42)', 'node.example:443', 'DomainSuffix', 'route west']
    assert assemble(record['template'], values)[0] == text


def test_identical_labeling_from_multiple_print_sites_is_not_ambiguous():
    rows = entry('''log.Infoln("time %d ms", n)
log.Infoln("time %d ms", m)''')
    assert SourceMatcher(rows).match('time 12 ms')[1] == 'matched'


def test_static_vs_dynamic_proxy_label_is_preserved_as_ambiguity():
    rows = entry('''
log.Infoln("[%s] %s --> %s using %s", strings.ToUpper(metadata.NetWork.String()), metadata.SourceDetail(), metadata.RemoteAddress(), name)
log.Infoln("[%s] %s --> %s using DIRECT", strings.ToUpper(metadata.NetWork.String()), metadata.SourceDetail(), metadata.RemoteAddress())''')
    assert SourceMatcher(rows).match('[TCP] 192.0.2.1:12 --> node.example:443 using DIRECT')[1] == 'ambiguous'


def test_ipv6_process_and_port_constraints():
    rows = entry('log.Infoln("from %s to %s", metadata.SourceDetail(), metadata.RemoteAddress())')
    matcher = SourceMatcher(rows)
    assert matcher.match('from [2001:db8::1]:123(worker) to [2001:db8::2]:443')[1] == 'matched'
    assert matcher.match('from 192.0.2.1:65536 to node.example:443')[1] == 'unmatched'
    assert matcher.match('from not-an-ip:123 to node.example:443')[1] == 'unmatched'


def test_credential_patterns_redact_only_values_before_span_assembly():
    for value, secret in [('https://user:pass@node.example/a?token=privatevalue', 'privatevalue'),
                           ('Authorization: Bearer eyJprivatepayload', 'eyJprivatepayload'),
                           ('{"api_key":"privatevalue"}', 'privatevalue')]:
        text, count = redact_value(value)
        assert count and secret not in text
        message, spans = assemble('error <*>', [text])
        assert message[spans[0][0]:spans[0][1]] == text


def test_snapshot_is_immutable_and_hashes_exact_bytes(tmp_path):
    source, dest = tmp_path/'input.log', tmp_path/'snapshot.log'
    data = b'one\r\ntwo\npartial'
    source.write_bytes(data)
    result = snapshot_file(source, dest)
    source.write_bytes(data+b' completed\n')
    assert dest.read_bytes() == data
    assert result['sha256'] == hashlib.sha256(data).hexdigest()
