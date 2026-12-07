from copy import deepcopy
import json
import pytest

from ai_quant_factors.bitget.stream_protocol import frame,apply


def state():
    return dict(server_id='s',engine_epoch='e',engine_generation=1,snapshot_seq=1,
        charts={'1m':[dict(time=i,close=i) for i in range(12020)]},
        fills=[dict(id=str(i)) for i in range(11919)],orders=[dict(id=str(i),active=False) for i in range(11921)],
        errors={'old':'x'},positions=[])


def test_lossless_delta_preserves_large_history_and_incremental_changes():
    old=state();new=deepcopy(old);new['snapshot_seq']=2
    new['charts']['1m'][-1]['close']=999
    new['fills'].insert(0,dict(id='new'))
    new['orders'][3]['active']=True
    new['errors']={'new':'y'};new['positions']=[dict(id='p',quantity=.001)]
    packet=frame(old,new)
    assert apply(old,packet)==new
    assert old['charts']['1m'][-1]['close']==12019
    assert len(json.dumps(packet))<2000
    assert apply(None,frame(None,new))==new


def test_resync_after_core_restart_and_wrong_delta_base():
    old=state();new=deepcopy(old);new.update(engine_epoch='new',engine_generation=2,snapshot_seq=1)
    assert frame(old,new)['type']=='snapshot'
    newer=deepcopy(old);newer['snapshot_seq']=2
    packet=frame(old,newer);wrong=deepcopy(old);wrong['snapshot_seq']=0
    with pytest.raises(ValueError,match='基线'):apply(wrong,packet)
