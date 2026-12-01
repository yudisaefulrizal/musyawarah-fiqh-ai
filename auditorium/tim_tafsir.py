"""Alur Tim Tafsir: Ketua memilih ayat, anggota (kode) mengambil tafsirnya, Ketua memvalidasi.

Hanya ayat yang VALID yang keluar dari tim. Semua yang lain tetap di folder tim-tafsir/.
"""
import os
import re

import tafsir_ibnkatsir
import tafsir_qurthubi
import tafsir_thabari
import tafsir_umum as U

ANGGOTA = [("tafsir_thabari", tafsir_thabari), ("tafsir_ibnkatsir", tafsir_ibnkatsir), ("tafsir_qurthubi", tafsir_qurthubi)]
MAKS_AYAT = 5            # putaran pertama
MAKS_TAMBAHAN = 3        # satu putaran tambahan
MAKS_SISIP = 120_000     # di atas ini Ketua diminta membuka berkas sendiri (batas argumen agy)
TIDAK_ADA = ("Tim Tafsir tidak mengirim dalil tafsir untuk topik ini. Hal ini TIDAK berarti "
             "tidak ada ayat atau tafsir yang berkaitan, dan tidak boleh ditulis demikian.")


def baca_daftar(teks: str, batas: int, kecuali=()) -> list:
    hasil = []
    for s, a in re.findall(r"(\d{1,3})\s*:\s*(\d{1,3})", teks or ""):
        q = (int(s), int(a))
        if 1 <= q[0] <= 114 and q[1] >= 1 and q not in hasil and q not in kecuali:
            hasil.append(q)
    return hasil[:batas]


def _nama(q) -> str:
    return f"{q[0]}:{q[1]}"


def ambil(daftar: list, emit) -> dict:
    """{ayat: [hasil tiap anggota]}; dikerjakan kode, tanpa AI."""
    data = {q: [] for q in daftar}
    for agent_id, modul in ANGGOTA:
        tahap = f"4. Tafsir — {modul.KITAB}"
        emit({"type": "thinking", "agentId": agent_id, "stage": tahap, "bubble": f"Mengambil tafsir {', '.join(map(_nama, daftar))}..."})
        baris, lokasi = [], []
        for q in daftar:
            try:
                h = modul.cari(*q)
            except Exception as exc:
                h = {"kitab": modul.KITAB, "ayat": _nama(q), "status": f"GAGAL: {exc}", "bagian": []}
            data[q].append(h)
            tempat = "; ".join(U.lokasi(b) for b in h["bagian"])
            baris.append(f"{_nama(q)}: {h['status']} {tempat}".strip())
            if tempat:
                lokasi.append(f"{_nama(q)} {tempat}")
        n = sum(1 for q in daftar if data[q][-1]["bagian"])
        emit({"type": "result", "step": {
            "stage": tahap, "agentId": agent_id,
            "bubble": f"{modul.KITAB}: {n} dari {len(daftar)} ayat ditemukan.",
            "detail": " | ".join(baris), "citation": f"{modul.KITAB}: {'; '.join(lokasi) or '-'}"}})
    return data


def bahan(data: dict, tanpa_harakat: bool) -> str:
    out = []
    for q, daftar in data.items():
        out.append(f"## Ayat {_nama(q)}")
        for h in daftar:
            teks = U.ke_markdown(h)
            out.append("#" + (U.HARAKAT.sub("", teks) if tanpa_harakat else teks))
    return "\n".join(out)


def _tulis(folder: str, nama: str, isi: str) -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, nama)
    with open(path, "w", encoding="utf-8") as f:
        f.write(isi)
    return path


def jalankan(topic: str, protokol: str, folder_path: str, folder_name: str, run_agent, emit, sub: str = "") -> dict:
    """`sub` memisahkan berkas pemanggilan ulang agar hasil sidang utama tidak tertimpa."""
    tim = os.path.join(folder_path, "tim-tafsir", sub)
    rel = "/".join(filter(None, [f"hasil/{folder_name}/tim-tafsir", sub]))
    tahap = "4. Ketua Tim Tafsir — Menentukan Ayat"
    emit({"type": "thinking", "agentId": "tafsir", "stage": tahap, "bubble": "Menentukan ayat yang relevan..."})
    pilih = run_agent(
        "tafsir", tahap,
        f"Topik: \"{topic}\".\nProtokol Metodologi: {protokol}\n\n"
        f"TUGAS 1 (menentukan ayat): dengan pengetahuan Anda, pilih paling banyak {MAKS_AYAT} ayat Al-Qur'an yang paling "
        f"relevan, urut dari yang terpenting. Pilih hanya yang benar-benar perlu karena tafsirnya akan dibaca utuh. "
        f"Pada tahap ini jangan mengutip ayat atau tafsir.",
        extra_format="AYAT: <nomor_surah:nomor_ayat dipisah koma, contoh 76:7, 22:29>\n",
    )
    emit({"type": "result", "step": pilih})
    daftar = baca_daftar(pilih.get("ayat_raw"), MAKS_AYAT)

    def kosong(sebab: str) -> dict:
        _tulis(tim, "keluaran.md", f"# Keluaran Tim Tafsir\n\n{TIDAK_ADA}\n")
        return {"stage": "4. Keluaran Tim Tafsir", "agentId": "tafsir", "bubble": sebab[:165], "detail": TIDAK_ADA, "citation": "-"}

    if not daftar:
        _tulis(tim, "pencarian.md", f"# Pencarian Tim Tafsir\n\nKetua tidak memberi daftar ayat yang terbaca.\n\n{pilih['detail']}\n")
        return kosong("Tidak ada daftar ayat yang dapat diproses.")

    data = ambil(daftar, emit)
    catatan = []
    for putaran in (1, 2):
        _tulis(tim, "pencarian.md", f"# Pencarian Tim Tafsir\n\nTopik: {topic}\n\n{bahan(data, False)}")
        isi = bahan(data, True)  # salinan tanpa harakat agar bacaan Ketua lebih ringkas
        berkas = _tulis(tim, "bacaan-ketua.md", isi)
        if len(isi.encode("utf-8")) <= MAKS_SISIP:
            sumber = f"=== TEKS TAFSIR (tanpa harakat) ===\n{isi}\n=== AKHIR TEKS ==="
        else:
            sumber = (f"Teksnya panjang. WAJIB buka dan baca SELURUH berkas `{rel}/{os.path.basename(berkas)}` "
                      f"({len(isi)} karakter) sebelum menilai.")
        boleh_tambah = putaran == 1
        tahap = f"4. Ketua Tim Tafsir — Validasi (Putaran {putaran})"
        emit({"type": "thinking", "agentId": "tafsir", "stage": tahap, "bubble": "Memvalidasi ayat dari teks tafsir asli..."})
        res = run_agent(
            "tafsir", tahap,
            f"Topik: \"{topic}\".\n\n{sumber}\n\n"
            f"TUGAS 2 (validasi dan telaah): nilai HANYA dari teks di atas, bukan dari ingatan.\n"
            f"1. Ayat VALID bila teks yang diambil memang membahas ayat itu dan relevan dengan topik. Satu bagian bisa mencakup beberapa ayat.\n"
            f"2. DETAIL: kesimpulan tafsir dari ayat VALID saja, dalam satu baris, sebut nama mufasir, dan salin ibarat Arab kunci persis dari teks. "
            f"JANGAN menyebut ayat yang ditolak, tidak ditemukan, atau proses pencarian.\n"
            + ("3. TAMBAHAN: bila dalil belum cukup, usulkan ayat lain (paling banyak "
               f"{MAKS_TAMBAHAN}); bila cukup tulis none." if boleh_tambah else "3. Tidak ada putaran tambahan lagi; tulis TAMBAHAN: none."),
            extra_format="VALID: <surah:ayat yang valid dipisah koma, atau none>\nTAMBAHAN: <surah:ayat dipisah koma, atau none>\n",
        )
        emit({"type": "result", "step": res})
        catatan.append(f"Putaran {putaran}\nVALID: {res.get('valid_raw')}\nTAMBAHAN: {res.get('tambahan_raw')}\n{res['detail']}")
        tambahan = baca_daftar(res.get("tambahan_raw"), MAKS_TAMBAHAN, data) if boleh_tambah else []
        if not tambahan:
            break
        data.update(ambil(tambahan, emit))

    _tulis(tim, "penilaian-ketua.md", "# Penilaian Ketua Tim Tafsir\n\n" + "\n\n".join(catatan) + "\n")
    # Hanya ayat yang dinyatakan VALID dan teksnya memang berhasil diambil
    valid = [q for q in baca_daftar(res.get("valid_raw"), 99) if any(h["bagian"] for h in data.get(q, []))]
    if not valid:
        return kosong("Tidak ada ayat yang lolos validasi.")

    # Teks keluaran disalin kode langsung dari kitab (berharakat), bukan diketik ulang oleh AI
    keluaran = {q: [h for h in data[q] if h["bagian"]] for q in valid}
    rujukan = "; ".join(f"{h['kitab']} {_nama(q)} ({', '.join(U.lokasi(b) for b in h['bagian'])})"
                        for q, hs in keluaran.items() for h in hs)
    _tulis(tim, "keluaran.md", f"# Keluaran Tim Tafsir\n\nAyat valid: {', '.join(map(_nama, valid))}\n\n"
                               f"## Kesimpulan Ketua\n\n{res['detail']}\n\n{bahan(keluaran, False)}")
    return {
        "stage": "4. Keluaran Tim Tafsir", "agentId": "tafsir", "bubble": res["bubble"],
        "detail": f"{res['detail']} [Ayat valid: {', '.join(map(_nama, valid))}. Teks asli lengkap: `{rel}/keluaran.md`]",
        "citation": rujukan,
    }
