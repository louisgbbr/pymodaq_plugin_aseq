"""32-bit helper process: owns adcDLL1.dll and serves commands over a local socket.

Started by aseq_lr1_client.LR1Remote with the 32-bit Python (e.g. the aseq32 env).
Only needs numpy; do not import pymodaq here.
"""
import faulthandler
import os
import sys
import traceback
from multiprocessing.connection import Listener

faulthandler.enable()

from aseq_lr1_wrapper import LR1  # same folder (script dir is on sys.path)


def main():
    port = int(sys.argv[1])
    authkey = bytes.fromhex(os.environ["ASEQ_AUTHKEY"])
    lr = None
    with Listener(("127.0.0.1", port), authkey=authkey) as listener:
        conn = listener.accept()
    while True:
        try:
            msg = conn.recv()
        except EOFError:
            break
        cmd = msg.get("cmd")
        try:
            if cmd == "init":
                lr = LR1(dll_path=msg["dll_path"], dev_number=msg["dev_number"])
                res = {"n_devices": lr.n_devices,
                       "wavelength": lr.wavelength_axis().tobytes()}
            elif cmd == "set_exposure":
                lr.set_exposure(msg["ms"])
                res = {"actual": lr.actual_exposure_ms()}
            elif cmd == "acquire":
                res = {"spectrum": lr.acquire().tobytes()}
            elif cmd == "quit":
                conn.send({"ok": True, "result": {}})
                break
            else:
                raise ValueError(f"unknown command {cmd!r}")
            conn.send({"ok": True, "result": res})
        except Exception:
            conn.send({"ok": False, "error": traceback.format_exc()})


if __name__ == "__main__":
    main()
