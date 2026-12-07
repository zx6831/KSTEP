"""Interpret the persisted status, result identity and frozen data of local backtests."""

import json
import hashlib
import os
import uuid
from math import isfinite
from pathlib import Path

DATASET_FILE = "dataset.sqlite"
HISTORY_LIMIT = 5
_BAD_ARCHIVE = (OSError, ValueError, TypeError, KeyError, RuntimeError)


def _read_mapping(path):
    with path.open(encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"本地归档文件无效：{path.name}")
    return value


class BacktestArchive:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.jobs = self.root / "jobs"

    def _folder(self, job):
        if not isinstance(job, str) or not job or job in {".", ".."} or any(c in job for c in "/\\:"):
            raise ValueError("本地结果路径无效")
        folder = self.jobs / job
        if folder.resolve() != folder:
            raise ValueError("本地结果路径无效")
        return folder

    def _metadata(self, job, *, required):
        folder = self._folder(job)
        request_path = folder / "request.json"
        state_path = folder / "state.json"
        view_path = folder / "view-state.json"
        if view_path.exists():
            view = _read_mapping(view_path)
            if view.get("state") != "succeeded" or view.get("job_id", job) != job:
                raise ValueError("本地监督记录未确认该回测成功")
        state = _read_mapping(state_path) if required or state_path.exists() else None
        if state is not None and state.get("state") != "succeeded":
            raise ValueError("本地回测未成功")
        if not required and not request_path.exists():
            return None
        spec = _read_mapping(request_path).get("spec")
        if not isinstance(spec, dict) or spec.get("kind") != "backtest":
            raise ValueError("存档不属于本地回测")
        if not required:
            return None
        finished = float(state["finished_at"])
        if not isfinite(finished):
            raise ValueError("本地回测缺少有效完成时间")
        return dict(job_id=job, finished_at=finished,
                    strategy=spec.get("class_name", ""), interval=spec.get("interval", ""),
                    start=str(spec.get("start", ""))[:10], end=str(spec.get("end", ""))[:10])

    def _result(self, job):
        result = _read_mapping(self._folder(job) / "result.json")
        manifest = result.get("research_manifest")
        parameters = manifest.get("parameters") if isinstance(manifest, dict) else None
        if not (isinstance(parameters, dict) and parameters.get("kind") == "backtest"
                and manifest.get("job_id") == job):
            raise ValueError("本地回测结果无效")
        return result

    def _recent(self):
        candidates = []
        for folder in self.jobs.iterdir() if self.jobs.is_dir() else ():
            if not folder.is_dir():
                continue
            try:
                candidates.append(self._metadata(folder.name, required=True))
            except _BAD_ARCHIVE:
                continue
        candidates.sort(key=lambda item: (item["finished_at"], item["job_id"]), reverse=True)
        accepted = 0
        for item in candidates:
            try:
                result = self._result(item["job_id"])
            except _BAD_ARCHIVE:
                continue
            yield item, result
            accepted += 1
            if accepted == HISTORY_LIMIT:
                break

    def history(self):
        return [item for item, _ in self._recent()]

    def _catalog_signature(self):
        versions=[]
        for folder in sorted(self.jobs.iterdir()) if self.jobs.is_dir() else ():
            if not folder.is_dir():continue
            fields=[]
            for name in ('request.json','state.json','view-state.json','result.json'):
                try:
                    info=(folder/name).stat();fields.append((info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns))
                except FileNotFoundError:fields.append(None)
            versions.append((folder.name,fields))
        return hashlib.sha256(json.dumps(versions,separators=(',',':')).encode()).hexdigest()

    def _cached_catalog(self,signature):
        try:
            saved=_read_mapping(self.root/'.history-catalog.json');items=saved['items']
            if (saved.get('schema')==1 and saved.get('signature')==signature and
                    isinstance(items,list) and len(items)<=HISTORY_LIMIT and
                    all(self._metadata(item['job_id'],required=True)==item for item in items)):
                return items
        except _BAD_ARCHIVE:pass
        return None

    def read_cached_history(self):
        """A bounded metadata-only read; never parses a full archived result."""
        return self._cached_catalog(self._catalog_signature())

    def cached_history(self):
        """Only cache previously validated display metadata, never restored results."""
        signature=self._catalog_signature();path=self.root/'.history-catalog.json'
        saved=self._cached_catalog(signature)
        if saved is not None:return saved
        items=self.history()
        if self._catalog_signature()==signature:
            temporary=self.root/('.history-catalog-'+uuid.uuid4().hex+'.tmp')
            try:
                temporary.write_text(json.dumps(dict(schema=1,signature=signature,items=items),ensure_ascii=False),encoding='utf-8')
                os.replace(temporary,path)
            except OSError:pass
            finally:temporary.unlink(missing_ok=True)
        return items

    def restore(self, job=None):
        if job is None:
            try:
                job = _read_mapping(self.root / "latest.json")["job_id"]
                # Older archives can have a result and pointer without task metadata.
                self._metadata(job, required=False)
                return job, self._result(job)
            except _BAD_ARCHIVE:
                recent = next(self._recent(), None)
                if recent is None:
                    raise FileNotFoundError("暂无可恢复的本地回测结果") from None
                item, result = recent
                return item["job_id"], result
        for item, result in self._recent():
            if item["job_id"] == job:
                return job, result
        raise ValueError("该历史结果已不可用")

    def frozen_dataset(self, job, manifest):
        try:
            folder = self._folder(job)
            if manifest.get("job_id", job) != job:
                return None
            path = folder / DATASET_FILE
            if path.resolve() == path and path.is_file():
                return path
        except _BAD_ARCHIVE:
            return None
        return None
