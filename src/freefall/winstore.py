"""Windows: tray-app settings file and API keys in Windows Credential Manager.

The Windows twin of the Mac app's UserDefaults + login Keychain. Keys are
generic credentials named "ai.freefall.app/<ENV_VAR>" (for example
ai.freefall.app/OPENROUTER_API_KEY), stored per user and encrypted by Windows.
They are handed only to the brain process the tray app starts, as that
process's environment, never written to files or logs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

SERVICE = os.environ.get("FREEFALL_KEYCHAIN_SERVICE") or "ai.freefall.app"


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Freefall"


def settings_path() -> Path:
    return app_dir() / "settings.json"


DEFAULT_SETTINGS = {
    "provider": "demo",  # one of cli.APP_PROVIDERS keys
    "model": "",  # model name for that provider ("" = the provider's default)
    "decider": "local",
    "stt": "",
    "live": False,
    "hotkey": "ctrl+space",
    "display": 0,
}


def load_settings() -> dict:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**DEFAULT_SETTINGS, **data}
    except (OSError, ValueError):
        pass
    return dict(DEFAULT_SETTINGS)


def save_settings(settings: dict) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------ Credential Manager
def _cred_api():
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
        ]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.CredReadW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(ctypes.POINTER(CREDENTIAL)))
    adv.CredWriteW.argtypes = (ctypes.POINTER(CREDENTIAL), wintypes.DWORD)
    adv.CredDeleteW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    adv.CredFree.argtypes = (ctypes.c_void_p,)
    return ctypes, adv, CREDENTIAL


CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2


def _target(account: str) -> str:
    return f"{SERVICE}/{account}"


def get_secret(account: str) -> str | None:
    ctypes, adv, CREDENTIAL = _cred_api()
    p = ctypes.POINTER(CREDENTIAL)()
    if not adv.CredReadW(_target(account), CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
        return None
    try:
        c = p.contents
        raw = bytes(c.CredentialBlob[: c.CredentialBlobSize])
        return raw.decode("utf-16-le")
    finally:
        adv.CredFree(p)


def secret_exists(account: str) -> bool:
    return get_secret(account) is not None


def set_secret(account: str, value: str) -> None:
    ctypes, adv, CREDENTIAL = _cred_api()
    blob = value.encode("utf-16-le")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = CREDENTIAL()
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = _target(account)
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = account
    if not adv.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(ctypes.get_last_error(), "could not save the key in Windows Credential Manager")


def delete_secret(account: str) -> bool:
    _ctypes, adv, _ = _cred_api()
    return bool(adv.CredDeleteW(_target(account), CRED_TYPE_GENERIC, 0))
