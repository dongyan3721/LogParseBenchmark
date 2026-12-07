import json
from pathlib import Path

import pytest

from src.extractor.transfer_extractor import extract_file, parse_format
from src.generator.transfer_corpus import assemble, fake_value, group_key, split_templates, valid_pool


def test_go_calls_decode_escapes_and_do_not_extract_comments_or_strings():
    code = r'''
// log.Infoln("not real %s", bad)
var text = `log.Infoln("also not real %s", bad)`
func run() {
  log.Infoln("client \"%s\" failed: %v", user, err)
  log.Errorln("invalid %s", "protocol")
  fmt.Errorf("not a log %s", err)
}
'''
    rows, _ = extract_file(code, 'proxy.go', 'mihomo', 'go')
    assert [r['template'] for r in rows] == ['client "<*>" failed: <*>', 'invalid protocol']
    assert [s['expression'] for s in rows[0]['slots']] == ['user', 'err']


def test_c_custom_loggers_adjacent_literals_and_precision_arguments():
    code = r'''
dropbear_log(LOG_INFO, "User '%.*s' from " "%s", length, name, addr);
log__printf(NULL, MOSQ_LOG_INFO, "size=%zu, load=%.2f%%", size, load);
// dropbear_log(LOG_INFO, "fake %s", x);
'''
    rows, _ = extract_file(code, 'network.c', 'dropbear', 'c')
    assert rows[0]['template'] == "User '<*>' from <*>"
    assert [s['expression'] for s in rows[0]['slots']] == ['name', 'addr']
    assert rows[1]['template'] == 'size=<*>, load=<*>%'


@pytest.mark.parametrize('fmt,args,language', [
    ('id %s', [], 'go'), ('id %s', ['a', 'b'], 'go'),
    ('id %*s', ['width', 'a'], 'go'), ('id %n', ['x'], 'c'),
    ('%s%s', ['a', 'b'], 'c'),
])
def test_unsupported_source_formats_are_rejected_not_padded(fmt, args, language):
    with pytest.raises(ValueError):
        parse_format(fmt, args, language)


def test_errno_verb_does_not_consume_an_argument():
    template, slots = parse_format('open %s failed: %m', ['path'], 'c')
    assert template == 'open <*> failed: <*>'
    assert [s['expression'] for s in slots] == ['path', 'strerror(errno)']


def test_literal_numeric_arguments_remain_static_and_keep_formatting():
    template, slots = parse_format('version=%d mode=%04x ratio=%.2f active=%t name=%s',
                                   ['2', '0x1f', '0.5', 'true', 'name'], 'go')
    assert template == 'version=2 mode=001f ratio=0.50 active=true name=<*>'
    assert [s['expression'] for s in slots] == ['name']


def test_assembly_preserves_empty_fields_unicode_quotes_and_offsets():
    template = '用户=<*>, path=<*>, error=<*>'
    values = ['', '"C:\\Program Files\\worker.exe"', 'permission denied']
    message, spans = assemble(template, values)
    assert spans[0][0] == spans[0][1]
    assert [message[a:b] for a, b in spans] == values
    assert '"C:\\Program Files' in message
    with pytest.raises(ValueError):
        assemble(template, values[:2])


def test_private_local_capture_values_are_all_substituted():
    for raw in ('secret-company.example:54321', 'alice@private-company', '192.168.93.1:45321'):
        assert raw not in fake_value(raw, 0)


def test_split_holds_out_entire_donor_and_protects_existing_test(tmp_path):
    old_train = tmp_path/'train.jsonl'
    old_test = tmp_path/'test.jsonl'
    old_train.write_text(json.dumps({'template': 'already trained <*>'})+'\n')
    old_test.write_text(json.dumps({'template': 'existing test <*>'})+'\n')
    entries = [
        {'repo': 'adguardhome', 'template': 'held out <*>'},
        {'repo': 'mihomo', 'template': 'held out <*>'},
        {'repo': 'adguardhome', 'template': 'already trained <*>'},
        {'repo': 'mosquitto', 'template': 'existing test <*>'},
    ]
    splits = split_templates(entries, old_train, old_test)
    assert splits[group_key('held out <*>')] == 'repo_holdout'
    assert splits[group_key('already trained <*>')] == 'excluded_old_training_overlap'
    assert splits[group_key('existing test <*>')] == 'excluded_existing_test'
    with pytest.raises(ValueError, match='forbidden'):
        split_templates(entries, Path('loghub2.0/train.jsonl'), None)


@pytest.mark.parametrize('values,verb', [(['-1', '2', '3'], '%u'),
                                       (['7', '8', '9'], '%o'),
                                       (['one', 'two', 'three'], '%d'),
                                       (['a', 'b', '<*>'], '%s')])
def test_llm_values_are_data_and_must_respect_slot_contract(values, verb):
    assert not valid_pool({'type': 'text', 'values': values}, {'verb': verb})
