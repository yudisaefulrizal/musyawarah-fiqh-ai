#!/usr/bin/env python3
"""Verifikasi Rujukan (Tahqiq al-Nuqul) tanpa AI.

- Kutipan Arab dicocokkan dengan database kitab lokal, termasuk juz, halaman, dan nomor hadits.
- DOI dan artikel jurnal dicocokkan dengan berkas yang diunduh di referensi-jurnal/.

Pemakaian manual: python3 auditorium/verifikasi_rujukan.py hasil/<folder>/<artikel>.md
"""
import difflib
import glob
import json
import os
import re
import sqlite3
import sys
import unicodedata

KITAB_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kitab-rujukan-inti")

OK, MISMATCH, MISSING = "TERVERIFIKASI", "TIDAK COCOK", "TIDAK DITEMUKAN"
MIN_QUOTE_WORDS = 4  # di bawah ini dianggap istilah, bukan kutipan
SIMILAR_RATIO = 0.6  # kemiripan minimal agar disebut "tidak cocok", bukan "tidak ditemukan"

ARABIC_CHARS = r"؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿"
QUOTE_RE = re.compile(
    rf"[{ARABIC_CHARS}](?:[{ARABIC_CHARS} \t«»(){{}}\[\].:!,;\"'“”‘’…\-–*0-9]|\n(?![ \t>]*\n))*"
)
PAGE_MARK_RE = re.compile(r"\[\s*ص\s*:\s*(\d+)\s*\]")
PAGE_FOOTER_RE = re.compile(r"^[> ]*\*(?:الحديث|الجزء|الصفحة)[^*\n]*\*\s*$", re.M)
ELLIPSIS_RE = re.compile(r"\[?\(?(?:…|\.{3,})\)?\]?")
INDEX_HARAKAT_RE = re.compile(r"[ً-ٰٟـ]")
LETTER_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ی": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه", "ک": "ك"})


def tokens(text: str) -> list:
    """Kata Arab tanpa harakat, penanda halaman, dan tanda baca."""
    text = PAGE_MARK_RE.sub(" ", PAGE_FOOTER_RE.sub(" ", text))
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Mn", "Cf") and c != "ـ")
    return re.findall(r"[ء-ي]+", text.translate(LETTER_MAP))


def _index_words(text: str) -> list:
    """Kata dengan normalisasi yang sama seperti kolom text_norm di database."""
    text = INDEX_HARAKAT_RE.sub("", PAGE_MARK_RE.sub(" ", text))
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي")):
        text = text.replace(a, b)
    return re.findall(r"[ء-يٱ-ۓ]+", text)


def extract_quotes(text: str) -> list:
    """Daftar (kutipan, konteks sitasi sesudahnya)."""
    found = []
    for m in QUOTE_RE.finditer(text):
        quote = m.group(0).strip(" \t\n*>-–([{\"'")
        if len(tokens(quote)) >= MIN_QUOTE_WORDS:
            found.append((m.start(), m.end(), quote))
    result = []
    for i, (_, end, quote) in enumerate(found):
        stop = found[i + 1][0] if i + 1 < len(found) else len(text)
        after = text[end:min(stop, end + 700)]
        after = re.split(r"\n[ \t]*\n(?![ \t]*>)|\n#", after)[0]
        result.append((quote, after))
    return result


def cited_numbers(context: str) -> dict:
    cited = {}
    juz = re.search(r"(?:\b[Jj]uz|\b[Jj]ilid|\b[Vv]ol\.|الجزء\s*:)\s*(\d+)", context)
    page = re.search(r"(?:\b[Hh]lm\.?|\b[Hh]al\.|\b[Hh]alaman|الصفحة\s*:)\s*(\d+)(?:\s*[–-]\s*(\d+))?", context)
    hadith = re.search(r"(?:\b[Nn]o\.|\b[Nn]omor(?: [Hh]adi(?:ts|th|s))?|الحديث\s*:|رقم)\s*(\d+)", context)
    if juz:
        cited["juz"] = int(juz.group(1))
    if page:
        first = int(page.group(1))
        cited["halaman"] = (first, max(first, int(page.group(2) or first)))
    if hadith:
        cited["hadits"] = int(hadith.group(1))
    return cited


class _Kitab:
    def __init__(self, root: str):
        self.dbs = [
            sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            for path in sorted(glob.glob(os.path.join(root, "*", "_indeks", "kitab.db")))
        ]
        if not self.dbs:
            raise FileNotFoundError(f"Database kitab tidak ditemukan di {root}")

    def close(self):
        for db in self.dbs:
            db.close()

    def candidates(self, segment: str) -> list:
        """(db, rowid) halaman yang memuat potongan 3 kata dari kutipan."""
        words = _index_words(segment)
        if len(words) < 3:
            return []
        last = len(words) - 3
        starts = sorted({0, last // 4, last // 2, last * 3 // 4, last})
        found = []
        for db in self.dbs:
            seen = set()
            for i in starts:
                phrase = '"' + " ".join(words[i:i + 3]) + '"'
                for (rowid,) in db.execute(
                    "SELECT rowid FROM pages_fts WHERE text_norm MATCH ? LIMIT 100", (phrase,)
                ):
                    seen.add(rowid)
            found.extend((db, r) for r in sorted(seen))
        return found

    @staticmethod
    def window(db, rowid: int) -> list:
        """Halaman kandidat beserta tetangganya dalam kitab yang sama (kutipan bisa menyeberang halaman)."""
        rows = db.execute(
            "SELECT rowid, kitab, page_info, text_orig FROM pages_fts WHERE rowid BETWEEN ? AND ? ORDER BY rowid",
            (rowid - 2, rowid + 3),
        ).fetchall()
        kitab = next(r[1] for r in rows if r[0] == rowid)
        return [r for r in rows if r[1] == kitab]


def _location(rows: list) -> dict:
    juz, pages, hadiths = set(), set(), set()
    for _, _, info, text in rows:
        info = info or ""
        # Label halaman yang tidak utuh (mis. database ushul fiqh) tidak bisa dipercaya
        if not re.search(r"الصفحة\s*:\s*\d", info):
            continue
        juz.update(int(x) for x in re.findall(r"الجزء\s*:\s*(\d+)", info))
        pages.update(int(x) for x in re.findall(r"الصفحة\s*:\s*(\d+)", info))
        pages.update(int(x) for x in PAGE_MARK_RE.findall(text))
        hadiths.update(int(x) for x in re.findall(r"الحديث\s*:\s*(\d+)", info))
    return {
        "kitab": rows[0][1].replace("_md", ""),
        "page_info": " | ".join(dict.fromkeys(r[2] for r in rows if r[2])),
        "juz": juz,
        "halaman": pages,
        "hadits": hadiths,
    }


def _number_problems(cited: dict, loc: dict) -> tuple:
    problems, unchecked = [], []
    for key, value in cited.items():
        actual = loc[key]
        label = {"juz": "juz", "halaman": "halaman", "hadits": "nomor hadits"}[key]
        if not actual:
            unchecked.append(label)
            continue
        if key == "halaman":
            ok = any(value[0] <= p <= value[1] for p in actual)
            shown = f"{value[0]}–{value[1]}" if value[1] != value[0] else str(value[0])
        else:
            ok, shown = value in actual, str(value)
        if not ok:
            problems.append(f"{label} disebut {shown}, di database {', '.join(map(str, sorted(actual)))}")
    return problems, unchecked


def _check_quote(kitab: _Kitab, quote: str, cited: dict) -> dict:
    segments = [s for s in ELLIPSIS_RE.split(quote) if len(tokens(s)) >= 3] or [quote]
    seg_tokens = [tokens(s) for s in segments]
    longest = max(range(len(segments)), key=lambda i: len(seg_tokens[i]))
    exact, best = [], (0.0, None)

    for db, rowid in kitab.candidates(segments[longest]):
        rows = kitab.window(db, rowid)
        words, owner = [], []
        for idx, row in enumerate(rows):
            row_words = tokens(row[3])
            words.extend(row_words)
            owner.extend([idx] * len(row_words))
        joined = f" {' '.join(words)} "
        positions = [joined.find(f" {' '.join(s)} ") for s in seg_tokens]
        if all(p >= 0 for p in positions):
            used = set()
            for pos, seg in zip(positions, seg_tokens):
                start = len(joined[:pos].split())
                used.update(owner[start:start + len(seg)])
            exact.append(_location([rows[i] for i in sorted(used)]))
            continue
        ratios, used, spans = [], set(), []
        for seg in seg_tokens:
            blocks = [b for b in difflib.SequenceMatcher(None, seg, words, autojunk=False).get_matching_blocks() if b.size >= 2]
            ratios.append((sum(b.size for b in blocks), len(seg)))
            for b in blocks:
                used.update(owner[b.b:b.b + b.size])
            if blocks:
                spans.append(words[blocks[0].b:blocks[-1].b + blocks[-1].size][: len(seg) + 15])
        ratio = sum(r[0] for r in ratios) / max(1, sum(r[1] for r in ratios))
        if used and ratio > best[0]:
            loc = _location([rows[i] for i in sorted(used)])
            loc["teks_db"] = " … ".join(" ".join(s) for s in spans)
            best = (ratio, loc)

    if exact:
        checked = [(_number_problems(cited, loc), loc) for loc in exact]
        # Kutipan yang sama bisa ada di beberapa kitab, pilih lokasi yang paling sesuai sitasi
        (problems, unchecked), loc = min(checked, key=lambda c: (len(c[0][0]), len(c[0][1])))
        note = "; ".join(problems)
        if not problems:
            note = "teks cocok"
            if not cited:
                note += ", sitasi tidak menyebut juz/halaman/nomor"
            elif unchecked:
                note += f", {', '.join(unchecked)} tidak tersedia di database"
        return {"status": MISMATCH if problems else OK, "catatan": note, "lokasi": f"{loc['kitab']} ({loc['page_info']})"}
    if best[0] >= SIMILAR_RATIO:
        loc = best[1]
        return {
            "status": MISMATCH,
            "catatan": f"teks hanya mirip {best[0]:.0%} dengan database",
            "lokasi": f"{loc['kitab']} ({loc['page_info']})",
            "teks_db": loc["teks_db"],
        }
    return {"status": MISSING, "catatan": "teks tidak ditemukan di database kitab lokal", "lokasi": ""}


def check_quotes(text: str, source: str = "", kitab_root: str = KITAB_ROOT) -> list:
    kitab = _Kitab(kitab_root)
    try:
        results = []
        for quote, context in extract_quotes(text):
            cited = cited_numbers(context)
            item = _check_quote(kitab, quote, cited)
            item.update({"jenis": "kitab", "sumber": source, "kutipan": re.sub(r"[\s>*]+", " ", quote)})
            results.append(item)
        return results
    finally:
        kitab.close()


DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\]\[<>\"'|]+")


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", text or "").lower()))


def _clean_doi(doi: str) -> str:
    doi = doi.rstrip(".,;:*_")
    while doi.endswith(")") and doi.count(")") > doi.count("("):
        doi = doi[:-1].rstrip(".,;:*_")
    return doi.lower()


def _load_journals(ref_dir: str) -> list:
    meta = {}
    try:
        with open(os.path.join(ref_dir, "metadata.json"), "r", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        pass
    journals = []
    for pdf in sorted(glob.glob(os.path.join(ref_dir, "*.pdf"))):
        name = os.path.basename(pdf)
        head = ""
        try:
            with open(pdf[:-4] + ".txt", "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(6000)  # bagian awal saja, agar DOI di daftar pustaka jurnal tidak ikut terhitung
        except OSError:
            pass
        info = meta.get(name, {})
        dois = {_clean_doi(d) for d in DOI_RE.findall(info.get("url", "") + "\n" + head)}
        slug = re.sub(r"^.*?(?:\d{4}|nd)_", "", name[:-4])
        journals.append({"file": name, "dois": dois, "title": _plain(info.get("title") or slug), "head": _plain(head)})
    return journals


def _same_article(line: str, journal: dict) -> bool:
    plain = _plain(line)
    title = journal["title"]
    if title and title in plain:
        return True
    # Judul unduhan bisa terpotong, jadi cocokkan beberapa kata awalnya
    words = title.split()
    return len(words) >= 4 and " ".join(words[:6]) in plain


def check_journals(text: str, ref_dir: str, source: str = "") -> list:
    journals = _load_journals(ref_dir)
    results, seen = [], set()
    for line in text.splitlines():
        dois = [_clean_doi(d) for d in DOI_RE.findall(line)]
        is_reference = bool(re.match(r"^\S.*\(\d{4}\)\.\s", line) and re.search(r"\*[^*]+,\s*\d+\*", line))
        for doi in dois:
            if doi in seen:
                continue
            seen.add(doi)
            owner = next((j for j in journals if doi in j["dois"]), None)
            if owner and (not is_reference or _same_article(line, owner)):
                status, note, where = OK, "DOI sesuai berkas unduhan", owner["file"]
            elif owner:
                status, note, where = MISMATCH, "DOI milik berkas ini, tetapi judul pada sitasi berbeda", owner["file"]
            else:
                same = next((j for j in journals if is_reference and _same_article(line, j)), None)
                if same:
                    note = "judul ada di berkas unduhan, tetapi DOI berbeda dari DOI berkas" if same["dois"] else "judul ada di berkas unduhan, tetapi berkas tidak memuat DOI sehingga DOI tidak bisa dipastikan"
                    status, where = MISMATCH, same["file"]
                else:
                    status, note, where = MISSING, "DOI tidak cocok dengan jurnal mana pun yang diunduh", ""
            results.append({"jenis": "jurnal", "sumber": source, "kutipan": line.strip() if is_reference else doi, "status": status, "catatan": note, "lokasi": where})
        if is_reference and not dois:
            same = next((j for j in journals if _same_article(line, j)), None)
            results.append({
                "jenis": "jurnal",
                "sumber": source,
                "kutipan": line.strip(),
                "status": OK if same else MISSING,
                "catatan": "judul sesuai berkas unduhan" if same else "artikel jurnal tidak ada di berkas unduhan",
                "lokasi": same["file"] if same else "",
            })
    return results


def summarize(results: list) -> str:
    count = {s: sum(r["status"] == s for r in results) for s in (OK, MISMATCH, MISSING)}
    return f"{len(results)} rujukan diperiksa: {count[OK]} terverifikasi, {count[MISMATCH]} tidak cocok, {count[MISSING]} tidak ditemukan"


def format_items(results: list, max_quote: int = 300) -> str:
    lines = []
    for i, r in enumerate(results, 1):
        source = f" [{r['sumber']}]" if r["sumber"] else ""
        lines.append(f"{i}. {r['status']}{source}: {r['kutipan'][:max_quote]}")
        lines.append(f"   Catatan: {r['catatan']}" + (f". Lokasi: {r['lokasi']}" if r["lokasi"] else ""))
        if r.get("teks_db"):
            lines.append(f"   Teks database (tanpa harakat): {r['teks_db'][:max_quote]}")
    return "\n".join(lines)


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    path = sys.argv[1]
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    results = check_quotes(text) + check_journals(text, os.path.join(os.path.dirname(os.path.abspath(path)), "referensi-jurnal"))
    print(summarize(results))
    print(format_items(results))


if __name__ == "__main__":
    main()
