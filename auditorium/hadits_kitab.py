#!/usr/bin/env python3
"""Anggota Tim Hadits: mengambil satu hadits berdasarkan kitab + nomor, tanpa AI.

Enam kitab memakai awalan "nomor - ". Shahih Muslim memakai nomor dalam kurung
(penomoran Muhammad Fu'ad Abd al-Baqi) dengan "(...)" untuk riwayat lanjutan.
Teks sesudah tanda ">" sampai penanda halaman adalah catatan penyunting.

Pakai: python3 auditorium/hadits_kitab.py bukhari 6696
"""
import functools
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = os.path.join(ROOT, "kitab-rujukan-inti", "kitab-hadits-utama")
KITAB = {
    "bukhari": ("Shahih al-Bukhari", "01_Shahih-al-Bukhari_md"),
    "muslim": ("Shahih Muslim", "02_Shahih-Muslim_md"),
    "abudawud": ("Sunan Abi Dawud", "03_Sunan-Abi-Dawud_md"),
    "tirmidzi": ("Jami' al-Tirmidzi", "04_Jami-al-Tirmidzi_md"),
    "nasai": ("Sunan al-Nasa'i", "05_Sunan-al-Nasai_md"),
    "ibnmajah": ("Sunan Ibn Majah", "06_Sunan-Ibn-Majah_md"),
    "ahmad": ("Musnad Ahmad", "07_Musnad-Ahmad_md"),
}
HARAKAT = re.compile(r"[ً-ٰٟۖ-ۭـ]")
FOOTER = re.compile(r"^> \*(?:.*الحديث: *(\d+))?.*?الجزء: *(\d+).*?الصفحة: *(\d+)")
AWAL = re.compile(r"^(?:\*\*)?\s*(\d{1,5})\s*[-–]\s+(?=\S)")
AWAL_MUSLIM = re.compile(r"^(?:\*\*)?\s*(?:\d+\s*)?(?:[-–]\s*)?\((\d{1,4}|\.\.\.|…)\)\s*(?=\S)")
PERAWI = re.compile(r"حدثنا|حدثني|اخبرنا|أخبرنا|اخبرني|أخبرني|أنبأنا|وحدث")
# Baris tebal yang benar-benar judul. Baris tebal lain (mis. **[ص: 143]**) bagian dari matan.
JUDUL = re.compile(r"^\*\*[\s\d\-–().\[\]]*(?:باب|كتاب|ابواب|أبواب|مسند|حديث|تتمة|بقية|اول|أول|اخر|آخر|ومن حديث|من حديث)")
ANOTASI = re.compile(r"^\*\*\[(?:تعليق|حكم|شرح)")
# Baris sebelum judul ini adalah pengantar penyunting yang juga memakai daftar bernomor
MULAI = {"ahmad": re.compile(r"^## مسند ابي بكر|^## مسند أبي بكر")}
MAKS_CATATAN = 2000


def _awal(kunci: str, polos: str, lalu: int):
    """Nomor hadits bila baris ini membuka hadits, selain itu None."""
    if kunci == "muslim":
        m = AWAL_MUSLIM.match(polos)
        if not m or not PERAWI.search(polos[:200]) and not re.match(r"^(?:\*\*)?\s*\d+\s*[-–]", polos):
            return None
        return int(m[1]) if m[1].isdigit() else (lalu or None)
    m = AWAL.match(polos)
    if not m:
        return None
    n = int(m[1])
    # nomor harus berurutan agar daftar bernomor di catatan kaki tidak dianggap hadits;
    # mundur sedikit diizinkan karena ada nomor salah letak di berkas sumber
    if 0 < n - lalu <= 30 or (0 < n - lalu <= 1500 and PERAWI.search(polos[:250])) \
            or (-30 <= n - lalu < 0 and PERAWI.search(polos[:250])):
        return n
    return None


@functools.lru_cache(maxsize=None)
def muat(kunci: str) -> dict:
    """{nomor: [entri]} untuk satu kitab."""
    daftar, entri, lalu = {}, None, 0
    mulai = MULAI.get(kunci)
    folder = os.path.join(FOLDER, KITAB[kunci][1])
    for path in sorted(glob.glob(os.path.join(folder, "bagian-*.md"))) or sorted(glob.glob(os.path.join(folder, "*.md"))):
        tertunda, catatan, di_catatan, pemilik = [], [], False, None  # tertunda: (nomor, entri) di halaman ini
        with open(path, encoding="utf-8") as f:
            baris = f.read().split("\n")
        for no, line in enumerate(baris, 1):
            kaki = FOOTER.match(line)
            if kaki:  # label halaman berada di AKHIR halaman
                hal = (int(kaki[2]), int(kaki[3]))
                if pemilik is not None and all(e is not pemilik[1] for _, e in tertunda):
                    sehalaman = tertunda + [pemilik]
                else:
                    sehalaman = tertunda
                nomor_halaman = list(dict.fromkeys(n for n, _ in sehalaman))
                for n, e in tertunda:
                    e["halaman_awal"] = e["halaman_awal"] or hal
                    e["halaman_akhir"] = hal
                    if kaki[1]:
                        e["label"].add(int(kaki[1]))
                if catatan:  # catatan berlaku per halaman, tidak bisa dipastikan milik hadits yang mana
                    for n, e in sehalaman:
                        e["catatan"] += catatan
                        e["berbagi"] |= {x for x in nomor_halaman if x != n}
                tertunda, catatan, di_catatan, pemilik = [], [], False, None
                continue
            polos = HARAKAT.sub("", line)
            if mulai:
                if mulai.match(polos):
                    mulai = None
                continue
            n = None if line.startswith(">") else _awal(kunci, polos, lalu)
            if n is not None:
                entri = {"teks": [line], "catatan": [], "berbagi": set(), "label": set(), "halaman_awal": None, "halaman_akhir": None,
                         "sumber": f"{os.path.basename(path)}:{no}"}
                daftar.setdefault(n, []).append(entri)
                lalu, di_catatan = n, False
                tertunda.append((n, entri))
                continue
            if line.startswith(">") or ANOTASI.match(polos):
                if not di_catatan:
                    di_catatan, pemilik = True, (lalu, entri) if entri is not None else None
                line = line.lstrip("> ")
            if line.strip() in ("", "---"):
                continue
            if di_catatan:
                catatan.append(line)
                continue
            if line.startswith("#"):
                continue
            if line.startswith("**") and JUDUL.match(polos):  # judul bab/kitab mengakhiri hadits
                entri = None
                continue
            if entri is not None:
                entri["teks"].append(line)
                if all(e is not entri for _, e in tertunda):
                    tertunda.append((lalu, entri))
    return daftar


def cari(kunci: str, nomor: int) -> dict:
    nama = KITAB[kunci][0]
    bagian = []
    for e in muat(kunci).get(nomor, []):
        catatan = "\n".join(e["catatan"])
        bagian.append({
            "halaman_awal": e["halaman_awal"], "halaman_akhir": e["halaman_akhir"], "sumber": e["sumber"],
            "teks": "\n".join(e["teks"]),
            "berbagi": sorted(e["berbagi"]),
            "catatan": catatan[:MAKS_CATATAN] + (" …(dipotong)" if len(catatan) > MAKS_CATATAN else ""),
        })
    return {"kitab": nama, "kunci": kunci, "nomor": nomor,
            "status": "DITEMUKAN" if bagian else "TIDAK DITEMUKAN", "bagian": bagian}


def lokasi(b: dict) -> str:
    (j1, h1), (_, h2) = b["halaman_awal"] or ("?", "?"), b["halaman_akhir"] or ("?", "?")
    return f"juz {j1}, hlm. {h1}" + (f"–{h2}" if h2 != h1 else "")


def ke_markdown(hasil: dict) -> str:
    out = [f"### {hasil['kitab']} no. {hasil['nomor']}", f"Status: {hasil['status']}"]
    for i, b in enumerate(hasil["bagian"], 1):
        judul = f"Riwayat {i} — " if len(hasil["bagian"]) > 1 else ""
        out += ["", f"{judul}{lokasi(b)} (sumber: {b['sumber']})", "", b["teks"]]
        if b["catatan"]:
            awas = (f" — PERHATIAN: catatan halaman ini juga memuat catatan untuk hadits no. "
                    f"{', '.join(map(str, b['berbagi']))}; hukum hadits di dalamnya belum tentu milik nomor ini") if b["berbagi"] else ""
            out += ["", f"Catatan penyunting (bukan matan){awas}: {b['catatan']}"]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in KITAB:
        sys.exit(__doc__)
    print(ke_markdown(cari(sys.argv[1], int(sys.argv[2]))))
