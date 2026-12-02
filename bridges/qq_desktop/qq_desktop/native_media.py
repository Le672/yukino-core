"""QQNT private image sending through its standard chooser and composer."""
import hashlib
import time

from .atspi import UiError, UiUncertain
from .native_dialog import NativeFileDialog
from .native_input import X11Clipboard
from .qqnt import classes


def send_private_image(desktop, binding, record):
    main = desktop.select(binding)
    pid = main.get_process_id()
    history = desktop.one_class(main, 'ml-list')
    editor = desktop.one_class(main, 'ExEditor-qq-msg-editor', 'section')
    if 'is-empty' not in classes(editor) or desktop.static_text(editor, editor=True):
        raise UiError('An existing draft is present; it was not overwritten')
    before = {key for key, _ in desktop.native_rows(main)}
    if len(before) < 2:
        raise UiError('The private history needs two visible rows to confirm its identity')

    def verify():
        current = desktop.private_main()
        if (current != main or current.get_process_id() != pid
                or desktop.one_class(current, 'ml-list') != history
                or desktop.one_class(current, 'ExEditor-qq-msg-editor', 'section') != editor
                or len(before & {key for key, _ in desktop.native_rows(current)}) < 2):
            raise UiError('The verified private conversation changed')

    toolbar = desktop.one_class(main, 'chat-func-bar')
    buttons = [node for node, _ in desktop.walk(toolbar) if
               (node.get_attributes() or {}).get('id') == 'id-func-bar-image']
    if len(buttons) != 1:
        raise UiError('The native image picker was not uniquely identified')
    native = desktop._input or X11Clipboard()
    modal = NativeFileDialog(native, pid, ('Open Files', 'Open File'))
    desktop.open_control(buttons[0])
    modal.wait()
    try:
        modal.stage_path(record['path'])
        modal.accept(record['path'], verify)
        deadline = time.monotonic() + 5
        while modal.focused() and time.monotonic() < deadline:
            time.sleep(.05)
        if modal.focused():
            raise UiError('The image picker did not accept the selected file')
    finally:
        if modal.focused():
            modal.cancel()

    def image_draft_ready():
        verify()
        marker = desktop.static_text(editor, editor=True)
        inline = [n for n, _ in desktop.walk(editor) if 'editor-el--inline-block' in classes(n)]
        return len(inline) == 1 and marker in ('\u200b', '\u200c', '\ufeff', '\ufffc')

    for _ in range(30):
        if image_draft_ready():
            break
        time.sleep(.1)
    else:
        raise UiError('The selected image did not become the only item in the QQ draft')
    # Reverify both QQ numbers immediately before sending the staged object.
    desktop.select(binding)
    if not image_draft_ready():
        raise UiError('The staged image draft changed before sending')
    try:
        desktop.activate(desktop.one_class(main, 'send-msg', 'push button'))
        for _ in range(40):
            verify()
            matches = []
            for key, row in desktop.native_rows(main):
                if key in before:
                    continue
                nodes = [node for node, _ in desktop.walk(row)]
                if (any('message-container--self' in classes(n) for n in nodes)
                        and any(n.get_role_name() == 'image' and 'pic-element' in classes(n) for n in nodes)):
                    matches.append(key)
            if len(matches) == 1:
                return hashlib.sha256(('qqnt-message:' + matches[0]).encode()).hexdigest()
            if len(matches) > 1:
                break
            time.sleep(.1)
    except Exception:
        raise UiUncertain('Image delivery could not be confirmed; no automatic resend') from None
    raise UiUncertain('A unique outgoing QQ image did not appear; no automatic resend')
