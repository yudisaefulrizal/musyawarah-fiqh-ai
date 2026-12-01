"""Perbandingan dengan keputusan lembaga, dilakukan SESUDAH tarjih.

Lembaga hanya ikut ke sidang bila dokumen resminya benar-benar membahas topik. Bila tidak,
tidak ada apa pun yang diteruskan, sehingga nama lembaga tidak terbawa ke artikel.
"""
from tim_tafsir import _tulis

STATUS_PAKAI = ("SAMA", "BEDA")


def jalankan(topic: str, tarjih: str, arsip: str, folder_path: str, folder_name: str, run_agent, emit):
    """Kembalikan {"status","detail","citation"} atau None bila tidak ada pembanding."""
    tahap = "7B. Perbandingan Keputusan Lembaga"
    emit({"type": "thinking", "agentId": "fatwa_kontemporer", "stage": tahap, "bubble": "Memeriksa dokumen resmi yang membahas topik..."})
    res = run_agent(
        "fatwa_kontemporer", tahap,
        f"Topik: \"{topic}\".\n\n=== KESIMPULAN TARJIH SISTEM (sudah ditetapkan) ===\n{tarjih}\n\n"
        f"=== HASIL PENELUSURAN (`hasil/{folder_name}/referensi-fatwa/referensi-link-fatwa.md`) ===\n{arsip}\n\n"
        f"Tugas: periksa apakah ada keputusan/fatwa resmi lembaga yang MEMBAHAS topik ini. Hasil penelusuran di atas hanya petunjuk, "
        f"sebagian bisa tidak berkaitan. Sebuah keputusan HANYA boleh dipakai bila Anda membuka dan membaca teks dokumen resminya "
        f"(arsip lokal `.txt` di `metodologi/01_iifa-oki/sumber-resmi/`, PDF resmi di `hasil/{folder_name}/referensi-fatwa/`, atau halaman resmi lembaga). "
        f"Judul atau tautan saja tidak cukup. Dokumen pedoman metodologi bukan keputusan atas topik.\n"
        f"DETAIL (satu baris): hanya lembaga yang dokumennya dipakai, dengan nomor/tahun keputusan, amar hukumnya, sumbernya, serta letak kesamaan atau perbedaannya "
        f"dengan tarjih. JANGAN menyebut lembaga yang tidak membahas topik atau yang tidak Anda baca.",
        extra_format=("STATUS: <SAMA bila semua pembanding sejalan, BEDA bila ada perbedaan penting, "
                      "atau TIDAK_ADA bila tidak ada dokumen resmi yang membahas topik>\n"),
    )
    status = (res.get("status") or "").upper().strip(" .")
    pakai = next((s for s in STATUS_PAKAI if status.startswith(s)), None)
    _tulis(f"{folder_path}/referensi-fatwa", "hasil-perbandingan.md",
           f"# Hasil Perbandingan (catatan tim)\n\nStatus: {res.get('status')}\n\n{res['detail']}\n\n{res['citation']}\n")
    if not pakai:
        res = {**res, "bubble": "Tidak ada pembanding yang disertakan.", "detail": "Tidak ada pembanding yang disertakan.", "citation": "-"}
    emit({"type": "result", "step": res})
    return {"status": pakai, "detail": res["detail"], "citation": res["citation"]} if pakai else None
