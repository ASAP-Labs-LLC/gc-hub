"""DDEML client over ctypes (spec §4): one DDE instance, one conversation
per topic (SYSTEM, CPWAIT, CPNOWAIT); request data is CF_TEXT, decoded
cp1252.

Windows only: user32 is bound inside ``_load_api()``, which runs when a
DdeTransport is created, so this module imports anywhere. DDEML ties an
instance to the thread that created it: every call must come from that
thread (the bridge thread), and the transport checks it. Pending window
messages for DDEML's hidden windows are dispatched before each transaction
(a server's terminate, a late ack), since the bridge thread has no message
loop of its own.

Commands go to the Unicode (DdeInitializeW) instance as UTF-16-LE text with
a double-NUL terminator (``execute_data``), which is what a Unicode DDEML
client hands a server; phase 0 confirms ChemStation runs them (GC-2)."""
from __future__ import annotations

import logging
import sys
import threading

from . import rules
from .transport import DdeError, DdeNoServer, DdeTimeout, Transport, check_execute, check_request

log = logging.getLogger("gc_agent.chemstation.dde")

CF_TEXT = 1
CP_WINUNICODE = 1200
APPCMD_CLIENTONLY = 0x00000010
CBF_SKIP_ALLNOTIFICATIONS = 0x003C0000
XCLASS_DATA = 0x2000
XCLASS_FLAGS = 0x4000
XTYP_REQUEST = 0x00B0 | XCLASS_DATA
XTYP_EXECUTE = 0x0050 | XCLASS_FLAGS
PM_REMOVE = 0x0001
DMLERR_NO_ERROR = 0
DMLERR_NO_CONV_ESTABLISHED = 0x400A
DMLERR_SERVER_DIED = 0x400E
DMLERR_TIMEOUTS = (0x4000, 0x4002, 0x4005, 0x400B, 0x4010)
DMLERR_NAMES = {
    0x4000: "ADVACKTIMEOUT", 0x4001: "BUSY", 0x4002: "DATAACKTIMEOUT",
    0x4003: "DLL_NOT_INITIALIZED", 0x4004: "DLL_USAGE", 0x4005: "EXECACKTIMEOUT",
    0x4006: "INVALIDPARAMETER", 0x4007: "LOW_MEMORY", 0x4008: "MEMORY_ERROR",
    0x4009: "NOTPROCESSED", 0x400A: "NO_CONV_ESTABLISHED", 0x400B: "POKEACKTIMEOUT",
    0x400C: "POSTMSG_FAILED", 0x400D: "REENTRANCY", 0x400E: "SERVER_DIED",
    0x400F: "SYS_ERROR", 0x4010: "UNADVACKTIMEOUT", 0x4011: "UNFOUND_QUEUE_ID",
}
# XTYP_EXECUTE data on the Unicode (DdeInitializeW) instance: UTF-16-LE plus
# a two-byte NUL. Phase 0 confirms ChemStation runs commands sent this way.
EXECUTE_ENCODING = "utf-16-le"
REQUEST_TIMEOUT_MS = 5000
MAX_DATA = 64 * 1024

_api = None
_api_lock = threading.Lock()


def execute_data(command):
    """The bytes an XTYP_EXECUTE carries for *command*."""
    return command.encode(EXECUTE_ENCODING) + b"\0\0"


def errname(code):
    return "DMLERR_%s (0x%04x)" % (DMLERR_NAMES.get(code, "UNKNOWN"), code)


def _load_api():
    """Bind user32's DDEML functions once. Raises DdeError off Windows."""
    global _api
    with _api_lock:
        if _api is not None:
            return _api
        if sys.platform != "win32":
            raise DdeError("DDE needs Windows")
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        HSZ = ctypes.c_void_p
        HCONV = ctypes.c_void_p
        HDDEDATA = ctypes.c_void_p
        CALLBACK = ctypes.WINFUNCTYPE(HDDEDATA, wintypes.UINT, wintypes.UINT, HCONV, HSZ, HSZ,
                                      HDDEDATA, ctypes.c_size_t, ctypes.c_size_t)
        u.DdeInitializeW.argtypes = [ctypes.POINTER(wintypes.DWORD), CALLBACK, wintypes.DWORD,
                                     wintypes.DWORD]
        u.DdeInitializeW.restype = wintypes.UINT
        u.DdeCreateStringHandleW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_int]
        u.DdeCreateStringHandleW.restype = HSZ
        u.DdeFreeStringHandle.argtypes = [wintypes.DWORD, HSZ]
        u.DdeFreeStringHandle.restype = wintypes.BOOL
        u.DdeConnect.argtypes = [wintypes.DWORD, HSZ, HSZ, ctypes.c_void_p]
        u.DdeConnect.restype = HCONV
        u.DdeClientTransaction.argtypes = [ctypes.c_void_p, wintypes.DWORD, HCONV, HSZ,
                                           wintypes.UINT, wintypes.UINT, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD)]
        u.DdeClientTransaction.restype = HDDEDATA
        u.DdeGetData.argtypes = [HDDEDATA, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        u.DdeGetData.restype = wintypes.DWORD
        u.DdeFreeDataHandle.argtypes = [HDDEDATA]
        u.DdeFreeDataHandle.restype = wintypes.BOOL
        u.DdeDisconnect.argtypes = [HCONV]
        u.DdeDisconnect.restype = wintypes.BOOL
        u.DdeUninitialize.argtypes = [wintypes.DWORD]
        u.DdeUninitialize.restype = wintypes.BOOL
        u.DdeGetLastError.argtypes = [wintypes.DWORD]
        u.DdeGetLastError.restype = wintypes.UINT
        u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                   wintypes.UINT, wintypes.UINT]
        u.PeekMessageW.restype = wintypes.BOOL
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        _api = (ctypes, wintypes, u, CALLBACK)
        return _api


class DdeTransport(Transport):
    def __init__(self, service, request_timeout_ms=REQUEST_TIMEOUT_MS):
        # v9.0.1, the last line of defence: no DDE instance (DdeInitializeW) while
        # the bridge is locked; refused before user32 is even loaded
        if rules.BRIDGE_LOCKED:
            raise DdeError(rules.BRIDGE_LOCKED_TEXT)
        if not isinstance(service, str) or not service:
            raise ValueError("bad DDE service %r" % (service,))
        self.service = service
        self.request_timeout_ms = request_timeout_ms
        self._closed = False
        self._thread = threading.get_ident()
        self._ctypes, self._wt, self._u, callback_type = _load_api()
        self._callback = callback_type(lambda *_args: 0)   # kept alive with the instance
        self._inst = self._wt.DWORD(0)
        rc = self._u.DdeInitializeW(self._ctypes.byref(self._inst), self._callback,
                                    APPCMD_CLIENTONLY | CBF_SKIP_ALLNOTIFICATIONS, 0)
        if rc != DMLERR_NO_ERROR:
            raise DdeError("DdeInitializeW failed: %s" % errname(rc))
        self._hsz = {}
        self._convs = {}

    # ── helpers ───────────────────────────────────────────────────────────
    def _own_thread(self):
        if self._closed:
            raise DdeError("the DDE transport is closed")
        if threading.get_ident() != self._thread:
            raise DdeError("a DDE instance belongs to the thread that created it")

    def _pump(self):
        msg = self._wt.MSG()
        for _ in range(1000):
            if not self._u.PeekMessageW(self._ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                return
            self._u.TranslateMessage(self._ctypes.byref(msg))
            self._u.DispatchMessageW(self._ctypes.byref(msg))

    def _last(self):
        return self._u.DdeGetLastError(self._inst.value)

    def _string(self, s):
        h = self._hsz.get(s)
        if h is None:
            h = self._u.DdeCreateStringHandleW(self._inst.value, s, CP_WINUNICODE)
            if not h:
                raise DdeError("DdeCreateStringHandleW(%r) failed: %s" % (s, errname(self._last())))
            self._hsz[s] = h
        return h

    def _conv(self, topic):
        c = self._convs.get(topic)
        if c:
            return c
        c = self._u.DdeConnect(self._inst.value, self._string(self.service), self._string(topic),
                               None)
        if not c:
            code = self._last()
            if code in (DMLERR_NO_CONV_ESTABLISHED, DMLERR_SERVER_DIED):
                raise DdeNoServer("no DDE server %r for topic %s (is ChemStation running?)"
                                  % (self.service, topic))
            raise DdeError("DdeConnect(%r, %s) failed: %s" % (self.service, topic, errname(code)))
        self._convs[topic] = c
        return c

    def _drop(self, topic):
        c = self._convs.pop(topic, None)
        if c:
            self._u.DdeDisconnect(c)

    def _fail(self, topic, what):
        code = self._last()
        self._drop(topic)
        if code in DMLERR_TIMEOUTS:
            return DdeTimeout("%s timed out: %s" % (what, errname(code)))
        if code in (DMLERR_NO_CONV_ESTABLISHED, DMLERR_SERVER_DIED):
            return DdeNoServer("%s: ChemStation stopped answering (%s)" % (what, errname(code)))
        return DdeError("%s failed: %s" % (what, errname(code)))

    # ── Transport ─────────────────────────────────────────────────────────
    def request(self, topic, item):
        check_request(topic, item)
        self._own_thread()
        self._pump()
        conv = self._conv(topic)
        result = self._wt.DWORD(0)
        h = self._u.DdeClientTransaction(None, 0, conv, self._string(item), CF_TEXT, XTYP_REQUEST,
                                         self.request_timeout_ms, self._ctypes.byref(result))
        if not h:
            raise self._fail(topic, "DDE request %s %s" % (topic, item))
        try:
            n = min(self._u.DdeGetData(h, None, 0, 0), MAX_DATA)
            if n <= 0:
                return ""
            buf = self._ctypes.create_string_buffer(n)
            got = self._u.DdeGetData(h, buf, n, 0)
            raw = buf.raw[:got]
        finally:
            self._u.DdeFreeDataHandle(h)
        return raw.split(b"\0", 1)[0].decode("cp1252", "replace").strip()

    def execute(self, topic, command, wait, timeout_s):
        check_execute(topic, command, wait, timeout_s)
        self._own_thread()
        self._pump()
        conv = self._conv(topic)
        data = execute_data(command)
        buf = self._ctypes.create_string_buffer(data, len(data))
        result = self._wt.DWORD(0)
        h = self._u.DdeClientTransaction(buf, len(data), conv, None, CF_TEXT, XTYP_EXECUTE,
                                         int(timeout_s * 1000), self._ctypes.byref(result))
        if not h:
            raise self._fail(topic, "DDE execute on %s" % topic)

    def close(self):
        if self._closed:
            return
        if threading.get_ident() != self._thread:
            log.warning("DDE transport closed from another thread; left to the process exit")
            self._closed = True
            return
        for topic in list(self._convs):
            self._drop(topic)
        for h in self._hsz.values():
            self._u.DdeFreeStringHandle(self._inst.value, h)
        self._hsz.clear()
        self._u.DdeUninitialize(self._inst.value)
        self._closed = True
