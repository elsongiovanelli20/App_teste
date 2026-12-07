"""Código da instalação: identifica a máquina do servidor para vincular a licença.

Windows: MachineGuid (registro) + número de série do volume do sistema.
Outros SO (desenvolvimento): /etc/machine-id.
Pode ser fixado com TP_FINGERPRINT_OVERRIDE apenas quando TP_DEV_MODE=true.
"""
from __future__ import annotations

import base64
import hashlib
import os
import platform
from functools import lru_cache


def _windows_sources() -> list[str]:
    import ctypes
    import winreg  # type: ignore[import-not-found]

    out: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            out.append(str(winreg.QueryValueEx(k, "MachineGuid")[0]))
    except OSError:
        pass
    serial = ctypes.c_uint32()
    drive = os.environ.get("SystemDrive", "C:") + "\\"
    if ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(drive), None, 0, ctypes.byref(serial),
                                                   None, None, None, 0):
        out.append(f"{serial.value:08X}")
    return out


def _posix_sources() -> list[str]:
    for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            v = open(p, encoding="ascii").read().strip()
            if v:
                return [v]
        except OSError:
            continue
    return [platform.node()]


@lru_cache
def installation_code() -> str:
    if os.environ.get("TP_DEV_MODE", "").lower() == "true" and os.environ.get("TP_FINGERPRINT_OVERRIDE"):
        return os.environ["TP_FINGERPRINT_OVERRIDE"]
    parts = _windows_sources() if os.name == "nt" else _posix_sources()
    digest = hashlib.sha256(("testpilot|" + "|".join(parts)).encode()).digest()
    code = base64.b32encode(digest).decode().rstrip("=")[:16]
    return "TPA-" + "-".join(code[i:i + 4] for i in range(0, 16, 4))
