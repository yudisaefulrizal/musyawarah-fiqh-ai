"""Alur Tim Hadits: Ketua menunjuk kitab + nomor, anggota (kode) mengambil teksnya, Ketua memvalidasi.

Hanya hadits yang VALID yang keluar dari tim. Semua yang lain tetap di folder tim-hadits/.
"""
import re

import hadits_kitab as H
from tim_tafsir import MAKS_SISIP, _tulis

MAKS_KLAIM = 12          # putaran pertama
MAKS_TAMBAHAN = 6        # satu putaran tambahan
TIDAK_ADA = ("Tim Hadits tidak mengirim dalil hadits untuk topik ini. Hal ini TIDAK berarti "
             "tidak ada hadits yang berkaitan, dan tidak boleh ditulis demikian.")
_POLA = re.compile(r"(bukhari|muslim|abudawud|abidawud|tirmidzi|nasai|ibnmajah|ahmad)\s*(?:no\.?)?\s*[:#]?\s*(\d{1,5})")


def baca_klaim(teks: str, batas: int, kecuali=()) -> list:
    bersih = re.sub(r"(?<=[a-z])[\s'’ʾʿ\-]+(?=[a-z])", "", (teks or "").lower()).replace("'", "").replace("’", "")
    hasil = []
    for kunci, nomor in _POLA.findall(bersih):
        q = ("abudawud" if kunci == "abidawud" else kunci, int(nomor))
        if q not in hasil and q not in kecuali:
            hasil.append(q)
    return hasil[:batas]


def _nama(q) -> str:
    return f"{q[0]}:{q[1]}"


def ambil(klaim: list, emit) -> dict:
    """{(kitab, nomor): hasil}; tiap anggota hanya membuka kitabnya sendiri, tanpa AI."""
    data = {}
    for kunci, (nama, _) in H.KITAB.items():
        milik = [q for q in klaim if q[0] == kunci]
        agent_id, tahap = f"hadits_{kunci}", f"4. Hadits — {nama}"
        if not milik:
            continue
        emit({"type": "thinking", "agentId": agent_id, "stage": tahap, "bubble": f"Membuka nomor {', '.join(str(q[1]) for q in milik)}..."})
        baris, lokasi = [], []
        for q in milik:
            try:
                data[q] = H.cari(*q)
            except Exception as exc:
                data[q] = {"kitab": nama, "kunci": kunci, "nomor": q[1], "status": f"GAGAL: {exc}", "bagian": []}
            tempat = "; ".join(H.lokasi(b) for b in data[q]["bagian"])
            baris.append(f"no. {q[1]}: {data[q]['status']} {tempat}".strip())
            if tempat:
                lokasi.append(f"no. {q[1]} ({tempat})")
        n = sum(1 for q in milik if data[q]["bagian"])
        emit({"type": "result", "step": {
            "stage": tahap, "agentId": agent_id,
            "bubble": f"{nama}: {n} dari {len(milik)} nomor ditemukan.",
            "detail": " | ".join(baris), "citation": f"{nama}: {'; '.join(lokasi) or '-'}"}})
    return data


def bahan(data: dict, ringkas: bool) -> str:
    out = []
    for hasil in data.values():
        teks = H.ke_markdown(hasil)
        out.append(H.HARAKAT.sub("", teks) if ringkas else teks)
    return "\n".join(out)


def jalankan(topic: str, protokol: str, folder_path: str, folder_name: str, run_agent, emit, sub: str = "") -> dict:
    """`sub` memisahkan berkas pemanggilan ulang agar hasil sidang utama tidak tertimpa."""
    tim = "/".join(filter(None, [f"{folder_path}/tim-hadits", sub]))
    rel = "/".join(filter(None, [f"hasil/{folder_name}/tim-hadits", sub]))
    tahap = "4. Ketua Tim Hadits — Menunjuk Nomor"
    emit({"type": "thinking", "agentId": "hadits", "stage": tahap, "bubble": "Menunjuk kitab dan nomor hadits..."})
    pilih = run_agent(
        "hadits", tahap,
        f"Topik: \"{topic}\".\nProtokol Metodologi: {protokol}\n\n"
        f"TUGAS 1 (menunjuk nomor): dengan pengetahuan Anda, tunjuk paling banyak {MAKS_KLAIM} hadits yang paling relevan "
        f"sebagai pasangan kitab:nomor. Kitab yang tersedia: {', '.join(H.KITAB)}. Penomoran berlaku PER KITAB; "
        f"untuk Muslim pakai nomor Muhammad Fu'ad Abd al-Baqi. Hadits yang sama di dua kitab dihitung dua klaim. "
        f"Pada tahap ini jangan mengutip matan.",
        extra_format="KLAIM: <kitab:nomor dipisah koma, contoh bukhari:6696, muslim:1645>\n",
    )
    emit({"type": "result", "step": pilih})
    klaim = baca_klaim(pilih.get("klaim_raw"), MAKS_KLAIM)

    def kosong(sebab: str) -> dict:
        _tulis(tim, "keluaran.md", f"# Keluaran Tim Hadits\n\n{TIDAK_ADA}\n")
        return {"stage": "4. Keluaran Tim Hadits", "agentId": "hadits", "bubble": sebab[:165], "detail": TIDAK_ADA, "citation": "-"}

    if not klaim:
        _tulis(tim, "pencarian.md", f"# Pencarian Tim Hadits\n\nKetua tidak memberi klaim yang terbaca.\n\n{pilih['detail']}\n")
        return kosong("Tidak ada klaim hadits yang dapat diproses.")

    data = ambil(klaim, emit)
    catatan = []
    for putaran in (1, 2):
        _tulis(tim, "pencarian.md", f"# Pencarian Tim Hadits\n\nTopik: {topic}\n\n{bahan(data, False)}")
        isi = bahan(data, True)  # salinan tanpa harakat agar bacaan Ketua lebih ringkas
        berkas = _tulis(tim, "bacaan-ketua.md", isi)
        if len(isi.encode("utf-8")) <= MAKS_SISIP:
            sumber = f"=== TEKS HADITS (tanpa harakat) ===\n{isi}\n=== AKHIR TEKS ==="
        else:
            sumber = (f"Teksnya panjang. WAJIB buka dan baca SELURUH berkas `{rel}/bacaan-ketua.md` "
                      f"({len(isi)} karakter) sebelum menilai.")
        boleh_tambah = putaran == 1
        tahap = f"4. Ketua Tim Hadits — Validasi (Putaran {putaran})"
        emit({"type": "thinking", "agentId": "hadits", "stage": tahap, "bubble": "Memvalidasi hadits dari teks asli..."})
        res = run_agent(
            "hadits", tahap,
            f"Topik: \"{topic}\".\n\n{sumber}\n\n"
            f"TUGAS 2 (validasi dan telaah): nilai HANYA dari teks di atas, bukan dari ingatan. Nomor yang ditemukan belum tentu "
            f"memuat hadits yang Anda maksud, jadi periksa matannya.\n"
            f"1. Klaim VALID bila matan pada nomor itu benar ada dan relevan dengan topik.\n"
            f"2. DETAIL: kesimpulan dari hadits VALID saja, dalam satu baris, salin matan Arab kunci persis dari teks, sebut kitab dan nomornya. "
            f"Derajat hadits hanya boleh disebut bila tertulis pada catatan penyunting nomor itu (atau hadits Bukhari/Muslim); "
            f"bila catatan halaman dipakai bersama dan pemiliknya tidak pasti, jangan menyebut derajatnya. "
            f"JANGAN menyebut klaim yang ditolak, tidak ditemukan, atau proses pencarian.\n"
            + ("3. TAMBAHAN: bila dalil belum cukup, tunjuk nomor lain (paling banyak "
               f"{MAKS_TAMBAHAN}); bila cukup tulis none." if boleh_tambah else "3. Tidak ada putaran tambahan lagi; tulis TAMBAHAN: none."),
            extra_format="VALID: <kitab:nomor yang valid dipisah koma, atau none>\nTAMBAHAN: <kitab:nomor dipisah koma, atau none>\n",
        )
        emit({"type": "result", "step": res})
        catatan.append(f"Putaran {putaran}\nVALID: {res.get('valid_raw')}\nTAMBAHAN: {res.get('tambahan_raw')}\n{res['detail']}")
        tambahan = baca_klaim(res.get("tambahan_raw"), MAKS_TAMBAHAN, data) if boleh_tambah else []
        if not tambahan:
            break
        data.update(ambil(tambahan, emit))

    _tulis(tim, "penilaian-ketua.md", "# Penilaian Ketua Tim Hadits\n\n" + "\n\n".join(catatan) + "\n")
    # Hanya klaim yang dinyatakan VALID dan teksnya memang berhasil diambil
    valid = [q for q in baca_klaim(res.get("valid_raw"), 99) if data.get(q, {}).get("bagian")]
    if not valid:
        return kosong("Tidak ada hadits yang lolos validasi.")

    # Teks keluaran disalin kode langsung dari kitab (berharakat), bukan diketik ulang oleh AI
    keluaran = {q: data[q] for q in valid}
    rujukan = "; ".join(f"{h['kitab']} no. {h['nomor']} ({', '.join(H.lokasi(b) for b in h['bagian'])})" for h in keluaran.values())
    _tulis(tim, "keluaran.md", f"# Keluaran Tim Hadits\n\nHadits valid: {', '.join(map(_nama, valid))}\n\n"
                               f"## Kesimpulan Ketua\n\n{res['detail']}\n\n{bahan(keluaran, False)}")
    return {
        "stage": "4. Keluaran Tim Hadits", "agentId": "hadits", "bubble": res["bubble"],
        "detail": f"{res['detail']} [Hadits valid: {', '.join(map(_nama, valid))}. Teks asli lengkap: `{rel}/keluaran.md`]",
        "citation": rujukan,
    }
