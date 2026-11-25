import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import title_archive  # noqa: E402


def _write_xlsx(path, rows):
    """A minimal .xlsx with one sheet of inline-string cells."""
    def cell(ref, text):
        return f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'
    sheet_rows = "".join(
        f'<row r="{r + 1}">' + "".join(cell(f"{chr(65 + c)}{r + 1}", v)
                                       for c, v in enumerate(row)) + "</row>"
        for r, row in enumerate(rows))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml",
                   '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   f"<sheetData>{sheet_rows}</sheetData></worksheet>")


class TitleArchiveTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = title_archive.PATH
        title_archive.PATH = os.path.join(self.dir, "title_archive.json")

    def tearDown(self):
        title_archive.PATH = self._old

    def test_normalize_drops_caption_tags_and_punctuation(self):
        self.assertEqual(title_archive.normalize("Twins (TG Caption)"), "twins")
        self.assertEqual(title_archive.normalize("Good Luck, Jessica!"), "good luck jessica")
        self.assertEqual(title_archive.normalize("Salt & Pepper - TG Caption"),
                         "salt and pepper")

    def test_exact_and_near_repeats(self):
        title_archive.add("Twins (TG Caption)", date="2021-01-14")
        title_archive.add("Sisters Wardrobe")
        self.assertTrue(title_archive.is_used("twins"))
        near = title_archive.find("Sister's Wardrobe")
        self.assertEqual([m["title"] for m in near], ["Sisters Wardrobe"])
        self.assertFalse(title_archive.find("A Brand New Story"))

    def test_series_parts_are_different_titles(self):
        title_archive.add("One Night Mistake Part 2")
        self.assertFalse(title_archive.find("One Night Mistake Part 3"))
        self.assertTrue(title_archive.find("One Night Mistake Part 2"))

    def test_add_skips_duplicates_and_remove(self):
        self.assertTrue(title_archive.add("Lesson Learned"))
        self.assertFalse(title_archive.add("lesson learned"))
        self.assertTrue(title_archive.add("Lesson Learned", url="https://x/1"))
        self.assertEqual(title_archive.remove("Lesson Learned"), 2)
        self.assertEqual(title_archive.entries(), [])

    def test_import_xlsx_csv_txt(self):
        xlsx = os.path.join(self.dir, "t.xlsx")
        _write_xlsx(xlsx, [["Title", "Date", "URL"],
                           ["Create A Girlfriend", "2026-08-26 04:00:02", "https://da/1"],
                           ["Spell Rebound", "Added in chat", ""]])
        self.assertEqual(title_archive.import_file(xlsx), 2)
        by_title = {e["title"]: e for e in title_archive.entries()}
        self.assertEqual(by_title["Create A Girlfriend"]["url"], "https://da/1")
        self.assertEqual(by_title["Spell Rebound"]["date"], "")   # a note, not a date
        csv_path = os.path.join(self.dir, "t.csv")
        with open(csv_path, "w", encoding="utf-8") as f:
            f.write("title,date\nPumpkin Spice Overdose,2025-10-01\n")
        txt_path = os.path.join(self.dir, "t.txt")
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write("Twin by Midnight\n\nSpell Rebound\n")
        self.assertEqual(title_archive.import_file(csv_path), 1)
        self.assertEqual(title_archive.import_file(txt_path), 1)
        self.assertEqual(len(title_archive.entries()), 4)

    def test_missing_archive_means_nothing_used(self):
        self.assertEqual(title_archive.entries(), [])
        self.assertFalse(title_archive.is_used("Anything"))


if __name__ == "__main__":
    unittest.main()
