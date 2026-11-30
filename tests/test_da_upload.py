import os
import sys
import tempfile
import unittest
from unittest import mock

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import da_client  # noqa: E402


def _ok():
    r = mock.Mock(status_code=200)
    r.json.return_value = {"status": "success", "itemid": 5, "stackid": 9}
    return r


class StashSubmitRetryTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".gif")
        os.write(fd, b"GIF89a")
        os.close(fd)
        self.addCleanup(os.remove, self.path)
        p = mock.patch.object(da_client.time, "sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_stalled_send_is_retried(self):
        post = mock.Mock(side_effect=[requests.exceptions.ConnectionError("write timed out"), _ok()])
        with mock.patch.object(da_client.requests, "post", post):
            sid = da_client.da_stash_submit("t", self.path, "Title")
        self.assertEqual((str(sid), sid.itemid), ("9", "5"))
        self.assertEqual(post.call_count, 2)

    def test_gives_up_after_three(self):
        post = mock.Mock(side_effect=requests.exceptions.ConnectionError("down"))
        with mock.patch.object(da_client.requests, "post", post):
            with self.assertRaises(requests.exceptions.ConnectionError):
                da_client.da_stash_submit("t", self.path, "Title")
        self.assertEqual(post.call_count, 3)

    def test_read_timeout_is_not_resent(self):
        # The whole file went up; it may be on Sta.sh already — no duplicate.
        post = mock.Mock(side_effect=requests.exceptions.ReadTimeout("slow reply"))
        with mock.patch.object(da_client.requests, "post", post):
            with self.assertRaises(requests.exceptions.ReadTimeout):
                da_client.da_stash_submit("t", self.path, "Title")
        self.assertEqual(post.call_count, 1)


if __name__ == "__main__":
    unittest.main()
