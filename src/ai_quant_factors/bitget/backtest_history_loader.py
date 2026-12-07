"""Read archive catalogs outside the GUI process so large JSON never holds its GIL."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from PySide6 import QtCore,QtWidgets


class BacktestHistoryLoader(QtCore.QObject):
    loaded=QtCore.Signal(str)
    failed=QtCore.Signal(str)
    completed=QtCore.Signal(int,str,str)

    def __init__(self,parent):
        super().__init__(parent)
        self.generation=0;self.running=False;self.pending=None;self.closing=False
        self.child=None;self.lock=threading.Lock()
        self.completed.connect(self._finish)
        app=QtWidgets.QApplication.instance()
        if app:app.aboutToQuit.connect(self.close)

    def load(self,root):
        self.generation+=1;self.pending=(self.generation,Path(root).resolve())
        if not self.running:self._start()

    def _start(self):
        if self.closing or self.pending is None:return
        generation,root=self.pending;self.pending=None;self.running=True
        def work():
            payload='';error=''
            try:
                from .backtest_archive import BacktestArchive
                cached=BacktestArchive(root).read_cached_history()
                if cached is not None:
                    payload=json.dumps(cached,ensure_ascii=False,allow_nan=False)
                    return
                env=os.environ.copy();source=str(Path(__file__).resolve().parents[2])
                env['PYTHONPATH']=source+os.pathsep+env.get('PYTHONPATH','');env['PYTHONUTF8']='1'
                flags=(subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name=='nt' else 0
                code='from pathlib import Path; import json,sys; from ai_quant_factors.bitget.backtest_archive import BacktestArchive; print(json.dumps(BacktestArchive(Path(sys.argv[1])).cached_history(),ensure_ascii=False,allow_nan=False))'
                with self.lock:
                    if self.closing:return
                    self.child=subprocess.Popen([sys.executable,'-X','utf8','-c',code,str(root)],env=env,
                        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                        text=True,encoding='utf-8',creationflags=flags)
                    child=self.child
                try:out,err=child.communicate(timeout=120)
                except subprocess.TimeoutExpired:
                    child.kill();child.communicate();raise
                if child.returncode:raise RuntimeError('本地历史目录读取进程失败')
                value=json.loads(out)
                if not isinstance(value,list):raise ValueError('本地历史目录格式无效')
                payload=json.dumps(value,ensure_ascii=False,allow_nan=False)
            except Exception as exc:error='无法读取本地回测历史：'+type(exc).__name__
            finally:
                with self.lock:self.child=None
                try:self.completed.emit(generation,payload,error)
                except RuntimeError:pass
        threading.Thread(target=work,name='backtest-history-catalog',daemon=True).start()

    @QtCore.Slot(int,str,str)
    def _finish(self,generation,payload,error):
        self.running=False
        if self.closing:return
        if generation==self.generation:
            if error:self.failed.emit(error)
            else:self.loaded.emit(payload)
        if self.pending:self._start()

    @QtCore.Slot()
    def close(self):
        self.closing=True;self.pending=None
        with self.lock:
            if self.child is not None and self.child.poll() is None:self.child.terminate()
