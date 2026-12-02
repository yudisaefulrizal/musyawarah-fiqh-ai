"""Alur Tim Mazhab: Ketua menentukan istilah fikih mazhabnya, anggota kitab (kode) mencari, Ketua memvalidasi.

Setiap sub-agent kitab bekerja murni lewat kode (tanpa AI). Hanya cuplikan VALID
yang keluar dari tim ke tahap berikutnya.
"""
import os
import re

import mazhab_kitab as M
from tim_tafsir import MAKS_SISIP, _tulis
from tim_ushul import baca_istilah

MAKS_ISTILAH = 5
MAKS_TAMBAHAN = 3
PER_KITAB = 4
PER_KITAB_TAMBAHAN = 2
TIDAK_ADA = "Tim Mazhab tidak menemukan cuplikan kitab yang lolos validasi untuk topik ini."


def ambil(mazhab: str, istilah: list, data: dict, batas: int, emit) -> None:
    """Tambahkan hasil pencarian ke data {id: hasil}; dikerjakan kode tiap kitab, tanpa AI."""
    label_mazhab, _ = M.MAZHAB_INFO[mazhab]
    for kunci, (nama, _) in M.KITAB[mazhab].items():
        tahap = f"5. {label_mazhab} — {nama}"
        emit({"type": "thinking", "agentId": kunci, "stage": tahap, "bubble": f"Mencari {'، '.join(istilah)}..."[:165]})
        lama = [d["rid"] for d in data.values() if d["kunci"] == kunci]
        try:
            hasil = M.cari(mazhab, kunci, istilah, batas, lama)
        except Exception:
            hasil = []
        for h in hasil:
            data[f"M{len(data) + 1}"] = {**h, "kunci": kunci, "kitab": nama}
        tempat = "; ".join(f"juz {h['juz']}, hlm. {h['halaman']}" for h in hasil)
        emit({
            "type": "result",
            "step": {
                "stage": tahap,
                "agentId": kunci,
                "bubble": f"{nama}: {len(hasil)} cuplikan.",
                "detail": tempat or "Tidak ada cuplikan.",
                "citation": f"{nama}: {tempat or '-'}",
            },
        })


def bahan(data: dict, ringkas: bool) -> str:
    out = []
    for kode, d in data.items():
        teks = M.HARAKAT.sub("", d["teks"]) if ringkas else d["teks"]
        out.append(f"### [{kode}] {d['kitab']}, juz {d['juz']}, hlm. {d['halaman']} ({d['berkas']})\n{teks}\n")
    return "\n".join(out)


def jalankan(
    mazhab: str,
    topic: str,
    protokol: str,
    expert_ctx: str,
    ar_query: str,
    folder_path: str,
    folder_name: str,
    run_agent,
    emit,
    sub: str = "",
) -> dict:
    """Jalankan 1 mazhab: Tugas 1 (istilah) -> 5-7 sub-agent kitab (kode) -> Tugas 2 (validasi & qaul mu'tamad)."""
    label_mazhab, _ = M.MAZHAB_INFO[mazhab]
    tim = "/".join(filter(None, [f"{folder_path}/tim-mazhab", sub, mazhab]))
    rel = "/".join(filter(None, [f"hasil/{folder_name}/tim-mazhab", sub, mazhab]))

    tahap = f"5. {label_mazhab} — Menentukan Istilah Fikih"
    emit({"type": "thinking", "agentId": mazhab, "stage": tahap, "bubble": f"Menentukan istilah bab & fikih khas {label_mazhab}..."})
    pilih = run_agent(
        mazhab,
        tahap,
        f"Topik: \"{topic}\" ({ar_query}).\nProtokol Metodologi:\n{protokol}\n\nFakta Panel Ahli:\n{expert_ctx}\n\n"
        f"TUGAS 1 (menentukan istilah pencarian): tentukan paling banyak {MAKS_ISTILAH} istilah/kata kunci Arab fikih "
        f"yang paling tepat untuk mencari bab terkait di kitab-kitab induk {label_mazhab} (misal istilah akad, syarat, "
        f"atau padanan klasiknya). Pakai redaksi yang lazim di kitab fikih klasik. Pada tahap ini jangan mengutip kitab.",
        extra_format="KATA: <istilah Arab dipisah koma>\n",
    )
    emit({"type": "result", "step": pilih})
    istilah = baca_istilah(pilih.get("kata_raw"), MAKS_ISTILAH) or baca_istilah(ar_query, MAKS_ISTILAH)

    def kosong(sebab: str) -> dict:
        _tulis(tim, "keluaran.md", f"# Keluaran {label_mazhab}\n\n{TIDAK_ADA}\n")
        return {
            "stage": f"5. Pandangan {label_mazhab}",
            "agentId": mazhab,
            "bubble": sebab[:165],
            "detail": TIDAK_ADA,
            "citation": "-",
        }

    data = {}
    if istilah:
        ambil(mazhab, istilah, data, PER_KITAB, emit)
    if not data:
        _tulis(tim, "pencarian.md", f"# Pencarian {label_mazhab}\n\nTidak ada hasil.\n\nIstilah: {istilah}\n\n{pilih['detail']}\n")
        return kosong("Tidak ada cuplikan kitab yang ditemukan.")

    catatan = []
    res = None
    for putaran in (1, 2):
        _tulis(tim, "pencarian.md", f"# Pencarian {label_mazhab}\n\nIstilah: {'، '.join(istilah)}\n\n{bahan(data, False)}")
        isi = bahan(data, True)
        _tulis(tim, "bacaan-ketua.md", isi)
        if len(isi.encode("utf-8")) <= MAKS_SISIP:
            sumber = f"=== CUPLIKAN KITAB {label_mazhab.upper()} (tanpa harakat) ===\n{isi}\n=== AKHIR CUPLIKAN ==="
        else:
            sumber = (
                f"Teksnya panjang. WAJIB buka dan baca SELURUH berkas `{rel}/bacaan-ketua.md` "
                f"({len(isi)} karakter) sebelum menilai."
            )
        boleh_tambah = putaran == 1
        tahap = f"5. {label_mazhab} — Telaah Kitab (Putaran {putaran})"
        emit({"type": "thinking", "agentId": mazhab, "stage": tahap, "bubble": f"Menelaah teks asli kitab {label_mazhab}..."})
        res = run_agent(
            mazhab,
            tahap,
            f"Topik: \"{topic}\".\nProtokol Metodologi:\n{protokol}\n\n{sumber}\n\n"
            f"TUGAS 2 (validasi & qaul mu'tamad): nilai HANYA dari cuplikan kitab di atas, bukan dari ingatan.\n"
            f"1. Cuplikan VALID bila benar membahas hukum/kaidah yang relevan dengan topik.\n"
            f"2. DETAIL: jelaskan qaul mu'tamad {label_mazhab} beserta 'illah, syarat/ambang batas hukum, dan rujukan kitabnya. "
            f"WAJIB salin TEKS ARAB ASLI (ibarat kitab secara verbatim, 1-3 kalimat kunci) persis dari cuplikan VALID di atas "
            f"disertai terjemahan bahasa Indonesianya dan Juz/Hlm. WAJIB nyatakan status nisbahnya secara jujur: "
            f"MANSHUSH/SHARIH atau TAKHRIJ/ILHAQ. JANGAN menyebut cuplikan yang ditolak atau proses pencarian.\n"
            + (
                f"3. TAMBAHAN: bila bab/istilah penting di {label_mazhab} belum terwakili, tulis istilah Arab lain "
                f"(paling banyak {MAKS_TAMBAHAN}); bila sudah cukup tulis none."
                if boleh_tambah
                else "3. Tidak ada putaran tambahan lagi; tulis TAMBAHAN: none."
            ),
            extra_format="VALID: <kode cuplikan valid, contoh M1, M4, atau none>\nTAMBAHAN: <istilah Arab dipisah koma, atau none>\n",
        )
        emit({"type": "result", "step": res})
        catatan.append(f"Putaran {putaran}\nVALID: {res.get('valid_raw')}\nTAMBAHAN: {res.get('tambahan_raw')}\n{res['detail']}")
        tambahan = [t for t in baca_istilah(res.get("tambahan_raw"), MAKS_TAMBAHAN) if t not in istilah] if boleh_tambah else []
        if not tambahan:
            break
        istilah += tambahan
        ambil(mazhab, tambahan, data, PER_KITAB_TAMBAHAN, emit)

    _tulis(tim, "penilaian-ketua.md", f"# Penilaian Ketua {label_mazhab}\n\n" + "\n\n".join(catatan) + "\n")
    valid = [k for k in dict.fromkeys(re.findall(r"M\d+", (res.get("valid_raw") or "").upper())) if k in data]
    if not valid:
        return kosong("Tidak ada cuplikan yang lolos validasi.")

    keluaran = {k: data[k] for k in valid}
    rujukan = "; ".join(f"{d['kitab']}, juz {d['juz']}, hlm. {d['halaman']}" for d in keluaran.values())
    _tulis(tim, "keluaran.md", f"# Keluaran {label_mazhab}\n\n## Kesimpulan {label_mazhab}\n\n{res['detail']}\n\n{bahan(keluaran, False)}")
    return {
        "stage": f"5. Pandangan {label_mazhab}",
        "agentId": mazhab,
        "bubble": res["bubble"],
        "detail": f"{res['detail']} [Teks asli: `{rel}/keluaran.md`]",
        "citation": rujukan,
    }
