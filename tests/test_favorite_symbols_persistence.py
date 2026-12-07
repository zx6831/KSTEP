import json
from pathlib import Path

from ai_quant_factors.bitget.remote_desktop import load_favorite_symbols, normalize_favorite_symbols

ROOT = Path(__file__).resolve().parents[1]


def test_normalize_dedupes_uppercases_and_rejects_bad_entries():
    assert normalize_favorite_symbols(['btcusdt', 'BTCUSDT', ' ethusdt ', '', 'bad symbol!', 'SOL_USDT']) == [
        'BTCUSDT', 'ETHUSDT', 'SOL_USDT']


def test_load_survives_missing_or_corrupt_file(tmp_path):
    assert load_favorite_symbols(tmp_path / 'missing.json') == []
    path = tmp_path / 'favorite_symbols.json'
    path.write_text('{not json', encoding='utf-8')
    assert load_favorite_symbols(path) == []
    path.write_text(json.dumps(['ethusdt', 'BTCUSDT']), encoding='utf-8')
    assert load_favorite_symbols(path) == ['ETHUSDT', 'BTCUSDT']


def test_terminal_uses_native_list_and_saves_through_bridge():
    source = (ROOT / 'src/ai_quant_factors/bitget/web_terminal/terminal.js').read_text(encoding='utf-8')
    assert 'window.DesktopFavoriteSymbols' in source
    assert 'save_favorite_symbols' in source
    assert "localStorage.setItem('kstepFavoriteSymbols'" in source
