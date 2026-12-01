"""Alur Tim Ushul: Ketua menentukan istilah, anggota (kode) mencari di kitabnya, Ketua memvalidasi.

Hanya cuplikan yang VALID yang keluar dari tim. Semua yang lain tetap di folder tim-ushul/.
"""
import re

import ushul_kitab as U
from tim_tafsir import MAKS_SISIP, _tulis

MAKS_ISTILAH = 5          # putaran pertama
MAKS_TAMBAHAN = 3         # satu putaran tambahan
PER_KITAB = 6
PER_KITAB_TAMBAHAN = 3
TIDAK_ADA = "Tim Ushul tidak mengirim kutipan kitab ushul untuk topik ini."


def baca_istilah(teks: str, batas: int) -> list:
    hasil = []
    for x in re.split(r"[,،;|]+", teks or ""):
        x = " ".join(re.findall(r"[ء-ٟ]+", x))
        if x and x not in hasil:
            hasil.append(x)
    return hasil[:batas]


def ambil(istilah: list, data: dict, batas: int, emit) -> None:
    """Tambahkan hasil pencarian ke data {id: hasil}; dikerjakan kode, tanpa AI."""
    for kunci, (nama, _) in U.KITAB.items():
        agent_id, tahap = f"ushul_{kunci}", f"5B. Ushul — {nama}"
        emit({"type": "thinking", "agentId": agent_id, "stage": tahap, "bubble": f"Mencari {'، '.join(istilah)}..."[:165]})
        lama = [d["rid"] for d in data.values() if d["kunci"] == kunci]
        try:
            hasil = U.cari(kunci, istilah, batas, lama)
        except Exception:
            hasil = []
        for h in hasil:
            data[f"U{len(data) + 1}"] = {**h, "kunci": kunci, "kitab": nama}
        tempat = "; ".join(f"juz {h['juz']}, hlm. {h['halaman']}" for h in hasil)
        emit({"type": "result", "step": {
            "stage": tahap, "agentId": agent_id, "bubble": f"{nama}: {len(hasil)} cuplikan.",
            "detail": tempat or "Tidak ada cuplikan.", "citation": f"{nama}: {tempat or '-'}"}})


def bahan(data: dict, ringkas: bool) -> str:
    out = []
    for kode, d in data.items():
        teks = U.HARAKAT.sub("", d["teks"]) if ringkas else d["teks"]
        out.append(f"### [{kode}] {d['kitab']}, juz {d['juz']}, hlm. {d['halaman']} ({d['berkas']})\n{teks}\n")
    return "\n".join(out)


def jalankan(topic: str, konteks: str, folder_path: str, folder_name: str, run_agent, emit, sub: str = "") -> dict:
    tim = "/".join(filter(None, [f"{folder_path}/tim-ushul", sub]))
    rel = "/".join(filter(None, [f"hasil/{folder_name}/tim-ushul", sub]))
    dasar = f"Topik: \"{topic}\".\n\n=== BAHAN SIDANG (dalil, pendapat mazhab, fakta) ===\n{konteks}\n=== AKHIR BAHAN ==="
    tahap = "5B. Ketua Tim Ushul — Menentukan Istilah"
    emit({"type": "thinking", "agentId": "ushul_ketua", "stage": tahap, "bubble": "Menentukan istilah ushul yang perlu dicari..."})
    pilih = run_agent(
        "ushul_ketua", tahap,
        f"{dasar}\n\nTUGAS 1 (menentukan istilah): tentukan paling banyak {MAKS_ISTILAH} istilah/kaidah ushul dalam bahasa Arab "
        f"yang perlu dicari di kitab untuk menimbang cara berdalil pada bahan di atas, termasuk titik beda antarmazhab. "
        f"Pakai redaksi yang lazim di kitab klasik, campur kata pokok dan frasa. Pada tahap ini jangan mengutip.",
        extra_format="KATA: <istilah Arab dipisah koma>\n",
    )
    emit({"type": "result", "step": pilih})
    istilah = baca_istilah(pilih.get("kata_raw"), MAKS_ISTILAH)

    def kosong(sebab: str) -> dict:
        _tulis(tim, "keluaran.md", f"# Keluaran Tim Ushul\n\n{TIDAK_ADA}\n")
        return {"stage": "5B. Keluaran Tim Ushul", "agentId": "ushul_ketua", "bubble": sebab[:165], "detail": TIDAK_ADA, "citation": "-"}

    data = {}
    if istilah:
        ambil(istilah, data, PER_KITAB, emit)
    if not data:
        _tulis(tim, "pencarian.md", f"# Pencarian Tim Ushul\n\nTidak ada hasil.\n\nIstilah: {istilah}\n\n{pilih['detail']}\n")
        return kosong("Tidak ada cuplikan yang dapat diproses.")

    catatan = []
    for putaran in (1, 2):
        _tulis(tim, "pencarian.md", f"# Pencarian Tim Ushul\n\nIstilah: {'، '.join(istilah)}\n\n{bahan(data, False)}")
        isi = bahan(data, True)
        _tulis(tim, "bacaan-ketua.md", isi)
        if len((dasar + isi).encode("utf-8")) <= MAKS_SISIP:
            sumber = f"=== CUPLIKAN KITAB USHUL (tanpa harakat) ===\n{isi}\n=== AKHIR CUPLIKAN ==="
        else:
            sumber = (f"Teksnya panjang. WAJIB buka dan baca SELURUH berkas `{rel}/bacaan-ketua.md` "
                      f"({len(isi)} karakter) sebelum menilai.")
        boleh_tambah = putaran == 1
        tahap = f"5B. Ketua Tim Ushul — Validasi (Putaran {putaran})"
        emit({"type": "thinking", "agentId": "ushul_ketua", "stage": tahap, "bubble": "Memvalidasi kaidah dari teks kitab..."})
        res = run_agent(
            "ushul_ketua", tahap,
            f"{dasar}\n\n{sumber}\n\n"
            f"TUGAS 2 (validasi dan istinbath): nilai HANYA dari cuplikan di atas, bukan dari ingatan.\n"
            f"1. Cuplikan VALID bila isinya benar memuat kaidah yang relevan. Bedakan pendapat penulis kitab dari pendapat yang ia kutip atau bantah, "
            f"dan catatan penyunting bukan perkataan penulis.\n"
            f"2. DETAIL: kerangka istinbath dari cuplikan VALID saja, dalam satu baris, salin ibarat Arab kunci persis, sebut kitab, juz, halaman, "
            f"dan jelaskan penerapannya pada dalil serta titik beda mazhab. JANGAN menyebut cuplikan yang ditolak atau proses pencarian.\n"
            + ("3. TAMBAHAN: bila belum cukup, tulis istilah Arab lain (paling banyak "
               f"{MAKS_TAMBAHAN}); bila cukup tulis none." if boleh_tambah else "3. Tidak ada putaran tambahan lagi; tulis TAMBAHAN: none."),
            extra_format="VALID: <kode cuplikan valid, contoh U1, U7, atau none>\nTAMBAHAN: <istilah Arab dipisah koma, atau none>\n",
        )
        emit({"type": "result", "step": res})
        catatan.append(f"Putaran {putaran}\nVALID: {res.get('valid_raw')}\nTAMBAHAN: {res.get('tambahan_raw')}\n{res['detail']}")
        tambahan = [t for t in baca_istilah(res.get("tambahan_raw"), MAKS_TAMBAHAN) if t not in istilah] if boleh_tambah else []
        if not tambahan:
            break
        istilah += tambahan
        ambil(tambahan, data, PER_KITAB_TAMBAHAN, emit)

    _tulis(tim, "penilaian-ketua.md", "# Penilaian Ketua Tim Ushul\n\n" + "\n\n".join(catatan) + "\n")
    valid = [k for k in dict.fromkeys(re.findall(r"U\d+", (res.get("valid_raw") or "").upper())) if k in data]
    if not valid:
        return kosong("Tidak ada cuplikan yang lolos validasi.")

    keluaran = {k: data[k] for k in valid}  # teks disalin kode dari kitab, bukan diketik ulang
    rujukan = "; ".join(f"{d['kitab']}, juz {d['juz']}, hlm. {d['halaman']}" for d in keluaran.values())
    _tulis(tim, "keluaran.md", f"# Keluaran Tim Ushul\n\n## Kesimpulan Ketua\n\n{res['detail']}\n\n{bahan(keluaran, False)}")
    return {"stage": "5B. Keluaran Tim Ushul", "agentId": "ushul_ketua", "bubble": res["bubble"],
            "detail": f"{res['detail']} [Teks asli: `{rel}/keluaran.md`]", "citation": rujukan}
