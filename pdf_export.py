"""
PDF export for audit reports.

Converts a Markdown audit/hook-analysis report to a presentation-ready PDF
using `markdown` + Playwright (headless Chromium). High-fidelity output —
same rendering engine VS Code's "Markdown PDF" extension uses.

Why Playwright instead of WeasyPrint or xhtml2pdf:
    - Real CSS3 support (flex, grid, modern font stacks, page counters)
    - Pure-Python install on Windows (no GTK/Pango/MSYS2 dependencies)
    - Microsoft-maintained, actively developed

Install dependencies (one-time):
    pip install markdown playwright
    playwright install chromium

The second command downloads a Chromium binary (~280 MB). Without it,
this module falls back to a clear error and Markdown is still written.

Usage:
    from pdf_export import md_to_pdf, load_config
    if load_config().get("emit_pdf"):
        md_to_pdf("output/audit_report.md")
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


# CSS for the body. Playwright renders modern CSS so we can use real font
# stacks, page counters in the footer, and proper page breaks.
_DEFAULT_CSS = """
@page {
    size: A4;
    margin: 2cm 1.8cm 2.5cm 1.8cm;
}
html, body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue",
                 Helvetica, Arial, sans-serif;
    font-size: 11pt;
    line-height: 1.55;
    color: #1f2933;
    margin: 0;
    padding: 0;
}
h1 {
    font-size: 22pt;
    margin: 0 0 0.4em 0;
    padding-bottom: 0.2em;
    border-bottom: 2px solid #0f3a5f;
    color: #0f3a5f;
    page-break-after: avoid;
}
h2 {
    font-size: 16pt;
    margin-top: 1.4em;
    margin-bottom: 0.5em;
    padding-bottom: 0.15em;
    border-bottom: 1px solid #d1dbe5;
    color: #0f3a5f;
    page-break-after: avoid;
}
h3 {
    font-size: 13pt;
    margin-top: 1.2em;
    margin-bottom: 0.4em;
    color: #1f2933;
    page-break-after: avoid;
}
h4 {
    font-size: 11.5pt;
    margin-top: 1em;
    margin-bottom: 0.3em;
    color: #4a5563;
}
p {
    margin: 0.5em 0;
}
strong { color: #0f3a5f; }

/* Tables */
table {
    border-collapse: collapse;
    width: 100%;
    font-size: 9.5pt;
    margin: 0.8em 0 1em 0;
    page-break-inside: auto;
}
thead { display: table-header-group; }
th, td {
    border: 1px solid #d1dbe5;
    padding: 6px 8px;
    text-align: left;
    vertical-align: top;
    word-wrap: break-word;
    overflow-wrap: break-word;
}
th {
    background-color: #0f3a5f;
    color: #fff;
    font-weight: 600;
}
tbody tr:nth-child(even) td {
    background-color: #f7f9fc;
}

/* Code */
code {
    font-family: "SF Mono", "Cascadia Mono", "Consolas", Monaco, monospace;
    font-size: 9.5pt;
    background-color: #f1f4f7;
    padding: 1px 4px;
    border-radius: 3px;
}
pre {
    background-color: #f1f4f7;
    border-left: 3px solid #0f3a5f;
    padding: 10px 12px;
    border-radius: 4px;
    font-size: 8.5pt;
    line-height: 1.45;
    overflow-x: auto;
    white-space: pre-wrap;
    word-wrap: break-word;
    page-break-inside: avoid;
}
pre code {
    background-color: transparent;
    padding: 0;
    border-radius: 0;
    font-size: 8.5pt;
}

/* Misc */
hr {
    border: 0;
    border-top: 1px solid #d1dbe5;
    margin: 1.5em 0;
}
blockquote {
    border-left: 3px solid #d1dbe5;
    color: #4a5563;
    padding-left: 1em;
    margin-left: 0;
}
ul, ol { margin: 0.4em 0 0.6em 1.5em; padding: 0; }
li { margin: 0.2em 0; }
"""


# Header & footer templates passed to Playwright's page.pdf(). These render
# in a tiny iframe — only inline styles work, and a few special CSS classes
# like .pageNumber and .totalPages are auto-substituted.
_FOOTER_TEMPLATE = """
<div style="
    font-size: 8pt;
    color: #8696a7;
    width: 100%;
    text-align: center;
    padding: 0 1.8cm;
    border-top: 1px solid #d1dbe5;
    padding-top: 4px;
    font-family: -apple-system, 'Segoe UI', sans-serif;
">
  Skills Auditor & Hooks Gap Analyzer
  &nbsp;·&nbsp;
  page <span class="pageNumber"></span> of <span class="totalPages"></span>
</div>
"""

_HEADER_TEMPLATE = '<div></div>'  # empty header; keeps layout balanced


def load_config(project_root: Path | None = None) -> dict:
    """Look for config.json in the project root, return its contents or {}."""
    if project_root is None:
        here = Path(__file__).resolve().parent
        for candidate in [here, *here.parents]:
            cfg = candidate / "config.json"
            if cfg.exists():
                project_root = candidate
                break
        if project_root is None:
            return {}
    cfg_path = Path(project_root) / "config.json"
    if not cfg_path.exists():
        return {}
    try:
        return json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[pdf_export] Warning: could not parse {cfg_path}: {e}", file=sys.stderr)
        return {}


def md_to_pdf(md_path: str | Path, pdf_path: str | Path | None = None) -> Path:
    """Convert a markdown file to PDF using headless Chromium via Playwright.

    Args:
        md_path: source .md file
        pdf_path: destination .pdf. If None, replaces .md with .pdf.

    Returns:
        Path to the generated PDF.

    Raises:
        ImportError if `markdown` or `playwright` aren't installed.
        RuntimeError if Chromium isn't installed (run `playwright install chromium`).
    """
    try:
        import markdown as _md
    except ImportError as e:
        raise ImportError(
            "PDF export requires the `markdown` package. Run: pip install markdown"
        ) from e
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise ImportError(
            "PDF export requires the `playwright` package. Run:\n"
            "    pip install playwright\n"
            "    playwright install chromium"
        ) from e

    md_path = Path(md_path)
    if pdf_path is None:
        pdf_path = md_path.with_suffix(".pdf")
    else:
        pdf_path = Path(pdf_path)

    md_text = md_path.read_text(encoding="utf-8")
    html_body = _md.markdown(
        md_text,
        extensions=["tables", "fenced_code", "toc"],
        output_format="html5",
    )
    full_html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        f"<title>{md_path.stem}</title>"
        f"<style>{_DEFAULT_CSS}</style></head>"
        f"<body>{html_body}</body></html>"
    )

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.set_content(full_html, wait_until="load")
            page.pdf(
                path=str(pdf_path),
                format="A4",
                print_background=True,
                display_header_footer=True,
                header_template=_HEADER_TEMPLATE,
                footer_template=_FOOTER_TEMPLATE,
                margin={
                    "top": "2cm",
                    "right": "1.8cm",
                    "bottom": "2.5cm",
                    "left": "1.8cm",
                },
            )
            browser.close()
    except Exception as e:
        msg = str(e)
        if "Executable doesn't exist" in msg or "playwright install" in msg.lower():
            raise RuntimeError(
                "Chromium binary not installed. Run: playwright install chromium"
            ) from e
        raise

    return pdf_path


def maybe_emit_pdf(md_path: str | Path, *, cli_pdf: bool | None = None) -> Path | None:
    """Generate a PDF next to the markdown if config or CLI flag enables it.

    Resolution order:
        1. cli_pdf=True / False  -> explicit user flag wins
        2. config.json "emit_pdf" -> default if no flag
        3. otherwise              -> skip

    Returns the PDF path on success, None if skipped, and prints a friendly
    message on failure rather than raising — so a missing Chromium doesn't
    stop the audit.
    """
    if cli_pdf is False:
        return None
    enabled = cli_pdf if cli_pdf is True else bool(load_config().get("emit_pdf"))
    if not enabled:
        return None
    try:
        out = md_to_pdf(md_path)
        print(f"Wrote PDF   -> {out}", file=sys.stderr)
        return out
    except ImportError as e:
        print(f"[pdf_export] Skipping PDF: {e}", file=sys.stderr)
        return None
    except RuntimeError as e:
        print(f"[pdf_export] Skipping PDF: {e}", file=sys.stderr)
        return None
    except Exception as e:
        print(f"[pdf_export] PDF generation failed: {e}", file=sys.stderr)
        return None
