#!/usr/bin/env python3
"""Pencari & pengarsip Fatwa Kontemporer resmi untuk Agent Ahli Fatwa Kontemporer.
1. Mencari langsung di kompilasi lokal resmi IIFA-OKI (IIFA_Resolutions_2024_Official.txt).
2. Menelusuri situs lembaga fatwa resmi (mui.or.id, dsnmui.or.id, iifa-aifi.org, nu.or.id, dar-alifta.org).
3. Mengunduh PDF fatwa bila tersedia ke `hasil/<folder>/referensi-fatwa/*.pdf`.
4. Mencatat seluruh tautan halaman fatwa yang terverifikasi ke `hasil/<folder>/referensi-fatwa/referensi-link-fatwa.md`.
"""
import argparse
import datetime
import html as html_lib
import os
import re
import ssl
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 MusyawarahFiqh/2.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_ROOT = os.path.dirname(BASE_DIR)
IIFA_TXT = os.path.join(
    WORKSPACE_ROOT,
    "metodologi",
    "01_iifa-oki",
    "sumber-resmi",
    "IIFA_Resolutions_2024_Official.txt",
)

TRUSTED_FATWA_DOMAINS = (
    ("mui.or.id", "Majelis Ulama Indonesia (MUI)"),
    ("dsnmui.or.id", "Dewan Syariah Nasional – MUI (DSN-MUI)"),
    ("fatwamui.com", "Arsip Fatwa MUI"),
    ("iifa-aifi.org", "International Islamic Fiqh Academy (IIFA–OKI)"),
    ("nu.or.id", "Lembaga Bahtsul Masail NU (LBM NU)"),
    ("dar-alifta.org", "Dar al-Ifta' al-Mishriyyah"),
    ("islamweb.net", "IslamWeb Fatwa Center"),
)

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE


def slugify(text: str, max_len: int = 50) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s[:max_len] or "fatwa"


def search_local_iifa(query_en: str, max_hits: int = 5):
    """Cari resolusi yang relevan pada arsip lokal IIFA_Resolutions_2024_Official.txt."""
    if not os.path.exists(IIFA_TXT):
        return []
    text = open(IIFA_TXT, "r", encoding="utf-8", errors="ignore").read()
    pages = text.split("\x0c")
    terms = [t.lower() for t in re.findall(r"[A-Za-z]{4,}", query_en)]
    if not terms:
        return []

    scored = []
    for pno, page in enumerate(pages, 1):
        low = page.lower()
        score = sum(low.count(t) for t in terms)
        if score <= 0:
            continue
        # Bonus if page starts or mentions a Resolution number
        has_res = bool(re.search(r"resolution\s+no\.?\s*\d+", low))
        scored.append((score + (5 if has_res else 0), pno, page))

    scored.sort(key=lambda x: x[0], reverse=True)
    hits = []
    for sc, pno, page in scored[:max_hits]:
        res_m = re.search(r"(Resolution\s+No\.?\s*[^\n]{1,60})", page, re.I)
        heading = res_m.group(1).strip() if res_m else f"IIFA Resolutions 2024 (hlm. {pno})"
        excerpt = re.sub(r"\s+", " ", page).strip()[:320]
        hits.append(
            {
                "lembaga": "International Islamic Fiqh Academy (IIFA–OKI)",
                "judul": heading,
                "halaman": pno,
                "excerpt": excerpt,
                "sumber": "metodologi/01_iifa-oki/sumber-resmi/IIFA_Resolutions_2024_Official.pdf",
            }
        )
    return hits


def try_download_pdf(url: str, dest_path: str) -> bool:
    if not url or not url.startswith("http"):
        return False
    tmp = dest_path + ".part"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/pdf,*/*;q=0.8"})
        with urllib.request.urlopen(req, context=SSL_CTX, timeout=20) as resp:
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
                    if total > 20 * 1024 * 1024:
                        break
        if os.path.getsize(tmp) < 10_000:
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


def verify_url(url: str) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA}, method="GET")
        with urllib.request.urlopen(req, context=SSL_CTX, timeout=12) as resp:
            return 200 <= resp.status < 400
    except Exception:
        return False


def search_ddg_fatwa(query: str, max_results: int = 8):
    """Cari tautan fatwa resmi melalui DuckDuckGo HTML (tanpa API key)."""
    found = []
    seen = set()
    queries = [
        f"fatwa MUI {query} site:mui.or.id OR site:dsnmui.or.id OR site:fatwamui.com",
        f"bahtsul masail {query} site:nu.or.id",
        f"resolution {query} site:iifa-aifi.org",
    ]
    for q in queries:
        try:
            url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q)
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            body = urllib.request.urlopen(req, context=SSL_CTX, timeout=15).read().decode("utf-8", "ignore")
            blocks = re.findall(
                r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                body,
                re.S | re.I,
            )
            for raw_href, raw_title in blocks[:4]:
                href = html_lib.unescape(raw_href)
                m_uddg = re.search(r"uddg=([^&]+)", href)
                if m_uddg:
                    href = urllib.parse.unquote(m_uddg.group(1))
                if not href.startswith("http") or href in seen:
                    continue
                domain_label = ""
                for dom, lbl in TRUSTED_FATWA_DOMAINS:
                    if dom in href.lower():
                        domain_label = lbl
                        break
                if not domain_label:
                    continue
                seen.add(href)
                title = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_title)).strip()
                found.append({"lembaga": domain_label, "judul": title or href, "url": href})
                if len(found) >= max_results:
                    return found
        except Exception:
            continue
    return found


def search_direct_official_sites(query_id: str, query_en: str, max_results: int = 6):
    """Fallback langsung ke endpoint pencarian situs resmi MUI & IIFA bila DuckDuckGo dibatasi."""
    found = []
    seen = set()
    targets = [
        ("https://iifa-aifi.org/en/?s=" + urllib.parse.quote(query_en or query_id), "iifa-aifi.org", "International Islamic Fiqh Academy (IIFA–OKI)"),
        ("https://mui.or.id/?s=" + urllib.parse.quote(query_id), "mui.or.id", "Majelis Ulama Indonesia (MUI)"),
    ]
    for search_url, dom, label in targets:
        try:
            req = urllib.request.Request(search_url, headers={"User-Agent": UA})
            body = urllib.request.urlopen(req, context=SSL_CTX, timeout=15).read().decode("utf-8", "ignore")
            links = re.findall(r'<a[^>]+href="(https?://[^"]*' + re.escape(dom) + r'[^"]*)"[^>]*>(.*?)</a>', body, re.S | re.I)
            for href, raw_t in links:
                if href in seen or any(skip in href.lower() for skip in ("/wp-", "/tag/", "/category/", "/page/", "#", "?s=")):
                    continue
                title = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_t)).strip()
                if len(title) < 12:
                    continue
                seen.add(href)
                found.append({"lembaga": label, "judul": title[:140], "url": href})
                if len(found) >= max_results:
                    return found
        except Exception:
            continue
    return found


def search_and_archive_fatwas(topic_id: str, query_en: str, dest_dir: str):
    """Cari fatwa lokal + web resmi, unduh PDF bila ada, dan tulis referensi-link-fatwa.md."""
    os.makedirs(dest_dir, exist_ok=True)
    iifa_hits = search_local_iifa(query_en or topic_id, max_hits=5)
    web_hits = search_ddg_fatwa(topic_id, max_results=8)
    if len(web_hits) < 3:
        seen_u = {w["url"] for w in web_hits}
        for item in search_direct_official_sites(topic_id, query_en, max_results=6):
            if item["url"] not in seen_u:
                web_hits.append(item)
                seen_u.add(item["url"])

    downloaded_pdfs = []
    verified_links = []

    for item in web_hits:
        u = item["url"]
        if u.lower().endswith(".pdf") or ".pdf?" in u.lower():
            fname = f"fatwa_{slugify(item['judul'])}.pdf"
            fpath = os.path.join(dest_dir, fname)
            if try_download_pdf(u, fpath):
                downloaded_pdfs.append(
                    {
                        "lembaga": item["lembaga"],
                        "judul": item["judul"],
                        "url": u,
                        "local_file": fname,
                        "size_kb": round(os.path.getsize(fpath) / 1024, 1),
                    }
                )
                continue
        if verify_url(u):
            verified_links.append(item)

    today = datetime.date.today().isoformat()
    md_path = os.path.join(dest_dir, "referensi-link-fatwa.md")
    lines = [
        f"# Referensi Fatwa Kontemporer — {topic_id}",
        "",
        f"- **Tanggal Penelusuran:** {today}",
        f"- **Kata Kunci:** `{topic_id}` / `{query_en}`",
        "",
        "## 1. File PDF Fatwa Resmi yang Berhasil Diunduh",
        "",
    ]
    if downloaded_pdfs:
        for idx, p in enumerate(downloaded_pdfs, 1):
            lines.append(
                f"{idx}. **{p['lembaga']}** — {p['judul']} | File lokal: `referensi-fatwa/{p['local_file']}` ({p['size_kb']} KB) | URL: {p['url']}"
            )
    else:
        lines.append("- *(Tidak ditemukan file PDF fatwa terpisah dari penelusuran web otomatis; rujukan menggunakan arsip lokal & tautan halaman resmi di bawah.)*")

    lines.extend(["", "## 2. Rujukan Arsip Resmi Lokal IIFA–OKI (IIFA Resolutions 2024)", ""])
    if iifa_hits:
        for idx, h in enumerate(iifa_hits, 1):
            lines.append(
                f"{idx}. **{h['judul']}** (hlm. {h['halaman']} pada `{h['sumber']}`): {h['excerpt']}"
            )
    else:
        lines.append("- *(Tidak ditemukan padanan kata kunci langsung pada kompilasi lokal IIFA Resolutions 2024.)*")

    lines.extend(["", "## 3. Tautan Halaman Web Fatwa Resmi Terverifikasi", ""])
    if verified_links:
        for idx, lk in enumerate(verified_links, 1):
            lines.append(f"{idx}. **{lk['lembaga']}** — [{lk['judul']}]({lk['url']}) *(diakses {today})*")
    else:
        lines.append("- *(Tidak ada halaman web fatwa resmi tambahan yang berhasil diverifikasi otomatis.)*")

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    return {
        "iifa_hits": iifa_hits,
        "downloaded_pdfs": downloaded_pdfs,
        "verified_links": verified_links,
        "md_path": md_path,
    }


def main():
    parser = argparse.ArgumentParser(description="Cari & arsipkan fatwa kontemporer resmi (PDF + referensi-link-fatwa.md)")
    parser.add_argument("topic", help="Topik bahasa Indonesia")
    parser.add_argument("--en", default="", help="Kata kunci bahasa Inggris untuk arsip IIFA")
    parser.add_argument("--dest", required=True, help="Folder tujuan referensi-fatwa/")
    args = parser.parse_args()
    res = search_and_archive_fatwas(args.topic, args.en or args.topic, args.dest)
    print(f"IIFA lokal: {len(res['iifa_hits'])} | PDF diunduh: {len(res['downloaded_pdfs'])} | Link terverifikasi: {len(res['verified_links'])}")
    print(f"Disimpan ke: {res['md_path']}")


if __name__ == "__main__":
    main()
