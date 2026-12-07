"""Manage immutable static releases independently of every trading process."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

VERSION = re.compile(r"[a-f0-9]{20}\Z")
ASSET = re.compile(r"(?:[a-zA-Z0-9_][\w.-]*/)*[a-zA-Z0-9_][\w.-]*\Z")


def verify(store, version):
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError("Invalid frontend version")
    folder = store / 'releases' / version
    if folder.is_symlink():
        raise ValueError("Release directory must not be a symlink")
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    if manifest['version'] != version:
        raise ValueError("Manifest version mismatch")
    for name, digest in {'index.html': manifest['entry'], **manifest['assets']}.items():
        if not ASSET.fullmatch(name):
            raise ValueError("Invalid artifact path")
        path = folder / name
        if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
            raise ValueError("Artifact escapes release")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Artifact hash mismatch: " + name)
    return manifest


def status(store):
    pointer = store / 'current'
    active = pointer.resolve().name if pointer.is_symlink() else None
    if active is not None and not VERSION.fullmatch(active):
        raise ValueError("Invalid current frontend pointer")
    history_path = store / 'history.json'
    history = json.loads(history_path.read_text(encoding='utf-8')) if history_path.exists() else {}
    return dict(active=active, previous=history.get(active))


@contextmanager
def lock(store):
    # Production activation uses Linux atomic directory symlink replacement.
    store.mkdir(parents=True, exist_ok=True)
    with (store / '.switch.lock').open('a+b') as stream:
        if os.name != 'nt':
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name != 'nt':
                fcntl.flock(stream, fcntl.LOCK_UN)


def switch(store, version=None):
    with lock(store):
        old = status(store)
        active = version or old['previous']
        verify(store, active)
        if active == old['active']:
            return old
        history_path = store / 'history.json'
        history = json.loads(history_path.read_text(encoding='utf-8')) if history_path.exists() else {}
        history[active] = old['active']
        suffix = uuid.uuid4().hex
        temporary_history = store / ('.history-' + suffix)
        temporary_pointer = store / ('.current-' + suffix)
        try:
            temporary_history.write_text(json.dumps(history) + '\n', encoding='utf-8')
            os.replace(temporary_history, history_path)
            temporary_pointer.symlink_to(Path('releases') / active, target_is_directory=True)
            # This is the sole source of the active version for Nginx and status.
            os.replace(temporary_pointer, store / 'current')
        finally:
            temporary_history.unlink(missing_ok=True)
            temporary_pointer.unlink(missing_ok=True)
        return status(store)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'verify', 'activate', 'rollback'))
    parser.add_argument('--store', type=Path, default=Path('/opt/quant-frontend'))
    parser.add_argument('--version')
    args = parser.parse_args()
    if args.action in ('activate', 'verify') and not args.version:
        parser.error('--version is required')
    if args.action == 'status':
        result = status(args.store)
    elif args.action == 'verify':
        result = verify(args.store, args.version)
    else:
        result = switch(args.store, args.version if args.action == 'activate' else None)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
