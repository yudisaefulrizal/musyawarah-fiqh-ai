"""Anggota Tim Tafsir: Ibn Katsir.

Awal bagian = blok ayat bernomor {... (6) ... (7)}. Nomor dalam kurung juga dipakai
untuk catatan kaki, jadi sebuah nomor hanya diterima bila teks sebelumnya cocok
dengan ujung ayat bernomor itu pada surah yang sedang dibahas.
"""
import bisect
import difflib
import functools
import re

import tafsir_umum as U

KITAB = "Tafsir Ibn Katsir"
BLOK = re.compile(r"(?m)^(?:\*\*\s*)?\{([^{}]{0,6000}?)\}")
SURAH = re.compile(r"(?m)^(?:\*\*\s*)?(?:آخر )?تفسير سور[ةه] [^\[\]{}\n]{1,60}$|^\*\*\s*سور[ةه] [^\[\]{}\d\n]{1,60}?\*\*\s*$")


def _ayat_cocok(isi: str, surah: int) -> list:
    ref, hasil = U.rujukan_ayat().get(surah, {}), []
    sebelum = 0
    for m in re.finditer(r"\(\s*(\d+)\s*\)|(?<=\s)(\d+)(?=\s*$)", isi):
        v = int(m[1] or m[2])
        if v not in ref:
            continue
        ekor = ref[v][-14:]
        potongan = U.kerangka(isi[sebelum:m.start()])[-len(ekor):]
        if sebelum == 0 and 6 <= len(potongan) < len(ekor):  # blok bisa dimulai dari tengah ayat
            ekor = ekor[-len(potongan):]
        if potongan and difflib.SequenceMatcher(None, potongan, ekor, autojunk=False).ratio() >= 0.8:
            hasil.append(v)
            sebelum = m.end()
    return hasil


@functools.lru_cache(maxsize=1)
def muat():
    teks = U.Teks(U.folder_kitab("02_Tafsir-Ibn-Katsir_md"))
    batas = U.batas_surah(teks)
    awal_surah = [x[0] for x in batas]
    terakhir, marks = {}, []
    for m in BLOK.finditer(teks.stream):
        baris = teks.baris_ke(m.start())
        n = bisect.bisect_right(awal_surah, baris)
        if not n or not re.search(r"\d", m[1]):
            continue
        # judul surah berada di awal halaman, jadi sisa surah sebelumnya masih mungkin muncul
        for surah in (batas[n - 1][1], batas[n - 1][1] - 1, batas[n - 1][1] + 1):
            if not 1 <= surah <= 114:
                continue
            v = _ayat_cocok(m[1], surah)
            lalu = terakhir.get(surah, 0)
            if v and lalu - 2 <= min(v) <= lalu + 40:  # urutan ayat harus maju
                marks.append((baris, surah, min(v), max(v)))
                terakhir[surah] = max(lalu, max(v))
                break
    cuts = sorted({x[0] for x in marks} | {teks.baris_ke(m.start()) for m in SURAH.finditer(teks.stream)})
    sections = []
    for awal, s, a, b in marks:
        i = bisect.bisect_right(cuts, awal)
        akhir = cuts[i] if i < len(cuts) else len(teks.lines)
        sections.append({"surah": s, "dari": a, "sampai": b, "awal": awal, "akhir": akhir})
    return teks, sections


def cari(surah: int, ayat: int) -> dict:
    teks, sections = muat()
    return U.cari_pada(teks, sections, KITAB, surah, ayat)
