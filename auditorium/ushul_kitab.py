"""Anggota Tim Ushul: pencarian per kitab tanpa AI, membaca berkas asli per halaman.

Kitab ushul tidak punya nomor yang bisa ditunjuk, jadi dicari dengan kata kunci:
variasi awalan kata, urutan BM25, dan cuplikan di sekitar kata yang dicari.
"""
import functools
import glob
import os
import re
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = os.path.join(ROOT, "kitab-rujukan-inti", "kitab-ushul-fiqh")
KITAB = {
    "risalah": ("Al-Risalah (al-Syafi'i)", "01_Al-Risalah_Imam-Syafii_md"),
    "raudhah": ("Raudhah al-Nazhir (Ibn Qudamah)", "02_Raudhah-al-Nazhir_Ibn-Qudamah_md"),
    "muwafaqat": ("Al-Muwafaqat (al-Syathibi)", "03_Al-Muwafaqat_al-Syathibi_md"),
    "qawaid": ("Al-Qawa'id (Ibn Rajab)", "04_Al-Qawaid_Ibn-Rajab_md"),
}
HARAKAT = re.compile(r"[ً-ٰٟۖ-ۭـ]")
# Tiga bentuk penanda halaman pada berkas sumber
KAKI = re.compile(r"^(?:> \*)?\s*الجزء: *([^¦*]+?) *¦ *الصفحة: *(\d+)\*?\s*$")  # di akhir halaman
KEPALA = re.compile(r"^## ج(\d+) - ص(\d+)")                                      # di awal halaman
AWALAN = ["", "و", "ف", "ب", "ل", "ال", "وال", "فال", "بال", "لل", "ولل", "كال"]
PANJANG = 900


def normal(teks: str) -> str:
    t = HARAKAT.sub("", teks).replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")
    return " ".join(re.findall(r"[ء-ي]+", t))


@functools.lru_cache(maxsize=None)
def halaman(kunci: str) -> tuple:
    """((juz, halaman, berkas, teks), ...)"""
    folder = os.path.join(FOLDER, KITAB[kunci][1])
    berkas = [p for p in sorted(glob.glob(os.path.join(folder, "*.md")))
              if os.path.basename(p) not in ("info-kitab.md", "README.md")]
    hasil = []
    for path in berkas:
        nama, isi, label = os.path.basename(path), [], None
        with open(path, encoding="utf-8") as f:
            for line in f.read().split("\n"):
                kaki, kepala = KAKI.match(line), KEPALA.match(line)
                if kaki or kepala:
                    if kaki:
                        label = (kaki[1].strip(), kaki[2])
                    if isi and "".join(isi).strip():
                        hasil.append((*(label or ("?", "?")), nama, "\n".join(isi).strip()))
                    isi, label = [], ((kepala[1], kepala[2]) if kepala else None)
                    continue
                if line.strip() not in ("---", "&nbsp;"):
                    isi.append(line.replace("&quot;", '"').replace("&nbsp;", " "))
        if "".join(isi).strip():
            hasil.append((*(label or ("?", "?")), nama, "\n".join(isi).strip()))
    return tuple(hasil)


@functools.lru_cache(maxsize=None)
def _indeks(kunci: str):
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.execute("create virtual table p using fts5(isi)")
    c.executemany("insert into p(rowid, isi) values(?, ?)", ((i + 1, normal(h[3])) for i, h in enumerate(halaman(kunci))))
    return c


def _pokok(kata: str) -> str:
    return kata[2:] if kata.startswith("ال") and len(kata) > 4 else kata


def _cuplikan(teks: str, kata: list) -> str:
    token = teks.split()
    pokok = {_pokok(k) for k in kata}
    tanda = [(i, p) for i, t in enumerate(token) for p in pokok if normal(t).replace(" ", "") in {a + p for a in AWALAN}]
    rata = " ".join(token)
    if not tanda:
        return rata[:PANJANG]
    pusat = max(tanda, key=lambda m: (len({p for j, p in tanda if 0 <= j - m[0] < 40}), -m[0]))[0]
    awal = max(0, len(" ".join(token[:pusat])) - PANJANG // 3)
    return ("… " if awal else "") + rata[awal:awal + PANJANG] + (" …" if awal + PANJANG < len(rata) else "")


def cari(kunci: str, istilah: list, batas: int = 6, kecuali=()) -> list:
    """Hasil tiap istilah diambil bergiliran agar satu istilah tidak menghabiskan jatah."""
    daftar = []
    for frasa in istilah:
        kata = normal(frasa).split()
        if not kata:
            continue
        pola = []
        if len(kata) > 1:
            pola.append('"' + " ".join(kata) + '"')
        pola.append(" AND ".join("(" + " OR ".join(f'"{a}{_pokok(k)}"' for a in AWALAN) + ")" for k in kata))
        baris = []
        for q in pola:
            for (rid,) in _indeks(kunci).execute("select rowid from p where p match ? order by bm25(p) limit ?", (q, batas * 2)):
                if rid not in baris:
                    baris.append(rid)
        daftar.append((kata, baris))
    hasil, terpakai = [], set(kecuali)
    for urutan in range(batas * 2):
        for kata, baris in daftar:
            if urutan < len(baris) and baris[urutan] not in terpakai and len(hasil) < batas:
                rid = baris[urutan]
                terpakai.add(rid)
                juz, hlm, berkas, teks = halaman(kunci)[rid - 1]
                hasil.append({"rid": rid, "juz": juz, "halaman": hlm, "berkas": berkas, "teks": _cuplikan(teks, kata)})
    return hasil
