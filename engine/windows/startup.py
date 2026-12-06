"""Start GeezFlow with Windows — Phase 4.

Windows-only implementation via the per-user Registry Run key::

    HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
    value "GeezFlow" = "<path to the installed app>"

No admin rights are needed (HKCU, not HKLM) and nothing runs for
other users. The value is the quoted path of the running executable:
in the packaged app that is GeezFlow.exe itself; when run from source
it is the Python interpreter, which is why the Settings toggle says
so on non-Windows systems.

Platform guard: on non-Windows the module loads, ``available`` is
False, ``is_enabled()`` returns False and ``set_enabled()`` returns
False without touching the registry. Tests inject a fake ``winreg``
module to exercise the toggle logic headlessly. The real registry
write needs Windows verification — see ``docs/phase4.md``.
"""

import sys

try:
    import winreg
except ImportError:  # non-Windows: no winreg module at all
    winreg = None

WINDOWS = sys.platform == "win32"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "GeezFlow"


def _available() -> bool:
    return WINDOWS and winreg is not None


available = _available()


def installed_exe_path() -> str:
    """Path the Run value should point at (the running executable)."""
    return sys.executable


def run_key_value(exe_path: str | None = None) -> str:
    """The exact Run-key value for an exe path (quoted, one string)."""
    exe = exe_path or installed_exe_path()
    return f'"{exe}"'


def is_enabled(exe_path: str | None = None) -> bool:
    """True when the Run key currently points at this app."""
    if not _available():
        return False
    assert winreg is not None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH,
                            0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, VALUE_NAME)
    except OSError:
        return False
    return value == run_key_value(exe_path)


def set_enabled(enabled: bool, exe_path: str | None = None) -> bool:
    """Create (True) or remove (False) the Run entry.

    Returns False on non-Windows (nothing was changed) and True when
    the registry now matches the request. Raises OSError only on a
    real registry failure on Windows.
    """
    if not _available():
        return False
    assert winreg is not None
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH,
                        0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ,
                              run_key_value(exe_path))
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass  # already absent: the requested state
    return True
