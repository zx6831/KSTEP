"""Lossless ordered snapshot deltas shared by the server and native viewer."""
from copy import deepcopy


def changes(old,new,path=()):
    if old is new:return []
    if isinstance(old,dict) and isinstance(new,dict):
        result=[]
        for key in old.keys()-new.keys():result.append(dict(op='delete',path=[*path,key]))
        for key,value in new.items():
            if key not in old:result.append(dict(op='set',path=[*path,key],value=value))
            elif old[key] is not value:result.extend(changes(old[key],value,(*path,key)))
        return result
    if isinstance(old,list) and isinstance(new,list):
        left=0;limit=min(len(old),len(new))
        while left<limit and old[left]==new[left]:left+=1
        if left==len(old)==len(new):return []
        right=0
        while right<limit-left and old[-1-right]==new[-1-right]:right+=1
        return [dict(op='splice',path=list(path),index=left,delete=len(old)-left-right,
                     items=new[left:len(new)-right if right else None])]
    return [] if old==new else [dict(op='set',path=list(path),value=new)]


def frame(previous,current):
    same=previous and all(previous.get(k)==current.get(k) for k in ('server_id','engine_epoch','engine_generation'))
    if not same:return dict(type='snapshot',snapshot=current)
    return dict(type='delta',server_id=current['server_id'],engine_epoch=current['engine_epoch'],
        engine_generation=current['engine_generation'],base_seq=previous['snapshot_seq'],
        snapshot_seq=current['snapshot_seq'],changes=changes(previous,current))


def apply(previous,message):
    if message['type']=='snapshot':return deepcopy(message['snapshot'])
    if not previous or any(previous.get(k)!=message.get(k) for k in ('server_id','engine_epoch','engine_generation')) or previous['snapshot_seq']!=message['base_seq']:
        raise ValueError('WebSocket状态基线不匹配，需要重新连接取得完整快照')
    result=previous
    for change in message['changes']:
        path=change['path'];op=change['op']
        key=path[-1] if path else None
        if op=='set' and key is None:
            result=deepcopy(change['value'])
            continue
        if op not in ('delete','set','splice'):raise ValueError('未知WebSocket差分操作')
        result=result.copy();target=result
        parents=path if op=='splice' and key is not None else path[:-1]
        for parent in parents:
            target[parent]=target[parent].copy()
            target=target[parent]
        if op=='delete':del target[key]
        elif op=='set':target[key]=deepcopy(change['value'])
        else:
            index=change['index'];target[index:index+change['delete']]=deepcopy(change['items'])
    if result['snapshot_seq']!=message['snapshot_seq']:raise ValueError('WebSocket快照序号无效')
    return result
