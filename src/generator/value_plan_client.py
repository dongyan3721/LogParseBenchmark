"""Ordered, resumable JSON-only value synthesis; credentials never enter logs."""
import json
from pathlib import Path
import time
import urllib.error
import urllib.request


class ProviderExhausted(RuntimeError):
    pass


class ValuePlanClient:
    def __init__(self, credential_file, opener=None, sleep=time.sleep):
        self.providers = json.loads(Path(credential_file).read_text(encoding='utf-8'))['providers']
        self.index = 0
        self.open = opener or urllib.request.urlopen
        self.sleep = sleep
        self.events = []
        self.usage = []
        allowed = {'https://api.deepseek.com', 'https://api.siliconflow.cn/v1',
                   'https://ws-u4gi1k521o2mwvk0.cn-beijing.maas.aliyuncs.com/compatible-mode/v1',
                   'https://api.x.ai/v1'}
        if any(p['endpoint'].rstrip('/') not in allowed for p in self.providers):
            raise ValueError('Endpoint is outside the user supplied allowlist')

    def complete(self, system, content):
        while self.index < len(self.providers):
            provider = self.providers[self.index]
            for attempt in range(3):
                payload = dict(model=provider['model'], temperature=0, max_tokens=6000,
                               response_format={'type': 'json_object'},
                               messages=[{'role':'system','content':system}, {'role':'user','content':content}])
                if provider['name'] == 'primary':
                    payload['thinking'] = {'type':'disabled'}
                req = urllib.request.Request(provider['endpoint'].rstrip('/') + '/chat/completions',
                    data=json.dumps(payload).encode(), headers={
                        'Authorization':'Bearer '+provider['key'], 'Content-Type':'application/json'})
                try:
                    with self.open(req, timeout=150) as response:
                        body = json.loads(response.read())
                    raw = body['choices'][0]['message']['content']
                    parsed = json.loads(raw)
                    self.usage.append(dict(provider=provider['name'], model=provider['model'],
                                           usage=body.get('usage', {})))
                    return parsed, dict(provider=provider['name'], model=provider['model'])
                except urllib.error.HTTPError as exc:
                    # Parse for routing, never expose raw errors or request headers.
                    error = exc.read(8192).decode('utf-8', errors='replace').lower()
                    quota = exc.code == 402 or any(word in error for word in
                        ('insufficient_quota', 'insufficient balance', 'quota exceeded',
                         'credit balance', '余额不足', '额度耗尽'))
                    unavailable = exc.code in (401, 403, 404) or (exc.code == 400 and
                        any(word in error for word in ('model', 'not found', 'unsupported')))
                    self.events.append(dict(provider=provider['name'], http_status=exc.code,
                                             quota=quota, unavailable=unavailable, attempt=attempt))
                    if quota or unavailable:
                        break
                    if exc.code not in (408, 429, 500, 502, 503, 504):
                        raise ProviderExhausted('Provider rejected JSON value request; inspect sanitized events') from None
                except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError):
                    self.events.append(dict(provider=provider['name'], retryable=True, attempt=attempt))
                if attempt < 2:
                    self.sleep(2 ** attempt)
            self.index += 1
        raise ProviderExhausted('All user supplied providers are exhausted or unavailable')
