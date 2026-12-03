"""Operate an observed native file dialog outside QQ's accessible tree."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time

from .atspi import UiError


class NativeFileDialog:
    def __init__(self, native_input, pid, titles):
        self.input = native_input
        self.x = native_input.x
        self.pid = pid
        self.titles = frozenset(titles)
        self.window = None
        self.staged = None
        self.x.XFetchName.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)]
        self.x.XFetchName.restype = ctypes.c_int
        self.x.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x.XGetSelectionOwner.restype = ctypes.c_ulong

    def _open(self):
        display = self.x.XOpenDisplay(os.environ.get('DISPLAY', '').encode())
        if not display:
            raise UiError('Could not open the calibrated desktop')
        return display

    def _find(self, display):
        focus, revert = ctypes.c_ulong(), ctypes.c_int()
        self.x.XGetInputFocus(display, ctypes.byref(focus), ctypes.byref(revert))
        for _ in range(8):
            if focus.value <= 1:
                break
            if self.input._pid(display, focus.value) == self.pid and self._title(display, focus.value) in self.titles:
                return focus.value
            root, parent, count = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
            children = ctypes.POINTER(ctypes.c_ulong)()
            found = self.x.XQueryTree(display, focus.value, ctypes.byref(root), ctypes.byref(parent),
                                     ctypes.byref(children), ctypes.byref(count))
            if children:
                self.x.XFree(children)
            if not found or parent.value in (0, root.value, focus.value):
                break
            focus = parent
        return None

    def _title(self, display, window):
        # GTK file-selection dialogs may expose only the EWMH UTF-8
        # name when the title cannot be converted to legacy Latin-1.
        atom = self.x.XInternAtom(display, b'_NET_WM_NAME', True)
        data = ctypes.c_void_p()
        if atom:
            kind, size, rest = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
            format_bits = ctypes.c_int()
            try:
                status = self.x.XGetWindowProperty(
                    display, window, atom, 0, 64, False, 0, ctypes.byref(kind), ctypes.byref(format_bits),
                    ctypes.byref(size), ctypes.byref(rest), ctypes.byref(data),
                )
                if status == 0 and data.value and format_bits.value == 8 and not rest.value:
                    return ctypes.string_at(data, size.value).decode('utf-8', errors='replace')
            finally:
                if data.value:
                    self.x.XFree(data)
        data = ctypes.c_void_p()
        try:
            if self.x.XFetchName(display, window, ctypes.byref(data)) and data.value:
                return ctypes.string_at(data).decode(errors='replace')
            return ''
        finally:
            if data.value:
                self.x.XFree(data)

    def wait(self, seconds=3):
        deadline = time.monotonic() + seconds
        display = self._open()
        try:
            while time.monotonic() < deadline:
                self.window = self._find(display)
                if self.window is not None:
                    return
                time.sleep(.05)
        finally:
            self.x.XCloseDisplay(display)
        raise UiError('The expected QQ file dialog did not receive focus')

    def _shortcut(self, key, *, ctrl=False):
        display = self._open()
        try:
            self.input._idle_keyboard(display)
            if self.window is None or self._find(display) != self.window:
                raise UiError('The verified QQ file dialog is no longer focused')
            symbols = (0xffe3, key) if ctrl else (key,)
            codes = [self.x.XKeysymToKeycode(display, symbol) for symbol in symbols]
            if not all(codes):
                raise UiError('The file-dialog shortcut is unavailable')
            pressed = []
            try:
                for code in codes:
                    if not self.input.xt.XTestFakeKeyEvent(display, code, True, 0):
                        raise UiError('The desktop rejected a file-dialog key')
                    pressed.append(code)
            finally:
                for code in reversed(pressed):
                    self.input.xt.XTestFakeKeyEvent(display, code, False, 0)
                self.x.XSync(display, False)
        finally:
            self.x.XCloseDisplay(display)

    def cancel(self):
        self.staged = None
        # With the location entry open, GTK may use the first Escape to
        # dismiss that entry. Only repeat while this exact dialog is focused.
        for _ in range(2):
            self._shortcut(0xff1b)
            deadline = time.monotonic() + .6
            while time.monotonic() < deadline:
                if not self.focused():
                    return
                time.sleep(.05)
        raise UiError('The verified QQ file dialog remained open after cancellation')

    def focused(self):
        if self.window is None:
            return False
        display = self._open()
        try:
            return self._find(display) == self.window
        finally:
            self.x.XCloseDisplay(display)

    def _selection_owner(self):
        display = self._open()
        try:
            atom = self.x.XInternAtom(display, b'CLIPBOARD', True)
            return self.x.XGetSelectionOwner(display, atom) if atom else 0
        finally:
            self.x.XCloseDisplay(display)

    def stage_path(self, path):
        """Type and read back an exact local path. This cannot accept the dialog."""
        self.staged = None
        if not isinstance(path, str) or not Path(path).is_absolute() or any(ch in path for ch in '\r\n\0'):
            raise UiError('Expected an absolute, single-line file path')
        self._shortcut(ord('l'), ctrl=True)
        self._shortcut(ord('a'), ctrl=True)
        # GTK startup can stall while the native picker first takes focus.
        owner = self.input._clipboard_owner(path, startup_timeout=10)
        try:
            old = self._selection_owner()
            if not old:
                raise UiError('The clipboard helper did not publish the file path')
            self._shortcut(ord('v'), ctrl=True)
            time.sleep(.1)
            self._shortcut(ord('a'), ctrl=True)
            self._shortcut(ord('c'), ctrl=True)
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                new = self._selection_owner()
                if new and new != old:
                    break
                time.sleep(.05)
            else:
                raise UiError('The file dialog did not copy its input for verification')
            reader = (
                "import gi,sys; gi.require_version('Gtk','3.0'); gi.require_version('Gdk','3.0'); "
                "from gi.repository import Gtk,Gdk; Gtk.init([]); "
                "sys.stdout.buffer.write((Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)"
                ".wait_for_text() or '').encode())"
            )
            try:
                result = subprocess.run([sys.executable, '-c', reader], check=True, capture_output=True, timeout=3)
            except (subprocess.SubprocessError, OSError) as error:
                raise UiError('Could not read back the file-dialog path') from error
            if result.stdout != path.encode():
                raise UiError('The file-dialog path did not match; nothing was submitted')
            self.staged = (path, new)
        finally:
            self.input._stop_owner(owner)

    def accept(self, path, verify_conversation):
        staged = self.staged
        self.staged = None
        if staged is None or staged[0] != path or staged[1] != self._selection_owner():
            raise UiError('The validated file selection changed before submission')
        verify_conversation()
        self._shortcut(0xff0d)
