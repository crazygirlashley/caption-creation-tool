"""Every story title already used, kept in title_archive.json so a new
caption doesn't repeat one.

Lives next to the app (app_paths.BASE_DIR) like the other per-user files:
the feature ships, the archive itself is personal. Titles come from an
imported list (a spreadsheet, CSV or text file), from the user's DeviantArt
gallery, from typing them in, and from every Sta.sh upload. A title counts
as used when it matches after normalizing ("Twins (TG Caption)" = "twins"),
or nearly matches ("Sister's Wardrobe" ~ "Sisters Wardrobe"). Series parts
with different numbers are different titles. Every function swallows I/O
errors: a missing or unreadable archive just means nothing is used yet.
"""

import csv
import datetime
import difflib
import json
import os
import re
import threading
import xml.etree.ElementTree as ET
import zipfile
from typing import Optional

from app_paths import BASE_DIR

PATH = os.path.join(BASE_DIR, "title_archive.json")
# How alike two normalized titles must be (difflib ratio) to count as a
# near repeat; typos and plural/possessive differences score ~0.9+.
NEAR = 0.88

_lock = threading.Lock()
_cache: dict = {"mtime": None, "entries": []}

# "(TG Caption)", "[GIF]", "- TG Caption" and the like aren't part of the title.
_SUFFIX = re.compile(r"\s*[\(\[][^)\]]*[\)\]]\s*$|\s*[-–:]\s*(tg )?caption\s*$", re.I)
_PART = re.compile(r"\b(?:part|pt\.?|chapter|ch\.?)\s*(\d+)\b", re.I)


def normalize(title: str) -> str:
    """Lowercase letters and digits only, without caption tags."""
    t = (title or "").strip()
    for _ in range(3):
        t2 = _SUFFIX.sub("", t)
        if t2 == t:
            break
        t = t2
    t = t.casefold().replace("&", " and ")
    return " ".join(re.findall(r"[a-z0-9]+", t))


def _part(title: str) -> Optional[str]:
    m = _PART.search(title or "")
    return m.group(1) if m else None


def _load() -> list:
    try:
        mtime = os.path.getmtime(PATH)
    except OSError:
        return []
    with _lock:
        if _cache["mtime"] == mtime:
            return _cache["entries"]
        try:
            with open(PATH, encoding="utf-8") as f:
                data = json.load(f)
            entries = [e for e in data.get("titles", []) if isinstance(e, dict)
                       and str(e.get("title", "")).strip()]
        except (OSError, ValueError, AttributeError):
            entries = []
        _cache.update(mtime=mtime, entries=entries)
        return entries


def _save(entries: list) -> None:
    with _lock:
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"titles": entries}, f, indent=1, ensure_ascii=False)
        os.replace(tmp, PATH)
        _cache["mtime"] = None


def entries() -> list:
    """Every archived title: {"title", "date", "url", "source"}, newest first."""
    return sorted(_load(), key=lambda e: str(e.get("date") or ""), reverse=True)


def find(title: str, near: bool = True) -> list:
    """Archived titles that `title` repeats, exact matches first. Each is an
    entry with "exact": True/False."""
    key = normalize(title)
    if not key:
        return []
    part = _part(title)
    exact, close = [], []
    for e in _load():
        other = normalize(e["title"])
        if other == key:
            exact.append(dict(e, exact=True))
        elif near and other and abs(len(other) - len(key)) <= max(3, len(key) // 5):
            other_part = _part(e["title"])
            if part and other_part and part != other_part:
                continue        # "Part 2" of the same series is a new title
            if difflib.SequenceMatcher(None, key, other).ratio() >= NEAR:
                close.append(dict(e, exact=False))
    return exact + close


def is_used(title: str) -> bool:
    return bool(find(title, near=False))


def add_many(items: list) -> int:
    """Add {"title", "date"?, "url"?, "source"?} items, skipping ones already
    archived (same title and same link, or same title with no link). Returns
    how many were added."""
    current = list(_load())
    seen = {(normalize(e["title"]), e.get("url") or "") for e in current}
    titled = {normalize(e["title"]) for e in current}
    added = 0
    for it in items:
        title = str(it.get("title") or "").strip()
        key = normalize(title)
        url = str(it.get("url") or "").strip()
        if not key or (key, url) in seen or (not url and key in titled):
            continue
        current.append({"title": title, "date": str(it.get("date") or "")[:19],
                        "url": url, "source": it.get("source") or ""})
        seen.add((key, url))
        titled.add(key)
        added += 1
    if added:
        try:
            _save(current)
        except OSError:
            return 0
    return added


def add(title: str, url: str = "", source: str = "", date: Optional[str] = None) -> bool:
    date = date or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return add_many([{"title": title, "url": url, "source": source, "date": date}]) == 1


def remove(title: str, url: str = "") -> int:
    """Remove the entries with this exact title (and link, if given)."""
    current = list(_load())
    keep = [e for e in current
            if not (e["title"] == title and (not url or (e.get("url") or "") == url))]
    if len(keep) != len(current):
        try:
            _save(keep)
        except OSError:
            return 0
    return len(current) - len(keep)


# ---------------------------------------------------------------------------
# Importing lists of titles
# ---------------------------------------------------------------------------
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _xlsx_rows(path: str) -> list:
    """Every row of every sheet of an .xlsx, as lists of cell strings (no
    third-party library: an .xlsx is zipped XML)."""
    rows = []
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(_NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(_NS + "t")))
        sheets = sorted((n for n in z.namelist()
                         if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                        key=lambda n: int(re.findall(r"\d+", n)[-1]))
        for name in sheets:
            sheet_rows = []
            for row in ET.fromstring(z.read(name)).iter(_NS + "row"):
                cells = {}
                for c in row.iter(_NS + "c"):
                    col = re.match(r"[A-Z]+", c.get("r", "A"))
                    idx = 0
                    for ch in col.group(0) if col else "A":
                        idx = idx * 26 + ord(ch) - 64
                    v = c.find(_NS + "v")
                    if c.get("t") == "s" and v is not None:
                        text = shared[int(v.text)]
                    elif c.get("t") == "inlineStr":
                        text = "".join(t.text or "" for t in c.iter(_NS + "t"))
                    else:
                        text = v.text if v is not None and v.text else ""
                    cells[idx - 1] = text
                if cells:
                    sheet_rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
            rows.append(sheet_rows)
    return rows


def _excel_date(value: str) -> str:
    """An Excel serial date (45678.5) as text; a date as it is; "" for
    anything else (a "Date/Context" column may hold notes)."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return value if re.match(r"\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}/\d{2,4}", value or "") else ""
    if 20000 < n < 80000:
        d = datetime.datetime(1899, 12, 30) + datetime.timedelta(days=n)
        return d.strftime("%Y-%m-%d %H:%M:%S")
    return value


def _from_table(rows: list, source: str) -> list:
    """Items from a table: the "Title" column (or the first one) plus "Date"
    and "URL"/"Link" columns when the header row has them."""
    if not rows:
        return []
    head = [str(c).strip().lower() for c in rows[0]]
    if "title" in head:
        ti = head.index("title")
        di = next((i for i, h in enumerate(head) if h.startswith("date")), None)
        ui = next((i for i, h in enumerate(head) if h in ("url", "link", "links")), None)
        body = rows[1:]
    else:
        ti, di, ui, body = 0, None, None, rows
    items = []
    for r in body:
        cell = lambda i: str(r[i]).strip() if i is not None and i < len(r) and r[i] else ""
        if cell(ti):
            items.append({"title": cell(ti), "date": _excel_date(cell(di)),
                          "url": cell(ui), "source": source})
    return items


def read_file(path: str) -> list:
    """The titles in a spreadsheet (.xlsx: every sheet), .csv or .txt (one
    per line). Raises OSError/ValueError for an unreadable file."""
    source = "Imported: " + os.path.basename(path)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        try:
            sheets = _xlsx_rows(path)
        except (zipfile.BadZipFile, ET.ParseError, KeyError) as e:
            raise ValueError(f"not a readable .xlsx file ({e})") from e
        return [it for rows in sheets for it in _from_table(rows, source)]
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        if ext == ".csv":
            return _from_table(list(csv.reader(f)), source)
        return [{"title": line.strip(), "source": source} for line in f if line.strip()]


def import_file(path: str) -> int:
    """Add the titles in a file; returns how many were new."""
    return add_many(read_file(path))
