#!/usr/bin/env python3
"""Pencari sumber terbuka & data statistik terkini untuk Tim Statistik.
Mengumpulkan data publik dari portal statistik resmi & sumber terbuka
(BPS, BI, OJK, Kemenkes, data.go.id, World Bank, WHO, Our World in Data, dll.)
tanpa bergantung pada jurnal akademik yang sering kurang mutakhir.
"""
import argparse
import html as html_lib
import os
import re
import ssl
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (X11; Linux x86_64) MusyawarahFiqh/2.0"
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

OPEN_DATA_DOMAINS = (
    ("bps.go.id", "Badan Pusat Statistik (BPS)"),
    ("data.go.id", "Satu Data Indonesia"),
    ("bi.go.id", "Bank Indonesia"),
    ("ojk.go.id", "Otoritas Jasa Keuangan (OJK)"),
    ("kemkes.go.id", "Kementerian Kesehatan RI"),
    ("kemenkeu.go.id", "Kementerian Keuangan RI"),
    ("kemenag.go.id", "Kementerian Agama RI"),
    ("kominfo.go.id", "Komdigi / Kominfo RI"),
    ("komdigi.go.id", "Komdigi RI"),
    ("worldbank.org", "World Bank Open Data"),
    ("who.int", "World Health Organization (WHO)"),
    ("ourworldindata.org", "Our World in Data"),
    ("imf.org", "International Monetary Fund (IMF)"),
    ("oecd.org", "OECD Data"),
    ("un.org", "United Nations Data"),
    ("unesco.org", "UNESCO"),
    ("unicef.org", "UNICEF"),
    ("fao.org", "FAO"),
    ("statista.com", "Statista"),
    ("pewresearch.org", "Pew Research Center"),
    ("databoks.katadata.co.id", "Katadata Databoks"),
    ("goodstats.id", "GoodStats"),
)


def _slugify(text: str, max_len: int = 45) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s[:max_len] or "sumber"


def _identify_source(url: str) -> str:
    low = (url or "").lower()
    for dom, label in OPEN_DATA_DOMAINS:
        if dom in low:
            return label
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host.removeprefix("www.") or "Sumber Terbuka"
    except Exception:
        return "Sumber Terbuka"


def _html_to_text(raw_html: str, max_chars: int = 12000) -> str:
    cleaned = re.sub(r"<(script|style|noscript|svg|header|footer|nav)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars]


def _fetch_page_text(url: str, timeout: int = 12) -> str:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
        with urllib.request.urlopen(req, context=SSL_CTX, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "pdf" in ctype or url.lower().endswith(".pdf"):
                return ""
            raw = resp.read(250_000).decode("utf-8", "ignore")
            return _html_to_text(raw)
    except Exception:
        return ""


def _search_ddg(query: str, max_results: int = 10):
    found = []
    seen = set()
    queries = [
        f"{query} data statistik terbaru site:bps.go.id OR site:data.go.id OR site:ojk.go.id OR site:bi.go.id OR site:kemkes.go.id",
        f"{query} statistics latest data site:worldbank.org OR site:who.int OR site:ourworldindata.org OR site:statista.com",
        f"{query} data statistik laporan terbaru",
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
            snippets = re.findall(
                r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>|<div[^>]+class="result__snippet"[^>]*>(.*?)</div>',
                body,
                re.S | re.I,
            )
            for idx, (raw_href, raw_title) in enumerate(blocks[:6]):
                href = html_lib.unescape(raw_href)
                m_uddg = re.search(r"uddg=([^&]+)", href)
                if m_uddg:
                    href = urllib.parse.unquote(m_uddg.group(1))
                if not href.startswith("http") or href in seen:
                    continue
                seen.add(href)
                title = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_title)).strip()
                snip = ""
                if idx < len(snippets):
                    raw_s = snippets[idx][0] or snippets[idx][1] or ""
                    snip = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_s)).strip()
                found.append({
                    "source": _identify_source(href),
                    "title": title or href,
                    "url": href,
                    "snippet": snip,
                })
                if len(found) >= max_results:
                    return found
        except Exception:
            continue
    return found


def search_open_sources(query: str, dest_dir: str, limit: int = 8, prefix: str = "stat"):
    """Cari sumber terbuka & data statistik terkini, ekstrak teks halaman, dan simpan indeksnya."""
    os.makedirs(dest_dir, exist_ok=True)
    hits = _search_ddg(query, max_results=limit)

    results = []
    for i, item in enumerate(hits, 1):
        txt_name = f"{prefix}_{i:02d}_{_slugify(item['title'])}.txt"
        txt_path = os.path.join(dest_dir, txt_name)
        page_text = _fetch_page_text(item["url"])
        content = (
            f"Sumber: {item['source']}\n"
            f"Judul: {item['title']}\n"
            f"URL: {item['url']}\n"
            f"Ringkasan Pencarian: {item['snippet']}\n"
            f"{'=' * 60}\n"
            f"{page_text or item['snippet']}\n"
        )
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(content)
        item["text_file"] = txt_name
        item["chars"] = len(page_text or item["snippet"])
        results.append(item)

    index_path = os.path.join(dest_dir, "referensi-sumber-terbuka.md")
    lines = [f"# Referensi Sumber Terbuka Tim Statistik ({query})\n"]
    if results:
        for r in results:
            lines.append(f"- **{r['source']}** — [{r['title']}]({r['url']}) | File lokal: `{r['text_file']}` ({r['chars']} karakter)")
            if r["snippet"]:
                lines.append(f"  - Ringkasan: {r['snippet']}")
    else:
        lines.append("- Tidak ditemukan hasil otomatis; agent dapat melengkapi dengan pencarian sumber terbuka langsung.")
    with open(index_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Cari sumber terbuka & data statistik terkini")
    parser.add_argument("query", help="Kata kunci topik")
    parser.add_argument("--dest", default=".", help="Direktori tujuan")
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    out = search_open_sources(args.query, args.dest, limit=args.limit)
    print(f"Ditemukan {len(out)} sumber terbuka.")
