import ctypes
from types import SimpleNamespace
import io
import unittest
from unittest.mock import Mock, patch

from qq_desktop.atspi import UiError
from qq_desktop.native_input import X11Clipboard


class NativeInputTests(unittest.TestCase):
    def test_hidden_same_pid_and_geometry_does_not_make_window_ambiguous(self):
        driver = X11Clipboard.__new__(X11Clipboard)
        children = (ctypes.c_ulong * 2)(42, 43)
        driver._pid = Mock(return_value=123)

        def tree(display, window, root, parent, result, count):
            if window == 1:
                ctypes.cast(result, ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)))[0] = children
                count._obj.value = len(children)
            return 1

        def geometry(display, window, root, x, y, width, height, border, depth):
            width._obj.value = 100
            height._obj.value = 100
            return 1

        def attributes(display, window, result):
            result._obj.map_state = 2 if window == 43 else 0
            return 1

        driver.x = SimpleNamespace(
            XDefaultRootWindow=Mock(return_value=1), XQueryTree=tree, XGetGeometry=geometry,
            XTranslateCoordinates=Mock(return_value=1), XFree=Mock(), XGetWindowAttributes=attributes,
        )
        self.assertEqual(driver._window(1, (0, 0, 100, 100), 123), 43)
        driver.x.XGetWindowAttributes = lambda display, window, result: attributes(display, 43, result)
        with self.assertRaisesRegex(UiError, 'ambiguous'):
            driver._window(1, (0, 0, 100, 100), 123)

    def test_reparented_client_raises_its_frame_before_clicking(self):
        driver = X11Clipboard.__new__(X11Clipboard)
        driver._window = Mock(return_value=42)
        driver._idle_keyboard = Mock(return_value=(30, 40))

        def tree(display, window, root, parent, children, count):
            root._obj.value = 1
            parent._obj.value = {42: 20, 20: 1}[window]
            return 1

        driver.x = SimpleNamespace(
            XOpenDisplay=Mock(return_value=1), XDefaultRootWindow=Mock(return_value=1),
            XQueryTree=tree, XRaiseWindow=Mock(), XSetInputFocus=Mock(), XSync=Mock(),
            XCloseDisplay=Mock(),
        )
        driver.xt = SimpleNamespace(XTestFakeMotionEvent=Mock(return_value=1),
                                    XTestFakeButtonEvent=Mock(return_value=1))
        with patch('qq_desktop.native_input.time.sleep'):
            driver.click((20, 30, 20, 20), (0, 0, 100, 100), 123)

        driver.x.XRaiseWindow.assert_called_once_with(1, 20)
        driver.x.XSetInputFocus.assert_called_once_with(1, 42, 2, 0)
        driver._idle_keyboard.assert_called_with(1, expected_frame=20)
        self.assertEqual(driver.xt.XTestFakeButtonEvent.call_count, 2)

    def test_pointer_over_another_frame_is_rejected(self):
        driver = X11Clipboard.__new__(X11Clipboard)

        def query(display, window, root, child, rx, ry, wx, wy, mask):
            child._obj.value = 21
            return 1

        driver.x = SimpleNamespace(XDefaultRootWindow=Mock(return_value=1), XQueryPointer=query)
        with self.assertRaisesRegex(UiError, 'Another window covers'):
            driver._idle_keyboard(1, expected_frame=20)

    def test_held_alt_ctrl_shift_super_and_mouse_are_rejected_without_releasing_them(self):
        d = X11Clipboard.__new__(X11Clipboard)
        for mask in (1, 4, 8, 32, 64, 128, 256, 4096, 0, 2, 16):
            def query(*args): args[-1]._obj.value = mask; return 1
            d.x = SimpleNamespace(XQueryPointer=query, XDefaultRootWindow=lambda _: 1)
            if mask & (1 | 4 | 8 | 32 | 64 | 128 | 0x1f00):
                with self.subTest(mask=mask), self.assertRaises(UiError): d._idle_keyboard(1)
            else: d._idle_keyboard(1)

    def fake_clipboard(self, readback):
        d = X11Clipboard.__new__(X11Clipboard); d.events = []; d.cleared = 0
        d._window = lambda *a: 42; d._idle_keyboard = lambda *a: None
        def focus(display, result, revert): result._obj.value = 42
        d.x = SimpleNamespace(XOpenDisplay=lambda _: 1, XSetInputFocus=lambda *a: None,
                              XSync=lambda *a: None, XGetInputFocus=focus, XCloseDisplay=lambda _: None,
                              XKeysymToKeycode=lambda display, value: 37 if value==0xffe3 else 55)
        def key(*args): d.events.append(args[1:3]); return 1
        d.xt = SimpleNamespace(XTestFakeKeyEvent=key)
        owner=SimpleNamespace(terminate=lambda: setattr(d,'cleared',d.cleared+1),wait=lambda **kw:None)
        def start(text):d.sent_text=text;return owner
        d._clipboard_owner=start
        return d

    def test_unicode_readback_is_independent_and_releases_only_our_keys(self):
        reads = iter(['', '中文\n回执']); d = self.fake_clipboard(None)
        d.paste('中文\n回执', (1, 2, 3, 4), 123, lambda: next(reads))
        self.assertEqual(d.sent_text,'中文\n回执'); self.assertEqual(d.cleared, 1)
        self.assertEqual(d.events, [(37, True), (55, True), (55, False), (55, False), (37, False)])

    def test_clipboard_readback_deadline_stops_the_separate_owner(self):
        d = self.fake_clipboard(None)
        with patch('qq_desktop.native_input.time.monotonic', side_effect=[0, 1, 2, 5]), patch('qq_desktop.native_input.time.sleep'):
            with self.assertRaises(UiError): d.paste('中文', (1, 2, 3, 4), 123, lambda: '')
        self.assertEqual(d.cleared, 1)

    def test_helper_text_uses_stdin_not_arguments_and_startup_timeout_stops_it(self):
        d=X11Clipboard.__new__(X11Clipboard);written=[];stopped=[]
        owner=SimpleNamespace(stdin=SimpleNamespace(write=lambda b:written.append(b),close=lambda:None),
            stdout=io.BytesIO(b'READY\n'),terminate=lambda:stopped.append(True),wait=lambda **kw:None)
        with patch('qq_desktop.native_input.subprocess.Popen',return_value=owner) as launch, patch('qq_desktop.native_input.select.select',return_value=([owner.stdout],[],[])):
            self.assertIs(d._clipboard_owner('私有中文'),owner)
            self.assertNotIn('私有中文',' '.join(launch.call_args.args[0]))
            self.assertEqual(written,[b'\xe7\xa7\x81\xe6\x9c\x89\xe4\xb8\xad\xe6\x96\x87'])
        with patch('qq_desktop.native_input.subprocess.Popen',return_value=owner),patch('qq_desktop.native_input.select.select',return_value=([],[],[])):
            with self.assertRaises(UiError):d._clipboard_owner('测试')
        self.assertEqual(stopped,[True])


if __name__ == '__main__': unittest.main()
