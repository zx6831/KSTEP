"""Fail closed on an inconsistent dedicated PAPER ledger, before engines start."""
import json
import math


def validate_ledger(path):
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema_version") != 2:
            raise ValueError("服务账本只支持schema 2，不自动迁移旧账户")
        def finite(value):
            if isinstance(value, dict):
                for child in value.values(): finite(child)
            elif isinstance(value, list):
                for child in value: finite(child)
            elif isinstance(value, float) and not math.isfinite(value):
                raise ValueError("账本含非有限数值")
        finite(data)
        if data["initial_balance"] <= 0 or not 0 <= data["fee_rate"] <= 1:
            raise ValueError("账本资金/费率无效")
        fills = data["fills"]
        ids = [f["tradeid"] for f in fills]
        # Account reset retains old deduplication IDs to prevent fill replay.
        if len(ids) != len(set(ids)) or not set(ids).issubset(data["seen_tradeids"]):
            raise ValueError("成交去重记录不一致")
        state = data["margin_state"]
        if not isinstance(state, dict):
            raise ValueError("缺少独立保证金账本")
        net = {}
        for identity, p in state["positions"].items():
            if p["side"] not in {"long","short"} or p["mode"] not in {"crossed","isolated"}:
                raise ValueError("仓位范围无效")
            if identity != "|".join((p["symbol"],p["mode"],p["side"])):
                raise ValueError("仓位标识不一致")
            if min(p["qty"],p["entry"],p["leverage"]) <= 0 or p["margin"] < 0:
                raise ValueError("仓位数值无效")
            symbol = p["symbol"]+".GLOBAL"
            net[symbol] = net.get(symbol,0)+p["qty"]*(1 if p["side"]=="long" else -1)
        for symbol in set(net)|set(data["positions"]):
            if abs(net.get(symbol,0)-data["positions"].get(symbol,{}).get("quantity",0)) > 1e-10:
                raise ValueError("gross仓位和净仓位投影不一致")
        for order in state["orders"].values():
            if min(order["remaining"],order["reserved"]) < 0:
                raise ValueError("委托冻结记录无效")
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("PAPER账本校验失败，拒绝启动且不重置数据："+str(exc)) from exc
