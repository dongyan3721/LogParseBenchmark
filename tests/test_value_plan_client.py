import io
import json
from pathlib import Path
import sys
import urllib.error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.generator.value_plan_client import ValuePlanClient


def test_quota_failover_respects_order_and_does_not_log_secrets(tmp_path):
    p=tmp_path/'keys.json'
    p.write_text(json.dumps({'providers':[
        dict(name='primary',model='a',endpoint='https://api.deepseek.com',key='private-a'),
        dict(name='backup',model='b',endpoint='https://api.siliconflow.cn/v1',key='private-b')]}))
    seen=[]
    class Response:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self):return json.dumps({'choices':[{'message':{'content':'{"items":[]}'}}]}).encode()
    def open_(req,**kw):
        seen.append(req.full_url)
        if len(seen)==1:raise urllib.error.HTTPError(req.full_url,402,'quota',{},io.BytesIO(b'insufficient_quota'))
        return Response()
    client=ValuePlanClient(p,opener=open_,sleep=lambda _:None)
    result,provider=client.complete('system','public source')
    assert provider['provider']=='backup' and result=={'items':[]}
    assert seen==['https://api.deepseek.com/chat/completions','https://api.siliconflow.cn/v1/chat/completions']
    assert 'private' not in json.dumps(client.events+client.usage)
