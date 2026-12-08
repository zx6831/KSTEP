"""Persistent workbench UI preferences and remote server connection settings."""
from __future__ import annotations

import fnmatch
import json
import os
import shlex
from pathlib import Path
from typing import Any

PAGE_OPEN_SAME_TAB = "same_tab"
PAGE_OPEN_NEW_WINDOW = "new_window"
VALID_PAGE_OPEN_MODES = (PAGE_OPEN_SAME_TAB, PAGE_OPEN_NEW_WINDOW)
VALID_TRANSPORTS = ("auto", "ssh", "cloudflared")
SSH_MODE_ALIAS = "alias"
SSH_MODE_EXPLICIT = "explicit"
VALID_SSH_MODES = (SSH_MODE_ALIAS, SSH_MODE_EXPLICIT)

DEFAULT_WORKBENCH_SETTINGS: dict[str, Any] = {
    "page_open_mode": PAGE_OPEN_SAME_TAB,
}

DEFAULT_CONNECTION_SETTINGS: dict[str, Any] = {
    "backend": "quant",
    "transport_mode": "auto",
    "server_host": "",
    "ssh_user": "",
    "ssh_port": 22,
    "ssh_key_path": "",
    "ssh_alias": "quant",
    "local_port": 18765,
    "remote_port": 8770,
    "cf_host": "",
}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json_dict(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def normalize_page_open_mode(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in VALID_PAGE_OPEN_MODES:
        return text
    return PAGE_OPEN_SAME_TAB


def default_connection_profile_path(client_root: Path | None = None) -> Path:
    """Resolve `.remote-quant/connection.json` from client_root or project root."""
    if client_root is not None:
        root = Path(client_root).resolve()
        if root.name == "client" and (root.parent / "connection.json").parent.name == ".remote-quant":
            return root.parent / "connection.json"
        if (root / "connection.json").is_file():
            return root / "connection.json"
    repo_root = Path(__file__).resolve().parents[3]
    return repo_root / ".remote-quant" / "connection.json"


def load_workbench_settings(path: Path) -> dict[str, Any]:
    raw = _read_json_dict(Path(path))
    merged = dict(DEFAULT_WORKBENCH_SETTINGS)
    merged["page_open_mode"] = normalize_page_open_mode(raw.get("page_open_mode"))
    return merged


def save_workbench_settings(path: Path, settings: dict[str, Any]) -> dict[str, Any]:
    clean = {
        "page_open_mode": normalize_page_open_mode(settings.get("page_open_mode")),
    }
    _atomic_write_json(Path(path), clean)
    return clean


def _parse_port(value: Any, *, field_label: str, min_port: int = 1, max_port: int = 65535, default: int) -> int:
    text = str(value if value is not None else "").strip()
    if not text:
        return default
    try:
        port = int(text)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_label}必须为整数") from exc
    if not (min_port <= port <= max_port):
        raise ValueError(f"{field_label}需在 {min_port} 到 {max_port} 之间")
    return port


def resolve_ssh_config_alias(alias: str, config_path: Path | None = None) -> dict[str, str]:
    """Parse OpenSSH `~/.ssh/config` for an alias (first-match-wins per option)."""
    target = str(alias or "").strip()
    path = Path(config_path) if config_path is not None else (Path.home() / ".ssh" / "config")
    result: dict[str, str] = {"config_path": str(path)}
    if not target or not path.is_file():
        return result
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return result

    matched = False
    found_host_block = False
    key_map = {
        "hostname": "hostname",
        "user": "user",
        "port": "port",
        "identityfile": "identity_file",
    }
    for raw_line in lines:
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        try:
            parts = shlex.split(line)
        except ValueError:
            parts = line.split()
        if len(parts) < 2:
            continue
        keyword = parts[0].lower()
        values = parts[1:]
        if keyword == "host":
            patterns = values
            matched = False
            negated = False
            for pat in patterns:
                if pat.startswith("!"):
                    if fnmatch.fnmatchcase(target, pat[1:]):
                        negated = True
                        break
                elif fnmatch.fnmatchcase(target, pat):
                    matched = True
            if negated:
                matched = False
            if matched and not any(p in ("*", "?") for p in patterns if not p.startswith("!")):
                found_host_block = True
            continue
        if keyword == "match":
            matched = False
            continue
        if not matched:
            continue
        mapped = key_map.get(keyword)
        if mapped and mapped not in result:
            result[mapped] = values[0]

    if found_host_block or "hostname" in result:
        result["matched"] = "1"
    return result


def load_connection_settings(path: Path) -> dict[str, Any]:
    raw = _read_json_dict(Path(path))
    transport = str(
        raw.get("transport_preference")
        or raw.get("transport_mode")
        or DEFAULT_CONNECTION_SETTINGS["transport_mode"]
    ).strip().lower()
    if transport not in VALID_TRANSPORTS:
        transport = "auto"
    try:
        ssh_port = int(raw.get("ssh_port") or 22)
        if not (1 <= ssh_port <= 65535):
            ssh_port = 22
    except (TypeError, ValueError):
        ssh_port = 22
    try:
        local_port = int(raw.get("local_port") or 18765)
        if not (1024 <= local_port <= 65535):
            local_port = 18765
    except (TypeError, ValueError):
        local_port = 18765
    try:
        remote_port = int(raw.get("remote_port") or 8770)
        if not (1024 <= remote_port <= 65535):
            remote_port = 8770
    except (TypeError, ValueError):
        remote_port = 8770
    server_host = str(raw.get("server_host") or "").strip()
    raw_ssh_mode = str(raw.get("ssh_mode") or "").strip().lower()
    if raw_ssh_mode in VALID_SSH_MODES:
        ssh_mode = raw_ssh_mode
    else:
        ssh_mode = SSH_MODE_EXPLICIT if server_host else SSH_MODE_ALIAS
    return {
        "backend": str(raw.get("backend") or "quant"),
        "transport_mode": transport,
        "ssh_mode": ssh_mode,
        "server_host": server_host,
        "ssh_user": str(raw.get("ssh_user") or "").strip(),
        "ssh_port": ssh_port,
        "ssh_key_path": str(raw.get("ssh_key_path") or "").strip(),
        "ssh_alias": str(raw.get("ssh_alias") or "quant").strip() or "quant",
        "local_port": local_port,
        "remote_port": remote_port,
        "cf_host": str(raw.get("cf_host") or "").strip(),
    }


def save_connection_settings(path: Path, updates: dict[str, Any]) -> dict[str, Any]:
    target = Path(path)
    existing = _read_json_dict(target)

    transport = str(updates.get("transport_mode") or existing.get("transport_mode") or "auto").strip().lower()
    if transport not in VALID_TRANSPORTS:
        raise ValueError(f"不支持的连接方式：{transport}")

    raw_ssh_mode = str(updates.get("ssh_mode") or "").strip().lower()
    server_host = str(updates.get("server_host") or "").strip()
    if raw_ssh_mode in VALID_SSH_MODES:
        ssh_mode = raw_ssh_mode
    else:
        ssh_mode = SSH_MODE_EXPLICIT if server_host else SSH_MODE_ALIAS

    if ssh_mode == SSH_MODE_ALIAS:
        server_host = ""
        ssh_user = ""
        ssh_key_path = ""
        ssh_port = 22
        if "ssh_alias" in updates:
            ssh_alias = str(updates.get("ssh_alias") or "").strip()
        else:
            ssh_alias = str(existing.get("ssh_alias") or "quant").strip()
        if not ssh_alias:
            raise ValueError("使用 SSH 别名模式时请填写 SSH 别名")
        if any(ch.isspace() for ch in ssh_alias):
            raise ValueError("SSH 别名不能包含空格")
    else:
        if not server_host:
            raise ValueError("使用显式配置模式时请填写远程服务器 IP / 地址")
        if any(ch.isspace() for ch in server_host):
            raise ValueError("远程服务器 IP / 地址不能包含空格")
        ssh_user = str(updates.get("ssh_user") or "").strip()
        if any(ch.isspace() for ch in ssh_user):
            raise ValueError("SSH 用户名不能包含空格")
        ssh_port = _parse_port(updates.get("ssh_port"), field_label="SSH 端口", min_port=1, max_port=65535, default=22)
        ssh_key_path = str(updates.get("ssh_key_path") or "").strip()
        ssh_alias = str(updates.get("ssh_alias") or existing.get("ssh_alias") or "quant").strip() or "quant"
        if any(ch.isspace() for ch in ssh_alias):
            raise ValueError("SSH 别名不能包含空格")

    local_port = _parse_port(
        updates.get("local_port"), field_label="本机转发端口", min_port=1024, max_port=65535, default=18765
    )
    remote_port = _parse_port(
        updates.get("remote_port"), field_label="远程服务端口", min_port=1024, max_port=65535, default=8770
    )

    cf_host = str(updates.get("cf_host") or "").strip()
    if transport == "cloudflared" and not cf_host:
        raise ValueError("使用 Cloudflare Tunnel 时必须填写 Cloudflare 主机名")
    if any(ch.isspace() for ch in cf_host):
        raise ValueError("Cloudflare 主机名不能包含空格")

    merged = dict(existing)
    merged["backend"] = str(updates.get("backend") or existing.get("backend") or "quant")
    merged["transport_preference"] = transport
    merged["transport_mode"] = transport if transport != "auto" else existing.get("transport_mode", "auto")
    merged["ssh_alias"] = ssh_alias
    merged["local_port"] = local_port
    merged["remote_port"] = remote_port
    merged["url"] = f"http://127.0.0.1:{local_port}"
    merged.setdefault("transport", "websocket")
    merged.setdefault("data_root", str(target.parent))
    merged.pop("ssh_mode", None)

    if server_host:
        merged["server_host"] = server_host
    else:
        merged.pop("server_host", None)

    if ssh_user:
        merged["ssh_user"] = ssh_user
    else:
        merged.pop("ssh_user", None)

    if ssh_mode == SSH_MODE_EXPLICIT and (ssh_port != 22 or server_host):
        merged["ssh_port"] = ssh_port
    else:
        merged.pop("ssh_port", None)

    if ssh_key_path:
        merged["ssh_key_path"] = ssh_key_path
    else:
        merged.pop("ssh_key_path", None)

    if cf_host:
        merged["cf_host"] = cf_host
    else:
        merged.pop("cf_host", None)

    # Clear cached server_id if target host/alias/port changed so next launch verifies cleanly.
    if (
        existing.get("server_host") != merged.get("server_host")
        or existing.get("ssh_alias") != merged.get("ssh_alias")
        or existing.get("remote_port") != merged.get("remote_port")
        or existing.get("cf_host") != merged.get("cf_host")
    ):
        merged.pop("server_id", None)

    _atomic_write_json(target, merged)
    return load_connection_settings(target)
