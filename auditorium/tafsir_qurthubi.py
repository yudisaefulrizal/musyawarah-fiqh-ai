#!/usr/bin/env python3
"""Anggota Tim Tafsir: Al-Qurthubi. Mengambil tafsir satu ayat tanpa AI.

Awal bagian ditandai baris tebal **[سورة ... (N): آية M]**. Judul `##` di berkas
sumber TIDAK dipakai sebagai batas karena letaknya di awal halaman cetak, sehingga
masih bisa diikuti lanjutan pembahasan ayat sebelumnya.


"""
import bisect
import functools
import re

import tafsir_umum as U

KITAB = "Tafsir al-Qurthubi"

SEP = r"[\s*]+"  # penanda bisa terpecah menjadi beberapa baris dan tanda bintang
AYAT = re.compile(
    rf"\*\*[\s*:]*(?:قوله تعالى\s*)?\[\s*سورة[^()\[\]]*?\((\d+)\)\s*:{SEP}(?:ال)?(?:آية|آيات)"
    rf"{SEP}(\d+)(?:{SEP}(?:إلى|الى){SEP}(\d+))?[\s*]*\]"
)
# Pembuka surah berikutnya mengakhiri bagian ayat terakhir surah sebelumnya
SURAH = re.compile(r"(?m)^(?=\*\*|\[)(?:\*\*)?\s*\[?\s*(?:تفسير )?سور[ةه] [^\[\]\d*\n]{1,40}\]?\s*(?:\*\*)?\s*$")


@functools.lru_cache(maxsize=1)
def muat():
    teks = U.Teks(U.folder_kitab("03_Tafsir-al-Qurthubi_md"))
    stream = teks.stream
    marks = [(teks.baris_ke(m.start()), int(m[1]), int(m[2]), int(m[3] or m[2])) for m in AYAT.finditer(stream)]
    cuts = sorted({m[0] for m in marks} | {teks.baris_ke(m.start()) for m in SURAH.finditer(stream)})
    sections = []
    for start, surah, a, b in marks:
        k = bisect.bisect_right(cuts, start)
        end = cuts[k] if k < len(cuts) else len(teks.lines)
        sections.append({"surah": surah, "dari": a, "sampai": b, "awal": start, "akhir": end})
    return teks, sections


def cari(surah: int, ayat: int) -> dict:
    teks, sections = muat()
    return U.cari_pada(teks, sections, KITAB, surah, ayat)
