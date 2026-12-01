"""Bagian bersama anggota Tim Tafsir: memuat berkas kitab, rujukan teks ayat, dan format hasil."""
import bisect
import functools
import glob
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARAKAT = re.compile(r"[ً-ٰٟۖ-ۭـ]")
FOOTER = re.compile(r"^> \*.*الجزء: *(\d+).*الصفحة: *(\d+)")


def folder_kitab(nama: str) -> str:
    return os.path.join(ROOT, "kitab-rujukan-inti", "kitab-tafsir", nama)


class Teks:
    """Seluruh bagian satu kitab menjadi satu daftar baris bersih + label halaman tiap baris."""

    def __init__(self, folder: str):
        self.lines, self.pages, self.sources, self.judul = [], [], [], []
        for path in sorted(glob.glob(os.path.join(folder, "bagian-*.md"))):
            pending, in_note = [], False
            with open(path, encoding="utf-8") as f:
                raw = f.read().split("\n")
            for no, line in enumerate(raw, 1):
                footer = FOOTER.match(line)
                if footer:  # label halaman berada di AKHIR halaman
                    for i in pending:
                        self.pages[i] = (int(footer[1]), int(footer[2]))
                    pending, in_note = [], False
                    continue
                if line.startswith(">"):  # awal blok catatan kaki penyunting
                    in_note = True
                elif line.startswith("**"):  # teks utama bisa berlanjut setelah catatan kaki
                    in_note = False
                if line.startswith("## "):  # judul daftar isi: dicatat, tidak ikut teks
                    self.judul.append((len(self.lines), HARAKAT.sub("", line[3:]).strip()))
                if in_note or line.startswith("#") or line.strip() in ("", "---", "**"):
                    continue
                pending.append(len(self.lines))
                self.lines.append(line)
                self.pages.append(None)
                self.sources.append((os.path.basename(path), no))
        plain = [HARAKAT.sub("", x) for x in self.lines]
        self.starts, pos = [], 0
        for x in plain:
            self.starts.append(pos)
            pos += len(x) + 1
        self.plain = plain
        self.stream = "\n".join(plain)  # teks tanpa harakat untuk mencari penanda

    def baris_ke(self, posisi: int) -> int:
        return bisect.bisect_right(self.starts, posisi) - 1

    def bagian(self, surah: int, dari: int, sampai: int, awal: int, akhir: int) -> dict:
        i, j = awal, akhir - 1
        return {
            "rentang": f"{surah}:{dari}" + (f"-{sampai}" if sampai != dari else ""),
            "halaman_awal": self.pages[i],
            "halaman_akhir": self.pages[j],
            "sumber": f"{self.sources[i][0]}:{self.sources[i][1]} s.d. {self.sources[j][0]}:{self.sources[j][1]}",
            "teks": "\n\n".join(self.lines[i:j + 1]),
        }


def kerangka(teks: str) -> str:
    """Rangka huruf untuk membandingkan ayat antar-ejaan (tanpa harakat, alif, hamzah, spasi)."""
    t = HARAKAT.sub("", teks).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    return "".join(c for c in t if "ب" <= c <= "ي")


def _nama(judul: str) -> str:
    return kerangka(re.sub(r"^\s*(?:القول في )?(?:تفسير )?سور[ةه]\s+", "", judul))


@functools.lru_cache(maxsize=1)
def nama_surah() -> tuple:
    """114 nama surah berurutan, dibaca dari judul "## سورة ..." pada al-Thabari."""
    teks = Teks(folder_kitab("01_Tafsir-al-Thabari_md"))
    nama = tuple(_nama(j) for _, j in teks.judul if re.match(r"(?:القول في )?(?:تفسير )?سور[ةه] ", j))
    if len(nama) != 114:
        raise RuntimeError(f"Judul surah pada al-Thabari berjumlah {len(nama)}, seharusnya 114")
    return nama


def batas_surah(teks: "Teks") -> list:
    """[(baris, nomor_surah)] dari judul surah kitab; judul yang tidak berurutan diabaikan."""
    nama, hasil, berikut = nama_surah(), [], 0
    for baris, judul in teks.judul:
        n = _nama(judul)
        for k in range(berikut, min(berikut + 2, 114)):
            if n == nama[k]:
                hasil.append((baris, k + 1))
                berikut = k + 1
                break
    return hasil


@functools.lru_cache(maxsize=1)
def rujukan_ayat() -> dict:
    """{surah: {ayat: rangka}} diambil dari kutipan ayat bernomor di al-Qurthubi."""
    import tafsir_qurthubi

    teks, sections = tafsir_qurthubi.muat()
    ref = {}
    for s in sections:
        head = "\n".join(teks.plain[s["awal"] + 1:min(s["akhir"], s["awal"] + 14)])
        head = re.sub(r"\*\*|\[\s*سورة[^\]]*\]|\d+\s*\]|\[ص:\s*\d+\]|«\d+»", " ", head)
        pos = 0
        for v in range(s["dari"], s["sampai"] + 1):
            m = re.compile(rf"\(\s*{v}\s*\)").search(head, pos)
            if not m:
                break
            potongan = re.sub(r"^.*(?:مسائل|مسألتان|مسألة واحدة)\s*:?", "", head[pos:m.start()], flags=re.S)
            huruf = kerangka(potongan)
            if v == 1 and s["surah"] != 1:  # basmalah pembuka surah bukan bagian ayat
                basmalah = kerangka("بسم الله الرحمن الرحيم")
                if basmalah in huruf:
                    huruf = huruf.split(basmalah)[-1] or huruf
            ref.setdefault(s["surah"], {}).setdefault(v, huruf)
            pos = m.end()
    return ref


@functools.lru_cache(maxsize=None)
def rangkaian_surah(surah: int):
    """Rangka seluruh surah sebagai satu untai + posisi awal tiap ayat."""
    ayat = rujukan_ayat().get(surah, {})
    untai, posisi, nomor = "", [], []
    for v in sorted(ayat):
        posisi.append(len(untai))
        nomor.append(v)
        untai += ayat[v]
    return untai, posisi, nomor


def ayat_pada(surah: int, posisi: int) -> int:
    _, awal, nomor = rangkaian_surah(surah)
    return nomor[bisect.bisect_right(awal, posisi) - 1]


def cari_pada(teks: Teks, sections: list, kitab: str, surah: int, ayat: int) -> dict:
    found = [s for s in sections if s["surah"] == surah and s["dari"] <= ayat <= s["sampai"]]
    gabung = []  # bagian yang bersambungan disatukan
    for s in sorted(found, key=lambda x: x["awal"]):
        if gabung and s["awal"] <= gabung[-1]["akhir"]:
            g = gabung[-1]
            g.update(akhir=max(g["akhir"], s["akhir"]), dari=min(g["dari"], s["dari"]), sampai=max(g["sampai"], s["sampai"]))
        else:
            gabung.append(dict(s))
    bagian = [teks.bagian(surah, s["dari"], s["sampai"], s["awal"], s["akhir"]) for s in gabung]
    return {"kitab": kitab, "ayat": f"{surah}:{ayat}",
            "status": "DITEMUKAN" if bagian else "TIDAK DITEMUKAN", "bagian": bagian}


def lokasi(b: dict) -> str:
    (j1, h1), (j2, h2) = b["halaman_awal"] or ("?", "?"), b["halaman_akhir"] or ("?", "?")
    if (j1, h1) == (j2, h2):
        return f"juz {j1}, hlm. {h1}"
    return f"juz {j1}, hlm. {h1}–{h2}" if j1 == j2 else f"juz {j1} hlm. {h1} – juz {j2} hlm. {h2}"


def ke_markdown(hasil: dict) -> str:
    out = [f"# {hasil['kitab']}: {hasil['ayat']}", "", f"Status: {hasil['status']}"]
    for b in hasil["bagian"]:
        out += ["", "---", "", f"Cakupan bagian: {b['rentang']}", f"Lokasi: {lokasi(b)}",
                f"Sumber: {b['sumber']}", "", b["teks"]]
    return "\n".join(out) + "\n"
