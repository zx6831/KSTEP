"""Human-confirmed same-account USDT transfers. No withdrawal/subaccount route."""
from decimal import Decimal,InvalidOperation
import hashlib,json,secrets,time,uuid
from urllib.parse import urlsplit
from .live_acceptance import LiveAcceptance
from .real_account import READ_PATHS,funding_view,account_view
from ..private import BitgetPrivateClient,PrivateRequestRejected
from .real_operations import serialized_write


class TransferTransport:
    def __init__(self,delegate):self.delegate=delegate
    def request(self,method,url,**kwargs):
        p=urlsplit(url);method=method.upper()
        allowed=(method=='GET' and p.path in READ_PATHS|{'/api/v3/account/max-transferable'}) or (method=='POST' and p.path=='/api/v3/account/transfer')
        if not allowed or p.scheme!='https' or p.hostname!='api.bitget.com' or p.port not in {None,443} or p.username or p.password:
            raise ValueError('划转通道拒绝该接口')
        kwargs['allow_redirects']=False;result=self.delegate.request(method,url,**kwargs)
        if 300<=result.status_code<400:raise RuntimeError('划转通道拒绝重定向')
        return result
    def close(self):self.delegate.close()


class AccountTransfers(LiveAcceptance):
    JOURNAL='account_transfers.sqlite'
    def config(self):
        try:data=json.loads((self.root/'account_transfers.json').read_text())
        except (OSError,ValueError):return dict(enabled=False)
        return dict(enabled=data.get('enabled') is True)
    def _make_client(self):
        from .secret_credentials import load_secret_credentials
        client=BitgetPrivateClient(*load_secret_credentials(self.root/'secret_manager_readonly.json'))
        client.base_url='https://api.bitget.com';client.session=TransferTransport(client.session)
        return client
    def _guard(self,s,opening=False):
        r=super()._guard(s)
        if opening:
            if not self.config()['enabled']:raise ValueError('人工划转未启用')
            if r.get('status') not in {'READY','SYNCING'} or not 0<=time.time()-r.get('received_at',0)<15:raise ValueError('实盘账户状态陈旧，请刷新')
            if r.get('settings',{}).get('accountMode')!='unified':raise ValueError('仅支持统一交易账户与资金账户间划转')
            identity=r.get('account_identity',{})
            if identity.get('status')!='READY' or identity.get('permission_type') not in {'read_and_write','read-and-write'} or 'uta_mgt' not in identity.get('permissions',[]):
                raise ValueError('未确认当前账户具备统一账户管理读写权限')
            funding=r.get('funding_account',{})
            if funding.get('status')!='READY' or not 0<=time.time()-funding.get('received_at',0)<45:raise ValueError('资金账户状态陈旧，请刷新')
            latest=self.db.execute("SELECT document FROM tickets WHERE phase='accepted' ORDER BY rowid DESC LIMIT 1").fetchone()
            if latest and json.loads(latest[0])['completed_at']>=min(r['received_at'],funding['received_at']):
                raise ValueError('上一笔划转已受理，请等待两账户余额刷新再操作')
        return r
    def _terms(self,s,ticket):
        r=self._guard(s,opening=True)
        if set(ticket)-{'fromType','toType','amount'}:raise ValueError('划转参数包含不支持的字段')
        source=ticket.get('fromType');target=ticket.get('toType')
        if (source,target) not in {('spot','uta'),('uta','spot')}:raise ValueError('只允许本账户资金账户与统一交易账户互转')
        try:amount=Decimal(str(ticket.get('amount')))
        except InvalidOperation:raise ValueError('请输入有效USDT金额') from None
        if not amount.is_finite() or amount<=0 or amount.as_tuple().exponent<-8:raise ValueError('金额须为正数，最多8位小数')
        client=self._client()
        if hasattr(client,'key') and 'REAL_'+hashlib.sha256(client.key.encode()).hexdigest()[:12]!=r['account_id']:
            raise ValueError('划转凭证与当前查看账户不一致')
        if source=='spot':available=funding_view(client.get_funding_assets())['usdt_available']
        else:
            maximum=client.get_max_transferable('USDT')
            if maximum.get('coin')!='USDT':raise ValueError('可划转币种不一致')
            available=maximum.get('maxTransfer')
            cash=account_view(client.get_account_assets())['available']
            try:
                cash=Decimal(str(cash));limit=Decimal(str(available))
            except InvalidOperation:raise ValueError('未获得有效可划转金额') from None
            if not cash.is_finite() or not limit.is_finite() or min(cash,limit)<0:raise ValueError('未获得有效可划转金额')
            available=min(cash,limit)
        try:available=Decimal(str(available))
        except InvalidOperation:raise ValueError('未获得有效可划转金额') from None
        if not available.is_finite() or available<0 or amount>available:raise ValueError('金额超过当前可划转USDT余额')
        return r,dict(fromType=source,toType=target,coin='USDT',amount=format(amount,'f'),allowBorrow='no'),str(available)
    def preview(self,s,ticket):
        r,payload,available=self._terms(s,ticket);identity=uuid.uuid4().hex;payload['clientOid']='gui_transfer_'+identity[:24]
        data=dict(quote_id=identity,phase='prepared',server_id=s['server_id'],engine_epoch=s['engine_epoch'],account_id=r['account_id'],
            expires_at=time.time()+30,created_at=time.time(),payload=payload,source_available=available,confirmation_token=secrets.token_urlsafe(32),
            request_sha256=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest())
        with self.lock:return self._save(data)
    @serialized_write
    def commit(self,identity,s,confirmed=False,confirmation_token=None):
        if confirmed is not True:raise ValueError('请亲自确认实际划转')
        with self.lock:
            data=self._get(identity,s)
            if data['phase']!='prepared':return data
            if not isinstance(confirmation_token,str) or not secrets.compare_digest(confirmation_token,data['confirmation_token']):raise ValueError('确认令牌无效')
            if time.time()>data['expires_at']:raise ValueError('划转预览已过期')
            self._terms(s,{k:data['payload'][k] for k in ('fromType','toType','amount')})
            self.db.execute('BEGIN IMMEDIATE')
            try:
                data=self._get(identity,s)
                if data['phase']!='prepared':self.db.execute('COMMIT');return data
                if time.time()>data['expires_at']:raise ValueError('划转预览已过期')
                self._guard(s,opening=True)
                if self.db.execute("SELECT 1 FROM tickets WHERE phase IN ('submitting','unknown') LIMIT 1").fetchone():raise ValueError('已有结果未确认的划转，禁止重复提交')
                data['phase']='submitting';self._save(data);self.db.execute('COMMIT')
            except Exception:self.db.execute('ROLLBACK');raise
            try:
                result=self._client().transfer(dict(data['payload']))
                if not result.get('transferId') or result.get('clientOid',data['payload']['clientOid'])!=data['payload']['clientOid']:raise ValueError('划转回执异常')
                data.update(phase='accepted',transfer_id=str(result['transferId']),completed_at=time.time(),message='交易所已返回划转编号，请核对两账户最新余额')
            except PrivateRequestRejected:data.update(phase='rejected',message='交易所明确拒绝划转，请核对权限、账户与可划转余额')
            except Exception:data.update(phase='unknown',message='划转结果未知，请在Bitget核对原clientOid；禁止换号重试')
            return self._save(data)
    def status(self,identity,s):
        with self.lock:return self._get(identity,s)
