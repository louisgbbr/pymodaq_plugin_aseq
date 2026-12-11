"""Low-level driver for the ASEQ LR1 spectrometer (adcDLL1.dll, x86 only)."""
import ctypes as C
import struct
import time

import numpy as np

DEFAULT_DLL_PATH = r"C:\Users\DQML-LAB\Documents\aseq control\adcDLL1.dll"

N_PIX = 3653              # elements of the spectrum array
START_PIX, END_PIX = 0, 3652
TOT_START, TOT_END = 33, 3685
T_UNIT_MS = 2.375         # exposure time (ms) = 2.375 * N

REPORT_LEN = 65
BUF_LEN = 4096            # real allocated size of the DLL report buffers (safety margin)
SPEC_BUF_LEN = 8192       # real allocated size of the spectrum buffer (safety margin)
STATUS_IDX = 3
FLASH_OFF = 0


class LR1:
    def __init__(self, dll_path=DEFAULT_DLL_PATH, dev_number=1):
        if struct.calcsize("P") * 8 != 32:
            raise RuntimeError("adcDLL1.dll is 32-bit: run PyMoDAQ in a 32-bit Python")
        self.dll = C.CDLL(dll_path)          # cdecl
        d = self.dll
        d.Device_List_and_Init.argtypes = [C.c_ubyte]
        d.Device_List_and_Init.restype = C.c_ubyte
        d.DevDetect.argtypes = [C.POINTER(C.c_ubyte)]
        d.DevDetect.restype = None
        for name in ("ReadAndWriteToDevice", "ReadAndWriteToDevice_new"):
            f = getattr(d, name)
            f.argtypes = [C.c_void_p, C.c_void_p, C.c_int]
            f.restype = C.c_void_p
        d.GetSpectra.argtypes = [C.POINTER(C.c_int16), C.c_ubyte, C.c_uint16, C.c_uint16,
                                 C.c_ubyte, C.c_ubyte, C.c_uint16, C.c_uint16]
        d.GetSpectra.restype = C.c_int

        # Persistent buffers: allocated once, never freed while the DLL may use them
        self._out = (C.c_ubyte * BUF_LEN)()
        self._inp = (C.c_ubyte * BUF_LEN)()
        self._spec = (C.c_int16 * SPEC_BUF_LEN)()

        n = d.Device_List_and_Init(0)
        if n == 0:
            raise RuntimeError("No LR1 found")
        self.n_devices = n
        d.Device_List_and_Init(dev_number)
        flag = C.c_ubyte(0)
        d.DevDetect(C.byref(flag))
        self._dev_det = 0 if flag.value else 1   # 1 = DLL initialises on next command
        self.fast = 0
        self.exposure_ms = None

    # -- low-level HID command ------------------------------------------------
    def _cmd(self, bytes_by_index, new=True):
        C.memset(self._out, 0, BUF_LEN)
        C.memset(self._inp, 0, BUF_LEN)
        for i, v in bytes_by_index.items():
            self._out[i] = v
        f = self.dll.ReadAndWriteToDevice_new if new else self.dll.ReadAndWriteToDevice
        f(self._inp, self._out, self._dev_det)
        self._dev_det = 0
        return bytes(self._inp[:REPORT_LEN])

    # -- flash ----------------------------------------------------------------
    def read_flash(self, address, n_bytes):
        cycles = int(n_bytes / 64) + 1
        data = b""
        for j in range(cycles):
            a = address + j * 64
            rep = self._cmd({1: 161, 2: (a >> 16) & 255, 3: (a >> 8) & 255, 4: a & 255}, new=True)
            data += rep[FLASH_OFF:FLASH_OFF + 64]
        return data[:n_bytes]

    def calibration(self):
        raw = self.read_flash(0, 80)
        coeffs = [raw[i:i + 16].split(b"\0")[0].decode("ascii", "replace").strip()
                  for i in range(0, 80, 16)]
        return dict(zip("A B C a b".split(), coeffs))

    def wavelength_axis(self):
        """lambda = A*x^2 + B*x + C, x = pixel index."""
        cal = self.calibration()
        x = np.arange(N_PIX)
        return float(cal["A"]) * x ** 2 + float(cal["B"]) * x + float(cal["C"])

    def correction_spectrum(self):
        raw = self.read_flash(4096, 7306)
        return np.frombuffer(raw, dtype="<u2")[:N_PIX].astype(float) / 32768.0

    # -- acquisition ----------------------------------------------------------
    def set_exposure(self, ms):
        self.exposure_ms = ms

    def actual_exposure_ms(self):
        n = max(1, min(int(round(self.exposure_ms / T_UNIT_MS)), 0xFFFF))
        return n * T_UNIT_MS

    def _start(self, scans=1, blank=0, use_trigger=0, keep_trigger=0):
        n = max(1, min(int(round(self.exposure_ms / T_UNIT_MS)), 0xFFFF))
        self._cmd({1: 1, 2: n & 255, 3: scans, 4: blank, 5: 1,
                   6: int(use_trigger) + 2 * int(keep_trigger), 7: (n >> 8) & 255})
        return n * T_UNIT_MS

    def acquire(self, timeout_s=30.0):
        """One spectrum (raw counts as float array of N_PIX)."""
        t_exp = self._start(scans=1) / 1000.0
        time.sleep(t_exp * 5)
        t0 = time.time()
        while self._cmd({1: 2})[STATUS_IDX] == 1:         # 1 = still exposing
            if time.time() - t0 > timeout_s:
                raise TimeoutError("acquisition did not finish")
            time.sleep(0.002)
        self._cmd({1: 3})                                  # reset address
        self.dll.GetSpectra(self._spec, 1, START_PIX, END_PIX, self.fast, 0, TOT_START, TOT_END)
        self._cmd({1: 3})                                  # reset address after the read
        return np.frombuffer(self._spec, dtype=np.int16)[:N_PIX].astype(float)

    def acquire_average(self, n_avg, stop_flag=None):
        """Mean of n_avg spectra; stop_flag() -> True aborts (returns None if no spectrum)."""
        acc, n = np.zeros(N_PIX), 0
        for _ in range(int(n_avg)):
            if stop_flag is not None and stop_flag():
                break
            acc += self.acquire()
            n += 1
        return acc / n if n else None
