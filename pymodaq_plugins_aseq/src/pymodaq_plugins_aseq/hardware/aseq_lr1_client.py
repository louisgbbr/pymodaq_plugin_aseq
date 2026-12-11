"""64-bit side: starts the 32-bit helper process and talks to it (same API as LR1)."""
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from multiprocessing.connection import Client

import numpy as np

from pymodaq_plugins_aseq.hardware.aseq_lr1_wrapper import N_PIX

SERVER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aseq_lr1_server.py")
DEFAULT_PYTHON32 = r"C:\Python\Miniconda\envs\aseq32\python.exe"


class LR1Remote:
    def __init__(self, python32=DEFAULT_PYTHON32, dll_path=None, dev_number=1,
                 server_path=SERVER_PATH, startup_timeout=15.0):
        if not os.path.isfile(python32):
            raise FileNotFoundError(f"32-bit python not found: {python32}")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        authkey = secrets.token_bytes(16)
        env = dict(os.environ, ASEQ_AUTHKEY=authkey.hex())
        self._log = tempfile.NamedTemporaryFile(prefix="aseq_lr1_", suffix=".log", delete=False)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen([python32, server_path, str(port)], env=env,
                                      stdout=self._log, stderr=subprocess.STDOUT,
                                      creationflags=flags)
        self._conn = None
        t0 = time.time()
        while self._conn is None:
            if self._proc.poll() is not None:
                raise RuntimeError("32-bit helper exited at startup:\n" + self._log_tail())
            try:
                self._conn = Client(("127.0.0.1", port), authkey=authkey)
            except (ConnectionRefusedError, OSError):
                if time.time() - t0 > startup_timeout:
                    self.close()
                    raise TimeoutError("32-bit helper did not start:\n" + self._log_tail())
                time.sleep(0.1)
        kw = {"dll_path": dll_path, "dev_number": dev_number}
        res = self._call({"cmd": "init", **{k: v for k, v in kw.items() if v is not None}})
        self.n_devices = res["n_devices"]
        self._wl = np.frombuffer(res["wavelength"], dtype=np.float64).copy()
        self.exposure_ms = None

    def _log_tail(self, n=2000):
        try:
            self._log.flush()
            with open(self._log.name, "r", errors="replace") as f:
                return f.read()[-n:]
        except Exception:
            return ""

    def _call(self, msg, timeout=60.0):
        try:
            self._conn.send(msg)
            if not self._conn.poll(timeout):
                raise TimeoutError(f"no answer from 32-bit helper to {msg['cmd']!r}")
            ans = self._conn.recv()
        except (EOFError, OSError):
            raise RuntimeError("32-bit helper died:\n" + self._log_tail())
        if not ans["ok"]:
            raise RuntimeError("32-bit helper error:\n" + ans["error"])
        return ans["result"]

    def wavelength_axis(self):
        return self._wl

    def set_exposure(self, ms):
        self.exposure_ms = ms
        self._actual = self._call({"cmd": "set_exposure", "ms": ms})["actual"]

    def actual_exposure_ms(self):
        return self._actual

    def acquire(self):
        res = self._call({"cmd": "acquire"}, timeout=60.0 + 10 * (self.exposure_ms or 0) / 1000)
        return np.frombuffer(res["spectrum"], dtype=np.float64).copy()

    def acquire_average(self, n_avg, stop_flag=None):
        acc, n = np.zeros(N_PIX), 0
        for _ in range(int(n_avg)):
            if stop_flag is not None and stop_flag():
                break
            acc += self.acquire()
            n += 1
        return acc / n if n else None

    def close(self):
        try:
            if self._conn is not None:
                self._call({"cmd": "quit"}, timeout=3)
        except Exception:
            pass
        try:
            try:
                self._proc.wait(2)
            except subprocess.TimeoutExpired:
                self._proc.terminate()
        except Exception:
            pass
        self._conn = None
