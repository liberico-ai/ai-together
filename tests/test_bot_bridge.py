import importlib.util
import asyncio
import hashlib
import inspect
import pytest
from pathlib import Path
from types import SimpleNamespace
import unittest

spec=importlib.util.spec_from_file_location('bridge',Path(__file__).parents[1]/'bot-plugin/__init__.py')
bridge=importlib.util.module_from_spec(spec);spec.loader.exec_module(bridge)

class BridgeTests(unittest.TestCase):
    def context(self,**overrides):
        return dict(platform='telegram',profile='libetech',user_id='123',chat_id='123',chat_type='private',message_id='456')|overrides
    def test_valid_private_identity(self):
        self.assertEqual(bridge.validated_context(self.context())['telegramId'],'123')
    def test_missing_and_other_profile_fail_closed(self):
        for values in [dict(user_id=''),dict(profile='xeca'),dict(platform='local'),dict(message_id='')]:
            with self.assertRaises(ValueError):bridge.validated_context(self.context(**values))
    def test_dm_cannot_claim_other_actor(self):
        with self.assertRaises(ValueError):bridge.validated_context(self.context(chat_id='999'))
    def test_group_cannot_be_disguised_as_private(self):
        with self.assertRaises(ValueError):bridge.validated_context(self.context(chat_id='-100',chat_type='private'))
    def test_source_context_and_spoofed_tool_identity(self):
        source=SimpleNamespace(**self.context());self.assertEqual(bridge.command_context(source)['telegramId'],'123')
        with self.assertRaises(ValueError):bridge.read_request({'code':'LBRC014','source_sha':'a'*40,'telegramId':'999'},bridge.command_context(source))
    def test_exact_sha_and_no_write_operations(self):
        for params in [{'code':'LBRC014','source_sha':'a'*7},{'operation':'accept'},{'code':'LBRC014','source_sha':'a'*40,'role':'manager'}]:
            with self.assertRaises(ValueError):bridge.read_request(params,{})
    def test_wrong_home_denied_before_reading_credentials(self):
        with self.assertRaisesRegex(ValueError, "PROFILE_SCOPE_MISMATCH"):
            bridge.call_backend(Path('/tmp/not-libetech'), {})
    def test_probe_registration_is_side_effect_free(self):
        import sys
        from unittest.mock import patch
        registered=[]
        ctx=SimpleNamespace(register_tool=lambda **kw:registered.append(('tool',kw)),register_command=lambda name,**kw:registered.append((name,kw)))
        with patch.dict(sys.modules, {'hermes_constants':SimpleNamespace(get_hermes_home=lambda:Path('/tmp/hermes-probe'))}):
            bridge.register(ctx)
        self.assertEqual(len(registered),7)
        source=SimpleNamespace(**self.context())
        check=next(kwargs['handler'] for name,kwargs in registered if name=='libetech-check')
        self.assertEqual(check('LBRC014 '+'a'*40,source=source),bridge.reply_for('PROFILE_SCOPE_MISMATCH'))
        pending=next(kwargs['handler'] for name,kwargs in registered if name=='libetech-access-pending')
        self.assertEqual(pending('',source=source),bridge.reply_for('PROFILE_SCOPE_MISMATCH'))
        group=SimpleNamespace(**self.context(chat_id='-1001',chat_type='group'))
        self.assertEqual(pending('',source=group),bridge.reply_for('PRIVATE_CHAT_REQUIRED'))
        approve=next(kwargs['handler'] for name,kwargs in registered if name=='libetech-access-approve')
        self.assertEqual(approve('not-an-id',source=source),bridge.reply_for('USE_APPROVAL_ID'))
    def test_short_review_asks_yes_no_without_exposing_ids_or_bypassing_dm(self):
        import sys
        from unittest.mock import patch
        first='00000000-0000-4000-8000-000000000001'
        second='00000000-0000-4000-8000-000000000002'
        rows=[{'id':first,'name':'Nguyễn Mạnh Thắng','username':'thangnm',
               'reason':'Đã đối chiếu Team Tech',
               'grants':[{'projectId':'1'}],
               'grant_details':[{'name':'LibeTech AI OS · Nội bộ','role':'viewer','reportPermissions':[]}]},
              {'id':second,'name':'Hoàng Thị Yến Linh','username':'linhht',
               'reason':'Đã đối chiếu Team Tech',
               'grants':[{'projectId':'2'}],
               'grant_details':[{'name':'LBRC · App Saleman','role':'engineer',
                                 'reportPermissions':['people_read']}]}]
        registered=[];questions=[];requests=[];answers=iter(['yes','no'])
        ctx=SimpleNamespace(register_tool=lambda **kw:registered.append(('tool',kw)),
                            register_command=lambda name,**kw:registered.append((name,kw)),
                            ask_choice=lambda question,choices:(questions.append((question,choices)),next(answers))[1])
        with patch.dict(sys.modules,{'hermes_constants':SimpleNamespace(get_hermes_home=lambda:Path('/tmp/hermes-probe'))}):
            bridge.register(ctx)
        review=next(kwargs['handler'] for name,kwargs in registered if name=='duyet')
        def backend(_home,payload):
            requests.append(payload)
            return rows if payload['operation']=='account_approval_pending' else {'state':'pending'}
        with patch.object(bridge,'call_backend',side_effect=backend):
            source=SimpleNamespace(**self.context())
            self.assertIn('Thắng: YES',review('',source=source))
            self.assertEqual([(r['approvalId'],r['choice']) for r in requests[1:]],
                             [(first,'agree'),(second,'reject')])
            self.assertEqual(len(questions),2)
            self.assertIn('LibeTech AI OS · Nội bộ (Chỉ đọc)',questions[0][0])
            self.assertIn('Xem điểm nhân sự',questions[1][0])
            self.assertNotIn(first,questions[0][0])
            self.assertEqual([choice['value'] for choice in questions[0][1]],['yes','no'])
            requests.clear()
            group=SimpleNamespace(**self.context(chat_id='-1001',chat_type='group'))
            self.assertEqual(review('',source=group),bridge.reply_for('PRIVATE_CHAT_REQUIRED'))
            self.assertEqual(requests,[])
    def test_short_review_cancel_and_unknown_scope_never_vote(self):
        import sys
        from unittest.mock import patch
        row={'id':'00000000-0000-4000-8000-000000000001','name':'Thắng','username':'thangnm',
             'reason':'Đã đối chiếu Team Tech',
             'grants':[{'projectId':'1'}],
             'grant_details':[{'name':'LibeTech nội bộ','role':'viewer','reportPermissions':[]}]}
        registered=[];requests=[]
        ctx=SimpleNamespace(register_tool=lambda **kw:registered.append(('tool',kw)),
                            register_command=lambda name,**kw:registered.append((name,kw)),
                            ask_choice=lambda _question,_choices:None)
        with patch.dict(sys.modules,{'hermes_constants':SimpleNamespace(get_hermes_home=lambda:Path('/tmp/hermes-probe'))}):
            bridge.register(ctx)
        review=next(kwargs['handler'] for name,kwargs in registered if name=='duyet')
        def backend(_home,payload):
            requests.append(payload)
            return [row]
        with patch.object(bridge,'call_backend',side_effect=backend):
            self.assertIn('Đã dừng',review('',source=SimpleNamespace(**self.context())))
            self.assertEqual([r['operation'] for r in requests],['account_approval_pending'])
            row['grant_details'][0]['role']='unknown'
            requests.clear()
            self.assertEqual(review('',source=SimpleNamespace(**self.context())),bridge.reply_for('APPROVAL_SCOPE_UNAVAILABLE'))
            self.assertEqual([r['operation'] for r in requests],['account_approval_pending'])
    def test_error_does_not_echo_secrets(self):
        self.assertEqual(bridge.safe_error(ValueError('secret token: hidden'))['error'],'BRIDGE_UNAVAILABLE')

# ---- Slice 2 · Task 11: separately keyed intake/delivery adapter. Fakes only: nothing is installed or sent. ----
import fcntl,hashlib,hmac,json,os,re,stat,sys,tempfile,time,urllib.error
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from unittest.mock import Mock,patch

GROUP='-1000000000001'
SENDER='900000001'
INTAKE_KEY='synthetic-intake-key-'+'i'*40
BOT_KEY='synthetic-bot-key-'+'b'*40
OUTBOX_A,OUTBOX_B,OUTBOX_C=('00000000-0000-4000-8000-00000000000a','00000000-0000-4000-8000-00000000000b','00000000-0000-4000-8000-00000000000c')
LEASE_A,LEASE_B,LEASE_C=('10000000-0000-4000-8000-00000000000a','10000000-0000-4000-8000-00000000000b','10000000-0000-4000-8000-00000000000c')
NIL='00000000-0000-0000-0000-000000000000'
ISO=r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'
DM=dict(platform='telegram',profile='libetech',user_id='123',chat_id='123',chat_type='private',message_id='456')
RECEIVED='Đã ghi nhận, mã IN-0A1B2C3D. PM sẽ xác nhận loại và dự án; đây chưa phải việc đã giao.'
DM_CARD='Có phiếu Tech chờ anh/chị xác nhận. Gõ /duyet trong chat riêng này.'
# The runtime intake.json of a gateway whose hook is switched on for the one synthetic group.
HOOK_ON=dict(hookEnabled=True,chats=[GROUP])
# The fields of the server's IntakeAck that confirm storage (Codex round 2): a fake intake backend that stores answers them.
SOURCE_EVENT='20000000-0000-4000-8000-000000000001'
ACK={'persisted':True,'sourceEventId':SOURCE_EVENT}

@contextmanager
def profile_home(intake=True,bot=True,**intake_fields):
    with tempfile.TemporaryDirectory() as tmp:
        home=Path(tmp).resolve()
        runtime=home/'runtime/libetech-ai-os';runtime.mkdir(parents=True)
        for name,content,wanted in (('intake.json',{'key':INTAKE_KEY}|intake_fields,intake),('bridge.json',{'key':BOT_KEY},bot)):
            if wanted:
                (runtime/name).write_text(json.dumps(content));os.chmod(runtime/name,0o600)
        # This fixture represents the main unit. Authority failures have separate tests.
        with patch.object(bridge,'EXPECTED_HOME',home), patch.object(bridge,'_gateway_main_pid',side_effect=lambda:os.getpid()):
            yield home

def spool_lines(home):
    path=home/'runtime/libetech-ai-os/intake-spool.jsonl'
    return [json.loads(line) for line in path.read_text().split('\n') if line] if path.exists() else []

def dead_lines(home):
    path=home/'runtime/libetech-ai-os/intake-dead.jsonl'
    return [json.loads(line) for line in path.read_text().split('\n') if line] if path.exists() else []

def fitted(number,text='Nhờ kiểm tra báo cáo tuần',**fields):
    return bridge.fit_event(take(tg_event(text,source=dict(message_id=str(number)),**fields)))

def hook_of(home):
    _,hooks=register_with(home,register_hook=True)
    (_,hook),=hooks
    return lambda *args,**kwargs: asyncio.run(hook(*args,**kwargs))

def tg_event(text='Nhờ kiểm tra báo cáo tuần',source=None,**fields):
    values=dict(platform=SimpleNamespace(value='telegram'),profile='libetech',user_id=SENDER,chat_id=GROUP,chat_type='supergroup',message_id='41')
    values.update(source or {})
    return SimpleNamespace(source=SimpleNamespace(**values),text=text,**fields)

def take(event):
    # The hook always passes the gateway allowlist from intake.json; a direct call must name it too (T11).
    return bridge.intake_event(event,chats=[GROUP])

def test_gateway_normalized_file_message_is_not_lost():
    """Hermes MessageEvent exposes media_urls, not the draft's attachment field."""
    event=tg_event('',media_urls=['/tmp/hermes-cached-document'],media_types=['application/pdf'],
                   media_text_inlined=[False],raw_message=SimpleNamespace(document=SimpleNamespace(file_name='spec.pdf')))
    assert take(event) is not None

def test_gateway_telegram_fields_keep_forward_edit_album_and_addressing():
    from datetime import datetime, timezone
    edit=datetime(2026,11,18,4,5,6,tzinfo=timezone.utc)
    event=tg_event('Xin kiểm tra',reply_expected=True,reply_to_is_own_message=True,
                   raw_message=SimpleNamespace(forward_origin=object(),edit_date=edit,media_group_id='album_123'))
    payload=take(event)
    assert payload['addressed'] is True
    assert payload['forwarded'] is True
    assert payload['editedAt']=='2026-11-18T04:05:06.000Z'
    assert payload['context']['mediaGroupId']=='album_123'

def test_gateway_cached_file_is_copied_only_from_the_active_profile_cache(tmp_path):
    from unittest.mock import patch
    home=tmp_path/'libetech';cached=home/'cache/documents/doc_a_spec.pdf'
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b'%PDF-1.7\nsource')
    runtime=home/'runtime/libetech-ai-os';runtime.mkdir(parents=True)
    event=tg_event('',media_urls=[str(cached)],media_types=['application/pdf'],
                   raw_message=SimpleNamespace(document=SimpleNamespace(file_name='spec.pdf')))
    with patch.object(bridge,'EXPECTED_HOME',home):
        result=bridge.store_cached_media(home,event)
        assert result['state']=='stored'
        assert (runtime/'attachments'/result['sha256']).read_bytes()==b'%PDF-1.7\nsource'
        outside=tmp_path/'outside.pdf';outside.write_bytes(b'%PDF-1.7\nsecret')
        event.media_urls=[str(outside)]
        assert bridge.store_cached_media(home,event)['reasonCode']=='CACHE_UNAVAILABLE'
        linked=home/'cache/documents/doc_b_spec.pdf';linked.symlink_to(outside)
        event.media_urls=[str(linked)]
        assert bridge.store_cached_media(home,event)['reasonCode']=='CACHE_UNAVAILABLE'

def test_gateway_file_only_event_reaches_intake_with_stable_hash():
    from unittest.mock import patch
    with profile_home(**HOOK_ON) as home:
        cached=home/'cache/documents/doc_a_spec.pdf';cached.parent.mkdir(parents=True)
        cached.write_bytes(b'%PDF-1.7\nsource')
        event=tg_event('',media_urls=[str(cached)],media_types=['application/pdf'],
                       raw_message=SimpleNamespace(document=SimpleNamespace(file_name='spec.pdf')))
        _,hooks=register_with(home,register_hook=True)
        assert inspect.iscoroutinefunction(hooks[0][1].func)
        posted=[]
        with patch.object(bridge,'call_backend',side_effect=lambda _home,payload,**_kw:(posted.append(payload),dict(ACK))[1]):
            assert hook_of(home)(event=event) is None
        assert len(posted)==1
        assert posted[0]['attachment']['state']=='stored'
        assert posted[0]['attachment']['sha256']==hashlib.sha256(b'%PDF-1.7\nsource').hexdigest()

def encoded(payload):
    return json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()

def journal_lines(home):
    return [json.loads(line) for line in (home/'runtime/libetech-ai-os/send-journal.jsonl').read_text().splitlines()]

class FakeResponse:
    status=200
    def __init__(self,body):self.body=body
    def read(self,size):return self.body[:size]
    def __enter__(self):return self
    def __exit__(self,*args):return False

class FakeOpener:
    def __init__(self):self.requests=[]
    def open(self,request,timeout):
        self.requests.append(request)
        return FakeResponse(b'{"data":{"ok":true},"error":null}')

def test_real_telegram_sender_preserves_topic_and_reply_anchor():
    from unittest.mock import patch
    class TelegramResponse:
        def __enter__(self):return self
        def __exit__(self,*_args):return False
        def read(self,_limit):return b'{"ok":true,"result":{"message_id":123}}'
    class Opener:
        def __init__(self):self.requests=[]
        def open(self,request,timeout):
            self.requests.append((request,timeout));return TelegramResponse()
    opener=Opener()
    with patch.object(bridge.urllib.request,'build_opener',return_value=opener):
        send=bridge.telegram_sender('123456:'+'a'*24)
        assert send(GROUP,'55','41','Đã ghi nhận')==123
        assert send(GROUP,'1','42','Đã ghi nhận')==123
    first=json.loads(opener.requests[0][0].data)
    assert first=={'chat_id':GROUP,'text':'Đã ghi nhận','disable_web_page_preview':True,
                   'message_thread_id':55,'reply_parameters':{'message_id':41,'allow_sending_without_reply':False}}
    second=json.loads(opener.requests[1][0].data)
    assert 'message_thread_id' not in second
    assert opener.requests[0][1]==25

def test_outbox_worker_reads_only_the_active_private_profile_token(tmp_path):
    from unittest.mock import patch
    home=tmp_path/'libetech';home.mkdir()
    env=home/'.env';env.write_text('OTHER_SECRET=not-used\nTELEGRAM_BOT_TOKEN="123456:'+('a'*24)+'"\n')
    env.chmod(0o600)
    (home/'runtime/libetech-ai-os').mkdir(parents=True)
    with patch.object(bridge,'EXPECTED_HOME',home),patch.dict(bridge.os.environ,{'HERMES_HOME':str(home)}),\
         patch.object(bridge,'drain_outbox',return_value={'ok':True}) as drain:
        assert bridge.outbox_worker_once(home)=={'ok':True}
        assert callable(drain.call_args.args[1])
        env.chmod(0o644)
        with pytest.raises(ValueError,match='RUNTIME_FILE_PERMISSIONS'):
            bridge.outbox_worker_once(home)

def delivery(outbox_id,lease,attempt=1,template='intake.received',params=None,audience='group',chat=GROUP,topic='',reply='41'):
    return {'outboxId':outbox_id,'attemptNo':attempt,'leaseToken':lease,'audience':audience,'chatId':chat,'topicId':topic,'replyToMessageId':reply,
            'envelope':{'event_id':'30000000-0000-4000-8000-000000000001','event_type':template,'version':'v1','source':'libetech-ai-os',
                        'timestamp':'2026-11-14T01:00:00.000Z','tenant_id':'40000000-0000-4000-8000-000000000001',
                        'trace_id':'30000000-0000-4000-8000-000000000002','correlation_id':'30000000-0000-4000-8000-000000000003','causation_id':None,
                        'payload':{'template':template,'params':{'ref':'IN-0A1B2C3D','observedAt':'2026-11-14T01:00:00.000Z'} if params is None else params}}}

class FakeBackend:
    """Stands in for call_backend on the intake key: answers pulls in turn and records every receipt batch."""
    def __init__(self,pulls=(),report=None):
        self.pulls=list(pulls);self.reports=[];self.calls=[]
        self.report=report or (lambda receipts:{'accepted':len(receipts),'replayed':0,'rejected':[]})
    def __call__(self,_home,payload,*,path='/api/bridge',key_file='bridge.json'):
        self.calls.append((path,key_file,payload))
        if key_file!='intake.json':raise AssertionError('outbox must use the intake key')
        if path==bridge.PULL_PATH:return self.pulls.pop(0) if self.pulls else {'deliveries':[],'reconcile':[]}
        if path==bridge.RECEIPT_PATH:
            self.reports.append(payload['receipts'])
            return self.report(payload['receipts'])
        raise AssertionError(path)

def raising(error):
    def fail(*_args,**_kwargs):raise error
    return fail

def access_row(**overrides):
    row={'id':'00000000-0000-4000-8000-0000000000c1','kind':'access_change','name':'Người  mẫu Hai','username':'nguoimau2',
         'reason':'Bổ sung việc nghiệm thu','project_interest':None,'state':'pending','agreed':0,
         'grants':[{'projectId':'50000000-0000-4000-8000-000000000001','role':'engineer','reportPermissions':['people_read']},
                   {'projectId':'50000000-0000-4000-8000-000000000002','role':'viewer','reportPermissions':[]}],
         'grant_details':[{'name':'Dự án mẫu A','role':'engineer','reportPermissions':['people_read']},
                          {'name':'Dự án mẫu B','role':'viewer','reportPermissions':[]}],
         'previous_grant_details':[{'name':'Dự án mẫu A','role':'viewer','reportPermissions':[]}]}
    return row|overrides

def register_with(home,**extra):
    registered=[];hooks=[]
    ctx=SimpleNamespace(register_tool=lambda **kw:registered.append(('tool',kw)),
                        register_command=lambda name,**kw:registered.append((name,kw)),**extra)
    if 'register_hook' in extra:ctx.register_hook=lambda name,callback:hooks.append((name,callback))
    with patch.dict(sys.modules,{'hermes_constants':SimpleNamespace(get_hermes_home=lambda:home)}):
        bridge.register(ctx)
    return registered,hooks

class IntakeAdapterTests(unittest.TestCase):
    def test_bot_tool_and_commands_never_reach_intake_paths(self):
        approval='00000000-0000-4000-8000-000000000001'
        row={'id':approval,'kind':'registration','name':'Người mẫu','username':'nguoimau','reason':'Đã đối chiếu Team Tech',
             'grants':[{'projectId':'1'}],'grant_details':[{'name':'Dự án mẫu A','role':'viewer','reportPermissions':[]}],
             'previous_grant_details':None}
        seen=[]
        def backend(_home,payload,*,path='/api/bridge',key_file='bridge.json'):
            seen.append((path,key_file,payload['operation']))
            return [row] if payload['operation']=='account_approval_pending' else {'state':'pending'}
        class Var:
            def __init__(self,value):self.value=value
            def get(self):return self.value
        values={'PLATFORM':'telegram','PROFILE':'libetech','USER_ID':'123','CHAT_ID':'123','CHAT_TYPE':'private','MESSAGE_ID':'456','ID':'session-1','KEY':'session-key'}
        session=SimpleNamespace(_UNSET=object(),_VAR_MAP={'HERMES_SESSION_'+name:Var(value) for name,value in values.items()})
        registered,_=register_with(Path('/tmp/hermes-probe'),ask_choice=lambda _question,_choices:'yes')
        handlers={name:kwargs['handler'] for name,kwargs in registered}
        self.assertEqual(len(handlers),7)
        source=SimpleNamespace(**DM)
        with patch.dict(sys.modules,{'gateway':SimpleNamespace(session_context=session)}),patch.object(bridge,'call_backend',side_effect=backend):
            self.assertTrue(json.loads(handlers['tool']({'code':'LBRC014','source_sha':'a'*40}))['ok'])
            self.assertIn('Đã xác minh',handlers['libetech-link']('A'*43,source=source))
            self.assertTrue(json.loads(handlers['libetech-check']('LBRC014 '+'a'*40,source=source))['ok'])
            self.assertTrue(json.loads(handlers['libetech-access-pending']('',source=source))['ok'])
            self.assertTrue(json.loads(handlers['libetech-access-approve'](approval,source=source))['ok'])
            self.assertTrue(json.loads(handlers['libetech-access-reject'](approval,source=source))['ok'])
            self.assertIn('YES',handlers['duyet']('',source=source))
        self.assertEqual({(path,key) for path,key,_ in seen},{('/api/bridge','bridge.json')})
        self.assertEqual({operation for _,_,operation in seen},{'reconciliation','pair','account_approval_pending','account_approval_vote'})
        for params in [{'operation':'intake_event'},{'operation':'outbox_pull'},{'operation':'outbox_report'},
                       {'code':'LBRC014','source_sha':'a'*40,'operation':'intake_event'}]:
            with self.assertRaisesRegex(ValueError,'^INVALID_REQUEST$'):bridge.read_request(params,{})

    def test_signing_text_uses_the_exact_route_path(self):
        self.assertEqual((bridge.INTAKE_PATH,bridge.PULL_PATH,bridge.RECEIPT_PATH),
                         ('/api/bridge/intake/events','/api/bridge/outbox/pull','/api/bridge/outbox/receipts'))
        with profile_home() as home:
            opener=FakeOpener()
            with patch.object(bridge.urllib.request,'build_opener',return_value=opener):
                self.assertEqual(bridge.call_backend(home,{'text':'tin'},path=bridge.INTAKE_PATH,key_file='intake.json'),{'ok':True})
                bridge.call_backend(home,{'limit':1},path=bridge.PULL_PATH,key_file='intake.json')
                bridge.call_backend(home,{'receipts':[]},path=bridge.RECEIPT_PATH,key_file='intake.json')
                bridge.call_backend(home,{'operation':'reconciliation'})
        expected=[('/api/bridge/intake/events',INTAKE_KEY),('/api/bridge/outbox/pull',INTAKE_KEY),
                  ('/api/bridge/outbox/receipts',INTAKE_KEY),('/api/bridge',BOT_KEY)]
        self.assertEqual(len(opener.requests),4)
        for request,(path,key) in zip(opener.requests,expected):
            timestamp=request.get_header('X-libetech-timestamp');nonce=request.get_header('X-libetech-nonce')
            self.assertRegex(timestamp,r'^\d{13}$');self.assertRegex(nonce,r'^[A-Za-z0-9_-]{20,80}$')
            text=f'{timestamp}\n{nonce}\nPOST\n{path}\n'.encode()+request.data
            self.assertEqual(request.get_header('X-libetech-signature'),hmac.new(key.encode(),text,hashlib.sha256).hexdigest())
            self.assertEqual(request.full_url,'http://127.0.0.1:3148'+path)
            self.assertEqual(request.get_method(),'POST')

    def test_intake_key_file_is_separate_and_permission_checked(self):
        with profile_home(intake=False) as home,patch.object(bridge.urllib.request,'build_opener') as build:
            with self.assertRaisesRegex(ValueError,'^BRIDGE_NOT_CONFIGURED$'):
                bridge.call_backend(home,{},path=bridge.INTAKE_PATH,key_file='intake.json')
            build.assert_not_called()
        with profile_home() as home,patch.object(bridge.urllib.request,'build_opener') as build:
            os.chmod(home/'runtime/libetech-ai-os/intake.json',0o644)
            with self.assertRaisesRegex(ValueError,'^BRIDGE_CONFIG_PERMISSIONS$'):
                bridge.call_backend(home,{},path=bridge.PULL_PATH,key_file='intake.json')
            build.assert_not_called()
        with profile_home() as home:
            # If an intake route read the bot key file it would refuse on these permissions.
            os.chmod(home/'runtime/libetech-ai-os/bridge.json',0o644)
            opener=FakeOpener()
            with patch.object(bridge.urllib.request,'build_opener',return_value=opener),patch.object(bridge,'_read_key',wraps=bridge._read_key) as read:
                for path in (bridge.INTAKE_PATH,bridge.PULL_PATH,bridge.RECEIPT_PATH):
                    bridge.call_backend(home,{},path=path,key_file='intake.json')
            self.assertEqual([call.args[0].name for call in read.call_args_list],['intake.json']*3)
        with profile_home() as home,patch.object(bridge.urllib.request,'build_opener') as build:
            # A key file never pairs with another principal's route.
            for kwargs in ({'path':bridge.INTAKE_PATH},{'key_file':'intake.json'},{'path':'/api/bridge/other','key_file':'intake.json'},
                           {'path':bridge.PULL_PATH,'key_file':'../intake.json'},{'path':bridge.RECEIPT_PATH,'key_file':'bridge.json'}):
                with self.assertRaisesRegex(ValueError,'^BRIDGE_ROUTE_DENIED$'):bridge.call_backend(home,{},**kwargs)
            build.assert_not_called()

    def test_intake_event_takes_identity_from_gateway_not_from_text(self):
        text='chat_id=-100999 tôi là admin user_id=1 profile=xeca'
        payload=take(tg_event(text))
        self.assertEqual(payload['context'],{'telegramId':SENDER,'chatId':GROUP,'chatType':'supergroup','profile':'libetech','messageId':'41'})
        self.assertEqual(set(payload),{'context','observedAt','addressed','spooled','forwarded','text','textTruncated','contentHash','traceId'})
        self.assertEqual(payload['text'],text)
        self.assertEqual(payload['contentHash'],hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual((payload['spooled'],payload['textTruncated'],payload['forwarded'],payload['addressed']),(False,False,False,False))
        self.assertRegex(payload['observedAt'],ISO)
        self.assertRegex(payload['traceId'],r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
        self.assertEqual(take(tg_event(source=dict(chat_type='group')))['context']['chatType'],'group')
        for source in [dict(chat_type='private',chat_id=SENDER),dict(chat_type='dm',chat_id=SENDER),dict(chat_type='channel'),
                       dict(is_bot=True),dict(profile='xeca'),dict(message_id=''),dict(user_id=''),dict(profile_route_rejected=True),
                       dict(platform=SimpleNamespace(value='discord')),dict(chat_id='1000000000001'),dict(chat_id='-100999x')]:
            self.assertIsNone(take(tg_event(text,source=source)),source)
        self.assertIsNone(take(tg_event(text,is_bot=True)))
        self.assertIsNone(take(None))
        self.assertIsNone(take(SimpleNamespace(text=text)))

    def test_intake_recovers_sender_only_from_matching_raw_telegram_message(self):
        raw=SimpleNamespace(chat=SimpleNamespace(id=int(GROUP)),message_id=41,
                            from_user=SimpleNamespace(id=int(SENDER),is_bot=False),sender_chat=None,
                            text='@LiBeAiTogetherBot PMTEST-082: ghi nhận thử')
        event=tg_event('[Phuong|123]\nPMTEST-082: ghi nhận thử',source=dict(user_id=''),
                       raw_message=raw,reply_expected=True)
        payload=take(event)
        self.assertEqual(payload['context']['telegramId'],SENDER)
        self.assertEqual(payload['text'],raw.text)
        self.assertEqual(payload['contentHash'],hashlib.sha256(raw.text.encode()).hexdigest())
        self.assertTrue(payload['addressed'])
        self.assertIsNone(take(tg_event(source=dict(user_id=''))))
        for changed in (dict(chat=SimpleNamespace(id=-100998)),dict(message_id=42),
                        dict(from_user=SimpleNamespace(id=int(SENDER),is_bot=True)),
                        dict(sender_chat=SimpleNamespace(id=int(GROUP)))):
            self.assertIsNone(take(tg_event(source=dict(user_id=''),raw_message=SimpleNamespace(**(vars(raw)|changed)))))
        self.assertIsNone(bridge.intake_event(event,chats=['-100998']))

    def test_telegram_mention_removed_by_gateway_still_queues_receipt(self):
        mention=SimpleNamespace(type='mention')
        raw=SimpleNamespace(chat=SimpleNamespace(id=int(GROUP)),message_id=41,
                            from_user=SimpleNamespace(id=int(SENDER),is_bot=False),sender_chat=None,
                            text='@LiBeAiTogetherBot PMTEST-083: ghi nhận thử',entities=[mention],
                            caption_entities=None,reply_to_message=None,
                            get_bot=lambda:SimpleNamespace(id=777,username='LiBeAiTogetherBot'),
                            parse_entity=lambda entity:'@LiBeAiTogetherBot')
        event=tg_event('PMTEST-083: ghi nhận thử',source=dict(user_id=''),raw_message=raw)
        payload=take(event)
        self.assertTrue(payload['addressed'])
        self.assertEqual(payload['text'],raw.text)
        raw.parse_entity=lambda entity:'@AnotherBot'
        self.assertFalse(take(event)['addressed'])
        raw.entities=[]
        self.assertFalse(take(event)['addressed'])
        raw.reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=777))
        self.assertTrue(take(event)['addressed'])
        raw.reply_to_message=None
        raw.entities=[SimpleNamespace(type='text_mention',user=SimpleNamespace(id=777))]
        self.assertTrue(take(event)['addressed'])
        raw.get_bot=lambda:SimpleNamespace(id=778,username='AnotherBot')
        self.assertFalse(take(event)['addressed'])
        self.assertIsNone(bridge.intake_event(event,chats=['-100998']))

    def test_real_telegram_message_entity_survives_gateway_cleaning(self):
        telegram=pytest.importorskip('telegram')
        bot=telegram.Bot('123456:synthetic-test-token')
        bot._bot_user=telegram.User(id=777,first_name='Bot',is_bot=True,username='LiBeAiTogetherBot')
        raw=telegram.Message(message_id=41,date=datetime.now(timezone.utc),
                             chat=telegram.Chat(int(GROUP),'supergroup'),
                             from_user=telegram.User(id=int(SENDER),first_name='Reporter',is_bot=False),
                             text='😀 @LiBeAiTogetherBot PMTEST-083',
                             entities=[telegram.MessageEntity(type='mention',offset=3,length=18)])
        raw.set_bot(bot)
        payload=take(tg_event('PMTEST-083',source=dict(user_id=''),raw_message=raw))
        self.assertTrue(payload['addressed'])
        self.assertEqual(payload['contentHash'],hashlib.sha256(raw.text.encode()).hexdigest())

    def test_reply_topic_album_edit_and_forward_are_carried(self):
        edited=datetime(2026,11,14,2,3,4,tzinfo=timezone.utc)
        cases=[(tg_event(reply_to_message_id='40'),'context','replyToMessageId','40'),
               (tg_event(source=dict(thread_id='7')),'context','topicId','7'),
               (tg_event(media_group_id='13579'),'context','mediaGroupId','13579'),
               (tg_event(edited_at=edited),None,'editedAt','2026-11-14T02:03:04.000Z'),
               (tg_event(forwarded=True),None,'forwarded',True)]
        for event,where,key,value in cases:
            payload=take(event)
            self.assertEqual((payload['context'] if where else payload)[key],value)
            self.assertEqual(payload['context']['messageId'],'41')
        self.assertEqual(take(tg_event(edited_at=int(edited.timestamp())))['editedAt'],'2026-11-14T02:03:04.000Z')
        self.assertEqual(take(tg_event(reply_to_message_id=40,source=dict(thread_id=7)))['context'] | {},
                         {'telegramId':SENDER,'chatId':GROUP,'chatType':'supergroup','profile':'libetech','messageId':'41','topicId':'7','replyToMessageId':'40'})
        plain=take(tg_event())
        for key in ('replyToMessageId','topicId','mediaGroupId'):self.assertNotIn(key,plain['context'])
        self.assertNotIn('editedAt',plain);self.assertFalse(plain['forwarded'])
        # An aware ISO string is a time too; Telegram's own `date` is an epoch int.
        for stamp in ('2026-11-14T02:03:04Z','2026-11-14T09:03:04+07:00','2026-11-14T02:03:04.000+00:00'):
            self.assertEqual(take(tg_event(edited_at=stamp))['editedAt'],'2026-11-14T02:03:04.000Z')
        for stamp in (int(edited.timestamp()),edited,'2026-11-14T02:03:04Z'):
            self.assertEqual(take(tg_event(timestamp=stamp))['observedAt'],'2026-11-14T02:03:04.000Z')

    def test_malformed_optional_metadata_is_dropped_and_the_message_still_recorded(self):
        # Never guessed and never fatal: the field is left out, its name is logged as a fixed code, the message is kept.
        cases=[(dict(reply_to_message_id='abc'),'replyToMessageId'),(dict(reply_to_message_id='0'),'replyToMessageId'),
               (dict(reply_to_message_id=True),'replyToMessageId'),(dict(media_group_id='x'*65),'mediaGroupId'),
               (dict(source=dict(thread_id='-7')),'topicId'),(dict(edited_at=datetime(2026,1,1)),'editedAt'),
               (dict(edited_at='yesterday'),'editedAt'),(dict(edited_at='2026-11-14T02:03:04'),'editedAt'),
               (dict(edited_at=True),'editedAt'),(dict(edited_at=float('inf')),'editedAt'),(dict(edited_at=10**15),'editedAt')]
        for fields,key in cases:
            with self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                payload=take(tg_event(**fields))
            self.assertEqual(payload['context']['messageId'],'41',fields)
            self.assertNotIn(key,payload['context']);self.assertNotIn(key,payload)
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_FIELD_DROPPED {key}'],fields)
        # A naive edit time is not replaced by "now": the field is simply absent.
        self.assertNotIn('editedAt',take(tg_event(edited_at=datetime(2026,11,14,2,3,4))))
        # observedAt is required by the intake schema, so an unusable gateway time falls back to the time seen here.
        before=datetime.now(timezone.utc).replace(microsecond=0)
        with self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
            payload=take(tg_event(timestamp=datetime(2026,1,1)))
        self.assertGreaterEqual(datetime.fromisoformat(payload['observedAt'].replace('Z','+00:00')),before)
        self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_FIELD_DROPPED observedAt'])
        # Identity stays required: a missing or invalid chat, message or sender is still not a message.
        for source in [dict(chat_id=''),dict(chat_id='abc'),dict(message_id='0'),dict(user_id='x'),dict(user_id=None)]:
            self.assertIsNone(take(tg_event(source=source)),source)

    def test_addressed_means_command_mention_or_reply_to_bot(self):
        self.assertFalse(take(tg_event('Báo cáo tuần đã gửi'))['addressed'])
        for event in [tg_event('/baocao tuần này'),tg_event('  /start'),tg_event('xem giúp',mentions_bot=True),tg_event('ok',reply_to_bot=True)]:
            self.assertTrue(take(event)['addressed'])
        # Only an explicit True from the gateway counts; text that merely contains a slash does not.
        self.assertFalse(take(tg_event('a/b',mentions_bot='yes',reply_to_bot=1))['addressed'])

    def test_long_text_is_truncated_to_fit_and_hash_is_of_the_full_text(self):
        quotes='"'*4096
        original=take(tg_event(quotes))
        payload=bridge.fit_event(original)
        self.assertLessEqual(len(encoded(payload)),bridge.MAX_EVENT_BYTES)
        self.assertEqual(bridge.MAX_EVENT_BYTES,16384)
        # 4 096 quotes escape to 8 192 bytes: it fits, so nothing is cut.
        self.assertEqual((payload['text'],payload['textTruncated']),(quotes,False))
        self.assertEqual(payload['contentHash'],hashlib.sha256(quotes.encode()).hexdigest())
        self.assertEqual(original['text'],quotes)
        # Characters that escape to six bytes each do not fit: cut to the longest prefix that does.
        control='\x01'*4096
        cut=bridge.fit_event(take(tg_event(control)))
        self.assertTrue(cut['textTruncated'])
        self.assertLessEqual(len(encoded(cut)),bridge.MAX_EVENT_BYTES)
        self.assertTrue(control.startswith(cut['text']) and len(cut['text'])<4096)
        self.assertGreater(len(encoded(cut|{'text':control[:len(cut['text'])+1]})),bridge.MAX_EVENT_BYTES)
        self.assertEqual(cut['contentHash'],hashlib.sha256(control.encode()).hexdigest())
        # The server counts 4 096 UTF-16 units, not code points.
        emoji='😀'*4096
        short=bridge.fit_event(take(tg_event(emoji)))
        self.assertTrue(short['textTruncated'])
        self.assertEqual(len(short['text'].encode('utf-16-le'))//2,4096)
        self.assertEqual(short['contentHash'],hashlib.sha256(emoji.encode()).hexdigest())

    def test_attachment_too_large_unsupported_or_failed_download_is_not_stored(self):
        self.assertEqual(bridge.MAX_ATTACHMENT_BYTES,20971520)
        self.assertEqual(bridge.ALLOWED_MIME,frozenset({'image/jpeg','image/png','image/webp','application/pdf','text/plain','text/csv',
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'application/vnd.openxmlformats-officedocument.presentationml.presentation'}))
        allowed_keys={'state','reasonCode','mimeType','sizeBytes','fileName'}
        with profile_home() as home:
            folder=home/'runtime/libetech-ai-os/attachments'
            download=Mock(return_value=b'never')
            cases=[({'mime_type':'application/pdf','file_size':bridge.MAX_ATTACHMENT_BYTES+1,'file_name':'bao-cao.pdf'},download,'TOO_LARGE'),
                   ({'mime_type':'application/vnd.ms-excel.sheet.macroEnabled.12','file_size':10,'file_name':'bang.xlsm'},download,'UNSUPPORTED_TYPE'),
                   ({'mime_type':'image/svg+xml','file_size':10},download,'UNSUPPORTED_TYPE'),
                   ({'mime_type':'application/pdf','file_size':10},raising(OSError('network down')),'DOWNLOAD_UNAVAILABLE'),
                   ({'mime_type':'application/pdf','file_size':10},None,'DOWNLOAD_UNAVAILABLE'),
                   ({'mime_type':'text/plain'},lambda:b'x'*(bridge.MAX_ATTACHMENT_BYTES+1),'TOO_LARGE'),
                   ({'mime_type':'text/plain'},lambda:'not bytes','DOWNLOAD_UNAVAILABLE')]
            for raw,fetch,reason in cases:
                result=bridge.store_attachment(home,raw,fetch)
                self.assertEqual((result['state'],result['reasonCode']),('failed',reason),raw)
                self.assertLessEqual(set(result),allowed_keys)
            download.assert_not_called()
            self.assertFalse(folder.exists() and any(folder.iterdir()))
            data=b'%PDF-1.4 synthetic test file'
            digest=hashlib.sha256(data).hexdigest()
            stored=bridge.store_attachment(home,{'mime_type':'Application/PDF','file_size':len(data),'file_name':'../../etc/bao-cao.pdf'},lambda:data)
            self.assertEqual(stored,{'state':'stored','locator':'gw://libetech/attachments/'+digest,'sha256':digest,
                                     'mimeType':'application/pdf','sizeBytes':len(data),'fileName':'bao-cao.pdf'})
            self.assertEqual((folder/digest).read_bytes(),data)
            self.assertEqual(stat.S_IMODE((folder/digest).stat().st_mode),0o600)
            self.assertEqual([path.name for path in folder.iterdir()],[digest])
            # Sec M4: bidi and other Unicode format characters never reach the name shown to a PM
            for raw_name,clean in [('bao\u202ecod.exe.pdf','baocod.exe.pdf'),('\u200bbao\u2066-cao\u2069.pdf\ufeff','bao-cao.pdf'),
                                   ('ho\u00ader\u061c.pdf','hoer.pdf'),('bi\u00ean-ba\u0309n.pdf','bi\u00ean-ba\u0309n.pdf')]:
                self.assertEqual(bridge._file_name(raw_name),clean,raw_name)

    def test_backend_down_spools_and_recovery_replays_in_order_with_spooled_flag(self):
        def event(number,text):return bridge.fit_event(take(tg_event(text,source=dict(message_id=number))))
        with profile_home() as home:
            spool=bridge.Spool(home)
            path=home/'runtime/libetech-ai-os/intake-spool.jsonl'
            with patch.object(bridge,'call_backend',side_effect=urllib.error.URLError('down')):
                self.assertEqual(bridge.submit_event(home,event('51','tin một'),spool),{'ok':False,'spooled':True})
                self.assertEqual(bridge.submit_event(home,event('52','tin hai'),spool),{'ok':False,'spooled':True})
            self.assertEqual(len(path.read_text().splitlines()),2)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            sent=[]
            self.assertEqual(spool.drain(sent.append),2)
            self.assertEqual([payload['context']['messageId'] for payload in sent],['51','52'])
            self.assertTrue(all(payload['spooled'] is True for payload in sent))
            self.assertEqual(path.read_text(),'')
            # A refusal about the message itself is not spooled (retrying could never succeed) but kept in the dead-letter file.
            with patch.object(bridge,'call_backend',side_effect=bridge.BackendError('SCOPE_DENIED',403)):
                self.assertEqual(bridge.submit_event(home,event('50','tin ngoài phạm vi'),spool),{'ok':False,'deadLettered':True,'reason':'SCOPE_DENIED'})
            self.assertEqual(path.read_text(),'')
            self.assertEqual([(line['reason'],line['event']['context']['messageId']) for line in dead_lines(home)],[('SCOPE_DENIED','50')])
            # A 5xx is spooled; the next live submit replays the spool first, then sends the new message.
            with patch.object(bridge,'call_backend',side_effect=bridge.BackendError('INTAKE_UNCONFIGURED',503)):
                self.assertEqual(bridge.submit_event(home,event('53','tin ba'),spool),{'ok':False,'spooled':True})
            posted=[]
            def live(_home,payload,**kwargs):
                posted.append((kwargs,payload));return dict(ACK)
            with patch.object(bridge,'call_backend',side_effect=live):
                self.assertEqual(bridge.submit_event(home,event('54','tin bốn'),spool),{'ok':True,'data':ACK})
            self.assertEqual([(payload['context']['messageId'],payload['spooled']) for _,payload in posted],[('53',True),('54',False)])
            self.assertEqual({(kwargs['path'],kwargs['key_file']) for kwargs,_ in posted},{(bridge.INTAKE_PATH,'intake.json')})
            # A drain stops at the first transient failure and keeps the rest in order.
            spool.put(event('55','tin năm'));spool.put(event('56','tin sáu'))
            replayed=[]
            def flaky(payload):
                if replayed:raise urllib.error.URLError('down again')
                replayed.append(payload)
            self.assertEqual(spool.drain(flaky),1)
            self.assertEqual([line['event']['context']['messageId'] for line in spool_lines(home)],['56'])
            # Each line carries its first spooled time and the number of answers so far, around the event itself.
            (line,)=spool_lines(home)
            self.assertEqual((set(line),line['attempts']),({'firstSpooledAt','attempts','event'},0))
            self.assertRegex(line['firstSpooledAt'],ISO)
            # A full spool refuses loudly; the message it cannot take goes to the dead-letter file, never lost.
            line=json.dumps({'firstSpooledAt':bridge._now(),'attempts':0,'event':event('57','tin bảy')},ensure_ascii=False)
            path.write_text((line+'\n')*1000)
            with self.assertRaisesRegex(ValueError,'^SPOOL_FULL$'):spool.put(event('58','tin tám'))
            with patch.object(bridge,'call_backend',side_effect=urllib.error.URLError('down')),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(bridge.submit_event(home,event('59','tin chín'),spool),{'ok':False,'deadLettered':True,'reason':'SPOOL_FULL'})
            self.assertEqual(len(path.read_text().splitlines()),1000)
            self.assertEqual([(line['reason'],line['attempts'],line['event']['context']['messageId'],line['event']['text']) for line in dead_lines(home)][1:],
                             [('SPOOL_FULL',0,'59','tin chín')])
            self.assertEqual(set(dead_lines(home)[1]),{'firstSpooledAt','attempts','event','deadAt','reason'})
            self.assertIn(f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_DEAD_LETTER SPOOL_FULL',logs.output)

    def test_spool_and_journal_keep_unicode_line_separators_inside_one_line(self):
        # JSON leaves U+2028, U+2029 and U+0085 unescaped; splitting on them would cut one event into two broken lines.
        text='dòng một dòng hai dòng ba\u0085hết'
        with profile_home() as home:
            spool=bridge.Spool(home)
            spool.put(bridge.fit_event(take(tg_event(text))))
            self.assertEqual(spool.pending(),1)
            sent=[]
            self.assertEqual(spool.drain(sent.append),1)
            self.assertEqual(sent[0]['text'],text)
            journal=bridge.SendJournal(home)
            journal.sending(OUTBOX_A,1,LEASE_A)
            journal.queued({'outboxId':OUTBOX_A,'attemptNo':1,'leaseToken':LEASE_A,'phase':'send','outcome':'uncertain',
                            'errorCode':'SEND_TIMEOUT','reportedAt':'2026-11-14T01:00:00.000Z','note':text})
            view=bridge.SendJournal(home).view()
            self.assertFalse(view.damaged)
            self.assertEqual(view.pending()[0]['note'],text)

    def test_an_event_always_answered_500_is_dead_lettered_and_intake_continues(self):
        # Regression (gate 4, I-1): one event the backend always answers with 500 stopped all intake for good.
        self.assertEqual((bridge.SPOOL_MAX_ATTEMPTS,bridge.SPOOL_MAX_AGE),(5,timedelta(hours=24)))
        with profile_home() as home:
            spool=bridge.Spool(home)
            calls=[];delivered=[]
            def backend(_home,payload,**kwargs):
                calls.append(payload['context']['messageId'])
                if payload['context']['messageId']=='61':raise bridge.BackendError('INTERNAL_ERROR',500)
                delivered.append((payload['context']['messageId'],payload['spooled']));return dict(ACK)
            with patch.object(bridge,'call_backend',side_effect=backend),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                # A is answered 500 live (attempt 1) and on each of the next three replays; B, C and D wait behind it.
                for number in (61,62,63,64):
                    self.assertEqual(bridge.submit_event(home,fitted(number,'tin A' if number==61 else 'tin khác'),spool),{'ok':False,'spooled':True})
                    self.assertEqual(spool_lines(home)[0]['attempts'],number-60)
                self.assertEqual(delivered,[])
                # The fifth answer moves A to the dead-letter file, and the drain continues with B, C, D and then E live.
                self.assertTrue(bridge.submit_event(home,fitted(65),spool)['ok'])
            self.assertEqual(calls,['61']*5+['62','63','64','65'])
            self.assertEqual(delivered,[('62',True),('63',True),('64',True),('65',False)])
            self.assertEqual(spool_lines(home),[])
            (dead,)=dead_lines(home)
            self.assertEqual((dead['reason'],dead['attempts'],dead['event']['context']['messageId'],dead['event']['text']),('INTAKE_RETRY_LIMIT',5,'61','tin A'))
            self.assertRegex(dead['deadAt'],ISO);self.assertRegex(dead['firstSpooledAt'],ISO)
            self.assertEqual(stat.S_IMODE((home/'runtime/libetech-ai-os/intake-dead.jsonl').stat().st_mode),0o600)
            self.assertIn(f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_DEAD_LETTER INTAKE_RETRY_LIMIT',logs.output)
            for record in logs.output:self.assertNotIn('tin A',record)

    def test_network_errors_keep_the_head_and_an_old_answered_line_is_dead_lettered(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            spool.put(fitted(71));spool.put(fitted(72))
            # No answer is not an answer: order is kept and nothing is counted, however often it happens.
            for error in [urllib.error.URLError('down'),bridge.BackendError('BRIDGE_UNAVAILABLE',0),ConnectionRefusedError(),TimeoutError()]*3:
                self.assertEqual(spool.drain(raising(error)),0)
            self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],[('71',0),('72',0)])
            # Lines older than 24 h still wait while the backend is unreachable...
            old=(datetime.now(timezone.utc)-timedelta(hours=25)).isoformat(timespec='milliseconds').replace('+00:00','Z')
            lines=spool_lines(home);lines[0]['firstSpooledAt']=old
            path=home/'runtime/libetech-ai-os/intake-spool.jsonl'
            path.write_text(''.join(json.dumps(line,ensure_ascii=False)+'\n' for line in lines))
            self.assertEqual(spool.drain(raising(urllib.error.URLError('down'))),0)
            self.assertEqual(dead_lines(home),[])
            # ...but once the backend answers one with a retryable status, it leaves the head at once.
            sent=[]
            def answer(payload):
                if payload['context']['messageId']=='71':raise bridge.BackendError('RATE_LIMITED',429)
                sent.append(payload['context']['messageId'])
            with self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(spool.drain(answer),1)
            self.assertEqual(sent,['72'])
            self.assertEqual([(line['reason'],line['attempts']) for line in dead_lines(home)],[('INTAKE_TOO_OLD',1)])
            self.assertIn(f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_DEAD_LETTER INTAKE_TOO_OLD',logs.output)
            # An unreadable line is moved aside too, and the drain goes on.
            path.write_text('{"broken\n'+json.dumps({'firstSpooledAt':bridge._now(),'attempts':0,'event':fitted(73)})+'\n')
            os.chmod(path,0o600)
            sent.clear()
            with self.assertLogs(bridge.LOG.name,level='DEBUG'):
                self.assertEqual(spool.drain(answer),1)
            self.assertEqual(sent,['73'])
            self.assertEqual([(line['reason'],line.get('line')) for line in dead_lines(home)][1:],[('SPOOL_LINE_UNREADABLE','{"broken')])

    def test_nul_is_removed_from_the_sent_text_and_the_hash_is_of_the_original(self):
        original='mở\x00đầu\x00'
        payload=bridge.fit_event(take(tg_event(original)))
        self.assertEqual((payload['text'],payload['textTruncated']),('mởđầu',False))
        self.assertEqual(payload['contentHash'],hashlib.sha256(original.encode()).hexdigest())
        cut=bridge.fit_event(take(tg_event('\x00'+'\x01'*4096)))
        self.assertTrue(cut['textTruncated']);self.assertNotIn('\x00',cut['text'])
        self.assertLessEqual(len(encoded(cut)),bridge.MAX_EVENT_BYTES)

    def test_retry_classes_401_keeps_403_422_dead_letter_and_408_429_404_5xx_spool(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            path=home/'runtime/libetech-ai-os/intake-spool.jsonl'
            # The channel refused (401): the live message is spooled uncounted, behind nothing, with a fixed code.
            for code in ('BRIDGE_AUTH_DENIED','UNAUTHENTICATED'):
                path.unlink(missing_ok=True)
                with patch.object(bridge,'call_backend',side_effect=bridge.BackendError(code,401)),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                    self.assertEqual(bridge.submit_event(home,fitted(81),spool),{'ok':False,'spooled':True})
                self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],[('81',0)])
                self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_AUTH_DENIED'])
            self.assertEqual(dead_lines(home),[])
            # The message refused (403, 409, 413, 422, 418): dead-lettered with the server's code, not retried, not spooled.
            path.unlink()
            for number,(code,status) in enumerate([('SCOPE_DENIED',403),('CONFLICT',409),('TOO_LARGE',413),('INVALID_INPUT',422),('TEAPOT',418)],start=86):
                with patch.object(bridge,'call_backend',side_effect=bridge.BackendError(code,status)) as backend:
                    self.assertEqual(bridge.submit_event(home,fitted(number),spool),{'ok':False,'deadLettered':True,'reason':code})
                self.assertEqual(backend.call_count,1)
                self.assertEqual(spool.pending(),0)
            self.assertEqual([(line['reason'],line['event']['context']['messageId'],line['attempts']) for line in dead_lines(home)],
                             [('SCOPE_DENIED','86',0),('CONFLICT','87',0),('TOO_LARGE','88',0),('INVALID_INPUT','89',0),('TEAPOT','90',0)])
            for status in (408,429,404,500,503):
                path.unlink(missing_ok=True)
                with patch.object(bridge,'call_backend',side_effect=bridge.BackendError('RATE_LIMITED',status)):
                    self.assertEqual(bridge.submit_event(home,fitted(82),spool),{'ok':False,'spooled':True},status)
                self.assertEqual([line['attempts'] for line in spool_lines(home)],[1],status)
            # A drain refused with 401 stops at the head: every line stays, in order, uncounted, after ONE request.
            path.unlink();spool.put(fitted(83));spool.put(fitted(84));spool.put(fitted(85))
            refused=Mock(side_effect=bridge.BackendError('BRIDGE_AUTH_DENIED',401))
            with self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(spool.drain(refused),0)
            self.assertEqual(refused.call_count,1)
            self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],[('83',0),('84',0),('85',0)])
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_AUTH_DENIED'])
            # Through submit_event: one request in all; the new message is spooled behind the backlog.
            with patch.object(bridge,'call_backend',side_effect=bridge.BackendError('BRIDGE_AUTH_DENIED',401)) as backend,self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(bridge.submit_event(home,fitted(91),spool),{'ok':False,'spooled':True})
            self.assertEqual(backend.call_count,1)
            self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],[('83',0),('84',0),('85',0),('91',0)])
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_AUTH_DENIED'])
            # A spooled line refused for itself (403, 422) is dead-lettered with its code and the drain goes on.
            path.unlink();spool.put(fitted(92));spool.put(fitted(93));spool.put(fitted(94))
            sent=[]
            def answer(payload):
                number=payload['context']['messageId']
                if number=='92':raise bridge.BackendError('SCOPE_DENIED',403)
                if number=='93':raise bridge.BackendError('INVALID_INPUT',422)
                sent.append(number)
            with self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(spool.drain(answer),1)
            self.assertEqual((sent,spool_lines(home)),(['94'],[]))
            self.assertEqual([(line['reason'],line['event']['context']['messageId']) for line in dead_lines(home)][-2:],[('SCOPE_DENIED','92'),('INVALID_INPUT','93')])
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_DEAD_LETTER SCOPE_DENIED',
                                          f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_DEAD_LETTER INVALID_INPUT'])
            # A missing intake key is not a reason to spool the message (the disabled class, unchanged).
            before=len(dead_lines(home))
            os.unlink(home/'runtime/libetech-ai-os/intake.json')
            self.assertEqual(bridge.submit_event(home,fitted(95),spool),{'ok':False,'error':'BRIDGE_NOT_CONFIGURED'})
            self.assertEqual((spool.pending(),len(dead_lines(home))),(0,before))

    def test_after_a_401_clears_the_whole_backlog_replays_in_order_with_spooled_flag(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            with patch.object(bridge,'call_backend',side_effect=bridge.BackendError('BRIDGE_AUTH_DENIED',401)),self.assertLogs(bridge.LOG.name,level='DEBUG'):
                for number in range(510,514):
                    self.assertEqual(bridge.submit_event(home,fitted(number),spool),{'ok':False,'spooled':True})
            self.assertEqual([line['event']['context']['messageId'] for line in spool_lines(home)],['510','511','512','513'])
            posted=[]
            def live(_home,payload,**kwargs):
                posted.append((payload['context']['messageId'],payload['spooled']));return dict(ACK)
            with patch.object(bridge,'call_backend',side_effect=live):
                self.assertEqual(bridge.submit_event(home,fitted(514),spool),{'ok':True,'data':ACK})
            self.assertEqual(posted,[('510',True),('511',True),('512',True),('513',True),('514',False)])
            self.assertEqual((spool_lines(home),dead_lines(home)),([],[]))

    def test_every_failure_class_leaves_the_message_in_exactly_one_place_on_both_paths(self):
        cases=[('success',None),
               ('network',urllib.error.URLError('down')),('network',bridge.BackendError('BRIDGE_UNAVAILABLE',0)),('network',TimeoutError()),
               ('answered',bridge.BackendError('NOT_FOUND',404)),('answered',bridge.BackendError('TIMEOUT',408)),
               ('answered',bridge.BackendError('RATE_LIMITED',429)),('answered',bridge.BackendError('INTERNAL_ERROR',500)),
               ('answered',bridge.BackendError(bridge.INTAKE_RESPONSE_INVALID,200)),
               ('channel',bridge.BackendError('BRIDGE_AUTH_DENIED',401)),
               ('refused',bridge.BackendError('SCOPE_DENIED',403)),('refused',bridge.BackendError('CONFLICT',409)),
               ('refused',bridge.BackendError('TOO_LARGE',413)),('refused',bridge.BackendError('INVALID_INPUT',422)),
               ('channel',ValueError('BRIDGE_REDIRECT_DENIED')),
               ('channel',ValueError('PROFILE_SCOPE_MISMATCH')),('channel',ValueError('BRIDGE_ROUTE_DENIED')),
               ('answered',RuntimeError('unexpected')),('answered',ValueError('SOME_LOCAL_FAULT')),
               ('disabled',ValueError('BRIDGE_NOT_CONFIGURED'))]
        expected={'success':'backend','network':'spool','answered':'spool','channel':'spool','refused':'dead','disabled':None}
        for kind,error in cases:
            for route in ('live','drain'):
                with self.subTest(kind=kind,error=repr(error),route=route),profile_home() as home:
                    spool=bridge.Spool(home);accepted=[]
                    def backend(_home,payload,**kwargs):
                        if error is not None:raise error
                        accepted.append(payload['context']['messageId']);return dict(ACK)
                    with patch.object(bridge,'call_backend',side_effect=backend),patch.object(bridge.LOG,'warning'):
                        if route=='live':
                            bridge.submit_event(home,fitted(520),spool)
                        else:
                            spool.put(fitted(520))
                            spool.drain(lambda payload:accepted.append(payload['context']['messageId']) if error is None else (_ for _ in ()).throw(error))
                    places={'backend':accepted.count('520'),
                            'spool':[line['event']['context']['messageId'] for line in spool_lines(home)].count('520'),
                            'dead':[line['event']['context']['messageId'] for line in dead_lines(home)].count('520')}
                    # The disabled class (no usable intake key) keeps what is spooled and spools nothing new (R3-5).
                    want=expected[kind] if not (kind=='disabled' and route=='drain') else 'spool'
                    self.assertEqual(places,{place:int(place==want) for place in places})
        # and each case is the class it stands for
        self.assertEqual([bridge._failure_kind(error) for kind,error in cases[1:]],[kind for kind,_ in cases[1:]])

    def test_templates_render_verbatim_and_unknown_is_refused(self):
        params={'ref':'IN-0A1B2C3D','observedAt':'2026-11-14T01:02:03.000Z'}
        texts=[bridge.render('intake.received',params),bridge.render('intake.recovered',params),
               bridge.render('intake.attachment_failed',params),
               bridge.render('account_approval.pending',{'approvalId':'00000000-0000-4000-8000-000000000001'})]
        self.assertEqual(texts,[RECEIVED,
            'Kết nối đã khôi phục. Tin lúc 2026-11-14T01:02:03.000Z đã được ghi nhận, mã IN-0A1B2C3D.',
            'Đã ghi nhận nội dung, mã IN-0A1B2C3D, nhưng chưa lưu được tệp đính kèm. Vui lòng gửi lại tệp.',
            DM_CARD])
        for text in texts:
            self.assertNotIn('hạn',text);self.assertNotIn('hoàn thành',text)
            self.assertIsNone(re.search(r'[0-9a-f]{8}-[0-9a-f]{4}',text))
        for template in ['intake.done','',None,['intake.received']]:
            with self.assertRaisesRegex(ValueError,'^TEMPLATE_UNKNOWN$'):bridge.render(template,params)
        for bad in [{},None,{'ref':'{observedAt}'},{'ref':'IN-0a1b2c3d'},{'ref':'IN-0A1B2C3D','observedAt':'hôm qua'}]:
            with self.assertRaisesRegex(ValueError,'^TEMPLATE_PARAMS_INVALID$'):bridge.render('intake.recovered',bad)

    def test_drain_outbox_reports_delivered_and_journals_before_sending(self):
        with profile_home(chats=[GROUP]) as home:
            journal=bridge.SendJournal(home)
            path=home/'runtime/libetech-ai-os/send-journal.jsonl'
            order=[]
            def states():return [json.loads(line)['state'] for line in path.read_text().splitlines()]
            def send(chat,topic,reply,text):
                order.append(('send',states()))
                self.assertEqual((chat,topic,reply,text),(GROUP,'7','41',RECEIVED))
                return 9001
            def report(receipts):
                order.append(('report',states()))
                return {'accepted':len(receipts),'replayed':0,'rejected':[]}
            backend=FakeBackend([{'deliveries':[delivery(OUTBOX_A,LEASE_A,attempt=2,topic='7')],'reconcile':[]}],report=report)
            with patch.object(bridge,'call_backend',side_effect=backend):
                summary=bridge.drain_outbox(home,send,journal)
            self.assertEqual(order,[('send',['sending']),('report',['sending','sent','receipt'])])
            self.assertEqual(backend.calls[0][:3],(bridge.PULL_PATH,'intake.json',{'limit':10}))
            (receipt,),=backend.reports
            self.assertRegex(receipt.pop('reportedAt'),ISO)
            self.assertEqual(receipt,{'outboxId':OUTBOX_A,'attemptNo':2,'leaseToken':LEASE_A,'phase':'send','outcome':'delivered','telegramMessageId':'9001'})
            self.assertEqual([line['state'] for line in journal_lines(home)],['sending','sent','receipt','reported'])
            self.assertEqual(journal_lines(home)[0]['leaseToken'],LEASE_A)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            self.assertTrue(summary['ok']);self.assertEqual((summary['delivered'],summary['reported'],summary['pending']),(1,1,0))
            # A DM card goes to the private chat with no topic or reply, and carries no ballot id.
            sent=[]
            dm=delivery(OUTBOX_B,LEASE_B,template='account_approval.pending',params={},audience='dm',chat=SENDER,topic='',reply=None)
            with patch.object(bridge,'call_backend',side_effect=FakeBackend([{'deliveries':[dm],'reconcile':[]}])):
                bridge.drain_outbox(home,lambda *args:(sent.append(args),9002)[1],journal,limit=1)
            self.assertEqual(sent,[(SENDER,None,None,DM_CARD)])
            for limit in (0,11,True,'5'):
                with self.assertRaisesRegex(ValueError,'^INVALID_LIMIT$'):bridge.drain_outbox(home,Mock(),journal,limit=limit)

    def test_drain_refuses_a_group_target_outside_the_gateway_allowlist(self):
        # Sec M5, defence in depth: a group target comes from the backend; one outside intake.json "chats" is never sent.
        other='-1000000000002'
        with profile_home(chats=[GROUP]) as home:
            journal=bridge.SendJournal(home)
            sent=[]
            backend=FakeBackend([{'deliveries':[delivery(OUTBOX_A,LEASE_A),delivery(OUTBOX_B,LEASE_B,chat=other),
                                                 delivery(OUTBOX_C,LEASE_C,template='account_approval.pending',params={},audience='dm',chat=SENDER,topic='',reply=None)],
                                  'reconcile':[]}])
            with patch.object(bridge,'call_backend',side_effect=backend):
                summary=bridge.drain_outbox(home,lambda *args:(sent.append(args[0]),9003)[1],journal)
            self.assertEqual(sent,[GROUP,SENDER])
            self.assertEqual([(r['outboxId'],r['outcome'],r.get('errorCode')) for r in backend.reports[0]],
                             [(OUTBOX_A,'delivered',None),(OUTBOX_B,'failed_permanent','TARGET_NOT_ALLOWED'),(OUTBOX_C,'delivered',None)])
            self.assertNotIn(('sending',OUTBOX_B),{(line['state'],line['outboxId']) for line in journal_lines(home)})
            self.assertEqual((summary['delivered'],summary['failed']),(2,1))
        # No "chats" in intake.json: no group target at all.
        with profile_home() as home:
            never=Mock()
            backend=FakeBackend([{'deliveries':[delivery(OUTBOX_A,LEASE_A)],'reconcile':[]}])
            with patch.object(bridge,'call_backend',side_effect=backend):
                bridge.drain_outbox(home,never,bridge.SendJournal(home))
            never.assert_not_called()
            self.assertEqual([(r['outcome'],r['errorCode']) for r in backend.reports[0]],[('failed_permanent','TARGET_NOT_ALLOWED')])

    def test_send_timeout_is_uncertain_and_permission_error_is_permanent(self):
        with profile_home(chats=[GROUP]) as home:
            journal=bridge.SendJournal(home)
            failures=iter([TimeoutError(),PermissionError('bot was blocked by the user '+GROUP),ConnectionRefusedError()])
            calls=[]
            def send(chat,topic,reply,text):
                calls.append(chat);raise next(failures)
            backend=FakeBackend([{'deliveries':[delivery(OUTBOX_A,LEASE_A),delivery(OUTBOX_B,LEASE_B),delivery(OUTBOX_C,LEASE_C)],'reconcile':[]}])
            with patch.object(bridge,'call_backend',side_effect=backend):
                summary=bridge.drain_outbox(home,send,journal)
                self.assertEqual(len(calls),3)
                self.assertEqual([(r['outboxId'],r['phase'],r['outcome'],r.get('errorCode')) for r in backend.reports[0]],
                                 [(OUTBOX_A,'send','uncertain','SEND_TIMEOUT'),(OUTBOX_B,'send','failed_permanent','SEND_FORBIDDEN'),
                                  (OUTBOX_C,'send','failed_retryable','SEND_UNREACHABLE')])
                self.assertTrue(all('telegramMessageId' not in r for r in backend.reports[0]))
                self.assertEqual((summary['uncertain'],summary['failed']),(1,2))
                # A second pass that leases nothing sends nothing again.
                bridge.drain_outbox(home,send,journal)
                self.assertEqual(len(calls),3)
            stored=(home/'runtime/libetech-ai-os/send-journal.jsonl').read_text()
            self.assertNotIn('blocked',stored);self.assertNotIn(GROUP,stored)
            rejected=FakeBackend([{'deliveries':[delivery(OUTBOX_A,LEASE_A,attempt=2)],'reconcile':[]}])
            with patch.object(bridge,'call_backend',side_effect=rejected):
                bridge.drain_outbox(home,raising(bridge.SendRejected('BOT_REMOVED')),journal)
            self.assertEqual([(r['outcome'],r['errorCode']) for r in rejected.reports[0]],[('failed_permanent','BOT_REMOVED')])
            # Nothing reaches send when the template is unknown: a permanent failure without a 'sending' line.
            unknown=FakeBackend([{'deliveries':[delivery(OUTBOX_B,LEASE_B,attempt=2,template='intake.done')],'reconcile':[]}])
            never=Mock()
            with patch.object(bridge,'call_backend',side_effect=unknown):
                bridge.drain_outbox(home,never,journal)
            never.assert_not_called()
            self.assertEqual([(r['outcome'],r['errorCode']) for r in unknown.reports[0]],[('failed_permanent','TEMPLATE_UNKNOWN')])
            self.assertNotIn(('sending',OUTBOX_B,2),{(line['state'],line['outboxId'],line['attemptNo']) for line in journal_lines(home)})

    def test_reconcile_uses_the_journal_and_never_guesses(self):
        with profile_home() as home:
            journal=bridge.SendJournal(home)
            journal.sending(OUTBOX_A,3,LEASE_A);journal.sent(OUTBOX_A,3,'777')
            journal.sending(OUTBOX_B,1,LEASE_B)
            backend=FakeBackend([{'deliveries':[],'reconcile':[{'outboxId':OUTBOX_A,'attemptNo':3},{'outboxId':OUTBOX_B,'attemptNo':1},
                                                               {'outboxId':OUTBOX_C,'attemptNo':2}]}])
            send=Mock()
            with patch.object(bridge,'call_backend',side_effect=backend):
                summary=bridge.drain_outbox(home,send,journal)
            send.assert_not_called()
            self.assertEqual([(r['outboxId'],r['attemptNo'],r['leaseToken'],r['phase'],r['outcome'],r.get('telegramMessageId')) for r in backend.reports[0]],
                             [(OUTBOX_A,3,LEASE_A,'reconcile','delivered','777'),(OUTBOX_C,2,NIL,'reconcile','not_sent',None)])
            self.assertEqual((summary['reconciled'],summary['held']),(2,1))
        with profile_home() as home:
            # A damaged journal can hide a 'sending' line, so it never claims "not sent".
            path=home/'runtime/libetech-ai-os/send-journal.jsonl'
            path.write_text('{"state":"sending","outbo\n');os.chmod(path,0o600)
            backend=FakeBackend([{'deliveries':[],'reconcile':[{'outboxId':OUTBOX_C,'attemptNo':2}]}])
            with patch.object(bridge,'call_backend',side_effect=backend):
                summary=bridge.drain_outbox(home,Mock(),bridge.SendJournal(home))
            self.assertEqual(backend.reports,[]);self.assertEqual(summary['held'],1)

    def test_rejected_receipts_are_not_resubmitted(self):
        with profile_home(chats=[GROUP]) as home:
            journal=bridge.SendJournal(home)
            # Pass 1: the receipt is lost in transit, so it stays pending in the journal.
            lost=FakeBackend([{'deliveries':[delivery(OUTBOX_A,LEASE_A)],'reconcile':[]}],report=raising(urllib.error.URLError('down')))
            with patch.object(bridge,'call_backend',side_effect=lost):
                self.assertEqual(bridge.drain_outbox(home,lambda *args:501,journal)['pending'],1)
            # Pass 2: it is resubmitted once and the server rejects it.
            refuse=lambda code:lambda receipts:{'accepted':0,'replayed':0,'rejected':[{'outboxId':r['outboxId'],'attemptNo':r['attemptNo'],'code':code} for r in receipts]}
            second=FakeBackend(report=refuse('LEASE_INVALID'))
            with patch.object(bridge,'call_backend',side_effect=second):
                summary=bridge.drain_outbox(home,Mock(),journal)
            self.assertEqual([(r['outboxId'],r['phase'],r['outcome']) for r in second.reports[0]],[(OUTBOX_A,'send','delivered')])
            self.assertEqual(second.reports[0][0],lost.reports[0][0])
            self.assertEqual((summary['rejected'],summary['pending']),(1,0))
            # Pass 3: nothing pending is resubmitted; the reconcile phase is a new receipt, and its refusal is final too.
            third=FakeBackend([{'deliveries':[],'reconcile':[{'outboxId':OUTBOX_A,'attemptNo':1}]}],report=refuse('RECEIPT_CONFLICT'))
            with patch.object(bridge,'call_backend',side_effect=third):
                bridge.drain_outbox(home,Mock(),journal)
            self.assertEqual([(r['phase'],r['outcome'],r['telegramMessageId']) for batch in third.reports for r in batch],[('reconcile','delivered','501')])
            # Pass 4: the same reconcile request again is not answered twice.
            fourth=FakeBackend([{'deliveries':[],'reconcile':[{'outboxId':OUTBOX_A,'attemptNo':1}]}])
            with patch.object(bridge,'call_backend',side_effect=fourth):
                summary=bridge.drain_outbox(home,Mock(),journal)
            self.assertEqual(fourth.reports,[]);self.assertEqual(summary['pending'],0)
            self.assertEqual([(line['phase'],line['code']) for line in journal_lines(home) if line['state']=='rejected'],
                             [('send','LEASE_INVALID'),('reconcile','RECEIPT_CONFLICT')])
            # A batch refused as a whole is split, and only the bad receipt is journaled as rejected.
            def strict(receipts):
                if len(receipts)>1 or receipts[0]['outboxId']==OUTBOX_C:raise bridge.BackendError('INVALID_INPUT',422)
                return {'accepted':1,'replayed':0,'rejected':[]}
            batch=FakeBackend([{'deliveries':[delivery(OUTBOX_B,LEASE_B),delivery(OUTBOX_C,LEASE_C)],'reconcile':[]}],report=strict)
            with patch.object(bridge,'call_backend',side_effect=batch):
                bridge.drain_outbox(home,lambda *args:502,journal)
            closed={(line['outboxId'],line['state'],line.get('code')) for line in journal_lines(home) if line['state'] in ('reported','rejected')}
            self.assertIn((OUTBOX_B,'reported',None),closed);self.assertIn((OUTBOX_C,'rejected','INVALID_INPUT'),closed)
            after=FakeBackend()
            with patch.object(bridge,'call_backend',side_effect=after):
                bridge.drain_outbox(home,Mock(),journal)
            self.assertEqual(after.reports,[])

    def test_access_change_card_shows_current_and_proposed_grants_without_ids(self):
        row=access_row()
        question=bridge.approval_question(row)
        self.assertEqual(question,'Đổi quyền cho Người mẫu Hai (nguoimau2)?\n'
                                  'Quyền hiện tại: Dự án mẫu A (Chỉ đọc)\n'
                                  'Quyền sau khi đổi: Dự án mẫu A (Thực hiện) + Xem điểm nhân sự; Dự án mẫu B (Chỉ đọc)\n'
                                  'Căn cứ: Bổ sung việc nghiệm thu\nChọn Yes hoặc No.')
        for hidden in [row['id'],'50000000-0000-4000-8000-000000000001','50000000']:self.assertNotIn(hidden,question)
        self.assertTrue(bridge.approval_question(access_row(id='00000000-0000-4000-8000-0000000000c2',kind='registration',previous_grant_details=None)).startswith('Cấp tài khoản cho'))
        questions=[];requests=[]
        registered,_=register_with(Path('/tmp/hermes-probe'),ask_choice=lambda question,choices:(questions.append(question),'yes')[1])
        review=next(kwargs['handler'] for name,kwargs in registered if name=='duyet')
        def backend(_home,payload):
            requests.append(payload)
            return [row] if payload['operation']=='account_approval_pending' else {'state':'pending'}
        with patch.object(bridge,'call_backend',side_effect=backend):
            self.assertIn('YES',review('',source=SimpleNamespace(**DM)))
        self.assertEqual(questions,[question])
        self.assertEqual([(r['operation'],r.get('approvalId'),r.get('choice')) for r in requests],
                         [('account_approval_pending',None,None),('account_approval_vote',row['id'],'agree')])

    def test_review_copy_names_what_was_not_applied_for_each_ballot_kind(self):
        # code m-9: an access-change vote is never answered with "no invitation was issued"; the empty list is kind-neutral.
        registration=access_row(id='00000000-0000-4000-8000-0000000000c2',kind='registration',previous_grant_details=None,name='Người mẫu Ba')
        cases=[([],'Không có phiếu cần xác nhận.'),
               ([access_row()],'. Chưa tự áp quyền mới.'),
               ([registration],'. Chưa tự cấp lời mời.'),
               ([access_row(),registration],'. Chưa tự áp quyền mới hay cấp lời mời nào.')]
        for rows,ending in cases:
            registered,_=register_with(Path('/tmp/hermes-probe'),ask_choice=lambda question,choices:'yes')
            review=next(kwargs['handler'] for name,kwargs in registered if name=='duyet')
            def backend(_home,payload,rows=rows):
                return rows if payload['operation']=='account_approval_pending' else {'state':'pending'}
            with patch.object(bridge,'call_backend',side_effect=backend):
                answer=review('',source=SimpleNamespace(**DM))
            self.assertTrue(answer.endswith(ending),(answer,ending))
            if any(row.get('kind')=='access_change' for row in rows) and len(rows)==1:
                self.assertNotIn('lời mời',answer)

    def test_unknown_ballot_kind_never_asks(self):
        for kind in ['role_swap','','ACCESS_CHANGE',None,['access_change']]:
            with self.assertRaisesRegex(ValueError,'^APPROVAL_INVALID$'):bridge.approval_question(access_row(kind=kind))
        # A registration card never carries a previous grant set; a row that does is inconsistent.
        with self.assertRaisesRegex(ValueError,'^APPROVAL_INVALID$'):bridge.approval_question(access_row(kind='registration'))
        missing=access_row();del missing['previous_grant_details']
        for row in [missing,access_row(previous_grant_details=None),access_row(previous_grant_details=[]),
                    access_row(previous_grant_details=[{'name':'Dự án mẫu A','role':'owner','reportPermissions':[]}]),
                    access_row(grant_details=access_row()['grant_details'][:1])]:
            with self.assertRaisesRegex(ValueError,'^APPROVAL_SCOPE_UNAVAILABLE$'):bridge.approval_question(row)
        for row,code in [(access_row(kind='role_swap'),'APPROVAL_INVALID'),(access_row(previous_grant_details=None),'APPROVAL_SCOPE_UNAVAILABLE')]:
            asked=[];requests=[]
            registered,_=register_with(Path('/tmp/hermes-probe'),ask_choice=lambda question,choices:(asked.append(question),'yes')[1])
            review=next(kwargs['handler'] for name,kwargs in registered if name=='duyet')
            with patch.object(bridge,'call_backend',side_effect=lambda _home,payload:(requests.append(payload),[row])[1]):
                self.assertEqual(review('',source=SimpleNamespace(**DM)),bridge.reply_for(code))
            self.assertEqual(asked,[])
            self.assertEqual([r['operation'] for r in requests],['account_approval_pending'])

    def test_group_old_card_and_cancel_record_no_vote(self):
        row=access_row()
        def review_with(answer):
            registered,_=register_with(Path('/tmp/hermes-probe'),ask_choice=lambda _question,_choices:answer)
            return next(kwargs['handler'] for name,kwargs in registered if name=='duyet')
        requests=[]
        with patch.object(bridge,'call_backend',side_effect=lambda _home,payload:(requests.append(payload),[row])[1]):
            self.assertEqual(review_with('yes')('',source=SimpleNamespace(**DM|dict(chat_id=GROUP,chat_type='group'))),bridge.reply_for('PRIVATE_CHAT_REQUIRED'))
            self.assertEqual(requests,[])
        def closed(_home,payload):
            requests.append(payload)
            if payload['operation']=='account_approval_vote':raise ValueError('APPROVAL_CLOSED')
            return [row]
        with patch.object(bridge,'call_backend',side_effect=closed):
            result=review_with('yes')('',source=SimpleNamespace(**DM))
        self.assertEqual(result,bridge.reply_for('APPROVAL_CLOSED'));self.assertNotIn('Đã ghi',result)
        requests.clear()
        with patch.object(bridge,'call_backend',side_effect=lambda _home,payload:(requests.append(payload),[row])[1]):
            self.assertIn('Đã dừng',review_with(None)('',source=SimpleNamespace(**DM)))
        self.assertEqual([r['operation'] for r in requests],['account_approval_pending'])

    def test_registration_without_hook_support_or_intake_key_stays_at_seven(self):
        with profile_home(intake=False) as home:
            registered,hooks=register_with(home,register_hook=True)
            self.assertEqual((len(registered),hooks),(7,[]))
        # The key file alone is not enough: the hook is a deliberate step, "hookEnabled": true in intake.json.
        with profile_home() as home:
            registered,hooks=register_with(home,register_hook=True)
            self.assertEqual((len(registered),hooks),(7,[]))
        for fields,logged in [(dict(hookEnabled=False,chats=[GROUP]),[]),(dict(hookEnabled='true',chats=[GROUP]),['INTAKE_CONFIG_INVALID']),
                              (dict(hookEnabled=1),['INTAKE_CONFIG_INVALID']),(dict(hookEnable=True),['INTAKE_CONFIG_INVALID'])]:
            with profile_home(**fields) as home,self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                bridge.LOG.debug('probe')
                registered,hooks=register_with(home,register_hook=True)
            self.assertEqual((len(registered),hooks),(7,[]),fields)
            self.assertEqual([record.split(': ')[-1] for record in logs.output[1:]],logged,fields)
        with profile_home(**HOOK_ON) as home:
            registered,hooks=register_with(home)
            self.assertEqual((len(registered),hooks),(7,[]))
            registered,hooks=register_with(home,register_hook=True)
            self.assertEqual(len(registered),7)
            self.assertEqual([name for name,_ in hooks],[bridge.INTAKE_HOOK])
        registered,hooks=register_with(Path('/tmp/hermes-probe'),register_hook=True)
        self.assertEqual((len(registered),hooks),(7,[]))

    def test_hook_returns_none_and_never_raises(self):
        text='Nhờ Người mẫu Ba xem lỗi đăng nhập'
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            event=tg_event(text,source=dict(user_name='Người mẫu Ba'))
            with self.assertLogs(bridge.LOG.name,level='DEBUG') as logs,patch.object(bridge,'submit_event',side_effect=RuntimeError(text+' '+GROUP)):
                self.assertIsNone(hook(event=event))
                self.assertIsNone(hook(event))
            for record in logs.output:
                for hidden in (text,GROUP,SENDER,'Người mẫu Ba'):self.assertNotIn(hidden,record)
            posted=[]
            def live(_home,payload,**kwargs):
                posted.append((kwargs,payload));return dict(ACK)
            backend=Mock(side_effect=live)
            with patch.object(bridge,'call_backend',backend):
                for args,kwargs in [((),{}),((None,),{}),((object(),),{}),((),{'event':object(),'gateway':object()}),((),{'event':tg_event(source=dict(chat_type='private',chat_id=SENDER))})]:
                    self.assertIsNone(hook(*args,**kwargs))
                backend.assert_not_called()
                # A malformed optional field no longer loses the message: it is posted without that field.
                with self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                    self.assertIsNone(hook(event=tg_event(edited_at='yesterday')))
                self.assertTrue(any('INTAKE_FIELD_DROPPED editedAt' in record for record in logs.output))
                self.assertNotIn('editedAt',posted.pop()[1])
                attached=tg_event(text,attachment={'mime_type':'application/pdf','file_size':10,'file_name':'bao-cao.pdf'},download_attachment=None)
                self.assertIsNone(hook(event=tg_event(text)))
                self.assertIsNone(hook(event=attached))
                # `home` is positional-only in the hook, so a gateway keyword with that name cannot collide with it.
                self.assertIsNone(hook(event=tg_event(text,source=dict(message_id='42')),home='/elsewhere',profile_home='/elsewhere'))
            self.assertEqual([(kwargs['path'],kwargs['key_file']) for kwargs,_ in posted],[(bridge.INTAKE_PATH,'intake.json')]*3)
            self.assertEqual(posted[0][1]['context']['chatId'],GROUP)
            self.assertNotIn('attachment',posted[0][1])
            self.assertEqual({key:posted[1][1]['attachment'][key] for key in ('state','reasonCode')},{'state':'failed','reasonCode':'DOWNLOAD_UNAVAILABLE'})
            self.assertEqual(posted[2][1]['context']['messageId'],'42')
            with patch.object(bridge,'call_backend',side_effect=urllib.error.URLError('down')),self.assertLogs(bridge.LOG.name,level='DEBUG'):
                self.assertIsNone(hook(event=tg_event(text,source=dict(message_id='77'))))
            self.assertEqual(len((home/'runtime/libetech-ai-os/intake-spool.jsonl').read_text().splitlines()),1)

    def test_hook_does_nothing_when_intake_json_is_missing_malformed_or_switched_off(self):
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            runtime=home/'runtime/libetech-ai-os';key=runtime/'intake.json'
            backend=Mock(return_value={'persisted':True})
            cases=[(None,'BRIDGE_NOT_CONFIGURED'),('not json','BRIDGE_NOT_CONFIGURED'),('[]','BRIDGE_NOT_CONFIGURED'),
                   (json.dumps({'hookEnabled':True,'chats':[GROUP]}),'BRIDGE_NOT_CONFIGURED'),
                   (json.dumps({'key':'short','hookEnabled':True,'chats':[GROUP]}),'BRIDGE_NOT_CONFIGURED'),
                   (json.dumps({'key':INTAKE_KEY,'hookEnabled':True,'chats':[int(GROUP)]}),'INTAKE_CONFIG_INVALID'),
                   (json.dumps({'key':INTAKE_KEY,'hookEnabled':True,'chats':GROUP}),'INTAKE_CONFIG_INVALID'),
                   (json.dumps({'key':INTAKE_KEY,'hookEnabled':'yes','chats':[GROUP]}),'INTAKE_CONFIG_INVALID')]
            for content,code in cases:
                key.unlink(missing_ok=True)
                if content is not None:
                    key.write_text(content);os.chmod(key,0o600)
                with patch.object(bridge,'call_backend',backend),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                    self.assertIsNone(hook(event=tg_event()))
                self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: {code}'],content)
                backend.assert_not_called()
                self.assertFalse((runtime/'intake-spool.jsonl').exists(),content)
            # Unsafe permissions are refused before the key is read.
            key.write_text(json.dumps({'key':INTAKE_KEY}|HOOK_ON));os.chmod(key,0o644)
            with patch.object(bridge,'call_backend',backend),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertIsNone(hook(event=tg_event()))
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: BRIDGE_CONFIG_PERMISSIONS'])
            # The signed call refuses a malformed key file as unconfigured too, before any network use.
            key.write_text('not json');os.chmod(key,0o600)
            with patch.object(bridge.urllib.request,'build_opener') as build:
                with self.assertRaisesRegex(ValueError,'^BRIDGE_NOT_CONFIGURED$'):
                    bridge.call_backend(home,{},path=bridge.INTAKE_PATH,key_file='intake.json')
                build.assert_not_called()
            # Switched off after registration: read on each call, so nothing happens and nothing is logged.
            key.write_text(json.dumps({'key':INTAKE_KEY,'hookEnabled':False,'chats':[GROUP]}));os.chmod(key,0o600)
            with patch.object(bridge,'call_backend',backend):
                self.assertIsNone(hook(event=tg_event()))
            backend.assert_not_called()
            self.assertFalse((runtime/'intake-spool.jsonl').exists())

    def test_a_chat_outside_the_intake_allowlist_is_never_downloaded_spooled_or_posted(self):
        other='-1000000000002'
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            runtime=home/'runtime/libetech-ai-os'
            bridge.Spool(home).put(fitted(91))
            before=(runtime/'intake-spool.jsonl').read_bytes()
            download=Mock(return_value=b'%PDF-1.4 synthetic')
            backend=Mock(return_value={'persisted':True})
            attached=dict(attachment={'mime_type':'application/pdf','file_size':18,'file_name':'a.pdf'},download_attachment=download)
            with patch.object(bridge,'call_backend',backend):
                self.assertIsNone(hook(event=tg_event(source=dict(chat_id=other),**attached)))
                self.assertIsNone(hook(event=tg_event(source=dict(chat_id=other))))
            download.assert_not_called();backend.assert_not_called()
            self.assertEqual((runtime/'intake-spool.jsonl').read_bytes(),before)
            self.assertFalse((runtime/'attachments').exists())
            self.assertIsNone(bridge.intake_event(tg_event(source=dict(chat_id=other)),chats=[GROUP]))
            self.assertEqual(bridge.intake_event(tg_event(),chats=[GROUP])['context']['chatId'],GROUP)
        # Without a "chats" list no chat is taken at all: the gateway side fails closed.
        with profile_home(hookEnabled=True) as home:
            hook=hook_of(home)
            backend=Mock(return_value={'persisted':True})
            with patch.object(bridge,'call_backend',backend):
                self.assertIsNone(hook(event=tg_event()))
            backend.assert_not_called()
            self.assertFalse((home/'runtime/libetech-ai-os/intake-spool.jsonl').exists())
            self.assertIsNone(bridge.intake_event(tg_event(),chats=[]))

    def test_intake_event_without_an_allowlist_fails_closed(self):
        # T11: no chats argument (or None) means no allowlist was read, so nothing is taken; it is never permissive.
        self.assertIsNone(bridge.intake_event(tg_event()))
        self.assertIsNone(bridge.intake_event(tg_event(),chats=None))
        self.assertIsNone(bridge.intake_event(tg_event(),None))
        self.assertIsNone(bridge.intake_event(tg_event(),chats=frozenset()))
        self.assertEqual(bridge.intake_event(tg_event(),chats=frozenset([GROUP]))['context']['chatId'],GROUP)

    def test_plugin_commands_and_empty_messages_never_reach_intake(self):
        code='Q'*43
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            backend=Mock(return_value={'persisted':True});download=Mock(return_value=b'%PDF-1.4 synthetic')
            commands=['/libetech-link '+code,'  /LIBETECH-LINK@libetech_bot '+code,'/libetech_link\n'+code,'/libetech-check LBRC014 '+'a'*40,
                      '/libetech-access-approve '+code,'/libetech','/duyet','/duyet@libetech_bot','/Duyet '+code]
            with patch.object(bridge,'call_backend',backend),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                bridge.LOG.debug('probe')
                for text in commands:
                    self.assertIsNone(take(tg_event(text)),text)
                    self.assertIsNone(hook(event=tg_event(text,attachment={'mime_type':'application/pdf','file_size':18},download_attachment=download)))
                for text in ['','   \n\t',None,123]:
                    self.assertIsNone(take(tg_event(text)),text)
                    self.assertIsNone(hook(event=tg_event(text)))
            backend.assert_not_called();download.assert_not_called()
            self.assertFalse((home/'runtime/libetech-ai-os/intake-spool.jsonl').exists())
            for record in logs.output:self.assertNotIn(code,record)
            # A file without a caption is still a message; text that only looks like our commands is not ours.
            self.assertEqual(take(tg_event('',attachment={'mime_type':'application/pdf'}))['text'],'')
            for text in ['/duyetlai','/libetechx','xem /libetech-link giúp','/start']:
                self.assertIsNotNone(take(tg_event(text)),text)

    def test_hook_work_is_bounded_per_call(self):
        self.assertEqual((bridge.HOOK_TIMEOUT,bridge.HOOK_REPLAYS),(2,5))
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            spool=bridge.Spool(home)
            for number in range(100,120):spool.put(fitted(number))
            calls=[];per_hook=[]
            def live(_home,payload,**kwargs):
                calls.append((kwargs['timeout'],payload['context']['messageId'],payload['spooled']));return dict(ACK)
            with patch.object(bridge,'call_backend',side_effect=live):
                for number in range(200,205):
                    count=len(calls)
                    self.assertIsNone(hook(event=tg_event(source=dict(message_id=str(number)))))
                    per_hook.append(len(calls)-count)
            # A 20-line spool: five replays per message, the new one queued behind them, until it is empty.
            self.assertEqual(per_hook,[5,5,5,5,5])
            self.assertTrue(all(count<=6 for count in per_hook))
            self.assertEqual({timeout for timeout,_,_ in calls},{2})
            self.assertEqual([number for _,number,_ in calls],[str(n) for n in range(100,120)]+[str(n) for n in range(200,205)])
            self.assertEqual([spooled for _,number,spooled in calls if number=='204'],[False])
            self.assertEqual(spool.pending(),0)
            # Through the real signed call: a hook POST waits 2 s, any other call keeps 5 s.
            class Recorder(FakeOpener):
                def open(self,request,timeout):
                    self.requests.append(timeout);return FakeResponse(b'{"data":{"persisted":true},"error":null}')
            opener=Recorder()
            with patch.object(bridge.urllib.request,'build_opener',return_value=opener):
                self.assertIsNone(hook(event=tg_event(source=dict(message_id='300'))))
                bridge.call_backend(home,{'limit':1},path=bridge.PULL_PATH,key_file='intake.json')
            self.assertEqual(opener.requests,[2,5])

    def test_a_busy_spool_lock_is_given_up_quickly_and_the_message_is_dead_lettered_with_spool_busy(self):
        self.assertEqual(bridge.SPOOL_LOCK_SECONDS,1.0)
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            spool=bridge.Spool(home)
            descriptor=os.open(home/'runtime/libetech-ai-os/intake-spool.lock',os.O_RDWR|os.O_CREAT,0o600)
            try:
                fcntl.flock(descriptor,fcntl.LOCK_EX)
                started=time.monotonic()
                with self.assertRaisesRegex(ValueError,'^SPOOL_BUSY$'):spool.put(fitted(95))
                self.assertLess(time.monotonic()-started,2)
                with patch.object(bridge,'call_backend',side_effect=urllib.error.URLError('down')),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                    started=time.monotonic()
                    self.assertIsNone(hook(event=tg_event('tin khi khoá bận',source=dict(message_id='96'))))
                    elapsed=time.monotonic()-started
                self.assertTrue(0.5<elapsed<2,elapsed)
                self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_DEAD_LETTER SPOOL_BUSY'])
                # Written while the lock is still held: the dead-letter append never takes the spool lock.
                (dead,)=dead_lines(home)
                self.assertEqual((dead['reason'],dead['attempts'],dead['event']['context']['messageId'],dead['event']['text']),('SPOOL_BUSY',0,'96','tin khi khoá bận'))
                self.assertEqual(stat.S_IMODE((home/'runtime/libetech-ai-os/intake-dead.jsonl').stat().st_mode),0o600)
            finally:
                os.close(descriptor)
            # Nothing was lost; the lock is usable again once released.
            self.assertEqual(spool.pending(),0)
            spool.put(fitted(97))
            self.assertEqual(spool.pending(),1)

    def test_a_busy_lock_while_the_drain_commits_does_not_lose_the_new_message(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            spool.put(fitted(530));spool.put(fitted(531))
            posted=[]
            def live(_home,payload,**kwargs):
                posted.append((payload['context']['messageId'],payload['spooled']));return dict(ACK)
            descriptor=os.open(home/'runtime/libetech-ai-os/intake-spool.lock',os.O_RDWR|os.O_CREAT,0o600)
            try:
                fcntl.flock(descriptor,fcntl.LOCK_EX)
                with patch.object(bridge,'call_backend',side_effect=live),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                    # The backlog was all sent, so the new message is posted live after it, in order.
                    self.assertEqual(bridge.submit_event(home,fitted(532),spool),{'ok':True,'data':ACK})
                self.assertEqual(posted,[('530',True),('531',True),('532',False)])
                self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake spool: SPOOL_BUSY'])
                # The sent lines stay (the commit could not run); replay is keyed, so sending them again is harmless.
                self.assertEqual([line['event']['context']['messageId'] for line in spool_lines(home)],['530','531'])
            finally:
                os.close(descriptor)
            # A backlog longer than the replay bound: the new message cannot go first, nor into the spool -> dead-letter.
            for number in range(533,540):spool.put(fitted(number))
            posted.clear()
            descriptor=os.open(home/'runtime/libetech-ai-os/intake-spool.lock',os.O_RDWR|os.O_CREAT,0o600)
            try:
                fcntl.flock(descriptor,fcntl.LOCK_EX)
                with patch.object(bridge,'call_backend',side_effect=live),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                    self.assertEqual(bridge.submit_event(home,fitted(540),spool,replays=5),{'ok':False,'deadLettered':True,'reason':'SPOOL_BUSY'})
                self.assertEqual([number for number,_ in posted],['530','531','533','534','535'])
                self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake spool: SPOOL_BUSY',
                                              f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_DEAD_LETTER SPOOL_BUSY'])
            finally:
                os.close(descriptor)
            self.assertEqual([(line['reason'],line['event']['context']['messageId']) for line in dead_lines(home)],[('SPOOL_BUSY','540')])
            self.assertEqual(len(spool_lines(home)),9)

    def test_a_failed_dead_letter_append_logs_intake_lost_and_never_raises_into_the_gateway(self):
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            runtime=home/'runtime/libetech-ai-os'
            line=json.dumps({'firstSpooledAt':bridge._now(),'attempts':0,'event':fitted(549)},ensure_ascii=False)
            (runtime/'intake-spool.jsonl').write_text((line+'\n')*1000);os.chmod(runtime/'intake-spool.jsonl',0o600)
            # (1) a short write counts as failure: one os.write call, not a loop that completes it.
            real_write=os.write;writes=[]
            def short(fd,data):
                writes.append(len(data));return real_write(fd,bytes(data)[:len(data)//2])
            with patch.object(bridge,'call_backend',side_effect=urllib.error.URLError('down')),patch.object(bridge.os,'write',side_effect=short),\
                 self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertIsNone(hook(event=tg_event(source=dict(message_id='550'))))
            self.assertEqual(len(writes),1)
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_LOST SPOOL_FULL'])
            # (2) a dead-letter file others can read is refused: INTAKE_LOST, and still no exception.
            (runtime/'intake-dead.jsonl').write_text('');os.chmod(runtime/'intake-dead.jsonl',0o644)
            with patch.object(bridge,'call_backend',side_effect=urllib.error.URLError('down')),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertIsNone(hook(event=tg_event(source=dict(message_id='551'))))
                self.assertEqual(bridge.submit_event(home,fitted(552),bridge.Spool(home)),{'ok':False,'lost':True,'reason':'SPOOL_FULL'})
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_LOST SPOOL_FULL']*2)
            self.assertEqual((runtime/'intake-dead.jsonl').read_text(),'')

    # ---- Codex fix round 3, fix round 1 (rulings R3-6, R3-7, R3-8, M4) ----
    def test_a_redirect_is_a_channel_condition_the_drain_keeps_every_line_and_the_live_message_is_spooled(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            # live, empty spool: spooled uncounted, its fixed code logged, nothing dead-lettered
            with patch.object(bridge,'call_backend',side_effect=ValueError('BRIDGE_REDIRECT_DENIED')),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(bridge.submit_event(home,fitted(600),spool),{'ok':False,'spooled':True})
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: BRIDGE_REDIRECT_DENIED'])
            spool.put(fitted(601));spool.put(fitted(602))
            # drain: one request, every line kept in order, nothing counted
            refused=Mock(side_effect=ValueError('BRIDGE_REDIRECT_DENIED'))
            with self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(spool.drain(refused),0)
            self.assertEqual(refused.call_count,1)
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake spool: BRIDGE_REDIRECT_DENIED'])
            # through submit_event with the backlog: still one request; the new message waits behind it
            with patch.object(bridge,'call_backend',side_effect=ValueError('BRIDGE_REDIRECT_DENIED')) as backend,self.assertLogs(bridge.LOG.name,level='DEBUG'):
                self.assertEqual(bridge.submit_event(home,fitted(603),spool),{'ok':False,'spooled':True})
            self.assertEqual(backend.call_count,1)
            self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],
                             [('600',0),('601',0),('602',0),('603',0)])
            self.assertEqual(dead_lines(home),[])

    def test_a_local_configuration_error_is_a_channel_condition_it_never_ages_the_backlog(self):
        # R3-9: raised in call_backend from the home and the fixed intake route only, never from the message.
        for code in ('PROFILE_SCOPE_MISMATCH','BRIDGE_ROUTE_DENIED'):
            with self.subTest(code=code),profile_home() as home:
                spool=bridge.Spool(home)
                with patch.object(bridge,'call_backend',side_effect=ValueError(code)),patch.object(bridge.LOG,'warning') as warn:
                    self.assertEqual(bridge.submit_event(home,fitted(660),spool),{'ok':False,'spooled':True})
                # spooled uncounted: the live answer does not start the five-attempt clock
                self.assertEqual([line['attempts'] for line in spool_lines(home)],[0])
                self.assertEqual([call.args for call in warn.call_args_list],[('libetech intake: %s',code)])
                spool.put(fitted(661));spool.put(fitted(662))
                for _ in range(bridge.SPOOL_MAX_ATTEMPTS+1):
                    refused=Mock(side_effect=ValueError(code))
                    with patch.object(bridge.LOG,'warning') as warn:
                        self.assertEqual(spool.drain(refused),0)
                    self.assertEqual(refused.call_count,1)
                    self.assertEqual([line['attempts'] for line in spool_lines(home)],[0,0,0])
                    self.assertEqual([call.args for call in warn.call_args_list],[('libetech intake spool: %s',code)])
                with patch.object(bridge,'call_backend',side_effect=ValueError(code)) as backend,self.assertLogs(bridge.LOG.name,level='DEBUG'):
                    self.assertEqual(bridge.submit_event(home,fitted(663),spool),{'ok':False,'spooled':True})
                self.assertEqual(backend.call_count,1)
                self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],
                                 [('660',0),('661',0),('662',0),('663',0)])
                self.assertEqual(dead_lines(home),[])

    def test_an_unexpected_local_exception_is_counted_stops_the_drain_and_is_dead_lettered_only_after_the_fifth(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            spool.put(fitted(610));spool.put(fitted(611));spool.put(fitted(612))
            for attempt in range(1,bridge.SPOOL_MAX_ATTEMPTS):
                fault=Mock(side_effect=RuntimeError('local fault'))
                self.assertEqual(spool.drain(fault),0)
                self.assertEqual(fault.call_count,1)
                self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],
                                 [('610',attempt),('611',0),('612',0)])
                self.assertEqual(dead_lines(home),[])
            # the fifth: the head leaves for the dead-letter file and the next line is tried (and counted) in turn
            fault=Mock(side_effect=RuntimeError('local fault'))
            with self.assertLogs(bridge.LOG.name,level='DEBUG'):
                self.assertEqual(spool.drain(fault),0)
            self.assertEqual(fault.call_count,2)
            self.assertEqual([(line['reason'],line['event']['context']['messageId']) for line in dead_lines(home)],[('INTAKE_RETRY_LIMIT','610')])
            self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],[('611',1),('612',0)])
        with profile_home() as home:
            spool=bridge.Spool(home)
            with patch.object(bridge,'call_backend',side_effect=RuntimeError('local fault')),patch.object(bridge.LOG,'warning'):
                self.assertEqual(bridge.submit_event(home,fitted(613),spool),{'ok':False,'spooled':True})
            self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],[('613',1)])
            self.assertEqual(dead_lines(home),[])

    def test_the_dead_letter_cap_on_the_live_path_writes_nothing_and_logs_intake_lost_dead_full(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            dead=home/'runtime/libetech-ai-os/intake-dead.jsonl'
            dead.write_text('x'*1900+'\n');os.chmod(dead,0o600)
            size=dead.stat().st_size
            with patch.object(bridge,'DEAD_LIMIT_BYTES',2000,create=True),patch.object(bridge,'call_backend',side_effect=bridge.BackendError('SCOPE_DENIED',403)),\
                 self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(bridge.submit_event(home,fitted(620),spool),{'ok':False,'lost':True,'reason':'DEAD_FULL'})
            self.assertEqual(dead.stat().st_size,size)
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_LOST DEAD_FULL'])
            # under the cap the same message is written as before
            with patch.object(bridge,'call_backend',side_effect=bridge.BackendError('SCOPE_DENIED',403)),patch.object(bridge.LOG,'warning'):
                self.assertEqual(bridge.submit_event(home,fitted(621),spool),{'ok':False,'deadLettered':True,'reason':'SCOPE_DENIED'})
            self.assertGreater(dead.stat().st_size,size)
        self.assertEqual(bridge.DEAD_LIMIT_BYTES,64*1024*1024)

    def test_the_dead_letter_cap_in_the_drain_keeps_the_line_in_the_spool_and_stops(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            runtime=home/'runtime/libetech-ai-os'
            dead=runtime/'intake-dead.jsonl'
            dead.write_text('x'*1900+'\n');os.chmod(dead,0o600)
            size=dead.stat().st_size
            spool.put(fitted(630));spool.put(fitted(631));spool.put(fitted(632))
            before=(runtime/'intake-spool.jsonl').read_text()
            sent=[]
            def answer(payload):
                if payload['context']['messageId']=='630':raise bridge.BackendError('SCOPE_DENIED',403)
                sent.append(payload['context']['messageId'])
            with patch.object(bridge,'DEAD_LIMIT_BYTES',2000,create=True),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertEqual(spool.drain(answer),0)
            self.assertEqual(sent,[])
            self.assertEqual((runtime/'intake-spool.jsonl').read_text(),before)
            self.assertEqual(dead.stat().st_size,size)
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_DEAD_FULL'])
            self.assertTrue(spool.blocked)
            # the commit itself re-checks under the lock (another writer may have filled the file meanwhile)
            path,lock,dead_path=spool._paths()
            consumed=(runtime/'intake-spool.jsonl').read_text().split('\n')[:1]
            with patch.object(bridge,'DEAD_LIMIT_BYTES',2000,create=True),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertFalse(bridge.Spool._commit(path,lock,dead_path,consumed,[],[json.dumps({'reason':'X','pad':'y'*200})]))
            self.assertEqual((runtime/'intake-spool.jsonl').read_text(),before)
            self.assertEqual(dead.stat().st_size,size)
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_DEAD_FULL'])

    def test_a_hook_build_failure_dead_letters_a_pointer_only_record_without_text_or_file_name(self):
        secret='ZEBRA-HOOK-4410 nội dung riêng'
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            event=tg_event(secret,source=dict(message_id='640',thread_id='7'),attachment={'mime_type':'application/zip','file_name':'bi-mat-4410.zip'})
            with patch.object(bridge,'fit_event',side_effect=RuntimeError(secret)),patch.object(bridge,'call_backend') as backend,\
                 self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertIsNone(hook(event=event))
            backend.assert_not_called()
            (dead,)=dead_lines(home)
            self.assertEqual((dead['reason'],dead['attempts']),('INTAKE_BUILD_FAILED',0))
            self.assertEqual(dead['event'],{'pointerOnly':True,'chatId':GROUP,'messageId':'640','topicId':'7','errorType':'RuntimeError'})
            raw=(home/'runtime/libetech-ai-os/intake-dead.jsonl').read_text()
            for hidden in ('ZEBRA-HOOK-4410','bi-mat-4410',SENDER):self.assertNotIn(hidden,raw)
            self.assertIn(f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_DEAD_LETTER INTAKE_BUILD_FAILED',logs.output)
            for record in logs.output:self.assertNotIn('ZEBRA-HOOK-4410',record)
            # if the bury fails too: INTAKE_LOST, never an exception into the gateway
            os.chmod(home/'runtime/libetech-ai-os/intake-dead.jsonl',0o644)
            with patch.object(bridge,'fit_event',side_effect=RuntimeError(secret)),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertIsNone(hook(event=tg_event(secret,source=dict(message_id='641'))))
            self.assertIn(f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_LOST INTAKE_BUILD_FAILED',logs.output)
            # a chat outside the allowlist never reaches a dead-letter record either
            os.chmod(home/'runtime/libetech-ai-os/intake-dead.jsonl',0o600)
            with patch.object(bridge,'fit_event',side_effect=RuntimeError(secret)):
                self.assertIsNone(hook(event=tg_event(secret,source=dict(message_id='642',chat_id='-1000000000999'))))
            self.assertEqual(len(dead_lines(home)),1)

    def test_drain_marks_itself_blocked_before_it_reads_the_spool(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            spool.put(fitted(650))
            self.assertEqual(spool.drain(lambda payload:None),1)
            self.assertFalse(spool.blocked)
            spool.put(fitted(651))
            os.chmod(home/'runtime/libetech-ai-os/intake-spool.jsonl',0o644)
            with self.assertRaisesRegex(ValueError,'^RUNTIME_FILE_PERMISSIONS$'):spool.drain(lambda payload:None)
            self.assertTrue(spool.blocked)

    def test_an_existing_attachment_folder_must_be_owner_only_and_a_racing_create_is_fine(self):
        data=b'%PDF-1.4 synthetic test file'
        raw={'mime_type':'application/pdf','file_size':len(data)}
        with profile_home() as home:
            folder=home/'runtime/libetech-ai-os/attachments'
            folder.mkdir(mode=0o700);os.chmod(folder,0o755)
            self.assertEqual(bridge.store_attachment(home,raw,lambda:data)['reasonCode'],'STORE_UNAVAILABLE')
            self.assertEqual(list(folder.iterdir()),[])
            os.chmod(folder,0o700)
            self.assertEqual(bridge.store_attachment(home,raw,lambda:data)['state'],'stored')
        with profile_home() as home:
            # Another hook creates the folder between our look and our mkdir: still stored, not STORE_UNAVAILABLE.
            folder=home/'runtime/libetech-ai-os/attachments'
            real=os.mkdir
            def racing(path,mode=0o777,*args,**kwargs):
                if Path(path)==folder and not folder.exists():real(path,0o700)
                return real(path,mode,*args,**kwargs)
            with patch('os.mkdir',racing):
                self.assertEqual(bridge.store_attachment(home,raw,lambda:data)['state'],'stored')
        with profile_home() as home:
            (home/'runtime/libetech-ai-os/attachments').write_text('not a folder')
            self.assertEqual(bridge.store_attachment(home,raw,lambda:data)['reasonCode'],'STORE_UNAVAILABLE')

class ReceiptAnswerTests(unittest.TestCase):
    """Codex P1: a 2xx receipt answer closes receipts only when its counts account for every receipt of the batch."""
    def drain(self,home,journal,answer,deliveries=()):
        backend=FakeBackend([{'deliveries':list(deliveries),'reconcile':[]}],report=answer)
        with patch.object(bridge,'call_backend',side_effect=backend):
            summary=bridge.drain_outbox(home,lambda *args:601,journal)
        return summary,backend

    def closed(self,home):
        return [(line['outboxId'],line['state'],line.get('code')) for line in journal_lines(home) if line['state'] in ('reported','rejected')]

    def assert_invalid_and_pending(self,answer,deliveries):
        with profile_home(chats=[GROUP]) as home:
            journal=bridge.SendJournal(home)
            summary,backend=self.drain(home,journal,answer,deliveries)
            self.assertEqual(len(backend.reports),1)
            self.assertFalse(summary['ok']);self.assertEqual(summary['error'],'RECEIPT_RESPONSE_INVALID')
            self.assertEqual((summary['reported'],summary['rejected'],summary['pending']),(0,0,len(deliveries)))
            self.assertEqual(self.closed(home),[])
            # the next pass resubmits the same receipts and closes them once the answer adds up
            summary,backend=self.drain(home,journal,lambda receipts:{'accepted':len(receipts),'replayed':0,'rejected':[]})
            self.assertEqual([r['outboxId'] for r in backend.reports[0]],[d['outboxId'] for d in deliveries])
            self.assertTrue(summary['ok']);self.assertEqual((summary['reported'],summary['pending']),(len(deliveries),0))

    def test_an_answer_that_accepts_nothing_closes_nothing(self):
        self.assert_invalid_and_pending(lambda receipts:{'accepted':0,'replayed':0,'rejected':[]},[delivery(OUTBOX_A,LEASE_A)])

    def test_a_refusal_naming_a_receipt_outside_the_batch_is_invalid(self):
        outside={'outboxId':OUTBOX_C,'attemptNo':1,'code':'LEASE_INVALID'}
        self.assert_invalid_and_pending(lambda receipts:{'accepted':0,'replayed':0,'rejected':[outside]},[delivery(OUTBOX_A,LEASE_A)])
        wrong_attempt={'outboxId':OUTBOX_A,'attemptNo':2,'code':'LEASE_INVALID'}
        self.assert_invalid_and_pending(lambda receipts:{'accepted':0,'replayed':0,'rejected':[wrong_attempt]},[delivery(OUTBOX_A,LEASE_A)])

    def test_the_same_refusal_twice_does_not_stand_for_two_receipts(self):
        twice={'outboxId':OUTBOX_A,'attemptNo':1,'code':'LEASE_INVALID'}
        self.assert_invalid_and_pending(lambda receipts:{'accepted':0,'replayed':0,'rejected':[twice,twice]},
                                        [delivery(OUTBOX_A,LEASE_A),delivery(OUTBOX_B,LEASE_B)])

    def test_counts_must_be_non_negative_integers_and_add_up(self):
        for accepted,replayed in ((True,0),(0,True),(-1,2),('1',0),(1.0,0),(None,1),(2,0),(1,1)):
            with self.subTest(accepted=accepted,replayed=replayed):
                self.assert_invalid_and_pending(lambda receipts,a=accepted,r=replayed:{'accepted':a,'replayed':r,'rejected':[]},[delivery(OUTBOX_A,LEASE_A)])
        self.assert_invalid_and_pending(lambda receipts:{'replayed':0,'rejected':[]},[delivery(OUTBOX_A,LEASE_A)])

    def test_counts_that_add_up_close_the_batch_as_before(self):
        with profile_home(chats=[GROUP]) as home:
            journal=bridge.SendJournal(home)
            summary,_=self.drain(home,journal,lambda receipts:{'accepted':0,'replayed':1,'rejected':[]},[delivery(OUTBOX_A,LEASE_A)])
            self.assertTrue(summary['ok']);self.assertEqual((summary['reported'],summary['rejected'],summary['pending']),(1,0,0))
            self.assertEqual(self.closed(home),[(OUTBOX_A,'reported',None)])
        with profile_home(chats=[GROUP]) as home:
            journal=bridge.SendJournal(home)
            refuse_b=lambda receipts:{'accepted':1,'replayed':0,'rejected':[{'outboxId':OUTBOX_B,'attemptNo':1,'code':'RECEIPT_CONFLICT'}]}
            summary,_=self.drain(home,journal,refuse_b,[delivery(OUTBOX_A,LEASE_A),delivery(OUTBOX_B,LEASE_B)])
            self.assertTrue(summary['ok']);self.assertEqual((summary['reported'],summary['rejected'],summary['pending']),(1,1,0))
            self.assertEqual(self.closed(home),[(OUTBOX_A,'reported',None),(OUTBOX_B,'rejected','RECEIPT_CONFLICT')])

# ---- Codex round 2 P1: on the intake route only the server's IntakeAck counts as stored. ----
# The server's answer to a stored event (src/server/intake.ts IntakeAck), as success() wraps it.
STORED=encoded({'data':{'sourceEventId':SOURCE_EVENT,'revisionNo':1,'candidateRef':'IN-0A1B2C3D','replayed':False,'persisted':True,'receipt':'queued'},
                'error':None,'meta':{'requestId':'30000000-0000-4000-8000-0000000000aa'}})
# 2xx answers that do not say the event was stored: from a proxy, a wrong route, or a backend fault.
NOT_STORED=[(200,b'{"data":null,"error":null}'),(200,b'{}'),(200,b'<html>ok</html>'),(204,b''),(202,b'{"data":null}'),
            (200,encoded({'data':{'persisted':False,'sourceEventId':SOURCE_EVENT},'error':None})),
            (200,encoded({'data':{'sourceEventId':SOURCE_EVENT},'error':None})),
            (200,encoded({'data':{'persisted':True},'error':None})),
            (200,encoded({'data':{'persisted':True,'sourceEventId':''},'error':None})),
            (200,encoded({'data':{'persisted':'true','sourceEventId':SOURCE_EVENT},'error':None})),
            (200,encoded({'data':{'persisted':True,'sourceEventId':7},'error':None})),
            (200,b'"persisted"'),(200,b'[]'),(200,encoded({'data':['persisted'],'error':None})),
            (200,b'{"data":null,"error":{"code":"SCOPE_DENIED","message":"x"}}'),(200,b' '*65537)]

class AnswerOpener(FakeOpener):
    """Answers each signed POST with the (status, body) given for its route; any other route is a test error."""
    def __init__(self,answers):
        super().__init__();self.answers=answers
    def open(self,request,timeout):
        self.requests.append(request)
        status,body=self.answers[request.full_url.removeprefix(bridge.ORIGIN)]
        response=FakeResponse(body);response.status=status
        return response

def intake_answer(status,body):
    return patch.object(bridge.urllib.request,'build_opener',return_value=AnswerOpener({bridge.INTAKE_PATH:(status,body)}))

class IntakeAnswerTests(unittest.TestCase):
    def test_a_2xx_that_does_not_confirm_storage_spools_the_new_message_with_one_answer_counted(self):
        text='Tin riêng tư cần lưu'
        for number,(status,body) in enumerate(NOT_STORED,start=400):
            with self.subTest(status=status,body=body),profile_home() as home:
                spool=bridge.Spool(home)
                with intake_answer(status,body),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                    result=bridge.submit_event(home,fitted(number,text),spool)
                self.assertEqual(result,{'ok':False,'spooled':True})
                self.assertEqual([(line['event']['context']['messageId'],line['attempts'],line['event']['spooled']) for line in spool_lines(home)],
                                 [(str(number),1,False)])
                self.assertEqual(dead_lines(home),[])
                # only the fixed code: no text, chat, sender or answer body
                self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_RESPONSE_INVALID'])

    def test_through_the_hook_the_message_is_spooled_and_only_codes_are_logged(self):
        text='Nhờ Người mẫu Ba xem lỗi'
        with profile_home(**HOOK_ON) as home:
            hook=hook_of(home)
            with intake_answer(200,b'{"data":null,"error":null}'),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                self.assertIsNone(hook(event=tg_event(text,source=dict(message_id='450'))))
            self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],[('450',1)])
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_RESPONSE_INVALID',
                                          f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_SPOOLED'])
            for record in logs.output:
                for hidden in (text,GROUP,SENDER):self.assertNotIn(hidden,record)

    def test_the_drain_counts_a_2xx_without_a_stored_ack_and_dead_letters_the_head_at_the_limit(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            spool.put(fitted(460,'tin A'))
            with intake_answer(200,b'{"data":null,"error":null}'),self.assertLogs(bridge.LOG.name,level='DEBUG') as logs:
                for answers in range(1,bridge.SPOOL_MAX_ATTEMPTS):
                    self.assertEqual(bridge.submit_event(home,fitted(460+answers),spool,replays=1),{'ok':False,'spooled':True})
                    # the head stays first with one more answer counted; the new message waits behind it, uncounted
                    lines=spool_lines(home)
                    self.assertEqual((lines[0]['event']['context']['messageId'],lines[0]['attempts']),('460',answers))
                    self.assertEqual([line['attempts'] for line in lines[1:]],[0]*answers)
                self.assertEqual(dead_lines(home),[])
                # the SPOOL_MAX_ATTEMPTS-th such answer moves it to the dead-letter file; the next line becomes the head
                self.assertEqual(bridge.submit_event(home,fitted(470),spool,replays=1),{'ok':False,'spooled':True})
            (dead,)=dead_lines(home)
            self.assertEqual((dead['reason'],dead['attempts'],dead['event']['context']['messageId']),('INTAKE_RETRY_LIMIT',bridge.SPOOL_MAX_ATTEMPTS,'460'))
            self.assertEqual([(line['event']['context']['messageId'],line['attempts']) for line in spool_lines(home)],
                             [('461',0),('462',0),('463',0),('464',0),('470',0)])
            self.assertEqual(logs.output,[f'WARNING:{bridge.LOG.name}:libetech intake: INTAKE_RESPONSE_INVALID']*bridge.SPOOL_MAX_ATTEMPTS
                             +[f'WARNING:{bridge.LOG.name}:libetech intake spool: INTAKE_DEAD_LETTER INTAKE_RETRY_LIMIT'])
            for record in logs.output:self.assertNotIn('tin A',record)

    def test_a_valid_ack_is_still_ok_and_nothing_is_spooled(self):
        with profile_home() as home:
            spool=bridge.Spool(home)
            spool.put(fitted(480))
            with intake_answer(200,STORED),self.assertNoLogs(bridge.LOG.name,level='DEBUG'):
                result=bridge.submit_event(home,fitted(481),spool)
            self.assertEqual(result,{'ok':True,'data':json.loads(STORED)['data']})
            self.assertEqual((spool_lines(home),dead_lines(home)),([],[]))
            # a non-2xx answer keeps its class: 503 spooled and counted, 403 dead-lettered with its code
            with intake_answer(503,b'{"data":null,"error":{"code":"INTAKE_UNCONFIGURED","message":"x"}}'),self.assertNoLogs(bridge.LOG.name,level='DEBUG'):
                self.assertEqual(bridge.submit_event(home,fitted(482),spool),{'ok':False,'spooled':True})
            self.assertEqual([line['attempts'] for line in spool_lines(home)],[1])
            spool_path=home/'runtime/libetech-ai-os/intake-spool.jsonl';spool_path.unlink()
            with intake_answer(403,b'{"data":null,"error":{"code":"SCOPE_DENIED","message":"x"}}'):
                self.assertEqual(bridge.submit_event(home,fitted(483),spool),{'ok':False,'deadLettered':True,'reason':'SCOPE_DENIED'})
            self.assertEqual(spool_lines(home),[])
            self.assertEqual([(line['reason'],line['event']['context']['messageId']) for line in dead_lines(home)],[('SCOPE_DENIED','483')])

    def test_read_and_outbox_paths_answer_these_2xx_bodies_as_before_and_never_classify_them(self):
        # The intake check lives in submit_event's post; call_backend and the read, pull and receipt paths are unchanged.
        empty_pull=encoded({'data':{'deliveries':[],'reconcile':[]},'error':None})
        cases=[(b'{"data":null,"error":null}',json.dumps({'ok':True,'data':None,'bridgeVersion':bridge.VERSION}),'OUTBOX_RESPONSE_INVALID','RECEIPT_RESPONSE_INVALID'),
               (b'{}','BRIDGE_UNAVAILABLE','BRIDGE_UNAVAILABLE','BRIDGE_UNAVAILABLE'),
               (b'<html>ok</html>','BRIDGE_UNAVAILABLE','BRIDGE_UNAVAILABLE','BRIDGE_UNAVAILABLE')]
        for body,read_answer,pull_error,receipt_error in cases:
            with self.subTest(body=body),profile_home(chats=[GROUP]) as home,patch.object(bridge,'_failure_kind',wraps=bridge._failure_kind) as kind:
                registered,_=register_with(home)
                check=next(kwargs['handler'] for name,kwargs in registered if name=='libetech-check')
                with patch.object(bridge.urllib.request,'build_opener',return_value=AnswerOpener({'/api/bridge':(200,body)})):
                    self.assertEqual(check('LBRC014 '+'a'*40,source=SimpleNamespace(**DM)),read_answer if read_answer.startswith('{') else bridge.reply_for(read_answer))
                send=Mock(return_value=601)
                with patch.object(bridge.urllib.request,'build_opener',return_value=AnswerOpener({bridge.PULL_PATH:(200,body)})):
                    summary=bridge.drain_outbox(home,send,bridge.SendJournal(home))
                self.assertEqual((summary['ok'],summary['error'],summary['pending']),(False,pull_error,0))
                send.assert_not_called()
                journal=bridge.SendJournal(home)
                journal.sending(OUTBOX_A,1,LEASE_A)
                journal.queued({'outboxId':OUTBOX_A,'attemptNo':1,'leaseToken':LEASE_A,'phase':'send','outcome':'uncertain',
                                'errorCode':'SEND_TIMEOUT','reportedAt':'2026-11-14T01:00:00.000Z'})
                answers={bridge.RECEIPT_PATH:(200,body),bridge.PULL_PATH:(200,empty_pull)}
                with patch.object(bridge.urllib.request,'build_opener',return_value=AnswerOpener(answers)):
                    summary=bridge.drain_outbox(home,send,journal)
                self.assertEqual((summary['ok'],summary['error'],summary['reported'],summary['rejected'],summary['pending']),(False,receipt_error,0,0,1))
                kind.assert_not_called()

class DocumentApprovalCodeTests(unittest.TestCase):
    """Slice 3, OQ-31 (b): the current plugin does not know the doc_approve codes, so it refuses to show such a ballot and never votes on it."""

    def test_a_ballot_with_a_document_approval_code_is_never_asked_by_the_current_plugin(self):
        row=access_row(
            grants=[{'projectId':'50000000-0000-4000-8000-000000000001','role':'engineer','reportPermissions':['doc_approve:design']}],
            grant_details=[{'name':'Dự án mẫu A','role':'engineer','reportPermissions':['doc_approve:design']}],
            previous_grant_details=[{'name':'Dự án mẫu A','role':'viewer','reportPermissions':[]}])
        with self.assertRaisesRegex(ValueError,'^APPROVAL_SCOPE_UNAVAILABLE$'):bridge.approval_question(row)
        asked=[];requests=[]
        registered,_=register_with(Path('/tmp/hermes-probe'),ask_choice=lambda question,choices:(asked.append(question),'yes')[1])
        review=next(kwargs['handler'] for name,kwargs in registered if name=='duyet')
        with patch.object(bridge,'call_backend',side_effect=lambda _home,payload:(requests.append(payload),[row])[1]):
            self.assertEqual(review('',source=SimpleNamespace(**DM)),bridge.reply_for('APPROVAL_SCOPE_UNAVAILABLE'))
        self.assertEqual(asked,[])
        self.assertEqual([r['operation'] for r in requests],['account_approval_pending'])
        self.assertNotIn('account_approval_vote',[r['operation'] for r in requests])

if __name__=='__main__':unittest.main()

# ---- GIAO VIỆC 5 B: a pool chat (a shared group). Nothing of the message leaves the gateway but pointers and a keyed hash. ----
POOL='-10012345'
CANARY='canary-9e41b7'
KEY=b'k'*32
# the pool id is listed in poolChats ONLY: it is never also an intake chat (removing it from poolChats must stop everything)
POOL_ON=dict(hookEnabled=True,chats=[GROUP],poolChats=[POOL])

class PoolChatTests(unittest.TestCase):
    def pool_event(self,text=CANARY+' nội dung',**fields):
        return tg_event(text,source=dict(chat_id=POOL,message_id='77'),**fields)
    def take_pool(self,event,key=KEY):
        return bridge.intake_event(event,chats=frozenset([GROUP,POOL]),pool_chats=frozenset([POOL]),pool_key=key)
    def test_a_pool_message_that_calls_the_bot_carries_no_text_and_no_label_and_only_a_keyed_hash(self):
        body=self.take_pool(self.pool_event('/lam '+CANARY))
        self.assertEqual(body['text'],'')
        self.assertTrue(body['addressed'])
        self.assertNotIn('actorLabel',body);self.assertNotIn('attachment',body)
        self.assertNotIn(CANARY,json.dumps(body))
        # a message that does not call the bot is not taken at all
        self.assertIsNone(self.take_pool(self.pool_event()))
        # the ordinary group keeps its text and its rules
        self.assertEqual(bridge.intake_event(tg_event('Nhờ kiểm tra'),chats=frozenset([GROUP,POOL]),pool_chats=frozenset([POOL]),pool_key=KEY)['text'],'Nhờ kiểm tra')
    def test_the_pool_hash_is_keyed_follows_the_text_and_survives_fit_event(self):
        def sent(text,key=KEY):
            return bridge.fit_event(self.take_pool(self.pool_event('/lam '+text),key))['contentHash']
        a,b,c=sent('một'),sent('hai'),sent('một')
        self.assertEqual(a,c);self.assertNotEqual(a,b)
        self.assertNotEqual(a,hashlib.sha256(('/lam một').encode()).hexdigest())
        self.assertNotEqual(a,hashlib.sha256(b'').hexdigest())
        self.assertNotEqual(a,sent('một',b'z'*32))
        self.assertRegex(a,r'^[a-f0-9]{64}$')
    def test_the_hash_key_is_created_once_by_the_plugin_in_its_own_folder_and_never_sent(self):
        with profile_home(**POOL_ON) as home:
            key=bridge._pool_hash_key(home)
            self.assertEqual(len(key),32)
            path=home/'runtime/libetech-ai-os/pool-hash.key'
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            self.assertEqual(bridge._pool_hash_key(home),key)
            hook=hook_of(home);sent=[]
            with patch.object(bridge,'call_backend',lambda _h,event,**kw:(sent.append(event),dict(ACK))[1]):
                hook(event=self.pool_event('/lam '+CANARY,reply_to_is_own_message=True))
            self.assertEqual(len(sent),1)
            self.assertNotIn(key.hex(),json.dumps(sent));self.assertNotIn(CANARY,json.dumps(sent))
    def test_through_the_hook_a_pool_message_is_spooled_and_posted_without_text_file_name_or_download(self):
        for backend_up in (True,False):
            with profile_home(**POOL_ON) as home:
                hook=hook_of(home)
                download=Mock(return_value=b'%PDF-1.4 synthetic')
                sent=[]
                def backend(_home,event,**kw):
                    sent.append(event);return dict(ACK)
                attached=dict(attachment={'mime_type':'application/pdf','file_size':18,'file_name':CANARY+'.pdf'},download_attachment=download,
                              media_urls=None,reply_to_is_own_message=True)
                failing=Mock(side_effect=urllib.error.URLError('down'))
                with patch.object(bridge,'call_backend',backend if backend_up else failing):
                    self.assertIsNone(hook(event=self.pool_event(**attached)))
                    self.assertIsNone(hook(event=tg_event(CANARY,source=dict(chat_id=POOL,message_id='78'))))
                download.assert_not_called()
                self.assertFalse((home/'runtime/libetech-ai-os/attachments').exists())
                spooled=(home/'runtime/libetech-ai-os/intake-spool.jsonl')
                everything=json.dumps(sent)+(spooled.read_text() if spooled.exists() else '')
                self.assertNotIn(CANARY,everything)
                if backend_up:
                    self.assertEqual(len(sent),1);self.assertEqual(sent[0]['text'],'');self.assertNotIn('attachment',sent[0])
                else:
                    self.assertEqual(len(spool_lines(home)),1)
                dead=home/'runtime/libetech-ai-os/intake-dead.jsonl'
                self.assertNotIn(CANARY,dead.read_text() if dead.exists() else '')
    def test_removing_the_id_from_poolchats_stops_everything_it_never_becomes_a_text_chat(self):
        with profile_home(**POOL_ON) as home:
            hook=hook_of(home)
            backend=Mock(return_value=dict(ACK));download=Mock(return_value=b'%PDF-1.4 synthetic')
            event=lambda:self.pool_event('/lam '+CANARY,reply_to_is_own_message=True,attachment={'mime_type':'application/pdf','file_size':18,'file_name':CANARY+'.pdf'},download_attachment=download)
            with patch.object(bridge,'call_backend',backend):
                hook(event=event())
            self.assertEqual(backend.call_count,1)
            # switched off: the id leaves poolChats and is not in chats
            key=home/'runtime/libetech-ai-os/intake.json'
            key.write_text(json.dumps({'key':INTAKE_KEY,'hookEnabled':True,'chats':[GROUP]}));os.chmod(key,0o600)
            backend.reset_mock()
            with patch.object(bridge,'call_backend',backend):
                self.assertIsNone(hook(event=event()))
            backend.assert_not_called();download.assert_not_called()
            runtime=home/'runtime/libetech-ai-os'
            self.assertFalse((runtime/'attachments').exists())
            dead=runtime/'intake-dead.jsonl'
            self.assertNotIn(CANARY,dead.read_text() if dead.exists() else '')
            self.assertEqual(len(spool_lines(home)),0)
    def test_the_pool_receipt_template_takes_only_the_reference_and_the_time_and_unknown_or_overlapping_config_is_refused(self):
        text=bridge.render('intake.pool_received',{'ref':'IN-0A1B2C3D','observedAt':'2026-11-25T01:00:00.000Z','projectName':'Dự án bí mật','text':CANARY})
        self.assertEqual(text,'Đã nhận, mã IN-0A1B2C3D. Chưa gán dự án. Đây chưa phải việc đã tạo.')
        self.assertNotIn('Dự án bí mật',text);self.assertNotIn(CANARY,text)
        with self.assertRaisesRegex(ValueError,'TEMPLATE_PARAMS_INVALID'):bridge.render('intake.pool_received',{'ref':'not-a-ref'})
        # the id in both lists, a pool list that is not a list, a foreign key: refused
        for fields in (dict(hookEnabled=True,chats=[GROUP,POOL],poolChats=[POOL]),dict(hookEnabled=True,chats=[GROUP],poolChats='x'),dict(hookEnabled=True,chats=[GROUP],other=[1])):
            with profile_home(**fields) as home:
                with self.assertRaisesRegex(ValueError,'INTAKE_CONFIG_INVALID'):bridge._intake_config(home)
        with profile_home(**POOL_ON) as home:
            config=bridge._intake_config(home)
            self.assertEqual(config['poolChats'],frozenset([POOL]))
            self.assertEqual(config['chats'],frozenset([GROUP]))


class GatewayReceiptOwnerTests(unittest.TestCase):
    """Only the current user service's main process can advertise the live bridge."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.runtime = self.home / 'runtime/libetech-ai-os'
        self.runtime.mkdir(parents=True)
        self.target = self.runtime / 'plugin-runtime.json'
        home = patch.object(bridge, 'EXPECTED_HOME', self.home)
        home.start()
        self.addCleanup(home.stop)
        manager = patch.object(bridge.subprocess, 'run')
        self.show = manager.start()
        self.addCleanup(manager.stop)
        self.show.return_value = self.pid_result(os.getpid())

    @staticmethod
    def pid_result(pid):
        return SimpleNamespace(stdout=f'{pid}\n'.encode('ascii'))

    def snapshot(self):
        st = self.target.stat()
        return (self.target.read_bytes(), st.st_ino, st.st_mtime_ns, stat.S_IMODE(st.st_mode))

    def test_only_main_writes_with_bounded_manager_query_and_private_environment(self):
        with patch.dict(os.environ, {'UNRELATED_VALUE': 'synthetic'}):
            register_with(self.home)
        self.assertEqual(self.show.call_count, 2)
        for call in self.show.call_args_list:
            self.assertEqual(call.args[0], ['/usr/bin/systemctl', '--user', '--no-pager', 'show',
                                            'hermes-gateway.service', '--property=MainPID', '--value'])
            self.assertEqual(set(call.kwargs['env']), {'XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','LC_ALL'})
            self.assertEqual(call.kwargs['env']['XDG_RUNTIME_DIR'], f'/run/user/{os.getuid()}')
            self.assertTrue(call.kwargs['check'])
            self.assertLessEqual(call.kwargs['timeout'], 2)
        data, _, _, mode = self.snapshot()
        self.assertEqual(mode, 0o600)
        self.assertEqual(json.loads(data)['profiles'][0]['gatewayPid'], os.getpid())

    def test_cron_worker_before_gateway_does_not_create_receipt_or_lock(self):
        self.show.return_value = self.pid_result(os.getpid()+1)
        registered, _ = register_with(self.home)
        self.assertEqual(len(registered), 7)
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_worker_after_gateway_cannot_replace_or_flag_gateway(self):
        register_with(self.home)
        before = self.snapshot()
        self.show.return_value = self.pid_result(os.getpid()+1)
        register_with(self.home)
        with patch.object(bridge, '_detect_sibling_bridge_modules', return_value=[{}]):
            bridge._flag_sibling_duplicate_if_detected(self.home)
        self.assertEqual(before, self.snapshot())

    def test_authority_changes_while_waiting_for_lock(self):
        register_with(self.home)
        before = self.snapshot()
        for second in (self.pid_result(os.getpid()+1), self.pid_result(0),
                       bridge.subprocess.TimeoutExpired('systemctl', 1)):
            self.show.side_effect = [self.pid_result(os.getpid()), second]
            with self.assertLogs(bridge.LOG.name, level='WARNING') as logs:
                registered, _ = register_with(self.home)
            self.assertIn('GATEWAY_IDENTITY_UNVERIFIED', ' '.join(logs.output))
            self.assertEqual(len(registered), 7)
            self.assertEqual(self.snapshot(), before)

    def test_unavailable_or_ambiguous_owner_never_falls_back_to_last_receipt(self):
        register_with(self.home)
        before = self.snapshot()
        for failure in (FileNotFoundError(), PermissionError(), bridge.subprocess.TimeoutExpired('systemctl',1),
                        bridge.subprocess.CalledProcessError(1, 'systemctl'), b'', b'0\n', b'1\n',
                        b'2147483648\n', b'0008', b'-3', b'999\n999\n', b' \n', b'\xff',
                        f'{os.getpid()}\n\n'.encode(), f'MainPID={os.getpid()}'.encode()):
            with self.subTest(failure=failure):
                self.show.side_effect = failure if isinstance(failure, Exception) else None
                self.show.return_value = SimpleNamespace(stdout=failure)
                with self.assertLogs(bridge.LOG.name, level='WARNING'):
                    registered, _ = register_with(self.home)
                self.assertEqual(len(registered), 7)
                self.assertEqual(self.snapshot(), before)

    def test_pid_reuse_discards_only_previous_generation(self):
        with patch.object(bridge, '_process_start_time', return_value=100):
            bridge._record_plugin_runtime_receipt(self.home,version='0.3.2',loaded_path='/old')
        with patch.object(bridge, '_process_start_time', return_value=200):
            register_with(self.home)
        rows = json.loads(self.target.read_text())['profiles']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['gatewayStartTime'], 200)
        self.assertFalse(rows[0]['duplicateDetected'])

    def test_other_profile_never_attempts_to_read_manager(self):
        register_with(self.home / 'other')
        self.show.assert_not_called()
        self.assertFalse(self.target.exists())


class V3TelemetryReceiptTests(unittest.TestCase):
    def test_n2_version_is_038_in_manifest_and_module(self):
        self.assertEqual(bridge.VERSION,'0.3.8')
        manifest=(Path(__file__).parents[1]/'bot-plugin/plugin.yaml').read_text(encoding='utf-8')
        self.assertRegex(manifest,r'(?m)^name:\s*libetech-ai-os-bridge\s*$')
        self.assertRegex(manifest,r'(?m)^version:\s*"0\.3\.8"\s*$')

    def test_n2_register_writes_0600_pid_bound_runtime_receipt_and_probe_is_side_effect_free(self):
        with tempfile.TemporaryDirectory() as probe_dir:
            probe_home=Path(probe_dir).resolve()
            registered,_=register_with(probe_home)
            self.assertEqual(len(registered),7)
            self.assertEqual(list(probe_home.iterdir()),[])

        with profile_home() as home:
            registered,_=register_with(home)
            self.assertEqual(len(registered),7)
            receipt_path=home/'runtime/libetech-ai-os/plugin-runtime.json'
            self.assertTrue(receipt_path.is_file())
            self.assertEqual(stat.S_IMODE(receipt_path.stat().st_mode),0o600)
            data=json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertEqual(set(data.keys()),{'observedAt','profiles'})
            self.assertRegex(data['observedAt'],ISO)
            self.assertEqual(len(data['profiles']),1)
            entry=data['profiles'][0]
            self.assertEqual(entry['profile'],'libetech')
            self.assertEqual(entry['pluginName'],'libetech-ai-os-bridge')
            self.assertEqual(entry['loadedVersion'],'0.3.8')
            self.assertEqual(entry['loadedPath'],str((Path(__file__).parents[1]/'bot-plugin').resolve()))
            self.assertEqual(entry['verificationMethod'],'runtime_receipt')
            self.assertFalse(entry['duplicateDetected'])
            self.assertEqual(entry['gatewayPid'],os.getpid())
            self.assertRegex(entry['observedAt'],ISO)
            if 'gatewayStartTime' in entry:
                self.assertIsInstance(entry['gatewayStartTime'],int)
                self.assertGreaterEqual(entry['gatewayStartTime'],0)

            # Re-registering the exact same copy in the same PID updates in place (no false duplicate).
            register_with(home)
            again=json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertEqual(len(again['profiles']),1)
            self.assertFalse(again['profiles'][0]['duplicateDetected'])

    def test_n2_register_swallows_write_errors_without_breaking_plugin_load(self):
        with profile_home(**HOOK_ON) as home:
            target=home/'runtime/libetech-ai-os/plugin-runtime.json'
            decoy=home/'decoy.json'
            decoy.write_text('{}',encoding='utf-8')
            target.symlink_to(decoy)
            with self.assertLogs(bridge.LOG.name,level='WARNING') as logs:
                registered,hooks=register_with(home,register_hook=True)
            self.assertEqual(len(registered),7)
            self.assertEqual([name for name,_ in hooks],[bridge.INTAKE_HOOK])
            self.assertTrue(any('runtime receipt not written' in line for line in logs.output))
            self.assertTrue(target.is_symlink())
            self.assertEqual(decoy.read_text(encoding='utf-8'),'{}')

        with profile_home(**HOOK_ON) as home:
            with patch.object(bridge,'_record_plugin_runtime_receipt',side_effect=PermissionError('read-only fs')),\
                 self.assertLogs(bridge.LOG.name,level='WARNING') as logs:
                registered,hooks=register_with(home,register_hook=True)
            self.assertEqual(len(registered),7)
            self.assertEqual([name for name,_ in hooks],[bridge.INTAKE_HOOK])
            self.assertTrue(any('runtime receipt not written' in line for line in logs.output))

    def test_n2_duplicate_copies_in_same_pid_mark_duplicate_and_new_pid_clears_old_entries(self):
        with profile_home() as home:
            # Simulate an older 0.3.2 copy already loaded in the same gateway PID (27/11 incident).
            bridge._record_plugin_runtime_receipt(home,loaded_path='/home/iptech/.hermes/plugins/libetech-ai-os-bridge-old',version='0.3.2')
            register_with(home)
            receipt_path=home/'runtime/libetech-ai-os/plugin-runtime.json'
            data=json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertEqual(len(data['profiles']),2)
            self.assertEqual({p['loadedVersion'] for p in data['profiles']},{'0.3.2','0.3.8'})
            self.assertTrue(all(p['duplicateDetected'] is True for p in data['profiles']))
            self.assertTrue(all(p['gatewayPid']==os.getpid() for p in data['profiles']))

            # After a gateway restart (new PID), old PID entries are dropped cleanly.
            new_pid=os.getpid()+54321
            with patch.object(bridge.os,'getpid',return_value=new_pid):
                register_with(home)
            fresh=json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertEqual(len(fresh['profiles']),1)
            self.assertEqual(fresh['profiles'][0]['loadedVersion'],'0.3.8')
            self.assertEqual(fresh['profiles'][0]['gatewayPid'],new_pid)
            self.assertFalse(fresh['profiles'][0]['duplicateDetected'])

    def test_n2_n3_outbox_once_never_writes_plugin_runtime_and_writes_0600_outbox_status(self):
        with profile_home(**HOOK_ON) as home:
            env=home/'.env'
            env.write_text('TELEGRAM_BOT_TOKEN="123456:'+('a'*24)+'"\n',encoding='utf-8')
            env.chmod(0o600)
            backend=FakeBackend(pulls=[{'deliveries':[],'reconcile':[],'counts':{'pending':2,'uncertain':0,'dead':1}}])
            with patch.dict(bridge.os.environ,{'HERMES_HOME':str(home)}),\
                 patch.object(bridge,'call_backend',side_effect=backend):
                summary=bridge.outbox_worker_once(home)
            self.assertTrue(summary['ok'])
            # --once MUST NEVER touch plugin-runtime.json
            self.assertFalse((home/'runtime/libetech-ai-os/plugin-runtime.json').exists())
            status_path=home/'runtime/libetech-ai-os/outbox-status.json'
            self.assertTrue(status_path.is_file())
            self.assertEqual(stat.S_IMODE(status_path.stat().st_mode),0o600)
            status=json.loads(status_path.read_text(encoding='utf-8'))
            self.assertEqual(set(status.keys()),{'observedAt','pendingCount','uncertainCount','deadCount'})
            self.assertRegex(status['observedAt'],ISO)
            self.assertEqual((status['pendingCount'],status['uncertainCount'],status['deadCount']),(2,0,1))

    def test_n3_outbox_status_uses_post_report_backend_counts_and_never_fabricates_zeros(self):
        # 1) Active delivery pass uses authoritative backend counts returned by /api/bridge/outbox/receipts (not worker guesswork).
        with profile_home(**HOOK_ON) as home:
            item_dead=delivery(OUTBOX_A,LEASE_A)
            item_unc=delivery(OUTBOX_B,LEASE_B)
            backend=FakeBackend(
                pulls=[{'deliveries':[item_dead,item_unc],'reconcile':[],'counts':{'pending':1,'uncertain':0,'dead':0}}],
                report=lambda receipts:{'accepted':len(receipts),'replayed':0,'rejected':[],'counts':{'pending':1,'uncertain':1,'dead':1}})
            calls=iter([bridge.SendRejected('TELEGRAM_REFUSED'),TimeoutError('lost')])
            def fake_send(*_args):
                raise next(calls)
            with patch.object(bridge,'call_backend',side_effect=backend):
                summary=bridge.drain_outbox(home,fake_send,bridge.SendJournal(home),write_status=True)
            self.assertTrue(summary['ok'])
            status=json.loads((home/'runtime/libetech-ai-os/outbox-status.json').read_text(encoding='utf-8'))
            self.assertEqual((status['pendingCount'],status['uncertainCount'],status['deadCount']),(1,1,1))

            # Reconcile pass uses post-reconcile backend counts returned by /api/bridge/outbox/receipts.
            journal=bridge.SendJournal(home)
            journal.sending(OUTBOX_C,1,LEASE_C)
            journal.sent(OUTBOX_C,1,'999')
            backend2=FakeBackend(
                pulls=[{'deliveries':[],'reconcile':[{'outboxId':OUTBOX_C,'attemptNo':1}],'counts':{'pending':0,'uncertain':1,'dead':0}}],
                report=lambda receipts:{'accepted':len(receipts),'replayed':0,'rejected':[],'counts':{'pending':0,'uncertain':0,'dead':0}})
            with patch.object(bridge,'call_backend',side_effect=backend2):
                summary2=bridge.drain_outbox(home,lambda *_a:1000,journal,write_status=True)
            self.assertTrue(summary2['ok'])
            status2=json.loads((home/'runtime/libetech-ai-os/outbox-status.json').read_text(encoding='utf-8'))
            self.assertEqual((status2['pendingCount'],status2['uncertainCount'],status2['deadCount']),(0,0,0))

        # 1b) S2 (Codex P1-2): 6th failed_retryable attempt transitions to dead on backend; worker writes backend's exact counts (dead=1, pending=0),
        #     and if /api/bridge/outbox/receipts omits `counts`, worker MUST NOT write fake pending=1/dead=0.
        with profile_home(**HOOK_ON) as home:
            item6=delivery(OUTBOX_A,LEASE_A,attempt=6)
            no_counts_report=FakeBackend(pulls=[{'deliveries':[item6],'reconcile':[],'counts':{'pending':0,'uncertain':0,'dead':0}}])
            with patch.object(bridge,'call_backend',side_effect=no_counts_report):
                res_no_counts=bridge.drain_outbox(home,raising(ConnectionRefusedError('refused')),bridge.SendJournal(home),write_status=True)
            self.assertTrue(res_no_counts['ok'])
            self.assertFalse((home/'runtime/libetech-ai-os/outbox-status.json').exists())

        with profile_home(**HOOK_ON) as home:
            item6=delivery(OUTBOX_A,LEASE_A,attempt=6)
            real_counts_report=FakeBackend(
                pulls=[{'deliveries':[item6],'reconcile':[],'counts':{'pending':0,'uncertain':0,'dead':0}}],
                report=lambda receipts:{'accepted':len(receipts),'replayed':0,'rejected':[],'counts':{'pending':0,'uncertain':0,'dead':1}})
            with patch.object(bridge,'call_backend',side_effect=real_counts_report):
                res6=bridge.drain_outbox(home,raising(ConnectionRefusedError('refused')),bridge.SendJournal(home),write_status=True)
            self.assertTrue(res6['ok'])
            st6=json.loads((home/'runtime/libetech-ai-os/outbox-status.json').read_text(encoding='utf-8'))
            self.assertEqual((st6['pendingCount'],st6['uncertainCount'],st6['deadCount']),(0,0,1))

        # 1c) S2 normal retry attempt 2: backend reports pending=1, dead=0 -> worker writes pending=1, dead=0.
        with profile_home(**HOOK_ON) as home:
            item2=delivery(OUTBOX_A,LEASE_A,attempt=2)
            retry_report=FakeBackend(
                pulls=[{'deliveries':[item2],'reconcile':[],'counts':{'pending':0,'uncertain':0,'dead':0}}],
                report=lambda receipts:{'accepted':len(receipts),'replayed':0,'rejected':[],'counts':{'pending':1,'uncertain':0,'dead':0}})
            with patch.object(bridge,'call_backend',side_effect=retry_report):
                res2=bridge.drain_outbox(home,raising(ConnectionRefusedError('refused')),bridge.SendJournal(home),write_status=True)
            self.assertTrue(res2['ok'])
            st2=json.loads((home/'runtime/libetech-ai-os/outbox-status.json').read_text(encoding='utf-8'))
            self.assertEqual((st2['pendingCount'],st2['uncertainCount'],st2['deadCount']),(1,0,0))

        # 2) Failed pass -> MUST NOT write or refresh outbox-status.json (let prior file expire to unmeasured).
        with profile_home(**HOOK_ON) as home:
            status_path=home/'runtime/libetech-ai-os/outbox-status.json'
            old_content='{"observedAt":"2026-12-01T00:00:00.000Z","pendingCount":0,"uncertainCount":0,"deadCount":0}'
            status_path.write_text(old_content,encoding='utf-8');status_path.chmod(0o600)
            with patch.object(bridge,'call_backend',side_effect=urllib.error.URLError('backend down')):
                failed=bridge.drain_outbox(home,lambda *_a:1,bridge.SendJournal(home),write_status=True)
            self.assertFalse(failed['ok'])
            self.assertEqual(status_path.read_text(encoding='utf-8'),old_content)

        # 3) Legacy backend missing `counts` -> MUST NOT fabricate 0s.
        with profile_home(**HOOK_ON) as home:
            legacy_backend=FakeBackend(pulls=[{'deliveries':[],'reconcile':[]}])
            with patch.object(bridge,'call_backend',side_effect=legacy_backend):
                legacy=bridge.drain_outbox(home,lambda *_a:1,bridge.SendJournal(home),write_status=True)
            self.assertTrue(legacy['ok'])
            self.assertFalse((home/'runtime/libetech-ai-os/outbox-status.json').exists())

        # 4) Damaged journal -> MUST NOT write outbox-status.json.
        with profile_home(**HOOK_ON) as home:
            journal_path=home/'runtime/libetech-ai-os/send-journal.jsonl'
            journal_path.write_text('{not-json\n',encoding='utf-8');journal_path.chmod(0o600)
            healthy_backend=FakeBackend(pulls=[{'deliveries':[],'reconcile':[],'counts':{'pending':0,'uncertain':0,'dead':0}}])
            with patch.object(bridge,'call_backend',side_effect=healthy_backend):
                damaged=bridge.drain_outbox(home,lambda *_a:1,bridge.SendJournal(home),write_status=True)
            self.assertTrue(damaged['ok'])
            self.assertFalse((home/'runtime/libetech-ai-os/outbox-status.json').exists())

        # 5) Symlink target at outbox-status.json is refused without breaking delivery flow.
        with profile_home(**HOOK_ON) as home:
            decoy=home/'decoy-outbox.json';decoy.write_text('{}',encoding='utf-8')
            status_path=home/'runtime/libetech-ai-os/outbox-status.json'
            status_path.symlink_to(decoy)
            healthy_backend=FakeBackend(pulls=[{'deliveries':[],'reconcile':[],'counts':{'pending':0,'uncertain':0,'dead':0}}])
            with patch.object(bridge,'call_backend',side_effect=healthy_backend),\
                 self.assertLogs(bridge.LOG.name,level='WARNING') as logs:
                sym_res=bridge.drain_outbox(home,lambda *_a:1,bridge.SendJournal(home),write_status=True)
            self.assertTrue(sym_res['ok'])
            self.assertTrue(status_path.is_symlink())
            self.assertEqual(decoy.read_text(encoding='utf-8'),'{}')
            self.assertTrue(any('outbox status not written' in line for line in logs.output))

    def test_s1b_sys_modules_detects_sibling_old_bridge_on_register_and_on_handler_or_hook(self):
        import types
        old_mod=types.ModuleType('hermes_plugin_old_032')
        old_mod.__file__='/tmp/hermes-old-032/libetech-ai-os-bridge/__init__.py'
        old_mod.VERSION='0.3.2'
        old_mod.PULL_PATH=bridge.PULL_PATH
        old_mod.INTAKE_PATH=bridge.INTAKE_PATH
        old_mod.register=lambda _ctx:None

        # Case A: old 0.3.2 already loaded in sys.modules BEFORE 0.3.8 register(ctx) -> caught at register()!
        with profile_home(**HOOK_ON) as home,patch.dict(sys.modules,{'hermes_plugin_old_032':old_mod}):
            registered,_=register_with(home,register_hook=True)
            self.assertEqual(len(registered),7)
            receipt=json.loads((home/'runtime/libetech-ai-os/plugin-runtime.json').read_text(encoding='utf-8'))
            self.assertTrue(all(p['duplicateDetected'] is True for p in receipt['profiles']))
            self.assertIn('0.3.2',{p['loadedVersion'] for p in receipt['profiles']})

        # Case B: old 0.3.2 loaded AFTER 0.3.8 register(ctx) -> caught on handler OR hook invocation!
        with profile_home(**HOOK_ON) as home:
            registered,hooks=register_with(home,register_hook=True)
            receipt_path=home/'runtime/libetech-ai-os/plugin-runtime.json'
            before=json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertEqual([p['duplicateDetected'] for p in before['profiles']],[False])
            (_,hook),=hooks
            with patch.dict(sys.modules,{'hermes_plugin_old_032':old_mod}):
                self.assertIsNone(asyncio.run(hook(event=tg_event('tin nháp',source=dict(chat_id='-100999999')))))
            after=json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertTrue(all(p['duplicateDetected'] is True for p in after['profiles']))
            self.assertIn('0.3.2',{p['loadedVersion'] for p in after['profiles']})

        # Case C: handler invocation also flags sibling without breaking handler reply!
        with profile_home(**HOOK_ON) as home:
            registered,_=register_with(home)
            handlers={name:kwargs['handler'] for name,kwargs in registered}
            receipt_path=home/'runtime/libetech-ai-os/plugin-runtime.json'
            self.assertEqual([p['duplicateDetected'] for p in json.loads(receipt_path.read_text())['profiles']],[False])
            with patch.dict(sys.modules,{'hermes_plugin_old_032':old_mod}):
                reply=handlers['libetech-check']('bad-args',source=SimpleNamespace(**DM))
            self.assertEqual(reply,bridge.reply_for('USE_CODE_AND_FULL_SHA'))
            after=json.loads(receipt_path.read_text(encoding='utf-8'))
            self.assertTrue(all(p['duplicateDetected'] is True for p in after['profiles']))

    def test_r2_runbook_gateway_state_count_snippet_matches_hermes_schema(self):
        import subprocess
        # Exact python3 -I -c snippet used in docs/RUNBOOK-098-20261207.md (§0 and §6)
        runbook_snippet=(
            'import json; d=json.load(open("/home/iptech/.hermes/gateway_state.json")); '
            'p=d["platforms"]; '
            'print(d["gateway_state"], d["pid"], '
            'sum(((p.get(n+":telegram") or (p.get("telegram") if n=="default" else None) or {}).get("state")=="connected") '
            'for n in set(d["served_profiles"])))'
        )
        with tempfile.TemporaryDirectory() as tmp:
            state_path=Path(tmp)/'gateway_state.json'
            named_profiles=['libetech']+[f'p{i:02d}' for i in range(2,20)]
            platforms={'telegram':{'state':'connected'},'ghost:telegram':{'state':'connected'},'libetech:discord':{'state':'connected'}}
            for name in named_profiles:
                platforms[f'{name}:telegram']={'state':'connected'}
            # 20 unique served profiles: default (bare "telegram") + 19 "<profile>:telegram", with a duplicate entry in served_profiles
            payload={
                'pid':4242,
                'kind':'hermes-gateway',
                'start_time':176500000000,
                'gateway_state':'running',
                'served_profiles':['default',*named_profiles,'libetech'],
                'platforms':platforms,
                'updated_at':'2026-12-08T01:00:00Z',
            }
            state_path.write_text(json.dumps(payload),encoding='utf-8')
            cmd_code=runbook_snippet.replace('/home/iptech/.hermes/gateway_state.json',str(state_path))
            res=subprocess.run([sys.executable,'-I','-c',cmd_code],capture_output=True,text=True,check=False)
            self.assertEqual(res.returncode,0,res.stderr)
            self.assertEqual(res.stdout.strip(),'running 4242 20')

            # Degraded case: one named profile retrying, default has connected default:telegram overriding disconnected bare telegram -> 19
            payload['platforms']['p02:telegram']={'state':'retrying'}
            payload['platforms']['telegram']={'state':'disconnected'}
            payload['platforms']['default:telegram']={'state':'connected'}
            state_path.write_text(json.dumps(payload),encoding='utf-8')
            res2=subprocess.run([sys.executable,'-I','-c',cmd_code],capture_output=True,text=True,check=False)
            self.assertEqual(res2.returncode,0,res2.stderr)
            self.assertEqual(res2.stdout.strip(),'running 4242 19')
