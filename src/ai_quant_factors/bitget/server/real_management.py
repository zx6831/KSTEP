"""Manual REAL configuration operations, independent of the PAPER book."""
from decimal import Decimal
import hashlib,json,secrets,time,uuid
from urllib.parse import urlsplit
from .live_acceptance import LiveAcceptance
from ..private import BitgetPrivateClient,PrivateRequestRejected,PrivateWriteCancelled,private_list_rows
from ..margin_management import ManagementScope,number_text
from .real_account import READ_PATHS
from .real_operations import serialized_write,opening_write_allowed


class ManagementTransport:
    def __init__(self,delegate):self.delegate=delegate
    def request(self,method,url,**kw):
        p=urlsplit(url);method=method.upper()
        allowed=(method=='GET' and p.path in READ_PATHS|{'/api/v3/account/pre-set-leverage'}) or (method=='POST' and p.path in {'/api/v3/account/set-leverage','/api/v3/account/set-margin'})
        if not allowed or p.scheme!='https' or p.hostname!='api.bitget.com' or p.port not in {None,443} or p.username or p.password:raise ValueError('实盘配置接口无效')
        response=self.delegate.request(method,url,allow_redirects=False,**kw)
        if 300<=response.status_code<400:raise RuntimeError('实盘配置拒绝重定向')
        return response
    def close(self):self.delegate.close()


class RealManagement(LiveAcceptance):
    JOURNAL='real_management.sqlite'
    @staticmethod
    def leverage_payload(scope,value,settings):
        p=dict(scope.payload_scope(),leverage=number_text(value))
        if scope.margin_mode=='isolated':
            p['posSide']=scope.pos_side
            if settings.get('holdMode')=='hedge_mode':
                # UTA currently requires the complete hedge pair. Preserve the
                # other direction from scoped authoritative data, never a default.
                from ..leverage_presentation import leverage_form
                other='short' if scope.pos_side=='long' else 'long'
                actual=leverage_form(settings,scope.symbol,'isolated',category=scope.category)
                peer=actual['leverageShort' if other=='short' else 'leverageLong']
                if peer is None:raise ValueError('交易所未返回另一侧逐仓倍率，请先同步或在官方页面初始化逐仓配置；不会猜测另一侧杠杆')
                p[scope.pos_side+'Leverage']=number_text(value)
                p[other+'Leverage']=peer
        return p
    def list(self,s):
        r=self._guard(s)
        with self.lock:return [json.loads(row[0]) for row in self.db.execute("SELECT document FROM tickets WHERE json_extract(document,'$.account_id')=? ORDER BY CASE WHEN phase IN ('submitting','unknown','confirming') THEN 0 ELSE 1 END,rowid DESC LIMIT 30",(r['account_id'],))]
    def config(self):
        try:return json.loads((self.root/'manual_trading.json').read_text())
        except (ValueError,OSError):return dict(enabled=False)
    def _make_client(self):
        from .secret_credentials import load_secret_credentials
        c=BitgetPrivateClient(*load_secret_credentials(self.root/'secret_manager_readonly.json'))
        c.base_url='https://api.bitget.com';c.session=ManagementTransport(c.session);return c
    @staticmethod
    def _number(value):
        from .manual_trading import ManualTrading
        return ManualTrading.number(value)
    def _read(self,scope):
        c=self._client();settings=c.get_account_settings()
        positions=[r for r in private_list_rows(c.get_positions(scope.category),'持仓') if r.get('symbol')==scope.symbol and r.get('marginMode')==scope.margin_mode and (scope.pos_side=='both' or r.get('posSide')==scope.pos_side)]
        values=[]
        for row in settings.get('symbolConfigList',[]):
            if row.get('category')!=scope.category or row.get('symbol')!=scope.symbol or row.get('marginMode')!=scope.margin_mode:continue
            value=row.get('leverage') if scope.margin_mode=='crossed' or settings.get('holdMode')=='one_way_mode' else row.get('longLeverage' if scope.pos_side=='long' else 'shortLeverage',row.get('leverage') if row.get('posSide')==scope.pos_side else None)
            if value in (None,'') and scope.margin_mode=='isolated' and row.get('posSide')==scope.pos_side:
                value=row.get('leverage')
            if value not in (None,''):values.append(str(self._number(value)))
        for row in positions:
            if row.get('leverage') not in (None,''):values.append(str(self._number(row['leverage'])))
        from ..leverage_presentation import leverage_form
        pair=leverage_form(settings,scope.symbol,scope.margin_mode,category=scope.category)
        signature=dict(uid=settings.get('uid'),hold_mode=settings.get('holdMode'),values=values,
            peer_leverage=pair['leverageShort' if scope.pos_side=='long' else 'leverageLong'] if scope.margin_mode=='isolated' and settings.get('holdMode')=='hedge_mode' else None,
            positions=sorted([[str(r.get(k,'')) for k in ('symbol','posSide','total','avgPrice','createdTime','positionBalance')] for r in positions]))
        return settings,positions,values,signature
    def prepare(self,s,ticket):
        r=self._guard(s)
        if not self.config().get('enabled') or r.get('status') not in {'READY','SYNCING'} or not 0<=time.time()-r.get('received_at',0)<15:raise ValueError('实盘账户未就绪')
        scope=ManagementScope(**ticket['scope']);action=ticket.get('operation');value=self._number(ticket.get('value'))
        if scope.symbol not in s.get('instrument_specs',{}):raise ValueError('未知合约')
        settings,positions,values,signature=self._read(scope)
        if settings.get('holdMode') not in {'hedge_mode','one_way_mode'}:raise ValueError('持仓模式未知')
        if action=='leverage':
            maximum=s['instrument_specs'][scope.symbol].get('maxLeverage')
            if value<1 or value!=value.to_integral_value() or (maximum is not None and value>self._number(maximum)):raise ValueError('杠杆须为合约范围内的整数倍')
            payload=self.leverage_payload(scope,value,settings)
            preview_payload=dict(scope.payload_scope(),marginMode='cross' if scope.margin_mode=='crossed' else 'isolated')
            field=('longLeverage' if scope.pos_side=='long' else 'shortLeverage') if scope.margin_mode=='isolated' and settings['holdMode']=='hedge_mode' else 'leverage'
            preview_payload[field]=number_text(value)
            preview=self._client().preview_leverage(preview_payload)
            if not isinstance(preview,dict):raise ValueError('交易所杠杆预览无效')
            before=values[0] if values and len(set(values))==1 else '未返回';expected=number_text(value);currency='x'
        elif action in {'add','remove'}:
            if scope.margin_mode!='isolated' or len(positions)!=1:raise ValueError('请选择一个已同步的逐仓仓位')
            balance=self._number(positions[0].get('positionBalance'));target=balance+value if action=='add' else balance-value
            if target<=0:raise ValueError('调整后保证金必须大于0')
            payload=dict(category=scope.category,symbol=scope.symbol,posSide=scope.pos_side,operation=action,amount=format(value,'f'))
            before=format(balance,'f');expected=format(target,'f');currency='USDT';preview=dict(localEstimate=True)
        else:raise ValueError('配置操作无效')
        identity=uuid.uuid4().hex
        d=dict(quote_id=identity,token=identity,confirmation_token=secrets.token_urlsafe(32),phase='prepared',status='prepared',
            server_id=s['server_id'],engine_epoch=s['engine_epoch'],account_id=r['account_id'],scope=scope.to_dict(),action=action,
            payload=payload,preview=preview,before=before,expected=expected,currency=currency,value=format(value,'f'),signature=signature,
            environment='REAL',generation=r.get('generation',0),created_at=time.time(),expires_at=time.time()+30,message='预览完成，请确认变更')
        d['request_sha256']=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
        with self.lock:return self._save(d)
    @serialized_write
    def commit(self,identity,s,confirmed=False,confirmation_token=None):
        with self.lock:
            d=self._get(identity,s)
            if d['phase']!='prepared':return d
            if confirmed is not True or not isinstance(confirmation_token,str) or not secrets.compare_digest(confirmation_token,d['confirmation_token']):raise ValueError('需要确认本次配置预览')
            if time.time()>d['expires_at'] or not self.config().get('enabled'):raise ValueError('预览已过期或实盘配置未启用')
            scope=ManagementScope(**d['scope']);settings,_,_,signature=self._read(scope)
            if signature!=d['signature']:raise ValueError('账户配置或仓位已变化，请重新预览')
            if d['action']=='leverage':
                expected_payload=self.leverage_payload(scope,Decimal(d['expected']),settings)
                if d['payload']!=expected_payload:raise ValueError('此预览使用旧版杠杆参数，请重新预览后确认')
            info=self._client().get_account_info()
            if 'uta_mgt' not in info.get('permissions',[]) or str(info.get('permType','')).replace('_','-') not in {'read-and-write','read-write'}:raise ValueError('缺少账户管理写权限')
            self.db.execute('BEGIN IMMEDIATE')
            try:
                d=self._get(identity,s)
                if d['phase']!='prepared':self.db.execute('COMMIT');return d
                if self.db.execute("SELECT 1 FROM tickets WHERE phase IN ('submitting','unknown','confirming') LIMIT 1").fetchone():raise ValueError('上次配置结果尚未确认')
                d.update(phase='submitting',status='submitting');self._save(d);self.db.execute('COMMIT')
            except Exception:self.db.execute('ROLLBACK');raise
            if not opening_write_allowed():
                d.update(phase='expired',status='failed',message='停止信号在发送前到达，本配置未提交')
                return self._save(d)
            try:
                getattr(self._client(),'set_leverage' if d['action']=='leverage' else 'set_margin')(dict(d['payload']))
                d.update(phase='confirming',status='confirming',message='变更已受理，正在回读')
            except PrivateWriteCancelled as exc:d.update(phase='expired',status='failed',message=str(exc))
            except PrivateRequestRejected as exc:d.update(phase='rejected',status='failed',message=str(exc))
            except Exception:d.update(phase='unknown',status='unknown',message='配置结果待核对，不会重复提交')
            self._save(d)
        return self.status(identity,s) if d['phase'] in {'unknown','confirming'} else d
    def status(self,identity,s):
        with self.lock:
            d=self._get(identity,s)
            if d['phase'] not in {'submitting','unknown','confirming'}:return d
            try:
                settings,positions,values,_=self._read(ManagementScope(**d['scope']))
                d['readback']=dict(leverages=values,position_balances=[p.get('positionBalance') for p in positions],received_at=time.time())
                d['settings_readback']=settings;d['positions_readback']=positions
                matches=bool(values) and all(Decimal(v)==Decimal(d['expected']) for v in values) if d['action']=='leverage' else len(positions)==1 and Decimal(str(positions[0].get('positionBalance')))==Decimal(d['expected'])
                if matches:d.update(phase='confirmed',status='confirmed',message='已回读确认配置变更')
                else:d.update(phase='unknown',status='unknown',message='实际配置尚未达到目标，请重新核对')
            except Exception:d.update(phase='unknown',status='unknown',message='实盘配置查询暂未完成，请重新核对')
            return self._save(d)
