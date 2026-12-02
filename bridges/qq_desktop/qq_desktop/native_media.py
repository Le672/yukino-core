"""QQNT attachment sending through standard chooser and confirmation controls."""
import hashlib
import time

from .atspi import UiError, UiUncertain
from .native_dialog import NativeFileDialog
from .native_input import X11Clipboard
from .qqnt import classes


def matches_outgoing_attachment(desktop, row, record):
    nodes = [node for node, _ in desktop.walk(row)]
    if not any('message-container--self' in classes(n) for n in nodes):
        return False
    if record['kind'] == 'image':
        return any(n.get_role_name() == 'image' and 'pic-element' in classes(n) for n in nodes)
    files = [node for node in nodes if 'file-message' in classes(node)]
    if len(files) != 1:
        return False
    names = [node for node, _ in desktop.walk(files[0]) if 'file-name' in classes(node)]
    return len(names) == 1 and desktop.static_text(names[0]) == record['name']


def send_native_attachment(desktop, binding, record):
    main = desktop.select(binding)
    pid = main.get_process_id()
    history = desktop.one_class(main, 'ml-list')
    editor = desktop.one_class(main, 'ExEditor-qq-msg-editor', 'section')
    if 'is-empty' not in classes(editor) or desktop.static_text(editor, editor=True):
        raise UiError('An existing draft is present; it was not overwritten')
    before = {key for key, _ in desktop.native_rows(main)}
    if len(before) < 2:
        raise UiError('The history needs two visible rows to confirm its identity')

    def verify():
        current = desktop.conversation_window(binding)
        if (current != main or current.get_process_id() != pid
                or desktop.one_class(current, 'ml-list') != history
                or desktop.one_class(current, 'ExEditor-qq-msg-editor', 'section') != editor
                or len(before & {key for key, _ in desktop.native_rows(current)}) < 2):
            raise UiError('The verified conversation changed')

    toolbar = desktop.one_class(main, 'chat-func-bar')
    purpose = 'image' if record['kind'] == 'image' else 'folder'
    buttons = [node for node, _ in desktop.walk(toolbar) if
               (node.get_attributes() or {}).get('id') == 'id-func-bar-' + purpose]
    if len(buttons) != 1:
        raise UiError('The native attachment picker was not uniquely identified')
    native = desktop._input or X11Clipboard()
    modal = NativeFileDialog(native, pid, ('Open Files', 'Open File'))
    desktop.click_in_conversation(binding, main, buttons[0])
    modal.wait()
    try:
        modal.stage_path(record['path'])
        modal.accept(record['path'], verify)
        deadline = time.monotonic() + 5
        while modal.focused() and time.monotonic() < deadline:
            time.sleep(.05)
        if modal.focused():
            raise UiError('The attachment picker did not accept the selected file')
    finally:
        if modal.focused():
            modal.cancel()

    def image_draft_ready():
        verify()
        marker = desktop.static_text(editor, editor=True)
        inline = [n for n, _ in desktop.walk(editor) if 'editor-el--inline-block' in classes(n)]
        return len(inline) == 1 and marker in ('\u200b', '\u200c', '\ufeff', '\ufffc')

    def confirmation():
        verify()
        modal = desktop.one_class(main, 'send-file-msg')
        if 'q-dialog-main' not in classes(modal):
            raise UiError('The file confirmation dialog is not a genuine QQ modal')
        name = desktop.static_text(desktop.one_class(modal, 'file-name'))
        if name != record['name']:
            raise UiError('The file confirmation name does not match the selected file')
        button = desktop.find(modal, {'role': 'push button', 'name': '发送(1)'})
        if 'q-button--primary' not in classes(button):
            raise UiError('The file confirmation button could not be verified')
        return button

    if record['kind'] == 'image':
        for _ in range(30):
            if image_draft_ready():
                break
            time.sleep(.1)
        else:
            raise UiError('The selected image did not become the only item in the QQ draft')
        if desktop.select(binding) != main:
            raise UiError('The verified conversation changed before sending the image')
        if not image_draft_ready():
            raise UiError('The staged image draft changed before sending')
        send = desktop.one_class(main, 'send-msg', 'push button')
    else:
        for _ in range(30):
            try:
                send = confirmation()
            except UiError:
                time.sleep(.1)
            else:
                break
        else:
            raise UiError('The matching one-file QQ confirmation did not appear')
    try:
        desktop.activate(send)
        for _ in range(40):
            verify()
            matches = [key for key, row in desktop.native_rows(main)
                       if key not in before and matches_outgoing_attachment(desktop, row, record)]
            if len(matches) == 1:
                return hashlib.sha256(('qqnt-message:' + matches[0]).encode()).hexdigest()
            if len(matches) > 1:
                break
            time.sleep(.1)
    except Exception:
        raise UiUncertain('Attachment delivery could not be confirmed; no automatic resend') from None
    raise UiUncertain('A unique outgoing QQ attachment did not appear; no automatic resend')
