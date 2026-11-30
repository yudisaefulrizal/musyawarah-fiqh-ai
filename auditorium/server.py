#!/usr/bin/env python3
"""Backend server untuk Auditorium Musyawarah Fiqh 3D (32 Agent — 8 Tahap).
- 1 Pimpinan Musyawarah + 1 Agent Notulis (Podium)
- 18 Ahl al-Khibrah (6 Bidang termasuk Tim Statistik x [Ahli Pro, Ahli Kontra, Pimpinan Ahli]) berbasis min. 6 PDF jurnal bereputasi Open-Access (bisa dipanggil hingga 2 putaran)
- 2 Ahli Dalil (Tafsir & Hadits) + 4 Mazhab (35 Kitab Maktabah Syamilah)
- 1 Ahli Fatwa Kontemporer (arsip PDF + referensi-link-fatwa.md) + 1 Ahli Pengukuran (Logika Ukur)
- 4 Dewan Metodologi (Pimpinan Metodologi hulu-hilir + 3 Ahli Metodologi: IIFA-OKI, Ushul al-Ifta', MUI)
"""
import json
import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_ROOT = os.path.dirname(BASE_DIR)
KITAB_ROOT = os.path.join(WORKSPACE_ROOT, "kitab-rujukan-inti")
AGENT_ROOT = os.path.join(WORKSPACE_ROOT, "agent")
AGY_BIN = "/home/nuscode/.local/bin/agy"

sys.path.insert(0, AGENT_ROOT)
sys.path.insert(0, BASE_DIR)
import cari_fatwa  # noqa: E402
import cari_jurnal  # noqa: E402
import pdf_journal  # noqa: E402

HARAKAT_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
ACTIVE_TOPICS = set()
ACTIVE_TOPICS_LOCK = threading.Lock()

EXPERT_DOMAINS = {
    "medis": ("Medis & Kesehatan", "medis", "medis", "medical clinical health"),
    "ekonomi": ("Ekonomi & Keuangan", "ekonomi", "general", "economic financial market"),
    "teknologi": ("Teknologi & Digital", "teknologi", "teknologi", "technology digital system"),
    "sains_falak": ("Sains, Pangan & Falak", "sains-falak", "sains_falak", "chemistry food science"),
    "sosial_hukum": ("Sosial & Hukum RI", "sosial-hukum", "general", "law legal regulation social"),
    "statistik": ("Tim Statistik & Data", "statistik", "general", "statistics quantitative meta-analysis empirical"),
}

AGENT_SKILL_MAP = {
    "pimpinan": ("agent-pimpinan-musyawarah", None),
    "tafsir": ("agent-ahli-tafsir", "kitab-tafsir"),
    "hadits": ("agent-ahli-hadits", "kitab-hadits-utama"),
    "fatwa_kontemporer": ("agent-ahli-fatwa-kontemporer", None),
    "pengukuran": ("agent-ahli-pengukuran", None),
    "syafii": ("agent-syafii", "kitab-mazhab-syafii"),
    "hanafi": ("agent-hanafi", "kitab-mazhab-hanafi"),
    "maliki": ("agent-maliki", "kitab-mazhab-maliki"),
    "hanbali": ("agent-hanbali", "kitab-mazhab-hanbali"),
    "metodologi_ushul": ("agent-metodologi-ushul-ifta", None),
    "metodologi_iifa": ("agent-metodologi-iifa-oki", None),
    "metodologi_mui": ("agent-metodologi-mui", None),
    "pimpinan_metodologi": ("agent-pimpinan-metodologi", None),
    "notulis": ("agent-notulis", None),
}
for _code, (_label, _slug, _jdom, _jkw) in EXPERT_DOMAINS.items():
    for _role in ("pro", "kontra", "pimpinan"):
        AGENT_SKILL_MAP[f"ahli_{_code}_{_role}"] = (f"agent-ahli-{_slug}-{_role}", _jdom)

ID_TO_AR = {
    "zakat fitrah": "زكاة الفطر",
    "zakat": "الزكاة",
    "sholat jamak": "الجمع بين الصلاتين",
    "shalat jamak": "الجمع بين الصلاتين",
    "jamak": "الجمع بين الصلاتين",
    "qashar": "قصر الصلاة",
    "sholat": "الصلاة",
    "shalat": "الصلاة",
    "wudhu": "الوضوء",
    "tayammum": "التيمم",
    "puasa": "الصيام",
    "ramadhan": "رمضان",
    "haji": "الحج",
    "umrah": "العمرة",
    "qurban": "الأضحية",
    "kurban": "الأضحية",
    "rokok": "الضرر",
    "vape": "الضرر",
    "riba": "الربا",
    "jual beli": "البيع",
    "salam": "السلم",
    "gadai": "الرهن",
    "wakaf": "الوقف",
    "nikah": "النكاح",
    "talak": "الطلاق",
    "waris": "الميراث",
    "faraidh": "الفرائض",
    "sewa": "الإجارة",
    "utang": "الدين",
    "hutang": "الدين",
    "qardh": "القرض",
    "dropship": "بيع ما ليس عنده",
    "online": "البيع",
    "emas": "الذهب",
    "kripto": "الغرر",
    "bunga bank": "الربا",
}


def normalize_ar(text: str) -> str:
    text = HARAKAT_RE.sub("", text)
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")
    return text


def infer_arabic_query(topic: str, explicit_ar: str = "") -> str:
    if explicit_ar.strip():
        return explicit_ar.strip()
    if re.search(r"[\u0600-\u06FF]", topic):
        return topic.strip()
    low = topic.lower()
    for k, v in sorted(ID_TO_AR.items(), key=lambda x: -len(x[0])):
        if k in low:
            return v
    return "الضرر"


def read_skill(agent_id: str) -> str:
    folder = AGENT_SKILL_MAP[agent_id][0]
    path = os.path.join(AGENT_ROOT, folder, "SKILL.md")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    return f"Anda adalah {folder}."


def search_category_db(category: str, ar_query: str, limit: int = 4):
    db_path = os.path.join(KITAB_ROOT, category, "_indeks", "kitab.db")
    if not os.path.exists(db_path):
        return []
    raw_terms = [q.strip() for q in re.split(r"[,،;|\n]+", ar_query or "") if q.strip()]
    if not raw_terms:
        return []
    results = []
    seen = set()
    try:
        conn = sqlite3.connect(db_path)
        for term in raw_terms[:4]:
            norm_q = normalize_ar(term).strip()
            tokens = [f'"{t}"' for t in norm_q.split() if t]
            if not tokens:
                continue
            fts_query = " AND ".join(tokens)
            rows = conn.execute(
                """
                SELECT kitab, file, start_line, page_info, text_orig
                FROM pages_fts
                WHERE text_norm MATCH ?
                LIMIT ?
                """,
                (fts_query, max(2, limit)),
            ).fetchall()
            for kitab, file_rel, line_no, page_info, text_orig in rows:
                key = (kitab, file_rel, line_no)
                if key in seen:
                    continue
                seen.add(key)
                clean_name = kitab.replace("_md", "")
                excerpt = re.sub(r"\s+", " ", text_orig).strip()
                if len(excerpt) > 420:
                    excerpt = excerpt[:420] + " ..."
                results.append(
                    {
                        "kitab": clean_name,
                        "file": f"{category}/{file_rel}:{line_no}",
                        "page": page_info or "-",
                        "excerpt": excerpt,
                    }
                )
                if len(results) >= limit:
                    break
            if len(results) >= limit:
                break
        conn.close()
        return results
    except Exception:
        return []


def run_agy_agent(agent_id: str, stage: str, prompt_body: str, extra_format: str = "", allow_write: bool = False) -> dict:
    skill_text = read_skill(agent_id)
    full_prompt = (
        f"Berikut adalah SKILL.md dan peran wajib Anda:\n"
        f"---\n{skill_text}\n---\n\n"
        f"{prompt_body}\n\n"
        f"Jawab SINGKAT, AKURAT, dan terstruktur persis dalam baris berlabel berikut (tanpa blok kode markdown):\n"
        f"BUBBLE: <ringkasan 1-2 kalimat maksimal 165 karakter untuk balon teks di atas kepala>\n"
        f"DETAIL: <penjelasan lengkap/ringkas beserta kutipan Arab atau temuan jurnal>\n"
        f"CITATION: <sumber kitab/jurnal/DOI/halaman>\n"
        f"{extra_format}"
    )
    cmd = [
        AGY_BIN,
        "-p",
        full_prompt,
        "--output-format",
        "text",
        "--effort",
        "low",
        "--print-timeout",
        "900s",
        "--add-dir",
        WORKSPACE_ROOT,
    ]
    if allow_write:
        cmd.extend(["--mode", "auto", "--dangerously-skip-permissions"])

    try:
        proc = subprocess.run(
            cmd,
            cwd=WORKSPACE_ROOT,
            capture_output=True,
            text=True,
            timeout=910,
        )
        out = (proc.stdout or "").strip()
        if not out:
            out = (proc.stderr or "Tidak ada output dari agy.").strip()
    except Exception as exc:
        out = f"BUBBLE: Gagal menjalankan agy ({exc})\nDETAIL: {exc}\nCITATION: Error"

    parsed = {"BUBBLE": "", "DETAIL": "", "CITATION": "", "AHLI": "", "QUERY_EN": "", "QUERY_AR": "", "FOLLOWUP_AHLI": "", "FOLLOWUP_Q": ""}
    for line in out.splitlines():
        s = line.strip()
        for key in parsed:
            if s.upper().startswith(key + ":"):
                parsed[key] = s.split(":", 1)[1].strip()
                break

    bubble = parsed["BUBBLE"] or (re.sub(r"\s+", " ", out).strip()[:160])
    detail = parsed["DETAIL"] or out
    citation = parsed["CITATION"] or f"Agent: {AGENT_SKILL_MAP[agent_id][0]}"

    return {
        "stage": stage,
        "agentId": agent_id,
        "bubble": bubble,
        "detail": detail,
        "citation": citation,
        "ahli_raw": parsed["AHLI"],
        "query_en": parsed["QUERY_EN"],
        "query_ar": parsed["QUERY_AR"],
        "followup_ahli": parsed["FOLLOWUP_AHLI"],
        "followup_q": parsed["FOLLOWUP_Q"],
    }


def parse_appointed_experts(ahli_raw: str):
    if not ahli_raw or "none" in ahli_raw.lower():
        return []
    found = []
    low = ahli_raw.lower()
    for code in EXPERT_DOMAINS:
        if code in low or code.replace("_", " ") in low or code.replace("_", "-") in low:
            found.append(code)
    return found


def next_hasil_folder(topic: str):
    hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
    os.makedirs(hasil_root, exist_ok=True)
    max_num = 0
    for entry in os.listdir(hasil_root):
        m = re.match(r"^(\d+)_", entry)
        if m and os.path.isdir(os.path.join(hasil_root, entry)):
            max_num = max(max_num, int(m.group(1)))
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", topic.lower()).strip("-")[:50] or "pembahasan"
    folder_name = f"{max_num + 1:02d}_{slug}"
    folder_path = os.path.join(hasil_root, folder_name)
    os.makedirs(folder_path, exist_ok=True)
    return folder_name, slug, folder_path


def stream_agy_musyawarah(topic: str, explicit_ar: str, emit):
    ar_query = infer_arabic_query(topic, explicit_ar)
    folder_name, slug, folder_path = next_hasil_folder(topic)
    ref_dir = os.path.join(folder_path, "referensi-jurnal")
    fatwa_dir = os.path.join(folder_path, "referensi-fatwa")

    # Tahap 1: Pimpinan Musyawarah (Tashwir + Penunjukan Bidang Ahl al-Khibrah)
    emit({"type": "thinking", "agentId": "pimpinan", "stage": "1. Pembukaan, Tashwir & Penunjukan Panel Ahli", "bubble": "Merumuskan Tashwir al-Mas'alah & menunjuk seluruh Panel Ahl al-Khibrah yang relevan..."})
    pimp_res = run_agy_agent(
        "pimpinan",
        "1. Pembukaan, Tashwir & Penunjukan Panel Ahli",
        (
            f"Topik musyawarah dari pengguna: \"{topic}\" (kata kunci Arab: {ar_query}).\n"
            f"1. Rumuskan Tashwir al-Mas'alah & Takyif Fiqhi secara utuh dan mendalam.\n"
            f"2. Tentukan seluruh bidang Ahl al-Khibrah yang relevan secara ilmiah untuk membedah topik ini dari daftar: medis, ekonomi, teknologi, sains_falak, sosial_hukum, statistik (atau `none` bila perkara ibadah murni)."
        ),
        extra_format=(
            "AHLI: <kode bidang dipisah koma, misal: medis, statistik, ekonomi — atau none>\n"
            "QUERY_EN: <kata kunci pencarian jurnal ilmiah bahasa Inggris 2-4 kata, misal: tobacco smoking health>\n"
            "QUERY_AR: <2-3 istilah fiqh bahasa Arab dipisah koma untuk pencarian 35 kitab klasik, misal: الصرف, بيع الذهب, الوديعة>\n"
        ),
    )
    emit({"type": "result", "step": pimp_res})

    if not explicit_ar.strip() and pimp_res.get("query_ar") and re.search(r"[\u0600-\u06FF]", pimp_res["query_ar"]):
        ar_query = pimp_res["query_ar"].strip()
    appointed_codes = parse_appointed_experts(pimp_res.get("ahli_raw", ""))
    query_en = pimp_res.get("query_en") or topic

    # Tahap 2: Pimpinan Metodologi (Awal) — Menetapkan Protokol Metodologi & Pertanyaan Kunci sebelum para ahli menelaah
    emit({"type": "thinking", "agentId": "pimpinan_metodologi", "stage": "2. Protokol Metodologi Awal (Pimpinan Metodologi)", "bubble": "Menyusun kerangka metodologi & pertanyaan kunci bagi Panel Ahli dan 4 Mazhab..."})
    appointed_labels = ", ".join(EXPERT_DOMAINS[c][0] for c in appointed_codes) if appointed_codes else "Tidak ada (perkara ibadah murni)"
    protocol_res = run_agy_agent(
        "pimpinan_metodologi",
        "2. Protokol Metodologi Awal (Pimpinan Metodologi)",
        (
            f"Sebagai Pimpinan Ahli Metodologi (mengacu pada dokumen resmi di `metodologi/01_iifa-oki/sumber-resmi/`, `metodologi/02_ushul-ifta/sumber-resmi/`, dan `metodologi/03_mui/sumber-resmi/`), "
            f"tetapkan PROTOKOL METODOLOGI SIDANG sebelum para ahli menelaah topik \"{topic}\" ({ar_query}):\n"
            f"Rumusan Pimpinan Musyawarah: {pimp_res['detail']}\n"
            f"Panel Ahli yang ditunjuk: {appointed_labels}\n\n"
            f"Susun:\n"
            f"1. Pertanyaan teknis dan indikator pembuktian spesifik (tahqiq al-manath) yang WAJIB dijawab oleh tiap Panel Ahli yang ditunjuk.\n"
            f"2. Kerangka takyif fiqhi dan titik kunci yang harus dijawab oleh Ahli Dalil dan 4 Mazhab."
        ),
    )
    emit({"type": "result", "step": protocol_res})

    # Tahap 3 (Dinamis & Paralel): Panel Ahl al-Khibrah Putaran 1
    expert_summaries = []
    panel_journals_ctx = {}

    if appointed_codes:
        def run_expert_panel(code):
            label, _, jdomain, domain_kw = EXPERT_DOMAINS[code]
            pro_id = f"ahli_{code}_pro"
            kon_id = f"ahli_{code}_kontra"
            lead_id = f"ahli_{code}_pimpinan"

            emit({"type": "thinking", "agentId": pro_id, "stage": f"3. Panel {label} (Putaran 1) — Ahli Pro", "bubble": f"Mengunduh min. 6 jurnal bereputasi ({query_en})..."})
            emit({"type": "thinking", "agentId": kon_id, "stage": f"3. Panel {label} (Putaran 1) — Ahli Kontra", "bubble": f"Menyiapkan telaah risiko dari 6 jurnal bereputasi..."})

            journals = cari_jurnal.search_and_download_journals(
                f"{query_en} {domain_kw}".strip(), dest_dir=ref_dir, domain=jdomain, limit=6, prefix=code
            )
            if len(journals) < 6:
                more = cari_jurnal.search_and_download_journals(
                    query_en, dest_dir=ref_dir, domain=jdomain, limit=6 - len(journals), prefix=code
                )
                journals.extend(more)

            if journals:
                j_ctx = "\n".join(
                    f"- [{j['tier']} | ISSN {j['issn']} | PDF: hasil/{folder_name}/referensi-jurnal/{j['local_file']} ({j['size_kb']} KB) | FULL TEXT ({j.get('full_text_pages', 0)} hlm, {j.get('full_text_chars', 0)} karakter): hasil/{folder_name}/referensi-jurnal/{j.get('full_text_file', '')}] {j['authors']} ({j['year']}). {j['title']} {j['journal']}. {j['url']}"
                    for j in journals
                )
            else:
                j_ctx = "Tidak ditemukan PDF jurnal bereputasi Open-Access yang dapat diunduh."
            panel_journals_ctx[code] = j_ctx

            def run_side(aid, side_label, focus_instruction):
                res = run_agy_agent(
                    aid,
                    f"3. Panel {label} (Putaran 1) — {side_label}",
                    (
                        f"Topik: \"{topic}\". Peran Anda: {side_label} bidang {label}.\n"
                        f"Protokol & Pertanyaan Kunci dari Pimpinan Metodologi:\n{protocol_res['detail']}\n\n"
                        f"Berikut kumpulan jurnal bereputasi (minimal 6 bila tersedia, prioritas internasional/Scopus lalu Indonesia) yang SUDAH DIUNDUH PDF-nya beserta EKSTRAK FULL TEXT seluruh halamannya (`.txt`) di `hasil/{folder_name}/referensi-jurnal/`:\n{j_ctx}\n\n"
                        f"{focus_instruction}\n"
                        f"ATURAN WAJIB: BACA SELURUH ISI FILE FULL TEXT (`.txt`) dari setiap jurnal di atas secara utuh (termasuk Abstract, Methods, Results, Tabel, angka N/M/SD/p, Discussion, dan Conclusion) menggunakan tool baca file Anda. Jawab pertanyaan protokol metodologi secara mendalam berbasis isi penuh jurnal, dan hanya rujuk jurnal yang berhasil diunduh di atas (sertakan Penulis, Tahun, Jurnal, ISSN, DOI/URL, dan nama file lokal `referensi-jurnal/...pdf`)."
                    ),
                )
                emit({"type": "result", "step": res})
                return res

            with ThreadPoolExecutor(max_workers=2) as sub_ex:
                f_pro = sub_ex.submit(run_side, pro_id, "Ahli Pro (Manfaat)", "Gali seluruh sisi manfaat, peluang, keunggulan, atau dukungan data positif dari jurnal-jurnal di atas.")
                f_kon = sub_ex.submit(run_side, kon_id, "Ahli Kontra (Risiko)", "Gali seluruh sisi risiko, bahaya, kelemahan, keterbatasan metodologis, atau mudarat dari jurnal-jurnal di atas.")
                res_pro = f_pro.result()
                res_kon = f_kon.result()

            emit({"type": "thinking", "agentId": lead_id, "stage": f"3. Panel {label} (Putaran 1) — Pimpinan Ahli", "bubble": "Menimbang bukti jurnal Pro vs Kontra secara objektif..."})
            res_lead = run_agy_agent(
                lead_id,
                f"3. Panel {label} (Putaran 1) — Pimpinan Ahli",
                (
                    f"Sebagai Pimpinan Panel Ahli {label}, timbang paparan Ahli Pro dan Ahli Kontra berikut untuk topik \"{topic}\" berdasarkan bobot bukti ilmiah dan konsensus riset, lalu simpulkan FAKTA ILMIAH OBJEKTIF lengkap dengan angka/ukuran konkret yang ditemukan:\n\n"
                    f"- Ahli Pro: {res_pro['detail']} ({res_pro['citation']})\n"
                    f"- Ahli Kontra: {res_kon['detail']} ({res_kon['citation']})"
                ),
            )
            emit({"type": "result", "step": res_lead})
            return (
                f"### Panel Ahli {label} (Putaran 1)\n"
                f"- Pro: {res_pro['detail']} ({res_pro['citation']})\n"
                f"- Kontra: {res_kon['detail']} ({res_kon['citation']})\n"
                f"- Kesimpulan Pimpinan Ahli {label}: {res_lead['detail']}"
            )

        with ThreadPoolExecutor(max_workers=len(appointed_codes)) as ex:
            futs = [ex.submit(run_expert_panel, c) for c in appointed_codes]
            for fut in as_completed(futs):
                expert_summaries.append(fut.result())

    expert_ctx = "\n\n".join(expert_summaries) if expert_summaries else "Tidak ada Panel Ahli yang ditunjuk (perkara ibadah murni)."

    # Tahap 4 (Paralel): Ahli Tafsir & Ahli Hadits
    dalil_specs = [
        ("tafsir", "4. Dalil Al-Qur'an & Tafsir", "kitab-tafsir"),
        ("hadits", "4. Dalil Hadits Utama", "kitab-hadits-utama"),
    ]
    for aid, stg, _ in dalil_specs:
        emit({"type": "thinking", "agentId": aid, "stage": stg, "bubble": f"Menelusuri kitab ({ar_query})..."})

    dalil_results = {}

    def run_dalil(aid, stg, cat):
        hits = search_category_db(cat, ar_query, 3)
        ctx = "\n".join(f"- {h['kitab']} ({h['page']} | {h['file']}): {h['excerpt']}" for h in hits) or "Tidak ada cuplikan langsung di DB."
        return run_agy_agent(
            aid,
            stg,
            f"Topik: \"{topic}\" ({ar_query}).\nProtokol Metodologi: {protocol_res['bubble']}\n\nHasil pencarian kitab lokal Anda:\n{ctx}\n\nSampaikan dalil pokok terbaik dari cuplikan kitab di atas secara lengkap dan akurat.",
        )

    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = {ex.submit(run_dalil, aid, stg, cat): aid for aid, stg, cat in dalil_specs}
        for fut in as_completed(futs):
            res = fut.result()
            dalil_results[res["agentId"]] = res
            emit({"type": "result", "step": res})

    # Tahap 5 (Paralel): 4 Mazhab
    mazhab_specs = [
        ("syafii", "5. Pandangan 4 Mazhab — Syafi'i", "kitab-mazhab-syafii"),
        ("hanafi", "5. Pandangan 4 Mazhab — Hanafi", "kitab-mazhab-hanafi"),
        ("maliki", "5. Pandangan 4 Mazhab — Maliki", "kitab-mazhab-maliki"),
        ("hanbali", "5. Pandangan 4 Mazhab — Hanbali", "kitab-mazhab-hanbali"),
    ]
    for aid, stg, _ in mazhab_specs:
        emit({"type": "thinking", "agentId": aid, "stage": stg, "bubble": f"Mengkaji kitab mu'tamad ({ar_query})..."})

    mazhab_results = {}

    def run_mazhab(aid, stg, cat):
        hits = search_category_db(cat, ar_query, 3)
        ctx = "\n".join(f"- {h['kitab']} ({h['page']} | {h['file']}): {h['excerpt']}" for h in hits) or "Tidak ada cuplikan langsung di DB."
        return run_agy_agent(
            aid,
            stg,
            f"Topik: \"{topic}\" ({ar_query}).\nProtokol Metodologi:\n{protocol_res['detail']}\n\nFakta Panel Ahli (Putaran 1):\n{expert_ctx}\n\nHasil pencarian kitab mazhab Anda:\n{ctx}\n\nJelaskan pendapat qaul mu'tamad mazhab Anda beserta 'illah, syarat/ambang batas hukum, dan rujukan kitabnya. WAJIB nyatakan secara jujur status nisbahnya (cara klaim): apakah MANSHUSH/SHARIH (dibahas langsung dalam kitab induk) atau TAKHRIJ/ILHAQ (diturunkan dari kaidah/kasus serupa dalam mazhab).",
        )

    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(run_mazhab, aid, stg, cat): aid for aid, stg, cat in mazhab_specs}
        for fut in as_completed(futs):
            res = fut.result()
            mazhab_results[res["agentId"]] = res
            emit({"type": "result", "step": res})

    dalil_ctx = "\n".join(f"- {k}: {v['detail']} ({v['citation']})" for k, v in dalil_results.items())
    mazhab_ctx = "\n".join(f"- {k}: {v['detail']} ({v['citation']})" for k, v in mazhab_results.items())

    # Tahap 6 (Paralel): Ahli Fatwa Kontemporer (arsip PDF + referensi-link-fatwa.md) & Ahli Pengukuran (Logika Ukur)
    emit({"type": "thinking", "agentId": "fatwa_kontemporer", "stage": "6. Penelusuran Fatwa Kontemporer", "bubble": "Menelusuri arsip IIFA 2024 & fatwa resmi (PDF / referensi-link-fatwa.md)..."})
    emit({"type": "thinking", "agentId": "pengukuran", "stage": "6. Logika Ukur & Audit Ambang Batas", "bubble": "Memetakan ambang batas hukum & memeriksa kecukupan satuan ukuran..."})

    def run_fatwa_kontemporer():
        archive = cari_fatwa.search_and_archive_fatwas(topic, query_en, fatwa_dir)
        fatwa_md = ""
        try:
            fatwa_md = open(archive["md_path"], "r", encoding="utf-8").read()
        except Exception:
            fatwa_md = "Arsip fatwa kosong."
        res = run_agy_agent(
            "fatwa_kontemporer",
            "6. Penelusuran Fatwa Kontemporer",
            (
                f"Topik: \"{topic}\" ({ar_query}).\n"
                f"Berikut hasil penelusuran & pengarsipan fatwa resmi yang sudah tersimpan di `hasil/{folder_name}/referensi-fatwa/referensi-link-fatwa.md`:\n\n{fatwa_md}\n\n"
                f"Petakan fatwa/qarar kontemporer yang SUDAH ADA (lembaga, nomor/tahun, amar hukum, dan rujukan file/link terverifikasi di atas). "
                f"DILARANG mengarang nomor fatwa atau link. Bila belum ada fatwa spesifik untuk kasus ini, nyatakan secara jujur."
            ),
        )
        emit({"type": "result", "step": res})
        return res

    def run_pengukuran_awal():
        res = run_agy_agent(
            "pengukuran",
            "6. Logika Ukur & Audit Ambang Batas",
            (
                f"Topik: \"{topic}\" ({ar_query}).\n"
                f"Fakta Panel Ahli (Putaran 1):\n{expert_ctx}\n\n"
                f"Dalil Pokok:\n{dalil_ctx}\n\n"
                f"Pandangan 4 Mazhab:\n{mazhab_ctx}\n\n"
                f"Tugas Anda sebagai Ahli Pengukuran (Logika Ukur):\n"
                f"1. Identifikasi seluruh syarat, batas aman, atau ambang batas (threshold) dari Dalil, 4 Mazhab, dan Panel Ahli.\n"
                f"2. Konversikan ambang batas tersebut ke satuan nyata sehari-hari yang mudah dipahami masyarakat umum menggunakan logika dan perhitungan yang transparan.\n"
                f"3. Jika masih ada variabel, satuan, atau data empiris yang belum tersedia dari Panel Ahli Putaran 1 untuk membuat ukuran benar-benar jelas (misalnya takaran per porsi, batas harian, rasio spesifik, atau angka risiko), JANGAN mengarang angka — cantumkan bidang ahli yang perlu ditanya ulang pada Putaran ke-2 di baris FOLLOWUP_AHLI dan pertanyaan konkretnya di FOLLOWUP_Q."
            ),
            extra_format=(
                "FOLLOWUP_AHLI: <kode bidang ahli yang perlu dipanggil Putaran ke-2: medis/ekonomi/teknologi/sains_falak/sosial_hukum/statistik — atau none jika semua variabel ukuran sudah lengkap>\n"
                "FOLLOWUP_Q: <pertanyaan teknis/satuan spesifik yang perlu dijawab pada Putaran ke-2 — atau none>\n"
            ),
        )
        emit({"type": "result", "step": res})
        return res

    with ThreadPoolExecutor(max_workers=2) as ex:
        f_fatwa = ex.submit(run_fatwa_kontemporer)
        f_ukur = ex.submit(run_pengukuran_awal)
        fatwa_res = f_fatwa.result()
        ukur_res = f_ukur.result()

    # Tahap 6B (Putaran ke-2 Ahli bila masih ada informasi/satuan yang dibutuhkan)
    followup_codes = parse_appointed_experts(ukur_res.get("followup_ahli", ""))
    followup_q = (ukur_res.get("followup_q") or "").strip()
    round2_summaries = []

    if followup_codes and followup_q and followup_q.lower() != "none":
        def run_expert_round2(code):
            label, _, jdomain, domain_kw = EXPERT_DOMAINS[code]
            lead_id = f"ahli_{code}_pimpinan"
            emit({"type": "thinking", "agentId": lead_id, "stage": f"6B. Panel {label} (Putaran 2 — Klarifikasi)", "bubble": f"Menjawab pertanyaan lanjutan Ahli Pengukuran: {followup_q[:70]}..."})

            j_ctx = panel_journals_ctx.get(code, "")
            # Unduh jurnal tambahan khusus untuk pertanyaan lanjutan bila perlu
            extra_j = cari_jurnal.search_and_download_journals(
                f"{query_en} {domain_kw} {followup_q[:60]}".strip(),
                dest_dir=ref_dir,
                domain=jdomain,
                limit=3,
                prefix=f"{code}_r2",
            )
            if extra_j:
                extra_txt = "\n".join(
                    f"- [{j['tier']} | ISSN {j['issn']} | PDF: hasil/{folder_name}/referensi-jurnal/{j['local_file']} ({j['size_kb']} KB) | FULL TEXT ({j.get('full_text_pages', 0)} hlm, {j.get('full_text_chars', 0)} karakter): hasil/{folder_name}/referensi-jurnal/{j.get('full_text_file', '')}] {j['authors']} ({j['year']}). {j['title']} {j['journal']}. {j['url']}"
                    for j in extra_j
                )
                j_ctx = (j_ctx + "\n" + extra_txt).strip()

            res_r2 = run_agy_agent(
                lead_id,
                f"6B. Panel {label} (Putaran 2 — Klarifikasi)",
                (
                    f"Topik: \"{topic}\". Anda dipanggil kembali pada PUTARAN KE-2 sebagai Pimpinan Panel Ahli {label}.\n"
                    f"Pertanyaan lanjutan yang perlu diklarifikasi agar batasan/ukuran hukum menjadi jelas:\n{followup_q}\n\n"
                    f"Jurnal PDF bereputasi beserta FULL TEXT (`.txt`) seluruh halamannya yang tersedia di `hasil/{folder_name}/referensi-jurnal/`:\n{j_ctx or 'Gunakan data terverifikasi dari jurnal Putaran 1.'}\n\n"
                    f"WAJIB baca file FULL TEXT (`.txt`) jurnal yang relevan secara utuh menggunakan tool baca file Anda, lalu jawab secara presisi dengan angka, takaran, satuan, atau parameter konkret dari jurnal."
                ),
            )
            emit({"type": "result", "step": res_r2})
            return f"### Klarifikasi Putaran 2 — Panel Ahli {label}\n{res_r2['detail']} ({res_r2['citation']})"

        with ThreadPoolExecutor(max_workers=len(followup_codes)) as ex:
            futs = [ex.submit(run_expert_round2, c) for c in followup_codes]
            for fut in as_completed(futs):
                round2_summaries.append(fut.result())

        # Finalisasi perhitungan oleh Ahli Pengukuran setelah mendapat jawaban Putaran ke-2
        round2_ctx = "\n\n".join(round2_summaries)
        emit({"type": "thinking", "agentId": "pengukuran", "stage": "6B. Finalisasi Logika Ukur (Pasca Putaran 2)", "bubble": "Menyelesaikan konversi ukuran konkret berdasarkan jawaban Putaran 2..."})
        ukur_res = run_agy_agent(
            "pengukuran",
            "6B. Finalisasi Logika Ukur (Pasca Putaran 2)",
            (
                f"Topik: \"{topic}\".\n"
                f"Analisis awal Anda:\n{ukur_res['detail']}\n\n"
                f"Jawaban Klarifikasi Putaran ke-2 dari Panel Ahli:\n{round2_ctx}\n\n"
                f"Selesaikan perhitungan logis dan operasionalisasi ambang batas konkret ke dalam satuan nyata sehari-hari yang mudah dipahami masyarakat umum."
            ),
        )
        emit({"type": "result", "step": ukur_res})
        expert_ctx = expert_ctx + "\n\n" + round2_ctx

    summary_ctx = (
        f"Topik: {topic} ({ar_query})\n"
        f"Pimpinan Musyawarah: {pimp_res['detail']}\n\n"
        f"Protokol Metodologi Awal (Pimpinan Metodologi):\n{protocol_res['detail']}\n\n"
        f"Fakta Panel Ahl al-Khibrah (Putaran 1 & Klarifikasi Putaran 2 bila ada):\n{expert_ctx}\n\n"
        f"Dalil Pokok:\n{dalil_ctx}\n\n"
        f"Pendapat 4 Mazhab:\n{mazhab_ctx}\n\n"
        f"Tinjauan Fatwa Kontemporer yang Sudah Ada (`referensi-fatwa/referensi-link-fatwa.md`):\n{fatwa_res['detail']} ({fatwa_res['citation']})\n\n"
        f"Operasionalisasi Pengukuran & Batasan Konkret (Ahli Pengukuran):\n{ukur_res['detail']} ({ukur_res['citation']})"
    )

    # Tahap 7 (Paralel -> Sintesis): Sidang Akhir Dewan Metodologi (3 Ahli Metodologi -> Pimpinan Metodologi)
    met_specs = [
        ("metodologi_iifa", "7. Sidang Akhir Metodologi — IIFA OKI"),
        ("metodologi_ushul", "7. Sidang Akhir Metodologi — Ushul al-Ifta'"),
        ("metodologi_mui", "7. Sidang Akhir Metodologi — MUI"),
    ]
    for aid, stg in met_specs:
        emit({"type": "thinking", "agentId": aid, "stage": stg, "bubble": "Menganalisis seluruh bukti, fatwa kontemporer & logika ukur..."})

    met_results = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {
            ex.submit(
                run_agy_agent,
                aid,
                stg,
                f"Analisis seluruh hasil musyawarah berikut (termasuk fakta Panel Ahli, Dalil, 4 Mazhab, Preseden Fatwa Kontemporer, dan hasil Ahli Pengukuran) menggunakan metodologi pada SKILL.md & dokumen resmi `sumber-resmi/` Anda, lalu rumuskan KESIMPULAN HUKUM (Qarar / Tarjih / Rekomendasi Fatwa) Anda sendiri:\n\n{summary_ctx}",
            ): aid
            for aid, stg in met_specs
        }
        for fut in as_completed(futs):
            res = fut.result()
            met_results[res["agentId"]] = res
            emit({"type": "result", "step": res})

    emit({"type": "thinking", "agentId": "pimpinan_metodologi", "stage": "7. Tarjih Final (Pimpinan Metodologi)", "bubble": "Mensintesis 3 Ahli Metodologi & mengetok Tarjih Final terukur..."})
    met_ctx = "\n".join(f"- {k}: {v['detail']} ({v['citation']})" for k, v in met_results.items())
    pimp_met_res = run_agy_agent(
        "pimpinan_metodologi",
        "7. Tarjih Final (Pimpinan Metodologi)",
        (
            f"Sebagai Pimpinan Ahli Metodologi (Ketua Dewan Metodologi), telaah ketiga analisis Ahli Metodologi berikut untuk topik \"{topic}\", petakan titik temu (ittifaq) dan titik beda (ikhtilaf), padukan dengan preseden Fatwa Kontemporer serta batasan konkret dari Ahli Pengukuran, lalu tetapkan TARJIH FINAL (Qarar Jami') yang tegas dan terukur:\n\n"
            f"{met_ctx}\n\nKonteks Musyawarah Lengkap:\n{summary_ctx}"
        ),
    )
    emit({"type": "result", "step": pimp_met_res})

    # Tahap 8: Agent Notulis — Menyusun Artikel Jurnal IMRaD + APA 7th Edition
    emit({"type": "thinking", "agentId": "notulis", "stage": "8. Penyusunan Artikel Jurnal Final", "bubble": f"Menyusun artikel jurnal IMRaD (APA 7th) ke hasil/{folder_name}/{slug}.md..."})
    notulis_res = run_agy_agent(
        "notulis",
        "8. Penyusunan Artikel Jurnal Final",
        (
            f"Susun ARTIKEL JURNAL ILMU SYARIAH siap terbit yang tenang, mengalir, mendalam, dan netral untuk topik \"{topic}\". "
            f"WAJIB: (1) JANGAN gunakan BAB I–VI, JANGAN gunakan garis pemisah `---`, JANGAN buat matriks pengulangan 4 mazhab, JANGAN sebut istilah internal ('Sistem 32 Agent', 'Nomor Risalah', 'Pro/Kontra/Pimpinan Ahli', 'Putaran 1/2'), dan DILARANG KERAS menggunakan Em-Dash (`—`) — gunakan koma atau tanda kurung; "
            f"(2) Struktur utama WAJIB mengikuti pola IMRaD: Judul (1 bahasa Indonesia), Abstrak & Kata Kunci, Abstract (diawali judul Inggris) & Keywords, Pendahuluan, Metode Penelitian, Hasil dan Pembahasan (memuat Tinjauan Fakta Ilmiah, Landasan Dalil Al-Qurʾān & Hadits, Perbandingan Empat Mazhab, Tinjauan Fatwa Kontemporer, Operasionalisasi Pengukuran dan Batasan Hukum, serta Analisis Lintas Metodologi dan Tarjih Final), Kesimpulan, Daftar Pustaka; seluruh heading memakai Title Case APA 7th; terapkan aturan italics (istilah asing/kitab miring; serapan baku KBBI & 'et al.' tegak), Koma Oxford, titik/koma di dalam tanda kutip penutup, en-dash (`–`) untuk rentang, serta Unicode `ʿ` (ain) dan `ʾ` (hamzah); "
            f"(3) Gunakan sitasi **APA 7th Edition**: sitasi dalam teks `(Penulis, Tahun)` atau `(Pengarang, Tahun, Juz/Hlm.)` — TANPA `[1]` dan TANPA Catatan Akhir — lalu susun **Daftar Pustaka** dalam **satu daftar alfabetis tunggal** APA 7th (tanpa subkategori, tanpa kota penerbit, tanpa nomor/bullet, tanpa titik setelah DOI/URL, mencakup kitab induk, jurnal PDF di `referensi-jurnal/`, dan fatwa resmi dari `referensi-fatwa/`). "
            f"Ikuti persis `metodologi/hasil/format-final.md`, simpan PERSIS ke `hasil/{folder_name}/{slug}.md`, dan perbarui tabel pemetaan di `hasil/readmi.md`.\n\n"
            f"{summary_ctx}\n\nAnalisis 3 Ahli Metodologi:\n{met_ctx}\n\nSintesis & Tarjih Final Pimpinan Ahli Metodologi:\n{pimp_met_res['detail']}"
        ),
        allow_write=True,
    )
    emit({"type": "result", "step": notulis_res})
    md_target = os.path.join(folder_path, f"{slug}.md")
    if os.path.exists(md_target):
        try:
            pdf_journal.markdown_to_journal_pdf(md_target, os.path.join(folder_path, f"{slug}.pdf"))
        except Exception:
            pass
    emit({"type": "done", "topic": topic, "ar_query": ar_query, "folder": folder_name})


def build_fast_db_session(topic: str, explicit_ar: str = ""):
    ar_query = infer_arabic_query(topic, explicit_ar)
    hits_map = {
        cat: search_category_db(cat, ar_query, 2)
        for cat in ["kitab-tafsir", "kitab-hadits-utama", "kitab-mazhab-syafii", "kitab-mazhab-hanafi", "kitab-mazhab-maliki", "kitab-mazhab-hanbali"]
    }

    def fmt_hit(cat, label):
        hits = hits_map[cat]
        if not hits:
            return f"Belum ditemukan padanan langsung untuk '{ar_query}' pada {label}.", "Gunakan kata kunci Arab yang lebih spesifik.", "-"
        h = hits[0]
        return f"Merujuk {h['kitab']} ({h['page']}): ditemukan {len(hits)} nash terkait '{ar_query}'.", h["excerpt"], f"{h['kitab']} | {h['page']} | {h['file']}"

    t_bub, t_exc, t_ref = fmt_hit("kitab-tafsir", "Kitab Tafsir")
    h_bub, h_exc, h_ref = fmt_hit("kitab-hadits-utama", "Kitab Hadits Utama")
    sy_bub, sy_exc, sy_ref = fmt_hit("kitab-mazhab-syafii", "Mazhab Syafi'i")
    hn_bub, hn_exc, hn_ref = fmt_hit("kitab-mazhab-hanafi", "Mazhab Hanafi")
    ml_bub, ml_exc, ml_ref = fmt_hit("kitab-mazhab-maliki", "Mazhab Maliki")
    hb_bub, hb_exc, hb_ref = fmt_hit("kitab-mazhab-hanbali", "Mazhab Hanbali")

    steps = [
        {"stage": "1. Pembukaan, Tashwir & Penunjukan Panel Ahli", "agentId": "pimpinan", "bubble": f"Sidang 27 Agent dibuka! Topik: \"{topic}\" ({ar_query}).", "detail": f"Mode Cepat (DB): Pratinjau penelusuran 35 kitab untuk \"{topic}\".", "citation": "Alur 7 Tahap — 27 Agent"},
        {"stage": "3. Dalil Al-Qur'an & Tafsir", "agentId": "tafsir", "bubble": t_bub, "detail": t_exc, "citation": t_ref},
        {"stage": "3. Dalil Hadits Utama", "agentId": "hadits", "bubble": h_bub, "detail": h_exc, "citation": h_ref},
        {"stage": "4. Pandangan 4 Mazhab — Syafi'i", "agentId": "syafii", "bubble": sy_bub, "detail": sy_exc, "citation": sy_ref},
        {"stage": "4. Pandangan 4 Mazhab — Hanafi", "agentId": "hanafi", "bubble": hn_bub, "detail": hn_exc, "citation": hn_ref},
        {"stage": "4. Pandangan 4 Mazhab — Maliki", "agentId": "maliki", "bubble": ml_bub, "detail": ml_exc, "citation": ml_ref},
        {"stage": "4. Pandangan 4 Mazhab — Hanbali", "agentId": "hanbali", "bubble": hb_bub, "detail": hb_exc, "citation": hb_ref},
        {"stage": "5. Ahli Metodologi — IIFA OKI", "agentId": "metodologi_iifa", "bubble": "Analisis ijtihad jama'i & maqashid (aktif penuh di Mode Agent agy).", "detail": "Pilih Mode Agent agy untuk analisis & Qarar IIFA–OKI.", "citation": "metodologi/01_iifa-oki/standar-iifa-oki.md"},
        {"stage": "5. Ahli Metodologi — Ushul al-Ifta'", "agentId": "metodologi_ushul", "bubble": "Verifikasi tautsiq & tarjih qaul mu'tamad (aktif penuh di Mode Agent agy).", "detail": "Pilih Mode Agent agy untuk kesimpulan berbasis nash klasik.", "citation": "metodologi/02_ushul-ifta/standar-ushul-ifta.md"},
        {"stage": "5. Ahli Metodologi — MUI", "agentId": "metodologi_mui", "bubble": "Analisis wasathiyah & konteks Indonesia (aktif penuh di Mode Agent agy).", "detail": "Pilih Mode Agent agy untuk rekomendasi fatwa versi MUI.", "citation": "metodologi/03_mui/standar-mui.md"},
        {"stage": "6. Sintesis & Tarjih Final (Pimpinan Metodologi)", "agentId": "pimpinan_metodologi", "bubble": "Sintesis 3 Ahli Metodologi & Tarjih Final (aktif penuh di Mode Agent agy).", "detail": "Pimpinan Ahli Metodologi menetapkan sintesis akhir.", "citation": "agent/agent-pimpinan-metodologi/SKILL.md"},
        {"stage": "7. Penyusunan Karya Tulis Ilmiah Final", "agentId": "notulis", "bubble": f"Pratinjau DB \"{topic}\" selesai. Gunakan Mode Agent agy untuk sidang 27 Agent penuh!", "detail": "Karya Tulis Ilmiah lengkap disusun di Mode Agent agy.", "citation": "metodologi/hasil/format-final.md"},
    ]
    return {"topic": topic, "ar_query": ar_query, "steps": steps}


class AuditoriumHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/hasil-list":
            hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
            items = []
            if os.path.isdir(hasil_root):
                for entry in sorted(os.listdir(hasil_root), reverse=True):
                    full = os.path.join(hasil_root, entry)
                    if os.path.isdir(full):
                        mds = [f for f in os.listdir(full) if f.endswith(".md")]
                        if mds:
                            items.append({"folder": entry, "md": mds[0]})
            body = json.dumps(items, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/api/download-pdf":
            qs = urllib.parse.parse_qs(parsed.query)
            folder = (qs.get("folder", [""])[0] or "").strip()
            hasil_root = os.path.join(WORKSPACE_ROOT, "hasil")
            if not folder and os.path.isdir(hasil_root):
                dirs = [
                    d for d in sorted(os.listdir(hasil_root), reverse=True)
                    if os.path.isdir(os.path.join(hasil_root, d))
                    and any(f.endswith(".md") for f in os.listdir(os.path.join(hasil_root, d)))
                ]
                folder = dirs[0] if dirs else ""

            if not folder or "/" in folder or "\\" in folder or ".." in folder:
                self.send_error(404, "Belum ada karya tulis hasil musyawarah untuk diunduh.")
                return

            target_dir = os.path.join(hasil_root, folder)
            mds = [f for f in os.listdir(target_dir) if f.endswith(".md")] if os.path.isdir(target_dir) else []
            if not mds:
                self.send_error(404, "File karya tulis .md tidak ditemukan di folder hasil.")
                return

            md_path = os.path.join(target_dir, mds[0])
            pdf_name = mds[0][:-3] + ".pdf"
            pdf_path = os.path.join(target_dir, pdf_name)
            try:
                if not os.path.exists(pdf_path) or os.path.getmtime(md_path) > os.path.getmtime(pdf_path):
                    pdf_journal.markdown_to_journal_pdf(md_path, pdf_path)
                with open(pdf_path, "rb") as f:
                    pdf_bytes = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", f'attachment; filename="{pdf_name}"')
                self.send_header("Content-Length", str(len(pdf_bytes)))
                self.end_headers()
                self.wfile.write(pdf_bytes)
            except Exception as exc:
                self.send_error(500, f"Gagal membuat PDF: {exc}")
            return

        if parsed.path == "/api/musyawarah-stream":
            qs = urllib.parse.parse_qs(parsed.query)
            topic = (qs.get("topic", ["Hukum Rokok"])[0] or "Hukum Rokok").strip()
            ar_q = (qs.get("ar_query", [""])[0] or "").strip()

            topic_key = topic.lower()
            with ACTIVE_TOPICS_LOCK:
                if topic_key in ACTIVE_TOPICS:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    msg = {"type": "done", "topic": topic, "ar_query": ar_q, "note": "Sidang topik ini sedang berjalan."}
                    self.wfile.write(f"data: {json.dumps(msg, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    return
                ACTIVE_TOPICS.add(topic_key)

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            ev_queue = queue.Queue()

            def emit(obj):
                ev_queue.put(obj)

            def guarded_worker():
                try:
                    stream_agy_musyawarah(topic, ar_q, emit)
                finally:
                    with ACTIVE_TOPICS_LOCK:
                        ACTIVE_TOPICS.discard(topic_key)

            worker = threading.Thread(target=guarded_worker, daemon=True)
            worker.start()

            try:
                while True:
                    try:
                        obj = ev_queue.get(timeout=20)
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        continue
                    data = f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(data)
                    self.wfile.flush()
                    if obj.get("type") == "done":
                        break
            except BrokenPipeError:
                pass
            return

        super().do_GET()

    def do_POST(self):
        if self.path == "/api/musyawarah":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", "ignore")
            try:
                payload = json.loads(raw) if raw else {}
            except Exception:
                payload = {}
            topic = str(payload.get("topic", "")).strip() or "Hukum Rokok"
            ar_q = str(payload.get("ar_query", "")).strip()
            result = build_fast_db_session(topic, ar_q)
            body = json.dumps(result, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404, "Not Found")

    def log_message(self, format, *args):
        pass


def main():
    port = int(os.environ.get("PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), AuditoriumHandler)
    print(f"Auditorium 3D (32 Agent • 8 Tahap + Fatwa Kontemporer + Pengukuran + 35 Kitab) berjalan di http://127.0.0.1:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
