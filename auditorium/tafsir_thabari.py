"""Anggota Tim Tafsir: Al-Thabari.

Awal bagian = judul tebal "القول في تأويل ... {kutipan ayat}". Kutipan dicocokkan
berurutan dengan rujukan teks ayat untuk menentukan surah dan rentang ayat.
"""
import bisect
import functools
import re

import tafsir_umum as U

KITAB = "Tafsir al-Thabari"
# Bentuk judul ayat di berkas sumber, tidak semuanya tebal atau memakai kurung {..}
_QAUL = r"(?:\*\*\s*)?القول في (?:تأويل|تاويل)"
_SELESAI = r"(?=\s*(?:يقول تعالى|يقول جل|يقول:|يعني بذلك|يعني تعالى|يعني جل|اختلف|قال أبو جعفر|\{|\}|\[|\*\*|$))"
JUDUL = re.compile(
    r"(?m)^(?:"
    + _QAUL + r"[^{}\n]{0,160}?\{([^{}]{1,1500})\}"
    + r"|\*\*(?:[^{}\n]{0,160}?(?:تأويل|تاويل|وقوله|قوله)[^{}]{0,200}?)?\{([^{}]{1,1500})\}"
    + r"|" + _QAUL + r" قوله(?: تعالى| جل ثناؤه| عز وجل)?\s*:?\s*\{?\s*([^{}\n]{8,900}?)" + _SELESAI
    + r")"
)
SURAH = re.compile(r"(?m)^\*\*\s*(?:القول في )?(?:تفسير )?سور[ةه] [^\[\]{}\d\n]{1,60}\*\*\s*$")
MIN_HURUF = 8   # kutipan lebih pendek hanya diterima tepat di posisi lanjutan


def _cocok(k: str, surah: int, mulai: int):
    """Posisi (awal, akhir) kutipan dalam surah, dicari mulai dari `mulai`."""
    untai = U.rangkaian_surah(surah)[0]
    n = min(len(k), 14)
    i = untai.find(k[:n], mulai)
    if i < 0 and len(k) >= 24:   # awal kutipan berbeda ejaan: coba potongan sesudahnya
        j = untai.find(k[8:22], mulai)
        i = j - 8 if j >= 8 else -1
    if i < 0:
        return None
    batas = i + int(len(k) * 1.3) + 40
    t = untai.rfind(k[-n:], i, batas)
    akhir = t + n if t >= 0 else min(i + len(k), len(untai))
    return i, akhir


@functools.lru_cache(maxsize=1)
def muat():
    teks = U.Teks(U.folder_kitab("01_Tafsir-al-Thabari_md"))
    batas = U.batas_surah(teks)
    awal_surah = [x[0] for x in batas]
    posisi, marks = {}, []
    for m in JUDUL.finditer(teks.stream):
        k = U.kerangka(re.sub(r"\[[^\]]*\]|\(\d+\)", " ", m[1] or m[2] or m[3]))
        baris = teks.baris_ke(m.start())
        n = bisect.bisect_right(awal_surah, baris)
        if len(k) < 2 or not n:
            continue
        # judul surah berada di awal halaman, jadi sisa surah sebelumnya masih mungkin muncul
        for surah in (batas[n - 1][1], batas[n - 1][1] - 1):
            if surah < 1:
                continue
            p = posisi.get(surah, 0)
            r = _cocok(k, surah, max(0, p - 400))
            if r and (len(k) >= 20 and r[0] - p < 3000 or len(k) >= MIN_HURUF and r[0] - p < 600 or abs(r[0] - p) <= 40):
                a, b = U.ayat_pada(surah, r[0]), U.ayat_pada(surah, max(r[0], r[1] - 1))
                marks.append((baris, surah, a, b))
                posisi[surah] = max(p, r[0])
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
