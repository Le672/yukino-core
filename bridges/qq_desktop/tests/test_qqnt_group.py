"""Detached native group identity and OneBot regressions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from qq_desktop.atspi import UiError, UiUncertain
from qq_desktop.bridge import Bridge
from qq_desktop.config import validate
from qq_desktop.native_input import UiOccluded
from qq_desktop.qqnt_group import QQNTGroupDesktop
from test_qqnt import Node, config, text_row


class NativeGroupFixture:
    def setUp(self):
        private_config = config()
        self.config = validate({
            **private_config, 'backend': 'qqnt_group', 'bindings': [{
                'kind': 'group', 'id': '10003', 'verified': True,
                'attachments': {'kinds': ['image', 'file'], 'verified': True, 'receive': True},
            }],
        })
        self.binding = self.config['bindings'][0]
        self.group_id = Node(role='static', text='10003')
        self.details = Node(css='group-profile-card__groupcode-wrap', children=[self.group_id])
        self.toggle = Node(attrs={'id': 'id-func-bar-more'}, click=self.toggle_details)
        header = Node(css='chat-header', children=[self.toggle, Node(attrs={'id': 'id-func-bar-group_application'})])
        self.editor = Node(css='ExEditor-qq-msg-editor is-empty', click=self.close_profiles)
        self.history = Node(css='ml-list', children=[text_row('1234567890000000001', '旧消息')])
        area = Node(css='chat-msg-area', children=[self.history])
        self.send = Node(role='push button', css='send-msg', click=self.send_draft)
        self.group = Node(role='frame', children=[header, area, self.editor, self.send])
        self.group.showing = True

        self.number = Node(role='static', text='10001')
        self.card = self.profile('QQ ', self.number)
        incompatible = self.profile('群号', Node(role='static', text='10003'))
        incompatible.showing = True
        self.owner_avatar = Node(role='push button', click=lambda: self.open_profile('10001'))
        self.home = Node(role='frame', children=[self.owner_avatar])
        hidden_group = Node(role='frame', children=[header])
        self.root = Node(role='application', children=[self.home, hidden_group, self.group, incompatible, self.card])

        self.driver = QQNTGroupDesktop.__new__(QQNTGroupDesktop)
        self.driver.config = self.config
        self.driver.group_proofs = {}
        self.driver.group_baselines = {}
        self.driver.api = SimpleNamespace(Text=Node, Action=Node, Component=Node, CoordType=SimpleNamespace(SCREEN=0))
        self.driver.app = lambda: self.root
        self.driver.window_showing = lambda node: getattr(node, 'showing', False)
        self.driver._input = SimpleNamespace(paste=self.paste, window_is_mapped=lambda *_: self.card.showing)
        self.driver.open_control = lambda node: node.click()
        self.driver.click_in_conversation = lambda binding, window, node: node.click()
        self.driver.click_group_window = lambda window, node: node.click()
        self.clicks = 0
        sleep = patch('qq_desktop.qqnt_group.time.sleep')
        sleep.start()
        self.addCleanup(sleep.stop)

    @staticmethod
    def profile(label, number):
        uid = Node(css='buddy-profile__header-uid', children=[Node(role='static', text=label), number])
        profile = Node(css='buddy-profile', attrs={'id': 'mini-buddy-profile'}, children=[uid])
        return Node(role='frame', name='资料卡', children=[profile])

    def open_profile(self, number):
        self.number.value = number
        self.card.showing = True

    def close_profiles(self):
        self.card.showing = False

    def toggle_details(self):
        if self.details in self.group.children:
            self.group.children.remove(self.details)
        else:
            self.group.children.append(self.details)

    def paste(self, text, rect, pid, readback):
        self.assertFalse(readback())
        self.editor.children = [Node(role='static', text=text)]

    def send_draft(self):
        self.clicks += 1
        self.history.children.append(text_row('1234567890000000009', self.driver.static_text(self.editor), own=True))
        self.editor.children = []

    def inbound(self, key, text='你好', number='10004'):
        row = text_row(key, text)
        avatar = Node(css='message-container__avatar', name='伪装昵称 10001',
                      click=lambda: self.open_profile(number))
        row.children[0].children.append(avatar)
        return row


class NativeGroupTests(NativeGroupFixture, unittest.TestCase):
    def test_editor_may_focus_an_exposed_point_without_clicking_the_popup(self):
        self.driver._input.click = Mock(side_effect=[UiOccluded('covered'), None])
        self.driver.geometry = lambda node: (10, 20, 100, 30) if node is self.editor else (0, 0, 200, 200)
        QQNTGroupDesktop.click_group_window(self.driver, self.group, self.editor)
        self.driver._input.click.assert_called_with((22, 35, 1, 1), (0, 0, 200, 200), 123)
        self.driver._input.click = Mock(side_effect=UiOccluded('covered'))
        with self.assertRaises(UiOccluded):
            QQNTGroupDesktop.click_group_window(self.driver, self.group, self.toggle)
        self.driver._input.click.assert_called_once()

    def test_unmapped_profile_is_ignored_even_when_accessibility_reports_visible(self):
        self.open_profile('10001')
        with patch.object(self.driver._input, 'window_is_mapped', return_value=False):
            self.assertEqual(self.driver.visible_profile_numbers(), [])
        self.assertEqual(self.driver.visible_profile_numbers(), [(self.card, '10001')])

    def test_config_allows_three_groups_and_only_one_private(self):
        private = config()['bindings'][0]
        groups = [self.binding, {**self.binding, 'id': '10008'}, {**self.binding, 'id': '10009'}]
        self.assertEqual(len(validate({**self.config, 'bindings': [private, *groups]})['bindings']), 4)
        with self.assertRaises(ValueError):
            validate({**self.config, 'bindings': [private, {**private, 'id': '10008'}]})

    def test_numeric_window_routing_keeps_group_histories_separate(self):
        other = {**self.binding, 'id': '10008'}
        third = {**self.binding, 'id': '10009'}
        self.config['bindings'].extend([other, third])
        second_window, third_window = Node(), Node()
        self.driver.group_windows = lambda: [third_window, self.group, second_window]
        self.driver.read_group_number = lambda window: {
            self.group: self.group_id.value, second_window: '10008', third_window: '10009',
        }[window]
        histories = {self.group: self.history.children, second_window: [], third_window: []}
        original_rows = self.driver.native_rows
        self.driver.native_rows = lambda window: original_rows(window) if window is self.group else histories[window]
        self.driver.verify_account = Mock()
        for binding in self.config['bindings']:
            self.assertEqual(self.driver.snapshot(binding), [])
        self.assertIs(self.driver.group_window(other), second_window)
        self.assertIs(self.driver.group_window(third), third_window)
        incoming = self.inbound('1234567890000000004')
        self.history.children.append(incoming)
        self.assertEqual(self.driver.snapshot(other), [])
        self.assertEqual(len(self.driver.snapshot(self.binding)), 1)
        self.group_id.value = '10010'
        with self.assertRaisesRegex(UiError, 'numeric group identity'):
            self.driver.select(self.binding)
        self.assertIs(self.driver.group_window(other), second_window)

    def test_no_replay_or_guessing_numeric_id_from_a_nickname(self):
        self.assertEqual(self.driver.group_windows(), [self.group])
        self.assertEqual(self.driver.snapshot(self.binding), [])
        self.history.children.append(self.inbound('1234567890000000002'))
        messages = self.driver.snapshot(self.binding)
        self.assertEqual([(m['user_id'], m['text']) for m in messages], [('10004', '你好')])
        self.assertEqual(self.driver.snapshot(self.binding), [])

    def test_stale_account_card_cannot_authorize_a_group_send(self):
        self.open_profile('10001')
        self.editor.click = lambda: None
        self.owner_avatar.click = lambda: None
        with self.assertRaisesRegex(UiError, 'logged-in account'):
            self.driver.send(self.binding, '不能发送')
        self.assertEqual(self.clicks, 0)

    def test_wrong_group_or_draft_preserves_editor_and_never_sends(self):
        self.group_id.value = '10009'
        with self.assertRaisesRegex(UiError, 'numeric group identity'):
            self.driver.send(self.binding, '不能发送')
        self.group_id.value = self.binding['id']
        self.editor.children = [Node(role='static', text='手写草稿')]
        with self.assertRaisesRegex(UiError, 'existing draft'):
            self.driver.send(self.binding, '不能发送')
        self.assertEqual(self.driver.static_text(self.editor), '手写草稿')
        self.assertEqual(self.clicks, 0)

    def test_failed_sender_resolution_keeps_earlier_rows_pending(self):
        self.driver.snapshot(self.binding)
        one = self.inbound('1234567890000000002', '第一条')
        two = self.inbound('1234567890000000003', '第二条', '10005')
        avatar = two.children[0].children[-1]
        real_click, avatar.click = avatar.click, lambda: None
        self.history.children.extend([one, two])
        with self.assertRaisesRegex(UiError, 'No fresh'):
            self.driver.snapshot(self.binding)
        avatar.click = real_click
        self.assertEqual([m['text'] for m in self.driver.snapshot(self.binding)], ['第一条', '第二条'])

    def test_uncertain_group_send_clicks_once(self):
        self.send.click = Mock()
        with self.assertRaises(UiUncertain):
            self.driver.send(self.binding, '唯一回执')
        self.send.click.assert_called_once()


class NativeGroupOneBotTests(NativeGroupFixture, unittest.IsolatedAsyncioTestCase):
    async def test_onebot_group_send_and_portable_incoming_file(self):
        with TemporaryDirectory() as directory:
            bridge = Bridge(self.config, self.driver, directory)
            try:
                self.assertFalse((await bridge.capabilities())['group']['ready'])
                self.assertEqual(await bridge.poll(), [])
                self.assertTrue((await bridge.capabilities())['group']['ready'])
                result = await bridge.action('send_group_msg', {'group_id': 10003, 'message': '回执'})
                self.assertTrue(result['ui_confirmed'])
                self.assertEqual(self.clicks, 1)
                row = self.inbound('1234567890000000002')
                container = row.children[0]
                container.attrs['class'] += ' file-message'
                container.children.extend([
                    Node(css='file-name', children=[Node(role='static', text='fixture.txt')]),
                    Node(css='file-message--content'),
                ])
                self.history.children.append(row)

                def save(binding, key, record, output):
                    self.assertEqual((binding['id'], key, record['name']), ('10003', '1234567890000000002', 'fixture.txt'))
                    path = Path(output) / record['name']
                    path.write_bytes(b'group fixture\n')
                    return str(path)

                self.driver.save_attachment = save
                event, = await bridge.poll()
                self.assertEqual((event['group_id'], event['user_id']), (10003, 10004))
                segment, = event['message']
                self.assertEqual(segment['type'], 'file')
                file_data = await bridge.action('get_file', {'file': segment['data']['file']})
                self.assertEqual(file_data['base64'], 'Z3JvdXAgZml4dHVyZQo=')
                self.assertEqual(await bridge.poll(), [])
            finally:
                await bridge.close()
