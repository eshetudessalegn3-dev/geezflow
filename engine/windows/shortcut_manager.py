"""Windows global hotkeys — Phase 4.

Global hotkeys via the proper Windows API (``user32.RegisterHotKey`` /
``UnregisterHotKey``), NOT a low-level keyboard hook. The hotkey is
delivered to this thread as a ``WM_HOTKEY`` message, which
:class:`ShortcutManager` picks up as a Qt native event filter.

Platform guard: on non-Windows the module loads, ``available`` is
False, and ``register()`` is a no-op returning False — ``windll`` is
never touched. Tests inject a fake ``user32`` object to exercise the
registration-table logic headlessly.

Actual hotkey *firing* needs Windows verification: nothing on this
Linux build machine can deliver a WM_HOTKEY. See ``docs/phase4.md``
for the exact checklist.

Default: ``Ctrl+Alt+A`` switches the input language
(English / Amharic phonetic). The user can change it in Settings;
it is stored in SQLite as ``language_switch_hotkey``.
"""

import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QObject

WINDOWS = sys.platform == "win32"
WM_HOTKEY = 0x0312

MOD_ALT = 0x1
MOD_CONTROL = 0x2
MOD_SHIFT = 0x4
MOD_WIN = 0x8

DEFAULT_LANGUAGE_HOTKEY = "Ctrl+Alt+A"

_MODIFIER_NAMES = {
    "ctrl": MOD_CONTROL, "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN, "meta": MOD_WIN, "super": MOD_WIN,
    "windows": MOD_WIN,
}
# Canonical display order for format_shortcut().
_MODIFIER_ORDER = (
    ("Ctrl", MOD_CONTROL), ("Alt", MOD_ALT),
    ("Shift", MOD_SHIFT), ("Win", MOD_WIN),
)

_NAMED_KEYS = {
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "esc": 0x1B, "escape": 0x1B, "backspace": 0x08, "delete": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21,
    "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25,
    "right": 0x27, "capslock": 0x14,
}


def _key_name(vk: int) -> str:
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    for name, code in _NAMED_KEYS.items():
        if code == vk:
            return name.capitalize()
    return f"VK_{vk:#x}"


def parse_shortcut(text: str) -> tuple[int, int]:
    """Parse e.g. ``"Ctrl+Alt+A"`` into (modifiers, virtual-key code).

    At least one modifier is required (a bare key must never be stolen
    globally) and exactly one non-modifier key. Raises ValueError with
    a plain-language message on anything else.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("hotkey is empty — use e.g. Ctrl+Alt+A")
    parts = [p.strip().lower() for p in text.split("+")]
    if any(not p for p in parts):
        raise ValueError(f"invalid hotkey {text!r}: empty part")
    modifiers = 0
    key: str | None = None
    for part in parts:
        if part in _MODIFIER_NAMES:
            flag = _MODIFIER_NAMES[part]
            if modifiers & flag:
                raise ValueError(f"invalid hotkey {text!r}: "
                                 f"modifier {part!r} repeated")
            modifiers |= flag
        elif key is not None:
            raise ValueError(f"invalid hotkey {text!r}: more than one key")
        else:
            key = part
    if not modifiers:
        raise ValueError(f"invalid hotkey {text!r}: needs at least one "
                         f"modifier (Ctrl, Alt, Shift or Win)")
    if key is None:
        raise ValueError(f"invalid hotkey {text!r}: no key given")
    if len(key) == 1 and (key.isalnum()):
        vk = ord(key.upper())
    elif key in _NAMED_KEYS:
        vk = _NAMED_KEYS[key]
    elif key.startswith("f") and key[1:].isdigit():
        number = int(key[1:])
        if not 1 <= number <= 24:
            raise ValueError(f"invalid hotkey {text!r}: no such key {key!r}")
        vk = 0x6F + number
    else:
        raise ValueError(f"invalid hotkey {text!r}: unknown key {key!r}")
    return modifiers, vk


def format_shortcut(modifiers: int, vk: int) -> str:
    """Canonical display form, e.g. ``"Ctrl+Alt+A"``."""
    parts = [name for name, flag in _MODIFIER_ORDER if modifiers & flag]
    parts.append(_key_name(vk))
    return "+".join(parts)


def canonical_shortcut(text: str) -> str:
    """Parse and re-format a shortcut string (validates + normalises)."""
    modifiers, vk = parse_shortcut(text)
    return format_shortcut(modifiers, vk)


class ShortcutManager(QAbstractNativeEventFilter, QObject):
    """Registers Windows global hotkeys and dispatches WM_HOTKEY.

    ``user32`` may be injected (tests pass a fake); by default it is
    ``ctypes.windll.user32`` on Windows and None elsewhere.
    """

    def __init__(self, user32=None, parent=None):
        QObject.__init__(self, parent)
        QAbstractNativeEventFilter.__init__(self)
        if user32 is not None:
            self._user32 = user32
        elif WINDOWS:
            import ctypes
            self._user32 = ctypes.windll.user32
        else:
            self._user32 = None
        self._next_id = 1
        self._by_id: dict[int, tuple[str, object]] = {}
        self._by_text: dict[str, int] = {}

    @property
    def available(self) -> bool:
        """True when a real (or injected) user32 is present."""
        return self._user32 is not None

    def register(self, shortcut_text: str, callback) -> bool:
        """Register a global hotkey; returns False when unavailable.

        Re-registering the same shortcut text replaces its callback.
        Raises ValueError for an unparseable shortcut string, and
        RuntimeError if Windows refuses the registration (e.g. the
        combination is already taken by another program).
        """
        if not self.available:
            return False
        modifiers, vk = parse_shortcut(shortcut_text)
        canonical = format_shortcut(modifiers, vk)
        if canonical in self._by_text:
            hotkey_id = self._by_text[canonical]
            self._by_id[hotkey_id] = (canonical, callback)
            return True
        hotkey_id = self._next_id
        self._next_id += 1
        if not self._user32.RegisterHotKey(None, hotkey_id,
                                           modifiers, vk):
            raise RuntimeError(
                f"Windows refused hotkey {canonical!r}: it may already "
                f"be in use by another program")
        self._by_id[hotkey_id] = (canonical, callback)
        self._by_text[canonical] = hotkey_id
        return True

    def unregister(self, shortcut_text: str) -> bool:
        """Unregister a hotkey by its (canonicalised) text."""
        if not self.available:
            return False
        try:
            modifiers, vk = parse_shortcut(shortcut_text)
        except ValueError:
            return False
        canonical = format_shortcut(modifiers, vk)
        hotkey_id = self._by_text.pop(canonical, None)
        if hotkey_id is None:
            return False
        self._by_id.pop(hotkey_id, None)
        self._user32.UnregisterHotKey(None, hotkey_id)
        return True

    def unregister_all(self) -> None:
        """Unregister every hotkey this manager owns."""
        for shortcut_text in list(self._by_text):
            self.unregister(shortcut_text)

    def registered(self) -> dict[str, int]:
        """Currently registered shortcuts: {canonical text: hotkey id}."""
        return dict(self._by_text)

    def nativeEventFilter(self, eventType, message):  # noqa: N802 - Qt naming
        """Qt native-event hook: dispatch WM_HOTKEY to the callback.

        On Windows, ``message`` is the address of a MSG struct; its
        ``message`` field is WM_HOTKEY (0x0312) and ``wParam`` is the
        hotkey id passed to RegisterHotKey. Returns (handled, 0).
        """
        if not self.available or message is None:
            return False, 0
        try:
            import ctypes
            from ctypes import wintypes

            class MSG(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("message", wintypes.UINT),
                    ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM),
                    ("time", wintypes.DWORD),
                    ("pt", wintypes.POINT),
                ]

            msg = ctypes.cast(int(message),
                              ctypes.POINTER(MSG)).contents
            if msg.message == WM_HOTKEY:
                return self.dispatch_hotkey(msg.wParam), 0
        except (TypeError, ValueError, AttributeError):
            pass
        return False, 0

    def dispatch_hotkey(self, hotkey_id: int) -> bool:
        """Call the callback registered for a hotkey id (WM_HOTKEY path).

        Split out of nativeEventFilter so tests can drive it without a
        real Windows message: on Windows the filter reads wParam from
        the MSG struct and calls this.
        """
        entry = self._by_id.get(hotkey_id)
        if entry is None:
            return False
        entry[1]()
        return True
