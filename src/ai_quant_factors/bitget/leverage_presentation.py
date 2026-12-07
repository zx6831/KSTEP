"""Display confirmed, correctly scoped leverage; unknown is never another scope's value."""
from decimal import Decimal,InvalidOperation


def leverage_form(settings,symbol,mode,positions=(),category='USDT-FUTURES'):
    rows=[r for r in settings.get('symbolConfigList',[]) if r.get('category',category)==category
          and r.get('symbol')==symbol and r.get('marginMode')==mode]
    hedge=settings.get('holdMode')=='hedge_mode'
    def value(side):
        values=[]
        for row in rows:
            item=row.get(side+'Leverage') if mode=='isolated' and hedge else row.get('leverage')
            if item is None and mode=='isolated' and hedge and row.get('posSide')==side:item=row.get('leverage')
            if item not in (None,''):values.append(item)
        for p in positions:
            if p.get('symbol')==symbol and p.get('category',category)==category and p.get('mode',p.get('marginMode'))==mode and (mode=='crossed' or p.get('side',p.get('posSide'))==side):
                if p.get('leverage') not in (None,''):values.append(p['leverage'])
        try:
            parsed={Decimal(str(v)) for v in values}
            if len(parsed)!=1:return None
            n=next(iter(parsed))
            return format(n.normalize(),'f') if n.is_finite() and n>0 else None
        except (InvalidOperation,ValueError):return None
    long,short=value('long'),value('short')
    caption=lambda v:v+'×' if v is not None else '待同步'
    return dict(leverage=caption(long)+' / '+caption(short) if mode=='isolated' and hedge else caption(long),
                leverageLong=long,leverageShort=short)
