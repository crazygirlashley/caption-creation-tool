import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import da_client  # noqa: E402

RAW = [
    {"folderid": "A", "name": "Featured"},
    {"folderid": "B", "name": "Wishes and Magic", "subfolders": [
        {"folderid": "B1", "name": "Antique Lamp"}]},
    {"folderid": "C", "name": "XChange x10",
     "premium_folder_data": {"type": "paid", "dollar_price": 10}},
    {"folderid": "D", "name": "Watchers Only", "premium_folder_data": {"type": "watchers"}},
    {"name": "no id"},
]


class FolderListTests(unittest.TestCase):
    def test_subfolders_follow_their_parent(self):
        f = da_client._folder_entries(RAW)
        self.assertEqual([x["id"] for x in f], ["A", "B", "B1", "C", "D"])
        self.assertEqual(f[2]["parent"], "Wishes and Magic")
        self.assertEqual(f[1]["parent"], "")

    def test_premium_type(self):
        f = {x["id"]: x["premium"] for x in da_client._folder_entries(RAW)}
        self.assertEqual((f["A"], f["C"], f["D"]), ("", "paid", "watchers"))

    def test_several_folders_publish_as_a_list(self):
        fields = da_client.publish_fields("1", {"galleryids": ["B", "B1", "C"]})
        self.assertEqual([v for k, v in fields if k == "galleryids[]"], ["B", "B1", "C"])


if __name__ == "__main__":
    unittest.main()
