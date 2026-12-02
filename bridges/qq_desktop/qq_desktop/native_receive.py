"""Read QQ attachments through the visible message's native Save As action."""
import time
from pathlib import Path

from .atspi import UiError
from .media import LIMIT
from .native_dialog import NativeFileDialog
from .native_input import X11Clipboard
from .qqnt import classes


SAVE_TITLES = ('另存为', '保存', '保存文件', 'Save', 'Save File', 'Save Files', 'Save As', 'Save As…', 'Save As...')


def incoming_attachment(desktop, row):
    nodes = [node for node, _ in desktop.walk(row)]
    containers = [node for node in nodes if 'message-container' in classes(node)]
    if len(containers) != 1 or 'message-container--self' in classes(containers[0]):
        return None
    if 'file-message' in classes(containers[0]):
        names = [node for node in nodes if 'file-name' in classes(node)]
        targets = [node for node in nodes if 'file-message--content' in classes(node)]
        if len(names) == len(targets) == 1:
            return 'file', desktop.static_text(names[0]), targets[0]
    pictures = [node for node in nodes if node.get_role_name() == 'image' and 'pic-element' in classes(node)]
    if len(pictures) == 1 and any('mix-message__container--pic' in classes(node) for node in nodes):
        return 'image', '图片', pictures[0]
    return None


def save_attachment(desktop, binding, native_key, expected, directory):
    main = desktop.select(binding)
    pid = main.get_process_id()
    history = desktop.one_class(main, 'ml-list')

    def verify():
        current = desktop.conversation_window(binding)
        if current != main or current.get_process_id() != pid or desktop.one_class(current, 'ml-list') != history:
            raise UiError('The verified conversation changed before saving')
        row = dict(desktop.native_rows(current)).get(native_key)
        result = incoming_attachment(desktop, row) if row is not None else None
        if result is None or result[:2] != (expected['kind'], expected['name']):
            raise UiError('The selected incoming attachment changed before saving')
        return result[2]

    def geometry(node):
        rect = desktop.api.Component.get_extents(node.get_component_iface(), desktop.api.CoordType.SCREEN)
        return rect.x, rect.y, rect.width, rect.height

    target = verify()
    x, y, w, h = geometry(target)
    hx, hy, hw, hh = geometry(desktop.one_class(main, 'chat-msg-area'))
    if w <= 0 or h <= 0 or not (hx <= x + w//2 < hx + hw and hy <= y + h//2 < hy + hh):
        raise UiError('The incoming attachment is outside the visible history')
    native = desktop._input or X11Clipboard()
    native.click(geometry(target), geometry(main), pid, button=3)
    for _ in range(25):
        try:
            menu = desktop.one_class(main, 'aio-right-click-menu', 'menu')
            entry = desktop.find(menu, {'role':'menu item', 'name':'另存为'})
            break
        except UiError:
            time.sleep(.1)
    else:
        desktop.focus_conversation(binding, main)
        raise UiError('The selected attachment has no unique Save As action')
    verify()
    native.click(geometry(entry), geometry(main), pid)
    dialog = NativeFileDialog(native, pid, SAVE_TITLES)
    dialog.wait()
    target_path = str(Path(directory) / 'attachment')
    try:
        dialog.stage_path(target_path)
        dialog.accept(target_path, verify)
        previous = None
        deadline = time.monotonic() + (8 if expected['kind']=='image' else 28)
        while time.monotonic() < deadline:
            files = list(Path(directory).iterdir())
            if len(files) == 1 and files[0].is_file() and not files[0].is_symlink():
                meta = files[0].stat()
                if meta.st_size > LIMIT:
                    raise UiError('The attachment exceeds the permitted size')
                stamp = (files[0], meta.st_size, meta.st_mtime_ns)
                if stamp == previous and not dialog.focused() and 0 < meta.st_size and meta.st_nlink == 1:
                    return str(files[0])
                previous = stamp
            time.sleep(.12)
    finally:
        if dialog.focused():
            dialog.cancel()
    raise UiError('QQ did not finish saving a single attachment')
