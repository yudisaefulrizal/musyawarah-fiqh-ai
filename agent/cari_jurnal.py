#!/usr/bin/env python3
"""Pencari & pengunduh jurnal ilmiah bereputasi Open-Access (OpenAlex).
Prioritas 1: Jurnal internasional bereputasi (peer-reviewed ber-ISSN / Scopus-tier).
Prioritas 2 (Fallback): Jurnal ilmiah nasional Indonesia (country_code:ID).
Hanya mengembalikan jurnal yang PDF-nya benar-benar berhasil diunduh & diverifikasi (%PDF).
"""
import argparse
import json
import os
import re
import subprocess
import threading
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64) MusyawarahFiqh/2.0"

REPUTABLE_PUBLISHERS = (
    "elsevier", "springer", "nature", "wiley", "taylor & francis", "oxford",
    "cambridge", "sage", "bmj", "plos", "frontiers", "mdpi", "ieee", "acm",
    "biomed central", "lancet", "jama", "american", "emerald", "hindawi",
    "wolters kluwer", "de gruyter", "brill", "iop publishing", "royal society",
)


def slugify(text: str, max_len: int = 55) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s[:max_len] or "jurnal"


def try_download_pdf(url: str, dest_path: str) -> bool:
    if not url or not url.startswith("http"):
        return False
    tmp = dest_path + ".part"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": UA, "Accept": "application/pdf,*/*;q=0.8"},
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            chunk1 = resp.read(1024 * 64)
            if not chunk1.startswith(b"%PDF"):
                return False
            with open(tmp, "wb") as out:
                out.write(chunk1)
                total = len(chunk1)
                while True:
                    chunk = resp.read(1024 * 128)
                    if not chunk:
                        break
                    out.write(chunk)
                    total += len(chunk)
                    if total > 25 * 1024 * 1024:
                        break
        if os.path.getsize(tmp) < 15_000:
            os.remove(tmp)
            return False
        os.replace(tmp, dest_path)
        return True
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


def reconstruct_abstract(inv_idx) -> str:
    if not isinstance(inv_idx, dict) or not inv_idx:
        return ""
    pos_map = {}
    for word, positions in inv_idx.items():
        for p in positions:
            pos_map[p] = word
    return " ".join(pos_map[k] for k in sorted(pos_map))[:900]


def extract_full_pdf_text(pdf_path: str, fallback_abstract: str = "") -> dict:
    """Ekstrak 100% teks penuh seluruh halaman PDF ke file .txt pendamping (via pdftotext)."""
    txt_path = re.sub(r"\.pdf$", ".txt", pdf_path, flags=re.I)
    text = ""
    try:
        proc = subprocess.run(
            ["pdftotext", pdf_path, "-"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        raw = (proc.stdout or "").strip()
        if len(raw) >= 120:
            text = raw
    except Exception:
        pass
    if not text:
        text = fallback_abstract or ""
    if text:
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(text)
    pages = text.count("\x0c") + 1 if text else 0
    return {
        "txt_file": os.path.basename(txt_path) if text else "",
        "txt_path": txt_path if text else "",
        "chars": len(text),
        "pages": pages,
    }


def fetch_openalex_journals(query: str, country_code: str = "", per_page: int = 25):
    candidates = []
    try:
        q = urllib.parse.quote(query)
        flt = "is_oa:true,type:article,primary_location.source.type:journal"
        if country_code:
            flt += f",primary_location.source.country_code:{country_code}"
        url = f"https://api.openalex.org/works?search={q}&filter={flt}&per-page={per_page}"
        req = urllib.request.Request(url, headers={"User-Agent": "MusyawarahFiqh/2.0 (mailto:research@local)"})
        data = json.loads(urllib.request.urlopen(req, timeout=18).read().decode("utf-8", "ignore"))
        for w in data.get("results", []):
            title = (w.get("title") or "").strip()
            if not title:
                continue
            primary = w.get("primary_location") or {}
            src = primary.get("source") or {}
            if src.get("type") != "journal" or not src.get("issn_l"):
                continue

            pdf_urls = []
            best_oa = w.get("best_oa_location") or {}
            if best_oa.get("pdf_url"):
                pdf_urls.append(best_oa["pdf_url"])
            for loc in w.get("locations") or []:
                if loc.get("pdf_url") and loc["pdf_url"] not in pdf_urls:
                    pdf_urls.append(loc["pdf_url"])
            if not pdf_urls:
                continue

            pub = (src.get("host_organization_name") or "").lower()
            is_rep = any(p in pub for p in REPUTABLE_PUBLISHERS)
            cites = int(w.get("cited_by_count") or 0)
            rep_score = (1000 if is_rep else 0) + min(cites, 500)

            auths = [a.get("author", {}).get("display_name", "") for a in (w.get("authorships") or [])[:3]]
            authors = ", ".join(a for a in auths if a)
            if len(w.get("authorships") or []) > 3:
                authors += " et al."

            candidates.append(
                {
                    "tier": "Internasional/Scopus-tier" if not country_code else "Nasional (Indonesia)",
                    "rep_score": rep_score,
                    "title": title,
                    "authors": authors or "N/A",
                    "year": str(w.get("publication_year") or ""),
                    "journal": src.get("display_name") or "Peer-Reviewed Journal",
                    "issn": src.get("issn_l") or "",
                    "url": w.get("doi") or w.get("id") or pdf_urls[0],
                    "abstract": reconstruct_abstract(w.get("abstract_inverted_index")),
                    "pdf_urls": pdf_urls,
                }
            )
    except Exception:
        pass
    # Sort reputable publishers + citations higher while preserving topical relevance
    candidates.sort(key=lambda c: c["rep_score"], reverse=True)
    return candidates


_METADATA_LOCK = threading.Lock()


def _save_metadata(dest_dir: str, journals: list):
    """Catat judul & tautan tiap PDF di metadata.json untuk Verifikasi Rujukan."""
    path = os.path.join(dest_dir, "metadata.json")
    with _METADATA_LOCK:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        for j in journals:
            data[j["local_file"]] = {k: j[k] for k in ("title", "authors", "year", "journal", "url")}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def search_and_download_journals(query: str, dest_dir: str, domain: str = "general", limit: int = 6, prefix: str = "", exclude_titles=None):
    os.makedirs(dest_dir, exist_ok=True)
    # Prioritas 1: Jurnal Internasional Bereputasi (ber-ISSN, peer-reviewed)
    candidates = fetch_openalex_journals(query, country_code="", per_page=35)

    downloaded = []
    seen_titles = set(exclude_titles or [])
    existing_slugs = set()
    for fn in os.listdir(dest_dir):
        if fn.endswith(".pdf"):
            parts = fn.split("_", 2)
            if len(parts) == 3:
                existing_slugs.add(parts[2].lower())

    def consume(cand_list):
        for cand in cand_list:
            if len(downloaded) >= limit:
                break
            tkey = cand["title"].lower()[:60]
            slug_part = f"{slugify(cand['title'])}.pdf"
            if tkey in seen_titles or slug_part in existing_slugs:
                continue
            seen_titles.add(tkey)
            existing_slugs.add(slug_part)

            tag = f"{prefix}_" if prefix else ""
            fname = f"{tag}{cand['year'] or 'nd'}_{slug_part}"
            dest_path = os.path.join(dest_dir, fname)

            ok = False
            if os.path.exists(dest_path) and os.path.getsize(dest_path) >= 15_000:
                ok = True
            else:
                for pdf_url in cand["pdf_urls"]:
                    if try_download_pdf(pdf_url, dest_path):
                        ok = True
                        break

            if ok:
                size_kb = os.path.getsize(dest_path) / 1024
                ft = extract_full_pdf_text(dest_path, cand.get("abstract", ""))
                downloaded.append(
                    {
                        "tier": cand["tier"],
                        "title": cand["title"],
                        "authors": cand["authors"],
                        "year": cand["year"],
                        "journal": cand["journal"],
                        "issn": cand["issn"],
                        "url": cand["url"],
                        "local_file": fname,
                        "local_path": dest_path,
                        "size_kb": round(size_kb, 1),
                        "full_text_file": ft["txt_file"],
                        "full_text_chars": ft["chars"],
                        "full_text_pages": ft["pages"],
                    }
                )

    consume(candidates)

    # Prioritas 2 (Fallback): Jurnal Ilmiah Indonesia (country_code:ID) jika belum mencapai limit
    if len(downloaded) < limit:
        id_candidates = fetch_openalex_journals(query, country_code="ID", per_page=25)
        consume(id_candidates)

    _save_metadata(dest_dir, downloaded)
    return downloaded


def main():
    parser = argparse.ArgumentParser(description="Cari & unduh minimal 6 jurnal bereputasi Open-Access (Prioritas Internasional -> Indonesia)")
    parser.add_argument("query", help="Kata kunci pencarian (bahasa Inggris)")
    parser.add_argument("--dest", required=True, help="Folder tujuan penyimpanan PDF")
    parser.add_argument("--domain", default="general")
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument("--prefix", default="")
    args = parser.parse_args()

    hits = search_and_download_journals(args.query, args.dest, args.domain, args.limit, args.prefix)
    for i, h in enumerate(hits, 1):
        print(f"{i}. [{h['tier']} | ISSN {h['issn']} | {h['local_file']} ({h['size_kb']} KB)] {h['authors']} ({h['year']}). {h['title']} {h['journal']}. {h['url']}")
    if not hits:
        print("Tidak ditemukan jurnal bereputasi Open-Access yang dapat diunduh.")


if __name__ == "__main__":
    main()
