# Musyawarah Fiqh AI (32 Agent • 8 Tahap • Auditorium 3D)

> **Perubahan alur:** metodologi tarjih adalah kaidah **ushul fiqh** (Tim Ushul). IIFA–OKI, MUI, dan lembaga lain tidak lagi dipakai sebagai metodologi; keputusannya hanya menjadi pembanding **sesudah** tarjih bila dokumen resminya membahas topik. Tim Tafsir, Hadits, dan Ushul mengambil teks dengan kode, lalu Ketua Tim memvalidasi. Uraian lama di bawah yang bertentangan dengan catatan ini tidak berlaku.

Sistem musyawarah fiqh berbasis multi-agent (`agy` CLI) dengan **32 Agent spesialis**, alur **8 tahap**, **Auditorium 3D interaktif (Three.js)**, pencarian **jurnal ilmiah bereputasi Open-Access**, penelusuran **fatwa kontemporer resmi**, serta generator **artikel jurnal PDF siap terbit** (IMRaD, APA 7th Edition, Times New Roman & Sakkal Majalla).

## Arsitektur 32 Agent (8 Tahap)

1. **Tahap 1 — Pembukaan & *Tashwir* (`agent-pimpinan-musyawarah`):** Merumuskan *tashwir al-masʾalah*, *takyif fiqhi*, dan menunjuk bidang *Ahl al-Khibrah* yang relevan.
2. **Tahap 2 — Protokol Metodologi Awal (`agent-pimpinan-metodologi`):** Menetapkan kerangka metodologis dan pertanyaan teknis kunci bagi Panel Ahli serta fokus *takyif* bagi 4 Mazhab sebelum telaah dimulai.
3. **Tahap 3 — Telaah *Ahl al-Khibrah* Putaran 1 (6 Bidang × 3 = 18 Agent):** Medis, Ekonomi, Teknologi, Statistik, Sains/Falak, dan Sosial/Hukum (masing-masing terdiri dari *Ahli Pro*, *Ahli Kontra*, dan *Ketua Tim*). Lima panel bidang mengunduh minimal 6 jurnal bereputasi Open-Access (prioritas internasional/Scopus-tier ber-ISSN, lalu fallback Indonesia) ke `hasil/<topik>/referensi-jurnal/`, sedangkan **Tim Statistik** menghimpun data terkini dari **sumber terbuka** (BPS, BI, OJK, Kemenkes, World Bank, WHO, dll.) ke `hasil/<topik>/referensi-statistik/` tanpa bergantung pada jurnal.
4. **Tahap 4 — Dalil Pokok (2 Agent):** `agent-ahli-tafsir` dan `agent-ahli-hadits` merujuk kitab tafsir & *Kutubus Sittah* + *Musnad Ahmad*.
5. **Tahap 5 — Perbandingan Empat Mazhab (4 Agent):** `agent-syafii`, `agent-hanafi`, `agent-maliki`, dan `agent-hanbali` menyampaikan *qaul muʿtamad* beserta kejujuran status nisbahnya (*Manshush / Sharih* vs *Takhrij / Ilhaq*).
6. **Tahap 6 — Ahli Fatwa Kontemporer, Ahli Pengukuran, & Putaran ke-2 Ahli (2 Agent + Klarifikasi):**
   - `agent-ahli-fatwa-kontemporer` menelusuri arsip lokal IIFA–OKI 2024 dan situs fatwa resmi (mengunduh PDF fatwa & mencatat tautan terverifikasi ke `referensi-fatwa/referensi-link-fatwa.md`).
   - `agent-ahli-pengukuran` menerjemahkan ambang batas hukum & ilmiah ke satuan nyata sehari-hari dan dapat memicu **Putaran ke-2 Panel Ahli** bila masih ada variabel/satuan yang perlu diklarifikasi.
7. **Tahap 7 — Sidang Akhir Dewan Metodologi (4 Agent):** `agent-metodologi-iifa-oki`, `agent-metodologi-ushul-ifta`, dan `agent-metodologi-mui` menganalisis seluruh bukti berbasis dokumen resmi di `metodologi/*/sumber-resmi/`, lalu `agent-pimpinan-metodologi` menetapkan **Tarjih Final (*Qarar Jamiʿ*)**.
8. **Tahap 8 — Penulisan Artikel Jurnal (`agent-notulis`):** Menyusun artikel jurnal siap terbit (IMRaD, APA 7th Edition, tanpa *em-dash*, transliterasi Unicode `ʿ`/`ʾ`) ke `hasil/<nomor>_<slug>/<slug>.md` dan merender otomatis ke `.pdf` dengan font lokal *bundled* (`Times New Roman` & `Sakkal Majalla`).

## Struktur Folder

- `agent/` — folder `SKILL.md` agent + skrip `cari_jurnal.py`, `cari_statistik.py`, dan `cari_fatwa.py`.
- `auditorium/` — Server Python (`server.py`), Auditorium 3D Three.js (`index.html`), konverter PDF (`pdf_journal.py`), dan font lokal (`fonts/`).
- `metodologi/` — Pedoman & sumber resmi mutakhir IIFA–OKI (Statuta 2023, Resolusi 2024), Ushul al-Iftaʾ (*Adab al-Mufti* & *Adab al-Fatwa*), PO Pedoman Penetapan Fatwa MUI, serta `hasil/format-final.md`.
- `kitab-rujukan-inti/` — Struktur katalog 35 kitab induk (`info-kitab.md`, panduan `readmi-*.md`, dan skrip `cari.py`). *(Teks lengkap 35 kitab & indeks SQLite FTS5 `kitab.db` tidak diunggah ke GitHub karena ukuran >2 GB.)*
- `hasil/` — Arsip hasil musyawarah per topik (`.md`, `.pdf`, `referensi-jurnal/`, `referensi-statistik/`, `referensi-fatwa/`).

## Menjalankan Auditorium 3D

```bash
python3 auditorium/server.py
```

Buka `http://127.0.0.1:8765` di browser.
