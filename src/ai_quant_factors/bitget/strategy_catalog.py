"""Shared strategy labels/descriptions with no GUI dependencies."""
from __future__ import annotations

PARAMETER_HELP: dict[str, tuple[str, str]] = {
    'max_leverage': ('最大测试杠杆', '从1倍逐步递增到此值，奇数全仓、偶数逐仓；先多后空，完成后停止。范围1至10。'),
    'buy_limit_price': ('开多限价 USDT', '实盘分钟测试的固定买入限价，不随市价追单。数量按最低名义金额和步长生成。'),
    'sell_limit_price': ('开空限价 USDT', '实盘分钟测试的固定卖出限价，不随市价追单。'),
    'max_notional_usdt': ('单笔名义额上限 USDT', '限制委托价格乘数量，与杠杆保证金分开；实盘测试最多10USDT。'),
    "margin_mode": ("保证金模式", "测试范围：crossed全仓，isolated逐仓；使用PAPER独立模拟账本，不切换真实账户。"),
    "entry_side": ("形态入场方向", "long仅阳线开多，short仅阴线开空；全仓杠杆仍然多空共享。"),
    "expected_leverage": ("策略杠杆倍数", "PAPER测试委托独立使用此倍数计算保证金，不读取或修改首页手动杠杆；同范围不同杠杆/所有者不能混仓。"),
    "strategy_leverage": ("策略杠杆倍数", "PAPER委托冻结和持仓保证金按此倍数计算，首页设置不影响；V13原有信号和名义仓位预算不因该值放大。"),
    "strategy_name": ("实例名称", "用于区分不同运行实例。名称必须唯一，建议包含策略、账户和用途。"),
    "symbol": ("交易合约", "选择 Bitget USDT 永续合约。"),
    "vt_symbol": ("交易合约", "vn.py 合约代码，例如 BITGET_USDT-FUTURES_BTCUSDT.GLOBAL。"),
    "fast_window": ("快速均线周期", "计算快速移动平均线使用的 K 线数量；越小越敏感。"),
    "slow_window": ("慢速均线周期", "计算慢速移动平均线使用的 K 线数量；通常应大于快速周期。"),
    "fixed_size": ("每次委托数量", "每次开仓或测试委托的固定合约数量；必须符合交易所最小数量和步长。"),
    "atr_length": ("ATR 计算周期", "计算平均真实波幅 ATR 使用的 K 线数量。"),
    "atr_ma_length": ("ATR 均线周期", "对 ATR 再平滑时使用的周期，用于判断波动状态。"),
    "rsi_length": ("RSI 计算周期", "计算相对强弱指标 RSI 使用的 K 线数量。"),
    "rsi_entry": ("RSI 入场阈值", "RSI 偏离中轴达到该幅度时才允许产生入场信号。"),
    "trailing_percent": ("移动止损百分比", "价格从有利方向回撤达到该百分比时触发移动止损。"),
    "boll_window": ("布林通道周期", "计算布林通道中轨和波动范围使用的 K 线数量。"),
    "boll_dev": ("布林通道倍数", "布林通道上下轨使用的标准差倍数；越大越不容易突破。"),
    "cci_window": ("CCI 计算周期", "计算顺势指标 CCI 使用的 K 线数量。"),
    "cci_level": ("CCI 信号阈值", "CCI 超过正负该数值时视为方向信号。"),
    "atr_window": ("ATR 周期", "计算止损或通道波动范围使用的 K 线数量。"),
    "sl_multiplier": ("止损 ATR 倍数", "止损距离等于 ATR 乘以该倍数。"),
    "kk_length": ("Keltner 通道周期", "计算 Keltner 通道中轴和波动范围使用的 K 线数量。"),
    "kk_dev": ("Keltner 通道倍数", "通道宽度使用的 ATR 倍数；越大越不容易突破。"),
    "rsi_window": ("RSI 周期", "计算 RSI 使用的 K 线数量。"),
    "rsi_level": ("RSI 信号幅度", "RSI 相对中轴偏离达到该幅度时产生方向信号。"),
    "rsi_signal": ("RSI 信号阈值", "多周期策略中 RSI 相对中轴需要达到的信号幅度。"),
    "k1": ("上轨系数 K1", "Dual Thrust 上轨的波动区间乘数，影响做多突破门槛。"),
    "k2": ("下轨系数 K2", "Dual Thrust 下轨的波动区间乘数，影响做空突破门槛。"),
    "entry_window": ("入场突破周期", "海龟策略计算入场最高价/最低价使用的 K 线数量。"),
    "exit_window": ("退出突破周期", "海龟策略计算退出通道使用的 K 线数量。"),
    "one_side_cost": ("单边交易成本率", "单次买入或卖出的手续费和冲击成本比例，例如 0.001 表示 0.1%。"),
    "warmup_days": ("预热历史天数", "初始化时加载的 1 分钟历史数据天数，用于让指标进入稳定状态。"),
    "order_slippage_bps": ("委托滑点（基点）", "委托价格相对参考价的保护偏移；10 个基点等于 0.1%。"),
    "quantity_step": ("数量步长", "策略目标仓位向交易所合法数量取整时使用的最小步长。"),
    "max_equity_fraction": ("最大权益占用比例", "策略目标名义仓位最多占账户权益的比例；1.0 表示 100%。"),
    "allow_live": ("允许实盘委托", "关闭时策略可回测和模拟，但在 BITGET 实盘路由会闭锁所有新委托。"),
    "signal_window": ("信号参考K线数", "用此前已收盘分钟线的收盘价均值作为参考；默认3根，不要求均线交叉。"),
    "signal_threshold_bps": ("收盘偏离阈值（基点）", "收盘价偏离前N根收盘均值超过该幅度才入场；默认0表示严格高于做多、低于做空，相等不交易。"),
    "hold_bars": ("持仓收盘K线数", "开仓成交后经过多少根完整实时分钟线再触发平仓；不使用定时器开平仓。"),
    "max_tick_gap_seconds": ("行情断档阈值（秒）", "相邻Tick超过该间隔视为断流，丢弃不完整线并重新收集，禁止用断档K线触发交易。"),
    "hold_seconds": ("测试持仓秒数", "心跳测试成交开仓后等待多少秒再发送平仓委托。"),
    "flat_seconds": ("测试空仓秒数", "一轮平仓后等待多少秒再开始下一轮测试。"),
    "order_timeout_seconds": ("委托超时秒数", "委托在该时间内未成交时请求撤单。"),
    "cancel_ack_timeout_seconds": ("撤单确认超时秒数", "请求撤单后等待最终状态的最长时间；超时会闭锁测试。"),
    "crossing_bps": ("测试穿价（基点）", "诊断测试限价相对盘口的穿价幅度，用于提高模拟成交概率。"),
    "max_round_trips": ("最大往返次数", "诊断策略完成指定开仓和平仓轮数后停止继续发单。"),
    "stop_buffer_pct": ("止损缓冲比例", "结构止损价外额外保留的价格缓冲比例。"),
    "max_risk_pct": ("单次最大风险比例", "单次交易允许承担的最大账户风险比例。"),
    "entry_slippage_pct": ("入场滑点比例", "计算入场委托价时相对信号价格增加的保护比例。"),
    "window_5m": ("5 分钟结构窗口", "内存中用于识别结构的 5 分钟 K 线最大数量。"),
    "warmup_5m": ("5 分钟预热数量", "产生交易信号前至少需要积累的 5 分钟 K 线数量。"),
    "center_max_distance_5m": ("中枢最大距离", "结构中心之间允许相隔的最大 5 分钟 K 线数量。"),
    "resonance_minutes": ("共振容差分钟数", "多周期结构时间对齐时允许的最大时间偏差。"),
    "execution_scope": ("执行范围", "冻结适配器声明的执行边界；用于说明该模板当前只允许研究复现。"),
    "source_market": ("原始研究市场", "冻结研究策略最初使用的市场代码，仅用于追溯来源。"),
    "test_trigger": ("测试触发值", "vn.py 示例测试策略使用的触发阈值，不代表可交易参数。"),
}


STRATEGY_TEMPLATE_HELP: dict[str, tuple[str, str]] = {
    'BtcUsdtV14DualCoreStrategy': ('BTC V14 双主仓（D0）', '两主仓共用80%核心预算；第一主仓盈利保护减仓后的下一决策线可加一次第二主仓。单一20%战术预算，总名义敞口上限3倍。支持回测、PAPER和独立实盘托管。'),
    'RealMinuteOrderProbe': ('实盘 · 分钟挂撤单测试', '每根新收盘1分钟K线先撤销上一笔并确认终态，再按有限序列切换杠杆和全仓/逐仓挂单；任何成交终止测试。由用户启动，后台重启不自动恢复。'),
    "BtcUsdtV13StrictStrategy": ("BTC V13 严格下单（10U / 100U）", "按当前权益分配80%核心/20%战术预算，严格向下取整；支持回测与PAPER，真实和Demo交易禁止。"),
    "MarginCandleProbeStrategy": ("PAPER K线形态与杠杆测试", "普通PAPER或离线测试窗口；使用策略自己的杠杆参数，阳线开多、阴线开空，默认持有2根收盘线平仓、最多1轮；禁止真实与Demo。"),
    "AtrRsiStrategy": ("ATR + RSI 趋势策略", "使用波动率过滤、RSI 入场和移动止损的示例趋势策略。"),
    "BitgetSmaStrategy": ("Bitget 双均线示例", "用于验证行情、K 线、均线信号和模拟委托链路。"),
    "BollChannelStrategy": ("布林通道突破策略", "结合布林通道、CCI 和 ATR 止损的通道突破策略。"),
    "BtcMtfNoEma60mReplayStrategy": ("BTC 多周期信号回放", "在 vn.py 图表中回放已经生成的 BTC 多周期研究信号。"),
    "BtcUsdtV8CalmarStrategy": ("BTC V8 Calmar 策略", "经过冻结验证的 V8 BTC 策略适配器，支持回测和 PAPER。"),
    "DoubleMaStrategy": ("双均线策略", "使用快速和慢速移动平均线交叉产生方向信号。"),
    "DualThrustStrategy": ("Dual Thrust 突破策略", "根据前一交易区间计算上下突破轨道。"),
    "KingKeltnerStrategy": ("Keltner 通道策略", "使用 Keltner 通道突破和移动止损。"),
    "MultiSignalStrategy": ("多信号组合策略", "组合 RSI、CCI 和双均线信号进行示例交易。"),
    "MultiTimeframeStrategy": ("多周期策略", "组合不同时间尺度的 RSI 与均线方向。"),
    "PaperBarSignalStrategy": ("模拟盘K线信号全链路测试", "历史1分钟线预热，实时Tick合成收盘线；收盘价偏离前3根均价即开仓，后续收盘线平仓，仅限PAPER。"),
    "PaperHeartbeatStrategy": ("模拟盘定时执行链路测试", "高频验证行情、托管、委托、成交、持仓和看板联动；不是盈利策略。"),
    "TestStrategy": ("vn.py 测试策略", "框架自带的开发测试模板，不用于真实交易。"),
    "TianGongWord1BtcStrategy": ("天工 Word1 BTC 策略", "天工结构策略的 24×7 BTC 迁移版本，默认禁止实盘。"),
    "TianGongWord1Tpe160FrozenStrategy": ("天工 TPE160 冻结复现", "只用于冻结研究结果的审计复现，不开放交易执行。"),
    "TurtleSignalStrategy": ("海龟突破策略", "使用入场/退出通道和 ATR 的经典趋势跟踪策略。"),
}


_BTC_TUNED_STRATEGIES = {
    "BtcUsdtV13StrictStrategy", "BtcUsdtV14DualCoreStrategy", "BtcUsdtV8CalmarStrategy",
    "TianGongWord1BtcStrategy", "BtcMtfNoEma60mReplayStrategy",
}


def is_btc_tuned_strategy(class_name: str) -> bool:
    return class_name in _BTC_TUNED_STRATEGIES


def strategy_symbol_scope(class_name: str) -> str:
    return "btc_tuned" if is_btc_tuned_strategy(class_name) else "multi"


def normalized_strategy_symbol(value) -> str:
    from .gateway import api_symbol

    if not isinstance(value, str):
        return ""
    try:
        symbol = api_symbol(value.strip().upper().removesuffix(".GLOBAL"))
    except ValueError:
        return ""
    return symbol if symbol.isascii() and symbol != "USDT" else ""


def strategy_template_help(class_name: str) -> tuple[str, str]:
    return STRATEGY_TEMPLATE_HELP.get(
        class_name,
        (class_name, "该模板尚未登记中文用途说明，创建前请先确认其代码来源和执行边界。"),
    )


def parameter_help(name: str, value) -> tuple[str, str]:
    """Return a plain-Chinese label and explanation for one editable field."""
    if name in PARAMETER_HELP:
        return PARAMETER_HELP[name]
    type_name = {bool: "开关", int: "整数", float: "小数", str: "文本"}.get(
        type(value), type(value).__name__
    )
    return (
        name.replace("_", " "),
        f"该模板未登记此字段的业务说明。类型为{type_name}，当前默认值为 {value!s}；不清楚用途时请保持默认值。",
    )
