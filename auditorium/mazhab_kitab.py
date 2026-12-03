"""Anggota Tim Mazhab: pencarian per kitab tanpa AI melalui indeks FTS5 lokal.

Setiap sub-agent kitab hanya membuka kitabnya sendiri dari `_indeks/kitab.db`,
dengan variasi awalan kata Arab, urutan BM25, dan cuplikan di sekitar istilah.
"""
import os
import re
import sqlite3

from ushul_kitab import AWALAN, HARAKAT, _cuplikan, _pokok, normal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KITAB_ROOT = os.path.join(ROOT, "kitab-rujukan-inti")

MAZHAB_INFO = {
    "syafii": ("Mazhab Syafi'i", "kitab-mazhab-syafii"),
    "hanafi": ("Mazhab Hanafi", "kitab-mazhab-hanafi"),
    "maliki": ("Mazhab Maliki", "kitab-mazhab-maliki"),
    "hanbali": ("Mazhab Hanbali", "kitab-mazhab-hanbali"),
}

KITAB = {
    "syafii": {
        "syafii_risalah": ("Al-Risalah (al-Syafi'i)", "01_Al-Risalah_Imam-Syafii_md"),
        "syafii_umm": ("Al-Umm (al-Syafi'i)", "02_Al-Umm_Imam-Syafii_md"),
        "syafii_majmu": ("Al-Majmu' (al-Nawawi)", "03_Al-Majmu-Syarh-al-Muhadzdzab_Imam-Nawawi_md"),
        "syafii_raudhah": ("Raudhah al-Thalibin (al-Nawawi)", "04_Raudhah-al-Thalibin_Imam-Nawawi_md"),
        "syafii_minhaj": ("Minhaj al-Thalibin (al-Nawawi)", "05_Minhaj-al-Thalibin_Imam-Nawawi_md"),
        "syafii_tuhfah": ("Tuhfat al-Muhtaj (Ibn Hajar al-Haitami)", "06_Tuhfat-al-Muhtaj_Ibn-Hajar-al-Haitami_md"),
        "syafii_nihayah": ("Nihayat al-Muhtaj (al-Ramli)", "07_Nihayat-al-Muhtaj_Syamsuddin-al-Ramli_md"),
    },
    "hanafi": {
        "hanafi_mabsuth": ("Al-Mabsuth (al-Sarakhsi)", "01_Al-Mabsuth_al-Sarakhsi_md"),
        "hanafi_quduri": ("Mukhtashar al-Quduri", "02_Mukhtashar-al-Quduri_md"),
        "hanafi_badai": ("Bada'i al-Shana'i (al-Kasani)", "03_Badai-al-Shanai_al-Kasani_md"),
        "hanafi_hidayah": ("Al-Hidayah (al-Marghinani)", "04_Al-Hidayah_al-Marghinani_md"),
        "hanafi_radd": ("Radd al-Muhtar (Ibn Abidin)", "05_Radd-al-Muhtar_Ibn-Abidin_md"),
    },
    "maliki": {
        "maliki_muwaththa": ("Al-Muwaththa' (Imam Malik)", "01_Al-Muwaththa_Imam-Malik_md"),
        "maliki_mudawwanah": ("Al-Mudawwanah (Imam Malik)", "02_Al-Mudawwanah-al-Kubra_Imam-Malik_md"),
        "maliki_risalah": ("Al-Risalah (Ibn Abi Zaid)", "03_Al-Risalah_Ibn-Abi-Zaid-al-Qairawani_md"),
        "maliki_khalil": ("Mukhtashar Khalil", "04_Mukhtashar-Khalil_md"),
        "maliki_kabir": ("Al-Syarh al-Kabir (al-Dardir)", "05_Al-Syarh-al-Kabir_al-Dardir_md"),
    },
    "hanbali": {
        "hanbali_mughni": ("Al-Mughni (Ibn Qudamah)", "01_Al-Mughni_Ibn-Qudamah_md"),
        "hanbali_inshaf": ("Al-Inshaf (al-Mardawi)", "02_Al-Inshaf_al-Mardawi_md"),
        "hanbali_zad": ("Zad al-Mustaqni' (al-Hajjawi)", "03_Zad-al-Mustaqni_al-Hajjawi_md"),
        "hanbali_raudh": ("Al-Raudh al-Murbi' (al-Buhuti)", "04_Al-Raudh-al-Murbi_al-Buhuti_md"),
        "hanbali_kasyaf": ("Kasyaf al-Qina' (al-Buhuti)", "05_Kasyaf-al-Qina_al-Buhuti_md"),
        "hanbali_iqtidha": ("Iqtidha' al-Shirath (Ibn Taymiyyah)", "06_Iqtidha-al-Shirath_Ibn-Taymiyyah_md"),
    },
}

_PAGE_RE = re.compile(r"الجزء:\s*([^¦\-*]+?)\s*(?:¦|-)\s*الصفحة:\s*(\d+)")


def _parse_page(page_info: str) -> tuple:
    m = _PAGE_RE.search(page_info or "")
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return (page_info or "?").strip(), "?"


def cari(mazhab: str, kunci_kitab: str, istilah: list, batas: int = 4, kecuali=()) -> list:
    """Cari istilah di satu kitab mazhab via FTS5 lokal, bergiliran per istilah."""
    _, cat = MAZHAB_INFO[mazhab]
    _, folder_kitab = KITAB[mazhab][kunci_kitab]
    db_path = os.path.join(KITAB_ROOT, cat, "_indeks", "kitab.db")
    if not os.path.exists(db_path):
        return []

    conn = sqlite3.connect(db_path)
    try:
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
            terlihat = set()
            for q in pola:
                rows = conn.execute(
                    "SELECT file, start_line, page_info, text_orig "
                    "FROM pages_fts WHERE text_norm MATCH ? AND kitab = ? "
                    "ORDER BY bm25(pages_fts) LIMIT ?",
                    (q, folder_kitab, batas * 2),
                ).fetchall()
                for file_rel, start_line, page_info, text_orig in rows:
                    rid = (file_rel, start_line)
                    if rid not in terlihat:
                        terlihat.add(rid)
                        baris.append((rid, page_info, text_orig))
            daftar.append((kata, baris))
    finally:
        conn.close()

    hasil, terpakai = [], set(kecuali)
    for urutan in range(batas * 2):
        for kata, baris in daftar:
            if urutan < len(baris):
                rid, page_info, text_orig = baris[urutan]
                if rid not in terpakai and len(hasil) < batas:
                    terpakai.add(rid)
                    juz, hlm = _parse_page(page_info)
                    hasil.append({
                        "rid": rid,
                        "juz": juz,
                        "halaman": hlm,
                        "berkas": os.path.basename(rid[0]),
                        "teks": _cuplikan(text_orig, kata),
                    })
    return hasil
