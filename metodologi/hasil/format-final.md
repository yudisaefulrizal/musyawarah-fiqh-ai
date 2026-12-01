# Format Final — Artikel Jurnal Ilmu Syariah (Netral, Monokrom, APA 7th Edition)

> Tulis sebagai **artikel jurnal ilmiah siap terbit** yang tenang, mengalir, dan netral. **DILARANG** memakai format skripsi (`BAB I–VI`), istilah internal sistem, garis pemisah `---`, matriks tabel pengulangan mazhab, maupun tanda ***em-dash* (`—`)**.

## 1. Ukuran & Gaya Font (Bundled Lokal di `auditorium/fonts/`)

| Elemen | Font Utama (Bundled) | Ukuran | Gaya & Spasi | Perataan |
|---|---|---|---|---|
| **Halaman & Margin** | — | A4 (`210 × 297 mm`) | Margin 25 mm semua sisi; tanpa header browser | — |
| **Teks Utama (*Body Text*)** | `Times New Roman` (`times.ttf`) | **12 pt** | Regular, spasi **1.15** (*Multiple*), *Before/After* **0 pt**, *First Line Indent* **12.7 mm** | Rata kiri-kanan (`justify`) |
| **Abstrak & Kata Kunci** | `Times New Roman` (`times.ttf`) | **10.5 pt** | Regular, spasi tunggal (**1.0**), tanpa indentasi baris pertama | Rata kiri-kanan (`justify`) |
| **Teks Arab Utama / *Inline*** | `Sakkal Majalla` (`majalla.ttf`) | **16 pt** | Regular, RTL, spasi *Multiple* (bukan *Exactly* agar harakat tidak terpotong) | Rata kanan / mengikuti paragraf |
| **Kutipan Panjang Arab (Ayat/Hadits/*Nash*)** | `Sakkal Majalla` (`majalla.ttf`) | **14 pt** | Regular, menjorok `12.7 mm`, spasi tunggal (**1.0**), RTL | Rata kanan (`right`) |
| **Kutipan Panjang Latin** | `Times New Roman` (`times.ttf`) | **11 pt** | Regular, menjorok `12.7 mm`, spasi tunggal (**1.0**) | Rata kiri-kanan (`justify`) |
| **Tabel & Keterangan Gambar** | `Times New Roman` (`times.ttf`) | **10 pt** | Spasi tunggal (**1.0**), monokrom *booktabs* | Kiri |
| **Daftar Pustaka (APA 7th)** | `Times New Roman` (`times.ttf`) | **11 pt** | Regular, spasi tunggal (**1.0**), *After* **6 pt**, *Hanging Indent* **12.7 mm** | Rata kiri (`left`) |
| **Heading 1–3** | `Times New Roman` | **12 pt** | *Before* **12 pt**, *After* **6 pt** | Rata kiri (`left`) |
| **Nomor Halaman** | `Times New Roman` (`times.ttf`) | **10 pt** | Regular, tengah bawah | Tengah |

## 2. Hierarki Judul (APA 7th Edition, *Title Case*)

| Level Heading | Markdown | Format Tampilan |
|---|---|---|
| **Judul Artikel** | `#` | **14 pt**, Bold, Tengah (*Title Case*, 1 bahasa Indonesia) |
| **Heading 1 (Bab Utama)** | `##` | **12 pt**, Bold, Rata Kiri, tanpa titik di akhir (*Title Case*) |
| **Heading 2 (Sub-bab)** | `###` | **12 pt**, Bold, Rata Kiri (*Title Case*) |
| **Heading 3 (Sub-sub-bab)** | `####` | **12 pt**, Bold Italic, Rata Kiri (*Title Case*) |
| **Heading 4 (Paragraf Sub)** | `#####` | **12 pt**, Bold, Menjorok (`12.7 mm`), diakhiri titik (`.`), teks paragraf langsung menyambung sebaris |

## 3. Aturan Huruf Miring (*Italics*)
- **Wajib miring:** istilah asing & transliterasi Arab yang belum baku di KBBI (*gharar*, *maysir*, *maqāṣid al-sharīʿah*), judul karya utuh/kitab *turats*/buku/jurnal (*Al-Muwāfaqāt*, *Minhaj al-Thalibin*), serta simbol statistik & variabel (*p* < 0.05, *N* = 120, *M* = 4.5, *SD* = 0.8).
- **Wajib tegak:** kata serapan baku KBBI (zakat, wakaf, halal, akad, fatwa, muamalah), nama lembaga asing (Islamic Development Bank), nama kota/negara, dan singkatan Latin umum APA 7th (et al., ibid., e.g., i.e.).

## 4. Aturan Tanda Baca & Transliterasi Unicode
- **DILARANG keras menggunakan *Em-Dash* (`—`).** Gunakan koma (`, ...,`) atau tanda kurung (`(...)`) untuk keterangan sisipan di tengah kalimat.
- **Koma Oxford (*Serial Comma*):** wajib sebelum kata hubung pada perincian tiga item atau lebih (`...murabahah, mudharabah, dan musyarakah.`).
- **Tanda kutip gaya Amerika (APA):** titik dan koma diletakkan di dalam tanda kutip penutup (`"...sesuai prinsip syariah."`).
- ***En-Dash* (`–`):** khusus rentang angka, halaman, atau tahun tanpa spasi (`hlm. 45–60`, `2020–2026`).
- **Spasi setelah titik:** tepat 1 spasi.
- **Transliterasi Unicode:**
  - Huruf *ain* (`ع`) memakai `ʿ` (`U+02BF`), contoh: *sharīʿah*, *baiʿ*.
  - Huruf *hamzah* (`ء`) memakai `ʾ` (`U+02BE`), contoh: *Qurʾān*, *jāʾiz*.

## 5. Sitasi, Kutipan Teks Asli Kitab, & Daftar Pustaka (APA 7th Edition)
- **Wajib Teks Arab Asli (*Verbatim*) untuk Kutipan Kitab:** Setiap kutipan dari Al-Qurʾān, Hadits, Tafsir, maupun kitab induk 4 Mazhab **WAJIB** mencantumkan **teks Arab aslinya secara *verbatim*** (1–3 kalimat *syahid* persis dari `kitab-rujukan-inti/`) dalam blok kutipan (`> ...`), diikuti tepat di bawahnya oleh terjemahan bahasa Indonesia (`*"..."*`) dan sitasi APA 7th `(Pengarang, Tahun, Juz X, hlm. Y)`. **DILARANG** mengarang teks Arab atau hanya memparafrase tanpa menyertakan *ibarat* asli kitabnya.
- **Sitasi dalam teks (*in-text citation*):** format *author–date* `(Bruce, 1989)`, `(Holland et al., 2022)`, `(al-Nawawi, 2005, Juz 1, hlm. 106)`, `(QS. al-Baqarah [2]: 198)` — **TANPA** nomor superskrip `[1]` dan **TANPA** bagian *Catatan Akhir*.
- **Daftar Pustaka:** **satu daftar alfabetis tunggal** berformat APA 7th Edition (rata kiri, *hanging indent* `12.7 mm`, tanpa subkategori, tanpa kota penerbit, tanpa nomor/peluru, tanpa titik setelah DOI/URL, dan hilangkan penerbit jika sama dengan penulis lembaga).

## 6. Struktur Utama Artikel (Standar IMRaD)

# [Judul Artikel dalam Title Case]

## Abstrak
Paragraf tunggal (150–250 kata) dalam bahasa Indonesia.

**Kata Kunci:** `<kata kunci 1>`, `<kata kunci 2>`, `<kata kunci 3>`, `<kata kunci 4>`

## Abstract
**[English Title in Title Case].** Single paragraph (150–250 words) in English.

**Keywords:** `<keyword 1>`, `<keyword 2>`, `<keyword 3>`, `<keyword 4>`

## Pendahuluan
Latar belakang masalah, urgensi dan realitas lapangan (*tashwir al-masʾalah*), pemetaan bab fiqh (*takyif fiqhi*), serta rumusan tujuan kajian.

## Metode Penelitian
Jenis dan pendekatan penelitian (kualitatif-komparatif *fiqh muqaran*), sumber data primer (Al-Qurʾān, *Kutubus Sittah*, kitab induk *muʿtamad* empat mazhab, serta jurnal ilmiah bereputasi), dan teknik analisis istinbath dengan kaidah ushul fiqh.

## Hasil dan Pembahasan
### Tinjauan Fakta Ilmiah dan Realitas Empiris
### Landasan Dalil Al-Qurʾān dan Hadits
### Perbandingan Pandangan Empat Mazhab
#### Mazhab Syafiʿi
#### Mazhab Hanafi
#### Mazhab Maliki
#### Mazhab Hanbali
### Perbandingan Keputusan Lembaga
*(Hanya bila ada dokumen resmi yang benar-benar dipakai sebagai pembanding. Bila tidak, subbab ini dihapus dan tidak ada lembaga yang disebut di bagian mana pun.)*
### Operasionalisasi Pengukuran dan Batasan Hukum
### Analisis Ushul Fiqh dan Tarjih Final

## Kesimpulan
Rumusan jawaban hukum final (*qarar* / *tarjih*), implikasi pokok, dan rekomendasi praktis.

## Daftar Pustaka
