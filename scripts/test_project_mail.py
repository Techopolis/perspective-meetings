import imaplib
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import project_mail as watcher

CONFIG = {"senders": ["jeff@example.org"], "phrase": "Perspective Meetings"}


class WatchTests(unittest.TestCase):
    def test_sender_and_body(self):
        header = b"From: Jeff <jeff@example.org>\r\nSubject: Note\r\n\r\n"
        body = b"Perspective   MEETINGS"
        self.assertTrue(watcher.matches(header + body, CONFIG))
        self.assertFalse(watcher.matches(header + b"> " + body, CONFIG))
        self.assertFalse(watcher.matches(header.replace(b"jeff@", b"other@") + body, CONFIG))

    @patch.object(watcher.subprocess, "run")
    def test_arrival_and_restart(self, notify):
        mail = Mock()
        mail.select.return_value = ("OK", [])
        mail.response.side_effect = [(None, [v]) for v in
                                     (b"1", b"20", b"1", b"21", b"1", b"21")]
        mail.idle.side_effect = [nullcontext([(event, [])])
                                 for event in ("EXISTS", "BYE", "BYE")]
        message = b"From: jeff@example.org\r\nSubject: Perspective Meetings\r\n\r\n"
        mail.uid.side_effect = [("OK", [b"20"]), ("OK", [(b"", message)]), ("OK", [])]
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "cursor.json"
            for _ in range(2):
                with self.assertRaises(imaplib.IMAP4.abort):
                    watcher.listen(mail, CONFIG, state)
                self.assertEqual(json.loads(state.read_text())["start"], 21)
        self.assertEqual(mail.uid.call_count, 3)
        mail.uid.assert_called_with("STORE", b"20", "+FLAGS.SILENT", r"(\Flagged)")


if __name__ == "__main__":
    unittest.main()
