from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


PACKAGE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
REQUIRED_FILES = ("__init__.py", "strategy.py", "strategy.json")


def inspect_strategy_packages(root: Path) -> list[dict[str, Any]]:
    """Inspect one-folder strategy packages without importing their code."""
    packages: list[dict[str, Any]] = []
    if not root.exists():
        return packages
    for folder in sorted(path for path in root.iterdir() if path.is_dir()):
        if folder.name.startswith((".", "__")):
            continue
        # strategy.json is the opt-in marker; research folders with an unrelated
        # strategy.py are deliberately ignored instead of being imported as CTA.
        if not folder.joinpath("strategy.json").is_file():
            continue
        errors: list[str] = []
        if not PACKAGE_NAME.fullmatch(folder.name):
            errors.append("文件夹名必须是小写字母、数字、下划线，且以字母开头")
        missing = [name for name in REQUIRED_FILES if not folder.joinpath(name).is_file()]
        if missing:
            errors.append("缺少文件：" + ", ".join(missing))
        metadata: dict[str, Any] = {}
        if not missing and folder.joinpath("strategy.json").is_file():
            try:
                metadata = json.loads(folder.joinpath("strategy.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"strategy.json 无法解析：{exc}")
        if metadata and metadata.get("entry_module") != "strategy":
            errors.append('entry_module 必须为 "strategy"')
        packages.append({
            "name": folder.name,
            "path": folder,
            "module": f"strategies.{folder.name}.strategy",
            "metadata": metadata,
            "errors": errors,
        })
    return packages


def load_strategy_packages(engine: Any, root: Path | None = None) -> None:
    """Load valid package entry modules through a vn.py CTA engine."""
    root = root or Path.cwd().joinpath("strategies")
    for package in inspect_strategy_packages(root):
        if package["errors"]:
            engine.write_log(
                f"策略包 {package['name']} 未加载：" + "；".join(package["errors"])
            )
            continue
        engine.load_strategy_class_from_module(package["module"])


def install_recursive_strategy_loader() -> None:
    """Extend CTA live/backtester loaders so dropped packages are discovered."""
    from vnpy_ctabacktester.engine import BacktesterEngine
    from vnpy_ctastrategy.engine import CtaEngine

    # Preserve the actual GUI-only traceback across restarts. MainEngine's
    # normal logfile does not receive CTA Backtester events.
    if not getattr(BacktesterEngine.write_log, '_persistent', False):
        original_log = BacktesterEngine.write_log

        def persistent_log(self, message):
            from datetime import datetime
            folder = Path('outputs')
            folder.mkdir(exist_ok=True)
            with (folder / 'cta_gui_backtester.log').open('a', encoding='utf-8') as stream:
                stream.write(f'{datetime.now().isoformat()} {message}\n')
            original_log(self, message)

        persistent_log._persistent = True
        BacktesterEngine.write_log = persistent_log

    for engine_class in (CtaEngine, BacktesterEngine):
        original = engine_class.load_strategy_class
        if getattr(original, "_folder_packages_enabled", False):
            continue

        def wrapped(self, _original=original) -> None:
            _original(self)
            load_strategy_packages(self)

        wrapped._folder_packages_enabled = True  # type: ignore[attr-defined]
        engine_class.load_strategy_class = wrapped
