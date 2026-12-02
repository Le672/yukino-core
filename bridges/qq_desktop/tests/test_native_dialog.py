import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from qq_desktop.atspi import UiError
from qq_desktop.native_dialog import NativeFileDialog


class NativeFileDialogTests(unittest.TestCase):
    def dialog(self, focused=17):
        dialog = NativeFileDialog.__new__(NativeFileDialog)
        dialog.window = 17
        dialog.staged = None
        dialog._open = lambda: 1
        dialog._find = lambda display: focused
        dialog.input = SimpleNamespace(_idle_keyboard=Mock(), xt=SimpleNamespace(XTestFakeKeyEvent=Mock()))
        dialog.x = SimpleNamespace(XKeysymToKeycode=lambda display, symbol: symbol,
                                   XSync=Mock(), XCloseDisplay=Mock())
        return dialog

    def test_never_types_into_a_different_window(self):
        dialog = self.dialog(focused=20)
        with self.assertRaises(UiError):
            dialog._shortcut(0xff1b)
        dialog.input.xt.XTestFakeKeyEvent.assert_not_called()
        dialog.x.XCloseDisplay.assert_called_once()

    def test_submit_is_one_shot_and_requires_the_same_clipboard_owner(self):
        dialog = self.dialog()
        dialog._selection_owner = lambda: 42
        dialog._shortcut = Mock()
        proof = Mock()
        dialog.staged = ('/tmp/media.png', 40)
        with self.assertRaises(UiError):
            dialog.accept('/tmp/media.png', proof)
        proof.assert_not_called()
        dialog._shortcut.assert_not_called()

        dialog.staged = ('/tmp/media.png', 42)
        dialog.accept('/tmp/media.png', proof)
        proof.assert_called_once()
        dialog._shortcut.assert_called_once_with(0xff0d)
        with self.assertRaises(UiError):
            dialog.accept('/tmp/media.png', proof)

    def test_submit_stops_if_the_verified_chat_changed(self):
        dialog = self.dialog()
        dialog._selection_owner = lambda: 42
        dialog.staged = ('/tmp/media.png', 42)
        dialog._shortcut = Mock()
        with self.assertRaises(UiError):
            dialog.accept('/tmp/media.png', Mock(side_effect=UiError('Target changed')))
        dialog._shortcut.assert_not_called()
