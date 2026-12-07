"""Launch the independent PAPER backend; never imports the desktop GUI."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

if __name__ == "__main__":
    if sys.argv[1:2] == ["--wait-for-launcher"]:
        del sys.argv[1]
        if sys.stdin.buffer.read(1) != b"1":
            raise SystemExit(1)
    from ai_quant_factors.bitget.server.processes import main
    raise SystemExit(main())
