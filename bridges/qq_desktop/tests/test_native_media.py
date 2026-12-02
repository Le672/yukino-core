import unittest
from types import SimpleNamespace

from qq_desktop.native_media import matches_outgoing_attachment


class Node:
    def __init__(self, css='', text='', children=()):
        self.css = css
        self.text = text
        self.children = children

    def get_attributes(self):
        return {'class': self.css}


def walk(node, path=()):
    yield node, path
    for index, child in enumerate(node.children):
        yield from walk(child, path + (index,))


class PrivateFileConfirmationTests(unittest.TestCase):
    def test_outgoing_file_confirmation_reads_the_entire_native_name_field(self):
        filename = Node('file-name', children=(Node(text='yukino-file-'), Node(text='test.txt')))
        attachment = Node('file-message', children=(filename,))
        own_file = Node('message-container--self', children=(attachment,))
        plain_text = Node('message-container--self', children=(filename,))
        received_file = Node('message-container', children=(attachment,))
        desktop = SimpleNamespace(walk=walk, static_text=lambda root: ''.join(node.text for node, _ in walk(root)))
        record = {'kind': 'file', 'name': 'yukino-file-test.txt'}

        self.assertTrue(matches_outgoing_attachment(desktop, own_file, record))
        self.assertFalse(matches_outgoing_attachment(desktop, plain_text, record))
        self.assertFalse(matches_outgoing_attachment(desktop, received_file, record))
