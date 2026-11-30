# Auditorium Musyawarah Fiqh 3D

Visualisasi **Auditorium 3D interaktif** untuk 12 Agent Musyawarah Fiqh, lengkap dengan:
- **12 Kursi & Avatar 3D** (Pimpinan, Notulis, Ahli Tafsir, Ahli Hadits, 4 Mazhab, dan 4 Penilai).
- **Balon Teks di Atas Kepala** yang muncul otomatis saat agent berbicara/menyampaikan dalil.
- **Layar Besar Alur Diskusi** di depan podium.
- **Input Topik Pembahasan** yang terhubung langsung ke database SQLite FTS5 (`../kitab-rujukan-inti/*/_indeks/kitab.db`).

## Cara Menjalankan
```bash
python3 /home/nuscode/nuscode/musyawarah/auditorium/server.py
```
Lalu buka di browser: `http://127.0.0.1:8765`
