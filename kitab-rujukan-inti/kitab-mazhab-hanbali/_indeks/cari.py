#!/usr/bin/env python3
"""Pencari cepat kitab di kategori ini (mendukung teks Arab tanpa harakat)."""
import argparse
import os
import re
import sqlite3

HARAKAT_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")


def normalize_ar(text: str) -> str:
    text = HARAKAT_RE.sub("", text)
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")
    return text


def main():
    parser = argparse.ArgumentParser(description="Cari teks atau bab di folder ini")
    parser.add_argument("query", help="Kata kunci Arab/Latin")
    parser.add_argument("--bab", action="store_true", help="Cari hanya di judul bab (indeks-bab.tsv)")
    parser.add_argument("--limit", type=int, default=15, help="Jumlah maksimal hasil")
    args = parser.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    norm_q = normalize_ar(args.query).strip()

    if args.bab:
        tsv_path = os.path.join(here, "indeks-bab.tsv")
        hits = 0
        with open(tsv_path, "r", encoding="utf-8") as f:
            next(f, None)
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 5 and norm_q in parts[4]:
                    print(f"[{parts[0]}] {parts[1]}:{parts[2]} -> {parts[3]}")
                    hits += 1
                    if hits >= args.limit:
                        break
        if hits == 0:
            print("Tidak ditemukan bab yang cocok.")
        return

    db_path = os.path.join(here, "kitab.db")
    conn = sqlite3.connect(db_path)
    tokens = [f'"{t}"' for t in norm_q.split() if t]
    fts_query = " AND ".join(tokens)
    rows = conn.execute(
        """
        SELECT kitab, file, start_line, page_info, snippet(pages_fts, 4, '>>', '<<', '...', 24)
        FROM pages_fts
        WHERE text_norm MATCH ?
        LIMIT ?
        """,
        (fts_query, args.limit),
    ).fetchall()
    for kitab, file_rel, line_no, page_info, snip in rows:
        print(f"[{kitab}] {file_rel}:{line_no} ({page_info})")
        print(f"  {snip}\n")
    if not rows:
        print("Tidak ditemukan hasil.")


if __name__ == "__main__":
    main()
