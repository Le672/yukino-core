"""Guarded OneBot operations for one detached native QQ group window."""
import hashlib
import time

from .atspi import UiError, UiUncertain
from .config import numeric, validate
from .native_input import UiOccluded, X11Clipboard
from .native_receive import incoming_attachment
from .qqnt import QQNTPrivateDesktop, classes


def message_key(key):
    return hashlib.sha256(('qqnt-group:' + key).encode()).hexdigest()


class QQNTGroupDesktop(QQNTPrivateDesktop):
    def __init__(self, config):
        super().__init__(config)
        self.group_proof = None
        self.group_baseline = None

    def group_window(self):
        app = self.app()
        home = self.main()
        windows = []
        for index in range(min(app.get_child_count(), 30)):
            window = app.get_child_at_index(index)
            if (window is None or window == home or window.get_role_name() != 'frame'
                    or window.get_process_id() != home.get_process_id() or not self.window_showing(window)):
                continue
            headers = [node for node, _ in self.walk(window) if 'chat-header' in classes(node)]
            if len(headers) != 1:
                continue
            ids = {(node.get_attributes() or {}).get('id') for node, _ in self.walk(headers[0])}
            if {'id-func-bar-group_application', 'id-func-bar-more'} <= ids:
                windows.append(window)
        if len(windows) != 1:
            raise UiError('Expected exactly one visible detached QQ group conversation')
        return windows[0]

    def geometry(self, node):
        component = node.get_component_iface()
        if not component:
            raise UiError('The native QQ control has no screen geometry')
        rect = self.api.Component.get_extents(component, self.api.CoordType.SCREEN)
        return rect.x, rect.y, rect.width, rect.height

    def native_input(self):
        if self._input is None:
            self._input = X11Clipboard()
        return self._input

    def conversation_window(self, binding):
        if binding['kind'] == 'group':
            return self.group_window()
        return super().conversation_window(binding)

    def click_in_conversation(self, binding, window, node):
        if binding['kind'] == 'private':
            super().click_in_conversation(binding, window, node)
            return
        if window != self.group_window():
            raise UiError('The detached group window changed before the click')
        driver, rect = self.native_input(), self.geometry(node)
        frame, pid = self.geometry(window), window.get_process_id()
        try:
            driver.click(rect, frame, pid)
        except UiOccluded:
            if 'ExEditor-qq-msg-editor' not in classes(node):
                raise
            # A native member card may cover the middle of the editor and be
            # kept above its parent. Focus an exposed point inside the editor.
            x, y, width, height = rect
            if width < 40 or height < 20:
                raise
            for target in ((x + 12, y + height // 2), (x + width - 12, y + height // 2)):
                if window != self.group_window() or self.geometry(node) != rect:
                    raise UiError('The detached group or editor changed before focusing')
                try:
                    driver.click((*target, 1, 1), frame, pid)
                    return
                except UiOccluded:
                    continue
            raise

    def group_number(self, window):
        cards = [node for node, _ in self.walk(window) if 'group-profile-card__groupcode-wrap' in classes(node)]
        if not cards:
            return None
        if len(cards) != 1:
            raise UiError('The native group number field is ambiguous')
        values = [self.text(node).strip() for node, _ in self.walk(cards[0]) if node.get_role_name() == 'static']
        if len(values) != 1:
            raise UiError('The native group number field changed')
        try:
            return numeric(values[0])
        except ValueError as error:
            raise UiError('The native group number is invalid') from error

    def verify_group(self, binding):
        self.group_proof = None
        if binding['kind'] != 'group':
            raise UiError('The native group worker requires a group binding')
        window = self.group_window()
        header = self.one_class(window, 'chat-header')
        toggles = [node for node, _ in self.walk(header) if
                   (node.get_attributes() or {}).get('id') == 'id-func-bar-more']
        if len(toggles) != 1:
            raise UiError('The group details toggle is ambiguous')

        number = self.group_number(window)
        if number is None:
            self.click_in_conversation(binding, window, toggles[0])
            for _ in range(20):
                number = self.group_number(window)
                if number is not None:
                    break
                time.sleep(.05)
        if number is not None:
            self.click_in_conversation(binding, window, toggles[0])
            for _ in range(20):
                if self.group_number(window) is None:
                    break
                time.sleep(.05)
            else:
                raise UiError('The QQ group details panel did not close')
        if number != binding['id'] or window != self.group_window():
            raise UiError('The numeric group identity does not match')
        self.group_proof = self.config, binding['id'], window, time.monotonic() + 15
        return window

    def available(self):
        if not self.config['enabled']:
            return False
        for binding in self.config['bindings']:
            try:
                self.conversation_window(binding)
            except UiError:
                continue
            return True
        return False

    def group_ready(self):
        if not self.config['enabled']:
            return False
        if self.group_proof:
            config, group_id, window, expires = self.group_proof
            if config is self.config and time.monotonic() < expires:
                try:
                    if window == self.group_window() and any(
                        b['kind'] == 'group' and b['id'] == group_id for b in config['bindings']
                    ):
                        return True
                except UiError:
                    pass
        return False

    def ready(self):
        return self.group_ready() or super().ready()

    def visible_profile_numbers(self):
        self._profile_cache = None
        # Electron can keep SHOWING and VISIBLE set after a popup is unmapped.
        # Confirm the X11 mapping before comparing profile transitions.
        profiles = []
        for card, number, _ in self.account_profiles(visible_only=True):
            if self.native_input().window_is_mapped(self.geometry(card), card.get_process_id()):
                profiles.append((card, number))
        return profiles

    def fresh_profile_number(self, before):
        for _ in range(30):
            after = [entry for entry in self.visible_profile_numbers() if entry not in before]
            if len(after) > 1:
                raise UiError('Multiple new numeric QQ profiles appeared after the click')
            if after:
                return after[0][1]
            time.sleep(.05)
        raise UiError('No fresh numeric QQ profile appeared after the click')

    def verify_account(self, binding, window):
        self.group_proof = None
        for _ in range(2):
            self.focus_conversation(binding, window)
            before = self.visible_profile_numbers()
            home = self.main()
            avatar = self.find(home, self.config['qqnt']['self_avatar'])
            self.open_control(avatar)
            try:
                account = self.fresh_profile_number(before)
            except UiError:
                continue
            if account != self.config['self_id']:
                raise UiError('The logged-in QQ number does not match the configured account')
            return
        raise UiError('The logged-in account could not be verified for group access')

    def select(self, binding):
        if binding['kind'] == 'private':
            return super().select(binding)
        if not self.config['enabled']:
            raise UiError('QQ is offline or the native group is unavailable')
        window = self.group_window()
        self.verify_account(binding, window)
        if self.verify_group(binding) != window:
            self.group_proof = None
            raise UiError('The detached group changed during account verification')
        return window

    def sender_id(self, binding, window, key):
        self.focus_conversation(binding, window)
        before = self.visible_profile_numbers()
        if window != self.group_window():
            raise UiError('The verified group window changed before identifying the sender')
        row = dict(self.native_rows(window)).get(key)
        if row is None:
            raise UiError('The group message is no longer in the verified window')
        avatar = self.one_class(row, 'message-container__avatar')
        x, y, width, height = self.geometry(avatar)
        hx, hy, hw, hh = self.geometry(self.one_class(window, 'chat-msg-area'))
        if not (width > 0 and height > 0 and hx <= x + width//2 < hx + hw and hy <= y + height//2 < hy + hh):
            raise UiError('The group member avatar is outside the visible history')
        self.click_in_conversation(binding, window, avatar)
        user_id = self.fresh_profile_number(before)
        if user_id == self.config['self_id']:
            raise UiError('An incoming group row resolved to the logged-in account')
        return user_id

    def group_row(self, binding, window, key, row):
        nodes = [node for node, _ in self.walk(row)]
        containers = [node for node in nodes if 'message-container' in classes(node)]
        if len(containers) != 1 or 'message-container--self' in classes(containers[0]):
            return None
        bodies = [node for node in nodes if {'message-content', 'mix-message__inner'} <= classes(node)]
        avatars = [node for node in nodes if 'message-container__avatar' in classes(node)]
        if len(avatars) != 1:
            return None

        media = binding.get('attachments', {})
        attachment = incoming_attachment(self, row) if media.get('verified') and media.get('receive') else None
        if attachment and attachment[0] in media['kinds']:
            kind, name, _ = attachment
            event = {'text': '', 'attachment': {'kind': kind, 'name': name, 'native_key': key}}
        else:
            if len(bodies) != 1:
                return None
            try:
                text = self.static_text(bodies[0])
            except UiError as error:
                if str(error) != 'QQNT private backend has no image/emoji text conversion':
                    raise
                return None
            if not text:
                return None
            event = {'text': text}
        return {
            **event, 'key': message_key(key),
            'user_id': self.sender_id(binding, window, key),
        }

    def snapshot(self, binding, navigate=True):
        if binding['kind'] == 'private':
            return super().snapshot(binding, navigate)
        if not navigate:
            raise UiError('Group sender IDs require opening native member profiles')
        window = self.group_window()
        rows = self.native_rows(window)
        baseline = self.group_baseline
        same_scope = baseline is not None and baseline[0] is self.config and baseline[1:3] == (binding['id'], window)
        if same_scope and self.group_ready() and all(key in baseline[3] for key, _ in rows):
            return []
        if window != self.select(binding):
            raise UiError('The detached group changed while reading its history')
        rows = self.native_rows(window)
        if not same_scope:
            self.group_baseline = self.config, binding['id'], window, {key for key, _ in rows}
            return []
        seen = baseline[3]
        events = []
        for key, row in rows:
            if key not in seen:
                event = self.group_row(binding, window, key, row)
                if event is not None:
                    events.append(event)
        seen.update(key for key, _ in rows)
        if len(seen) > 5000:
            seen.intersection_update(key for key, _ in rows)
        return events

    def send(self, binding, text):
        if binding['kind'] == 'private':
            return super().send(binding, text)
        window = self.select(binding)
        editor = self.one_class(window, 'ExEditor-qq-msg-editor', 'section')
        if self.static_text(editor, editor=True):
            raise UiError('An existing draft is present; it was not overwritten')
        before = {key for key, _ in self.native_rows(window)}
        self.click_in_conversation(binding, window, editor)
        self.native_input().paste(text, self.geometry(window), window.get_process_id(),
                                  lambda: self.static_text(editor, editor=True))
        if window != self.select(binding) or self.static_text(editor, editor=True) != text:
            raise UiError('The verified group or draft changed before sending')
        button = self.one_class(window, 'send-msg', 'push button')
        try:
            self.activate(button)
            for _ in range(40):
                if window != self.group_window():
                    raise UiUncertain('The verified group window changed after sending')
                found = []
                for key, row in self.native_rows(window):
                    if key in before:
                        continue
                    nodes = [node for node, _ in self.walk(row)]
                    bodies = [node for node in nodes if {'message-content', 'mix-message__inner'} <= classes(node)]
                    if (any('message-container--self' in classes(node) for node in nodes)
                            and len(bodies) == 1 and self.static_text(bodies[0]) == text):
                        found.append(key)
                if len(found) == 1:
                    return message_key(found[0])
                if len(found) > 1:
                    break
                time.sleep(.1)
        except Exception:
            raise UiUncertain('Group send may have reached QQ; no automatic resend') from None
        raise UiUncertain('A unique outgoing group message did not appear; no automatic resend')

    def probe(self, config, binding=None):
        old = self.config
        try:
            self.config = validate({**config, 'enabled': False})
            numeric(self.config.get('self_id'))
            targets = [binding] if binding is not None else self.config['bindings']
            checks = []
            for target in targets:
                if target['kind'] == 'private':
                    checks.append(super().probe(self.config, target))
                    continue
                window = self.group_window()
                self.verify_account(target, window)
                if self.verify_group(target) != window:
                    raise UiError('The detached group changed during account verification')
                checks.append({
                    'identity_verified': True, 'visible_rows': len(self.native_rows(window)),
                    'identity_source': 'native_group_profile_and_account_card',
                    'no_qq_message_sent': True,
                })
            if not checks:
                raise UiError('A native conversation binding is required before calibration')
            if len(checks) == 1:
                return checks[0]
            return {'identity_verified': True, 'conversations': checks, 'no_qq_message_sent': True}
        finally:
            self.config = old
            self.group_proof = None

    def diagnose(self):
        try:
            self.group_window()
            available = True
        except UiError:
            available = False
        ready = self.group_ready()
        return {'identity_ready': ready, 'no_qq_message_sent': True, 'checks': [
            {'code': 'native_group_ui', 'ok': available, 'message': 'QQ 独立群窗口可读取' if available else 'QQ 独立群窗口尚未就绪',
             'next_step': '' if available else '登录 QQ 并将绑定群聊打开为独立窗口。'},
            {'code': 'native_group_identity', 'ok': ready, 'message': '最近一次数字身份核验有效' if ready else '需要重新核验数字身份',
             'next_step': '' if ready else '打开绑定群聊后运行校准。'},
        ]}
