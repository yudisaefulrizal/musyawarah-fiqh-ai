#!/usr/bin/env python3
"""Konverter Artikel Jurnal Markdown (.md) -> PDF monokrom akademis
Standar: Template Jurnal Siap Terbit 1 Kolom, Times New Roman 12pt (justify, 1.15),
Sakkal Majalla 16pt (blok kutipan Arab 14pt, spasi 1.0), Hierarki Heading APA 7th
(termasuk Heading 4 run-in), dan Daftar Pustaka APA 7th (hanging indent 12.7mm).
"""
import glob
import html
import os
import re
import shutil
import subprocess
import tempfile


def _find_chrome_bin() -> str:
    env_bin = os.environ.get("CHROME_BIN", "").strip()
    if env_bin and os.path.exists(env_bin):
        return env_bin
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    for path in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if os.path.exists(path):
            return path
    pw_patterns = [
        os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome"),
        os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"),
    ]
    for pattern in pw_patterns:
        matches = sorted(glob.glob(pattern), reverse=True)
        for m in matches:
            if os.path.exists(m) and os.access(m, os.X_OK):
                return m
    return "/usr/bin/google-chrome"


CHROME_BIN = _find_chrome_bin()
FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
ARABIC_SPAN_RE = re.compile(
    r"([\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+(?:[\s\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF\u0640،؛؟«»\-]+[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF])?)"
)


def has_mostly_arabic(text: str) -> bool:
    ar = len(ARABIC_RE.findall(text))
    lat = len(re.findall(r"[A-Za-z]", text))
    return ar > 10 and ar >= lat


def inline_md(text: str, wrap_arabic: bool = True) -> str:
    t = html.escape(text)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", t)
    t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', t)
    if wrap_arabic and ARABIC_RE.search(t):
        t = ARABIC_SPAN_RE.sub(r'<span class="ar-inline" dir="rtl">\1</span>', t)
    return t


def classify_section(heading_text: str) -> str:
    low = heading_text.lower()
    if low.startswith("abstrak") or low.startswith("abstract"):
        return "sec-abstract"
    if any(k in low for k in ("daftar pustaka", "al-mashadir", "referensi", "references")):
        return "sec-notes"
    return "sec-body"


def md_to_html_body(md_text: str):
    lines = md_text.splitlines()
    title = "Artikel Ilmiah"
    out = []
    i = 0
    in_ul = False
    in_ol = False
    in_quote = False
    in_section = False
    quote_buf = []
    pending_h4 = None

    def close_lists():
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    def close_section():
        nonlocal in_section
        if in_section:
            out.append("</section>")
            in_section = False

    def flush_pending_h4():
        nonlocal pending_h4
        if pending_h4 is not None:
            out.append(f'<p class="h4-runin"><span class="h4-lead">{pending_h4}</span></p>')
            pending_h4 = None

    def flush_quote():
        nonlocal in_quote, quote_buf
        if in_quote and quote_buf:
            is_ar = has_mostly_arabic(" ".join(quote_buf))
            joined = "<br/>".join(inline_md(q, wrap_arabic=not is_ar) for q in quote_buf)
            cls = "quote-arabic" if is_ar else "quote-prose"
            dir_attr = ' dir="rtl"' if is_ar else ""
            out.append(f'<blockquote class="{cls}"{dir_attr}>{joined}</blockquote>')
        in_quote = False
        quote_buf = []

    while i < len(lines):
        raw = lines[i]
        s = raw.strip()

        if s.startswith(">"):
            close_lists()
            flush_pending_h4()
            in_quote = True
            quote_buf.append(s.lstrip(">").strip())
            i += 1
            continue
        else:
            flush_quote()

        if not s or s == "---" or s == "***":
            close_lists()
            i += 1
            continue

        if s.startswith("# ") and title == "Artikel Ilmiah":
            close_lists()
            flush_pending_h4()
            title = s[2:].strip()
            i += 1
            continue

        if s.startswith("# "):
            close_lists()
            flush_pending_h4()
            out.append(f"<h1>{inline_md(s[2:].strip())}</h1>")
            i += 1
            continue
        if s.startswith("## "):
            close_lists()
            flush_pending_h4()
            close_section()
            heading_txt = s[3:].strip()
            sec_cls = classify_section(heading_txt)
            out.append(f'<section class="{sec_cls}">')
            in_section = True
            out.append(f"<h2>{inline_md(heading_txt)}</h2>")
            i += 1
            continue
        if s.startswith("### "):
            close_lists()
            flush_pending_h4()
            out.append(f"<h3>{inline_md(s[4:].strip())}</h3>")
            i += 1
            continue
        if s.startswith("#### "):
            close_lists()
            flush_pending_h4()
            out.append(f"<h4>{inline_md(s[5:].strip())}</h4>")
            i += 1
            continue
        # APA 7th Heading 4 (Level 4): 12pt, Bold, Indented, ends with period, run-in paragraph
        if s.startswith("##### "):
            close_lists()
            flush_pending_h4()
            h4_txt = s[6:].strip()
            if not h4_txt.endswith("."):
                h4_txt += "."
            pending_h4 = inline_md(h4_txt)
            i += 1
            continue

        # Booktabs-style monochrome table (if present)
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:\-|]+\|$", lines[i + 1].strip()):
            close_lists()
            flush_pending_h4()
            headers = [c.strip() for c in s.strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            tbl = ["<table><thead><tr>"]
            for h in headers:
                tbl.append(f"<th>{inline_md(h)}</th>")
            tbl.append("</tr></thead><tbody>")
            for r in rows:
                tbl.append("<tr>")
                for c in r:
                    tbl.append(f"<td>{inline_md(c)}</td>")
                tbl.append("</tr>")
            tbl.append("</tbody></table>")
            out.append("".join(tbl))
            continue

        if s.startswith("- ") or s.startswith("* "):
            flush_pending_h4()
            if in_ol:
                out.append("</ol>")
                in_ol = False
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{inline_md(s[2:].strip())}</li>")
            i += 1
            continue

        m_ol = re.match(r"^(\d+)\.\s+(.*)$", s)
        if m_ol:
            flush_pending_h4()
            if in_ul:
                out.append("</ul>")
                in_ul = False
            if not in_ol:
                out.append("<ol>")
                in_ol = True
            out.append(f"<li>{inline_md(m_ol.group(2).strip())}</li>")
            i += 1
            continue

        close_lists()
        if pending_h4 is not None:
            out.append(f'<p class="h4-runin"><span class="h4-lead">{pending_h4}</span> {inline_md(s)}</p>')
            pending_h4 = None
        elif has_mostly_arabic(s):
            out.append(f'<p class="arabic-para" dir="rtl">{inline_md(s, wrap_arabic=False)}</p>')
        else:
            out.append(f"<p>{inline_md(s)}</p>")
        i += 1

    flush_quote()
    flush_pending_h4()
    close_lists()
    close_section()
    return title, "\n".join(out)


def _build_font_faces() -> str:
    specs = [
        ("Times New Roman", "times.ttf", 400, "normal"),
        ("Times New Roman", "timesbd.ttf", 700, "normal"),
        ("Times New Roman", "timesi.ttf", 400, "italic"),
        ("Times New Roman", "timesbi.ttf", 700, "italic"),
        ("Sakkal Majalla", "majalla.ttf", 400, "normal"),
        ("Sakkal Majalla", "majallab.ttf", 700, "normal"),
    ]
    rules = []
    for fam, fname, weight, style in specs:
        fpath = os.path.join(FONTS_DIR, fname)
        if os.path.exists(fpath):
            rules.append(
                f"@font-face {{ font-family: '{fam}'; src: url('file://{fpath}') format('truetype'); font-weight: {weight}; font-style: {style}; }}"
            )
    return "\n  ".join(rules)


def build_journal_html(md_text: str) -> str:
    title, body_html = md_to_html_body(md_text)
    plain_title = re.sub(r"[*_`]", "", title)
    font_faces = _build_font_faces()
    return f"""<!DOCTYPE html>
<html lang="id">
<head>
<meta charset="UTF-8" />
<title>{html.escape(plain_title)}</title>
<style>
  {font_faces}
  @page {{
    size: A4;
    margin: 25mm 25mm 25mm 25mm;
    @bottom-center {{
      content: counter(page);
      font-family: 'Times New Roman', 'Liberation Serif', serif;
      font-size: 10pt;
      color: #111111;
    }}
  }}
  body {{
    font-family: 'Times New Roman', 'Liberation Serif', serif;
    color: #111111;
    font-size: 12pt;
    line-height: 1.15;
    margin: 0;
  }}
  /* Judul Artikel: 14 pt, Bold, Center */
  .paper-title {{
    font-family: 'Times New Roman', 'Liberation Serif', serif;
    font-size: 14pt;
    font-weight: 700;
    color: #000000;
    text-align: center;
    line-height: 1.25;
    margin: 0 0 18px 0;
  }}
  /* Heading 1 (Bab Utama): 12 pt, Bold, Rata Kiri, Before 12pt, After 6pt */
  h1, h2 {{
    font-size: 12pt;
    font-weight: 700;
    color: #000000;
    text-align: left;
    line-height: 1.15;
    margin: 12pt 0 6pt 0;
    page-break-after: avoid;
  }}
  /* Heading 2 (Sub-bab): 12 pt, Bold, Rata Kiri, Before 12pt, After 6pt */
  h3 {{
    font-size: 12pt;
    font-weight: 700;
    color: #000000;
    text-align: left;
    line-height: 1.15;
    margin: 12pt 0 6pt 0;
    page-break-after: avoid;
  }}
  /* Heading 3 (Sub-sub-bab): 12 pt, Bold Italic, Rata Kiri, Before 12pt, After 6pt */
  h4 {{
    font-size: 12pt;
    font-weight: 700;
    font-style: italic;
    color: #000000;
    text-align: left;
    line-height: 1.15;
    margin: 12pt 0 6pt 0;
    page-break-after: avoid;
  }}
  /* Heading 4 (Paragraf Sub): 12 pt, Bold, Menjorok 12.7mm, diakhiri titik, teks menyambung */
  p.h4-runin {{
    text-indent: 12.7mm;
    text-align: justify;
    margin: 0;
  }}
  span.h4-lead {{
    font-weight: 700;
    color: #000000;
  }}
  /* Paragraf Utama: Before 0pt, After 0pt, First Line Indent 12.7mm (0.5 inci) */
  p {{
    text-align: justify;
    text-indent: 12.7mm;
    margin: 0;
  }}
  ul, ol {{
    margin: 4pt 0 6pt 12.7mm;
    padding: 0;
  }}
  li {{
    margin-bottom: 2pt;
    text-align: justify;
  }}
  /* Abstrak & Kata Kunci: 10.5pt, spasi tunggal (1.0), tanpa indentasi baris pertama */
  .sec-abstract {{
    font-size: 10.5pt;
    line-height: 1.0;
  }}
  .sec-abstract h2 {{
    font-size: 12pt;
    margin: 12pt 0 6pt 0;
  }}
  .sec-abstract p {{
    text-indent: 0;
    margin: 0 0 6pt 0;
  }}
  /* Daftar Pustaka (APA 7th Siap Terbit): spasi tunggal (1.0), After 6pt, Hanging Indent 12.7mm */
  .sec-notes {{
    font-size: 11pt;
    line-height: 1.0;
  }}
  .sec-notes h2 {{
    font-size: 12pt;
    margin: 12pt 0 6pt 0;
  }}
  .sec-notes p {{
    padding-left: 12.7mm;
    text-indent: -12.7mm;
    margin: 0 0 6pt 0;
    text-align: left;
  }}
  .sec-notes ul, .sec-notes ol {{
    list-style: none;
    margin: 0;
    padding: 0;
  }}
  .sec-notes li {{
    padding-left: 12.7mm;
    text-indent: -12.7mm;
    margin: 0 0 6pt 0;
    text-align: left;
  }}
  /* Teks Arab Utama / Inline: Sakkal Majalla 16 pt, line-height Multiple (bukan Exactly) */
  .ar-inline {{
    font-family: 'Sakkal Majalla', 'Noto Naskh Arabic', serif;
    font-size: 16pt;
    line-height: 1.35;
    color: #000000;
  }}
  .arabic-para {{
    font-family: 'Sakkal Majalla', 'Noto Naskh Arabic', serif;
    font-size: 16pt;
    line-height: 1.6;
    text-align: right;
    text-indent: 0;
    margin: 6pt 0;
    color: #000000;
    page-break-inside: avoid;
  }}
  /* Kutipan Panjang Latin: spasi tunggal (1.0), menjorok 12.7mm */
  .quote-prose {{
    font-family: 'Times New Roman', 'Liberation Serif', serif;
    margin: 6pt 12.7mm;
    padding: 0;
    font-size: 11pt;
    line-height: 1.15;
    color: #111111;
    text-align: justify;
    page-break-inside: avoid;
  }}
  /* Kutipan Panjang Arab (Ayat / Hadits / Nash): menjorok 12.7mm, 14 pt, spasi lega untuk harakat Sakkal Majalla */
  .quote-arabic {{
    font-family: 'Sakkal Majalla', 'Noto Naskh Arabic', serif;
    font-size: 14pt;
    line-height: 1.55;
    text-align: right;
    margin: 7pt 12.7mm;
    padding: 0;
    color: #000000;
    page-break-inside: avoid;
  }}
  /* Tabel & Caption: spasi tunggal (1.0) */
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 8pt 0;
    font-size: 10pt;
    line-height: 1.0;
    page-break-inside: avoid;
  }}
  th {{
    color: #000000;
    font-weight: 700;
    text-align: left;
    padding: 5px 8px;
    border-top: 1.5px solid #000000;
    border-bottom: 1px solid #000000;
  }}
  td {{
    padding: 5px 8px;
    border-bottom: 0.5px solid #cccccc;
    vertical-align: top;
  }}
  tr:last-child td {{ border-bottom: 1.5px solid #000000; }}
  code {{
    font-family: 'Liberation Mono', 'DejaVu Sans Mono', monospace;
    font-size: 9.5pt;
  }}
  a {{
    color: #111111;
    text-decoration: none;
    word-break: break-all;
  }}
</style>
</head>
<body>
  <div class="paper-title">{inline_md(title)}</div>
  <main>
    {body_html}
  </main>
</body>
</html>
"""


def markdown_to_journal_pdf(md_path: str, pdf_path: str) -> str:
    with open(md_path, "r", encoding="utf-8") as f:
        md_text = f.read()
    html_str = build_journal_html(md_text)

    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as tf:
        tf.write(html_str)
        tmp_html = tf.name

    try:
        cmd = [
            CHROME_BIN,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            f"--print-to-pdf={pdf_path}",
            "--no-pdf-header-footer",
            f"file://{tmp_html}",
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        if not (os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 5_000):
            raise RuntimeError("PDF gagal dibuat atau berukuran kosong.")
        return pdf_path
    finally:
        if os.path.exists(tmp_html):
            os.remove(tmp_html)
