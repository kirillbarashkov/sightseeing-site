#!/usr/bin/env python3
"""Печатает страницы сайта в PDF и кладёт их в хранилище Obsidian.

Куда: 05-Archives/Lenochka-coming — поездка, ноябрь 2026/PDF/. Файл должен остаться, даже если сайт
погасят, поэтому он живёт рядом с исходниками, а не в сборке.

PDF — не скриншот главной: в один документ складываются и вложенные страницы
(дни, места), а ссылки переписываются на внутренние якоря, чтобы в PDF они
оставались кликабельными.

Вызывается из build.py автоматически; отдельный запуск — пересобрать без сайта.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "site_build"
VAULT_PDF = Path(r"/opt/vault/mstr_obs_git/05-Archives/Lenochka-coming — поездка, ноябрь 2026/PDF")

TARGETS = [
    ("lenochka.html", "Леночка приезжает.pdf"),
    ("kak-eto-bylo.html", "Как это было.pdf"),
]

CHROME_CANDIDATES = [
    r"C:/Program Files/Google/Chrome/Application/chrome.exe",
    r"C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    r"/opt/hermes/tools/chromium-1254/chrome-linux64/chrome",
]

WRAP_OPEN = '<div class="wrap">'
BUNDLE_CSS = """
<style>
  .pdf-section { break-before: page; page-break-before: always; }
  .pdf-section.first { break-before: auto; page-break-before: auto; }
  .pdf-section .topnav { display: none; }
  .pdf-day-head { margin: 0 0 18px; font-family: 'Geist Mono', ui-monospace, monospace;
                  font-size: 11px; letter-spacing: 0.14em; text-transform: uppercase;
                  color: #8a7a6d; }
  .pdf-back { margin: 26px 0 0; font-size: 13px; color: #8a7a6d; }
  @media print {
    .trip-hero { margin-bottom: 20px; }
    .trip-hero h1 { font-size: 34px; letter-spacing: -1.2px; }
    .trip-hero .lead { font-size: 15px; }
    .trip-facts { margin-top: 12px; }
    .trip-letter { margin-top: 18px; padding: 16px 18px; break-inside: auto; }
    .trip-letter .letter-body { font-size: 13.2px; line-height: 1.55; }
    .trip-letter .letter-body p { margin: 0 0 8px; }
    .days-grid { break-before: page; page-break-before: always; }
    /* Фотографии в печати — не на весь лист: иначе сорок кадров дают сорок страниц. */
    .prose img, .after-photo {
      max-width: 100%;
      max-height: 96mm;
      width: auto;
      height: auto;
      object-fit: contain;
      break-inside: avoid;
      page-break-inside: avoid;
    }
    .after-photo { margin: 8px 0 4px; border-radius: 3px; }

    /* Глава «Как это было» — по логике сайта: отдельные карточки блоков,
       страницы по дням, кадры целиком, одиночные справа с обтеканием. */
    .after-page.v-album { max-width: none; padding: 0; box-shadow: none; background: transparent; }
    .after-page.v-album > .after-voice-block,
    .after-page.v-album > .after-closing-block,
    .after-page.v-album > .after-day,
    .after-page.v-album > .after-gallery {
      border: 1px solid rgba(36, 31, 28, .14);
      border-radius: 12px;
      padding: 16px 20px 18px;
      margin: 0 0 12px;
      background: #fff;
    }
    .after-voice-block > .after-part,
    .after-closing-block > .after-part { margin: 0; padding: 0; }
    .after-voice-block > .after-part + .after-part {
      margin-top: 14px; padding-top: 14px; border-top: 1px solid rgba(36, 31, 28, .12);
    }
    .after-voice-block > .after-part h2 { margin-top: 0; }
    .after-closing-block > .after-summary { margin: 0 0 12px; padding: 0; }
    .after-page .after-closing-block > .after-poem {
      margin: 0; padding: 16px 18px; border-radius: 10px; background: #f1eae0;
    }
    .after-page > .after-day {
      break-before: page; page-break-before: always;
      -webkit-box-decoration-break: clone; box-decoration-break: clone;
    }
    .after-page > .after-day.day-6,
    .after-page > .after-day.day-8 { break-before: auto; page-break-before: auto; }
    .after-page p { font-size: 14px; line-height: 1.5; margin: 0 0 8px; }
    .after-page h2 { font-size: 22px; margin: 14px 0 7px; }
    .v-album .after-day { display: flow-root; margin: 0; }
    .v-album .after-day .day-head {
      text-align: left; max-width: none; margin: 0 0 12px;
      padding-bottom: 9px; border-bottom: 1px solid rgba(36, 31, 28, .12);
    }
    .v-album .after-day .day-head h2 { font-size: 27px; }
    .v-album .after-day p,
    .after-voice-block p, .after-voice-block blockquote,
    .after-closing-block p, .after-gallery p, .after-gallery ul {
      max-width: none; margin-left: 0;
    }
    .after-figure figcaption { font-size: 11px; line-height: 1.3; margin-top: 3px; }
    .v-album .after-day > .after-figure {
      float: right; width: 26%; margin: 2px 0 10px 14px;
    }
    .v-album .after-day > .after-figure .after-photo {
      width: 100%; height: auto; aspect-ratio: auto; object-fit: contain; max-height: none;
    }
    .v-album .after-day > .fig-row {
      clear: both; display: flex; flex-wrap: wrap; justify-content: center;
      align-items: flex-start; gap: 6px; margin: 9px 0 10px;
    }
    .v-album .fig-row .after-figure { flex: 0 1 calc(25% - 4.5px); margin: 0; }
    .v-album .fig-row .after-photo {
      width: 100%; height: auto; aspect-ratio: 3 / 4; object-fit: contain; max-height: none;
      background: transparent;
    }
    .v-album .fig-row figcaption { font-size: 10px; line-height: 1.25; }

    /* Пары 5–6 и 7–8 делят страницу — карточки чуть плотнее. */
    .after-page .day-5, .after-page .day-6,
    .after-page .day-7, .after-page .day-8 {
      padding: 9px 14px 10px; margin-bottom: 7px;
    }
    .after-page .day-5 p, .after-page .day-6 p,
    .after-page .day-7 p, .after-page .day-8 p {
      font-size: 12px; line-height: 1.36; margin-bottom: 4px;
    }
    .after-page .day-5 h2, .after-page .day-6 h2,
    .after-page .day-7 h2, .after-page .day-8 h2 { font-size: 22px; }
    .after-page .day-5 .day-head, .after-page .day-6 .day-head,
    .after-page .day-7 .day-head, .after-page .day-8 .day-head {
      margin-bottom: 6px; padding-bottom: 5px;
    }
    .v-album .day-6 > .after-figure { width: 18%; }

    /* День второй и четвёртый — плотные, чтобы не рвать карточку. */
    .after-page .day-2 p { font-size: 13px; line-height: 1.42; margin-bottom: 6px; }
    .v-album .day-2 .fig-row .after-photo { aspect-ratio: 4 / 5; }
    .v-album .day-2 .fig-row { margin-bottom: 7px; }
    .v-album .day-2 .fig-row figcaption { font-size: 9.5px; }
    .v-album .day-2 > .after-figure { width: 15%; }
    .after-page .day-4 p { font-size: 13px; line-height: 1.42; margin-bottom: 6px; }
    .v-album .day-4 .fig-row .after-photo { aspect-ratio: 4 / 5; }
    .v-album .day-4 .fig-row { margin-bottom: 7px; }
    .after-page .after-gallery { break-inside: avoid; page-break-inside: avoid; }
  }
</style>
"""


def chrome():
    for path in CHROME_CANDIDATES:
        if Path(path).is_file():
            return path
    return shutil.which("chrome") or shutil.which("chromium")


def _wrap_content(markup: str) -> str:
    """Внутренности .wrap без навигации и подвала."""
    if WRAP_OPEN in markup:
        markup = markup.split(WRAP_OPEN, 1)[1]
    markup = markup.rsplit("</div>", 2)[0]
    markup = re.sub(r'<nav class="topnav">.*?</nav>', "", markup, flags=re.S)
    markup = re.sub(r'<footer class="foot">.*?</footer>', "", markup, flags=re.S)
    return markup.strip()


def _anchor(name: str) -> str:
    return "t-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def bundle(main_html: Path, children: list[Path]) -> str:
    """Один документ: главная страница + вложенные, со ссылками на якоря."""
    mapping = {}
    for child in children:
        key = child.stem
        mapping[key] = _anchor(key)

    def fix(markup: str) -> str:
        def repl(match):
            href = match.group(1)
            base = Path(href.split("#")[0]).stem if href else ""
            if base in mapping:
                return 'href="#' + mapping[base] + '"'
            if href.endswith((".html", "/")) or href in ("index.html", "lenochka.html"):
                return 'href="#t-top"'
            return match.group(0)

        markup = re.sub(r'href="([^"]+\.html[^"]*)"', repl, markup)
        return markup

    def prep(markup: str, base_dir: Path) -> str:
        return absolutize(fix(markup), base_dir).replace('loading="lazy"', 'loading="eager"')

    parts = ['<section class="pdf-section first" id="t-top">'
             + prep(_wrap_content(main_html.read_text(encoding="utf-8")), main_html.parent) + "</section>"]
    for child in children:
        body = prep(_wrap_content(child.read_text(encoding="utf-8")), child.parent)
        parts.append(
            '<section class="pdf-section" id="' + mapping[child.stem] + '">'
            + '<p class="pdf-back"><a href="#t-top">↑ к оглавлению</a></p>'
            + body
            + "</section>"
        )

    head = main_html.read_text(encoding="utf-8")
    head = head.split("</head>", 1)[0] + BUNDLE_CSS + "</head>\n<body class=\"trip\">\n<div class=\"wrap\">"
    doc = head + "\n".join(parts) + "\n</div>\n</body>\n</html>\n"
    return absolutize(doc, BUILD)


REL_RE = re.compile(r'(src|href)="((?!https?:|#|file:|mailto:|data:)[^"]+)"')


def absolutize(markup: str, base_dir: Path = BUILD) -> str:
    """Пути считаются от папки самой страницы: у дней картинки лежат рядом (img/…),
    у главной — от корня сборки. Иначе в PDF остаются пустые рамки."""
    base = base_dir.as_uri() + "/"

    def repl(match):
        attr, value = match.group(1), match.group(2)
        return attr + '="' + base + value.lstrip("./") + '"'

    return REL_RE.sub(repl, markup)


def children_for(main_html: Path) -> list[Path]:
    """Дни и места, на которые ссылается главная страница."""
    kids = []
    markup = main_html.read_text(encoding="utf-8")
    for href in re.findall(r'href="((?:\.\./)?[^"]+\.html)"', markup):
        base = Path(href).name
        if base == main_html.name or base in ("index.html",):
            continue
        candidate = BUILD / "lenochka" / base
        if candidate.is_file() and candidate not in kids:
            kids.append(candidate)
    days = sorted(p for p in kids if p.name.startswith("den-"))
    venues = sorted(p for p in kids if not p.name.startswith("den-"))
    return days + venues


def export_one(binary, html, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    cmd = [
        binary,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--hide-scrollbars",
        "--no-pdf-header-footer",
        "--run-all-compositor-stages-before-draw",
        "--virtual-time-budget=25000",
        "--print-to-pdf=" + str(out).replace("\\", "/"),
        html.resolve().as_uri(),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not out.exists():
        print("  ! pdf не напечатался: " + html.name + " (код " + str(r.returncode) + ")")
        print("    " + (r.stderr or "")[-300:])
        return False
    print("  pdf: " + out.name + " (" + ("%.2f" % (out.stat().st_size / 1e6)) + " МБ)")
    return True


def export_all(build_dir=BUILD):
    binary = chrome()
    if not binary:
        print("  ! не найден Chrome/Edge — PDF пропущен")
        return 0
    stage = build_dir / "_print"
    made = 0
    for name, pdf_name in TARGETS:
        main_html = build_dir / name
        if not main_html.is_file():
            continue
        # глава «Как это было» — самостоятельный документ: дни плана в неё не вшиваем
        kids = [] if name == "kak-eto-bylo.html" else children_for(main_html)
        stage.mkdir(exist_ok=True)
        bundled = stage / (Path(name).stem + "-print.html")
        bundled.write_text(bundle(main_html, kids), encoding="utf-8")
        print("  разделов в PDF: " + str(1 + len(kids)))
        if export_one(binary, bundled, VAULT_PDF / pdf_name):
            made += 1
    return made


def main():
    if not BUILD.is_dir():
        print("нет site_build: сначала python build.py", flush=True)
        return 1
    return 0 if export_all() else 1


if __name__ == "__main__":
    sys.exit(main())
