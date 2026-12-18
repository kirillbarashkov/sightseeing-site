#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Site builder for the Sightseeing site -- two tabs, one build.

Reads notes tagged #public from two Obsidian projects and produces a static
site in ./site_build:

    index.html              -- TAB 1: grid of place cards
    places/<slug>.html      -- one detail page per place
    lenochka.html           -- TAB 2: "Леночка приезжает" (days in Moscow)
    lenochka/den-NN.html    -- one page per day
    lenochka/<slug>.html    -- one page per venue / hotel / restaurant
    assets/style.css        -- base design system (shared chrome + tab 1)
    assets/trip.css         -- warm editorial theme for tab 2
    .nojekyll               -- stop GitHub Pages from running Jekyll

Usage:  python build.py
"""

from __future__ import annotations

import datetime as dt
import html
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

try:
    import yaml
except ImportError:
    sys.exit("Missing dependency: pip install pyyaml")

try:
    import markdown as md
except ImportError:
    sys.exit("Missing dependency: pip install markdown")


VAULT_PLACES = Path(r"/opt/vault/mstr_obs_git/05-Archives/Sightseeing/Places")
# Поездка снята с публикации 25.11.2026: материалы в архиве хранилища.
VAULT_TRIP = Path(r"/opt/vault/mstr_obs_git/05-Archives/Lenochka-coming — поездка, ноябрь 2026")
TRIP_DAYS = VAULT_TRIP / "Days"
TRIP_PLACES = VAULT_TRIP / "Places"
ROOT = Path(__file__).resolve().parent
OUT = ROOT / "site_build"
TRIP_IMG_OUT = OUT / "lenochka" / "img"   # images copied out of the trip project

TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

PRIORITY_CLASS = {
    "must visit": "prio-high",
    "nice to have": "prio-low",
}

MONTHS_GEN = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]

WEEKDAYS = [
    "Понедельник", "Вторник", "Среда", "Четверг",
    "Пятница", "Суббота", "Воскресенье",
]

# Venue categories that count as "события" in the trip hero.
EVENT_CATEGORIES = {"концерт", "театр", "круиз", "спектакль"}
HOTEL_CATEGORIES = {"отель", "гостиница"}

# The day schedule lives in the note BODY as a markdown table, so it is visible
# and editable in Obsidian (its Properties panel cannot render nested objects).
SCHEDULE_HEADING = "## Расписание"
PHOTOS_HEADING = "## Фотографии дня"   # снимки живут в главе «Как это было», не в плане
SCHEDULE_COLUMNS = ("Время", "Что", "Тип")
PERIOD_MAP = {
    "": "day",
    "день": "day",
    "day": "day",
    "вечер": "evening",
    "evening": "evening",
    "без меня": "alone",
    "один": "alone",
    "одна": "alone",
    "alone": "alone",
}
LINKS_HEADING = "## Ссылки"
# A clock time is a real checkpoint (flight, concert, theatre); anything else
# ("днём", "после обеда", "к вечеру") is a soft hint and is rendered softer.
EXACT_TIME_RE = re.compile(r"^\d{1,2}:\d{2}$")
CHIP_LABELS = {
    "сайт": "site",
    "site": "site",
    "карта": "maps",
    "maps": "maps",
    "билеты": "tickets",
    "афиша": "tickets",
    "tickets": "tickets",
}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def slugify(name: str) -> str:
    """Transliterate a Cyrillic note title into a URL-safe ASCII slug."""
    chunks = []
    for ch in name.lower():
        if ch in TRANSLIT:
            chunks.append(TRANSLIT[ch])
        elif ch.isascii() and ch.isalnum():
            chunks.append(ch)
        else:
            chunks.append("-")
    slug = re.sub(r"-+", "-", "".join(chunks)).strip("-")
    return slug or "place"


def clean(value):
    """Return an escaped string, or None for empty/placeholder values."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return html.escape(text)


def raw(value) -> str:
    """Return a plain stripped string, or '' when empty."""
    if value is None:
        return ""
    return str(value).strip()


class NoteError(Exception):
    """Raised when a note is malformed. Aborts the build."""


def read_note(path: Path):
    """Parse one note. Returns a dict for #public notes, else None.

    Raises NoteError when the frontmatter is not valid YAML, so a broken note
    stops the build instead of silently vanishing from the published site.
    """
    text = path.read_text(encoding="utf-8")
    if not text.lstrip().startswith("---"):
        return None
    parts = text.split("---", 2)
    if len(parts) < 3:
        return None

    try:
        meta = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError as exc:
        raise NoteError("YAML error in %s: %s" % (path.name, exc)) from None

    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = tags.split(",")
    tags = [str(t).strip().lstrip("#") for t in tags]
    if "public" not in tags:
        return None

    return {
        "stem": path.stem,
        "meta": meta,
        "body": parts[2],
        "tags": tags,
    }


CALLOUT_ICONS = {
    "info": "\u2139\ufe0f",
    "note": "\U0001f4dd",
    "tip": "\U0001f4a1",
    "hint": "\U0001f4a1",
    "warning": "\u26a0\ufe0f",
    "caution": "\u26a0\ufe0f",
    "danger": "\u26d4",
    "important": "\u2757",
    "success": "\u2705",
    "quote": "\U0001f4ac",
}


def _callout(match):
    icon = CALLOUT_ICONS.get(match.group(1).lower(), "\U0001f4a1")
    title = match.group(2).strip()
    label = icon + (" " + title if title else "")
    return "> **" + label + "**"


def _mask_autolinks(markup: str) -> str:
    """Replace anchors whose text is the raw URL with a short human label."""
    def repl(match):
        url = match.group(1)
        if match.group(2) != url:
            return match.group(0)
        rest = re.sub(r"^https?://", "", url)
        host, _, path = rest.partition("/")
        segments = [seg for seg in path.split("/") if seg]
        label = host + ("/\u2026/" + segments[-1] if segments else "")
        if len(label) > 46:
            label = label[:43].rstrip("/") + "\u2026"
        return '<a href="' + url + '">' + html.escape(label) + "</a>"

    return re.sub(r'<a href="([^"]+)">([^<]+)</a>', repl, markup)


WIKI_LINKS = {}   # note stem / title -> slug, rebuilt per section
LINK_PREFIX = ""  # relative prefix for wiki-link targets on the current page

WIKI_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def set_prefix(value: str) -> None:
    """Set the relative prefix used for wiki-link targets ('' or 'lenochka/')."""
    global LINK_PREFIX
    LINK_PREFIX = value


def _link_target(match):
    """[[Note]] / [[Note|Alias]] -> (label, slug or None)."""
    target = match.group(1).strip()
    alias = match.group(2)
    label = (alias or target).strip()
    return label, WIKI_LINKS.get(target)


def _wiki_link(match):
    """Obsidian wiki-link -> anchor to the published page.

    Links to notes that are not published degrade to plain text, so the site
    never shows literal double brackets or a dead link.
    """
    label, slug = _link_target(match)
    if slug is None:
        return label
    return '<a href="' + LINK_PREFIX + slug + '.html">' + html.escape(label) + "</a>"


def linkify(text: str) -> str:
    """Escape plain text but keep [[wiki-links]] as real anchors."""
    out = []
    pos = 0
    for match in WIKI_RE.finditer(text):
        out.append(html.escape(text[pos:match.start()]))
        label, slug = _link_target(match)
        if slug is None:
            out.append(html.escape(label))
        else:
            out.append(
                '<a href="' + LINK_PREFIX + slug + '.html">' + html.escape(label) + "</a>"
            )
        pos = match.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def to_html(body: str, embed=None) -> str:
    """Markdown body -> HTML, with Obsidian checkboxes and callouts handled."""
    # drop the note's own leading H1 -- the page already renders the title
    body = re.sub(r"^\s*#\s+[^\n]*\n?", "", body, count=1)
    # Obsidian embeds ![[файл.jpg]] -> картинка (до WIKI_RE, иначе он съест скобки)
    body = EMBED_RE.sub(embed or _embed_image, body)
    # Obsidian wiki-links -> real anchors (or plain text when not published)
    body = WIKI_RE.sub(_wiki_link, body)
    # Obsidian callouts: "> [!info] Title" -> "> **INFO Title**"
    body = re.sub(r"^>\s*\[!(\w+)\]\s*(.*)$", _callout, body, flags=re.M)
    # strip empty template fields like "- Транспорт: "
    body = re.sub(r"^\s*[-*]\s+[^\n:]+:\s*$", "", body, flags=re.M)
    body = re.sub(r"^(\s*)- \[ \]", lambda m: m.group(1) + "- \u2610", body, flags=re.M)
    body = re.sub(r"^(\s*)- \[[xX]\]", lambda m: m.group(1) + "- \u2611", body, flags=re.M)
    markup = md.markdown(body, extensions=["extra", "sane_lists", "nl2br"])
    return _mask_autolinks(markup)


EMBED_RE = re.compile(r"!\[\[([^\]\|]+)(?:\|([^\]]*))?\]\]")


def _embed_image(match) -> str:
    """![[имя.jpg]] или ![[папка/имя.jpg|600]] -> <img class="after-photo">."""
    target = match.group(1).strip()
    if not target.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")):
        return match.group(0)          # не картинка — оставляем как было
    if re.match(r"^[a-z]+://|^[a-z]+:", target, flags=re.I):
        return match.group(0)          # внешние ссылки не трогаем
    src = (VAULT_TRIP / target)
    if not src.is_file():
        found = sorted(VAULT_TRIP.rglob(Path(target).name))
        if not found:
            return match.group(0)
        src = found[0]
    rel = src.resolve().relative_to(VAULT_TRIP.resolve()).as_posix()
    name = prepare_image(rel, "embed " + target)
    if not name:
        return match.group(0)
    return ('<img class="after-photo" src="' + image_src(name) + '" alt="" '
            'loading="eager" decoding="async">')


def excerpt(body: str, limit: int = 160) -> str:
    """First meaningful line of the note, as plain text for a card.

    Skips the leading H1, Obsidian callouts/blockquotes, headings and
    checklist items so cards never show markup like "[!info]".
    """
    candidates = []
    for line_text in body.splitlines():
        line = line_text.strip()
        if not line:
            continue
        if line.startswith(">"):        # callouts and quotes
            continue
        if line.startswith("#"):        # headings
            continue
        if line.startswith("|"):        # tables
            continue
        candidates.append(line)

    text = ""
    # prefer the explicit description bullet
    for line in candidates:
        if re.match(r"^\s*[-*]\s+\*\*Что это", line, flags=re.I):
            text = line
            break
    if not text:
        for line in candidates:
            if re.match(r"^\s*[-*]\s*\[[ xX]?\]", line):   # checklist
                continue
            text = line
            break

    text = re.sub(r"^\s*[-*]\s*", "", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)           # bold markers
    text = re.sub(r"^\s*[^:]{1,30}:\s*", "", text)         # leading "Label:"
    text = re.sub(r"\[(.+?)\]\((.+?)\)", r"\1", text)      # links
    text = re.sub(r"<(.+?)>", r"\1", text)                 # autolinks
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "\u2026"
    return html.escape(text)


def plural_word(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def plural(n: int) -> str:
    return plural_word(n, "место", "места", "мест")


def as_date(value):
    """YAML date / string -> date, or None."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str) and value.strip():
        for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d-%m-%Y"):
            try:
                return dt.datetime.strptime(value.strip(), fmt).date()
            except ValueError:
                continue
    return None


def ru_date(day: dt.date) -> str:
    return str(day.day) + " " + MONTHS_GEN[day.month - 1]


def maps_url(address: str) -> str:
    return "https://yandex.ru/maps/?text=" + quote(address)


# --------------------------------------------------------------------------- #
# images: a note names a file inside the trip project, the build copies it out
# --------------------------------------------------------------------------- #

COPIED_IMAGES = {}   # absolute source path -> published file name


def prepare_image(value, label, max_w: int = 1000, quality: int = 80, suffix: str = ""):
    """Resolve an `image:` field to a published file name (or a remote URL).

    Vault-local images are copied into site_build/lenochka/img so the published
    site stays self-contained: replacing a photo is one line of YAML.

    max_w/quality/suffix let the closing page get its own, lighter copies: forty
    frames on one phone page must stay under ~3 MB, while a day page keeps 1000.
    """
    name = raw(value)
    if not name:
        return None
    if name.startswith(("http://", "https://")):
        return name
    src = (VAULT_TRIP / name).resolve()
    if not src.is_file():
        raise NoteError("image not found for " + label + ": " + name)
    out_name = Path(src.name).stem + suffix + src.suffix
    if COPIED_IMAGES.get(str(src) + "|" + out_name) != out_name:
        TRIP_IMG_OUT.mkdir(parents=True, exist_ok=True)
        dest = TRIP_IMG_OUT / out_name
        shipped = False
        try:                                   # сжать: 40 кадров в PDF и весе страницы
            from PIL import Image
            with Image.open(src) as im:
                if im.width > max_w:
                    im = im.convert("RGB")
                    ratio = max_w / im.width
                    im = im.resize((max_w, int(im.height * ratio)), Image.LANCZOS)
                    im.save(dest, "JPEG", quality=quality, optimize=True)
                    shipped = True
        except Exception:
            shipped = False
        if not shipped:
            shutil.copyfile(src, dest)
        COPIED_IMAGES[str(src) + "|" + out_name] = out_name
    return out_name


def image_src(name: str) -> str:
    if name.startswith(("http://", "https://")):
        return name
    return LINK_PREFIX + "img/" + name


def credit_html(meta, css_class: str) -> str:
    credit = raw(meta.get("image_credit"))
    if not credit:
        return ""
    text = html.escape(credit)
    url = raw(meta.get("image_credit_url"))
    if url:
        text = ('<a href="' + html.escape(url)
                + '" target="_blank" rel="noopener">' + text + "</a>")
    return '<p class="' + css_class + '">' + text + "</p>"


def cover_html(meta, label) -> str:
    """Wide photo for a day or venue page, with its credit line."""
    name = prepare_image(meta.get("image"), label)
    if not name:
        return ""
    return ('<img class="day-cover" src="' + image_src(name)
            + '" alt="" decoding="async">'
            + credit_html(meta, "photo-credit"))


# --------------------------------------------------------------------------- #
# styling -- base (shared chrome + tab 1, Vercel-flavoured)
# --------------------------------------------------------------------------- #

STYLE = """
:root {
  --ink: #171717;
  --muted: #4d4d4d;
  --faint: #808080;
  --line: rgba(0, 0, 0, 0.08);
  --surface: #ffffff;
  --canvas: #ffffff;
  --wash: #fafafa;
  --accent-bg: #ebf5ff;
  --accent-fg: #0068d6;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  padding: 80px 24px 120px;
  background: var(--canvas);
  color: var(--ink);
  font-family: 'Geist', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
  font-size: 16px;
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}
.wrap { max-width: 960px; margin: 0 auto; }

/* ---------- top navigation (both tabs) ---------- */
.topnav {
  display: flex;
  align-items: center;
  gap: 26px;
  margin: 0 0 56px;
  padding-bottom: 15px;
  box-shadow: 0 1px 0 0 var(--line);
}
.topnav-brand {
  margin-right: auto;
  font-family: 'Geist Mono', ui-monospace, monospace;
  font-size: 11px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--faint);
  text-decoration: none;
  white-space: nowrap;
}
.topnav-link {
  position: relative;
  padding: 2px 0;
  font-size: 14px;
  color: var(--muted);
  text-decoration: none;
  white-space: nowrap;
}
.topnav-link:hover { color: var(--ink); }
.topnav-link.active { color: var(--ink); }
.topnav-link.active::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  bottom: -7px;
  height: 1.5px;
  background: var(--accent-fg);
}
/* ---------- print / PDF ---------- */
@media print {
  @page { margin: 14mm 12mm 16mm; }
  html, body { background: #fff !important; }
  * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .topnav, .foot, .after-link, .back, .prevnext { display: none !important; }
  .wrap { max-width: none; margin: 0; }
  a { color: inherit; text-decoration: none; }
  .after-photo, .card, .day-card, .timeline li, figure, .evening-block, .alone-block {
    break-inside: avoid;
    page-break-inside: avoid;
  }
  h1, h2, h3 { break-after: avoid; page-break-after: avoid; }
  /* Письмо должно уместиться на первой странице вместе с шапкой, а не
     оставлять вторую страницу с двумя абзацами и пустотой. */
  .trip-hero { margin-bottom: 20px; }
  .trip-hero h1 { font-size: 34px; letter-spacing: -1.2px; }
  .trip-hero .lead { font-size: 15px; }
  .trip-facts { margin-top: 12px; }
  .trip-letter { margin-top: 18px; padding: 16px 18px; break-inside: auto; }
  .trip-letter .letter-body { font-size: 13.2px; line-height: 1.55; }
  .trip-letter .letter-body p { margin: 0 0 8px; }
  .days-grid { break-before: page; page-break-before: always; }
  .after-page h2 { break-before: auto; }
  img { max-width: 100% !important; }
}

/* ---------- header ---------- */
.masthead { margin-bottom: 72px; }
.masthead h1 {
  margin: 0 0 12px;
  font-size: 48px;
  font-weight: 600;
  line-height: 1.05;
  letter-spacing: -2.4px;
}
.masthead p { margin: 0; color: var(--faint); font-size: 18px; }
.masthead .count {
  display: inline-block;
  margin-top: 20px;
  font-family: 'Geist Mono', ui-monospace, monospace;
  font-size: 12px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--faint);
}

/* ---------- card ---------- */
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 24px;
}
.card {
  display: block;
  padding: 24px;
  border-radius: 8px;
  background: var(--surface);
  color: inherit;
  text-decoration: none;
  box-shadow: var(--line) 0 0 0 1px, rgba(0,0,0,0.04) 0 2px 2px,
              var(--wash) 0 0 0 1px;
  transition: box-shadow .2s ease, transform .2s ease;
}
.card:hover {
  box-shadow: rgba(0,0,0,0.14) 0 0 0 1px, rgba(0,0,0,0.06) 0 6px 10px;
  transform: translateY(-1px);
}
.card-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.card h2 {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.6px;
  line-height: 1.3;
}
.card .excerpt {
  margin: 0 0 18px;
  color: var(--muted);
  font-size: 14px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.card .meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-family: 'Geist Mono', ui-monospace, monospace;
  font-size: 11px;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--faint);
}

/* ---------- badges ---------- */
.badge {
  flex: none;
  padding: 3px 10px;
  border-radius: 9999px;
  background: var(--accent-bg);
  color: var(--accent-fg);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.badge-quiet {
  background: var(--wash);
  color: var(--muted);
  box-shadow: var(--line) 0 0 0 1px;
}
.prio-high { color: #0a72ef; }
.prio-low  { color: var(--faint); }

/* ---------- detail page ---------- */
.back {
  display: inline-block;
  margin-bottom: 32px;
  color: var(--faint);
  font-size: 14px;
  text-decoration: none;
}
.back:hover { color: var(--ink); }
.detail h1 {
  margin: 0 0 14px;
  font-size: 40px;
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -2px;
}
.detail .badges { display: flex; gap: 8px; margin-bottom: 20px; }
.actions { display: flex; flex-wrap: wrap; gap: 10px; margin: 0 0 40px; }
.chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 8px 14px;
  border-radius: 6px;
  background: var(--surface);
  color: var(--ink);
  font-size: 14px;
  font-weight: 500;
  text-decoration: none;
  box-shadow: var(--line) 0 0 0 1px, rgba(0,0,0,0.04) 0 1px 1px;
  transition: box-shadow .18s ease, transform .18s ease;
}
.chip:hover {
  box-shadow: rgba(0,0,0,0.14) 0 0 0 1px, rgba(0,0,0,0.06) 0 4px 8px;
  transform: translateY(-1px);
}
.chip svg { flex: none; color: var(--faint); }
.chip:hover svg { color: var(--accent-fg); }
.specs {
  margin: 0 0 48px;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 10px;
}
.specs > div {
  padding: 12px 16px;
  border-radius: 8px;
  background: var(--wash);
  box-shadow: var(--line) 0 0 0 1px;
}
.specs dt {
  font-family: 'Geist Mono', ui-monospace, monospace;
  font-size: 11px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--faint);
  margin-bottom: 4px;
}
.specs dd { margin: 0; font-size: 15px; }
.specs dd a { color: var(--accent-fg); text-decoration: none; }
.specs dd a:hover { text-decoration: underline; }

/* ---------- prose ---------- */
.prose h2 {
  margin: 48px 0 16px;
  font-size: 24px;
  font-weight: 600;
  letter-spacing: -0.96px;
  padding-bottom: 10px;
  box-shadow: 0 1px 0 0 var(--line);
}
.prose h3 { margin: 32px 0 12px; font-size: 18px; font-weight: 600; }
.prose p, .prose li { color: var(--muted); }
.prose ul { padding-left: 22px; }
.prose li { margin: 6px 0; }
.prose a { color: var(--accent-fg); }
.prose code {
  padding: 2px 6px;
  border-radius: 4px;
  background: var(--wash);
  box-shadow: var(--line) 0 0 0 1px;
  font-family: 'Geist Mono', ui-monospace, monospace;
  font-size: 0.9em;
}
.prose blockquote {
  margin: 24px 0;
  padding: 4px 0 4px 20px;
  border-left: 2px solid var(--line);
  color: var(--faint);
}
.prose table { border-collapse: collapse; width: 100%; margin: 24px 0; font-size: 14px; }
.prose th, .prose td { padding: 10px 12px; text-align: left; box-shadow: var(--line) 0 0 0 1px; }
.prose th { font-weight: 600; background: var(--wash); }
.prose hr { margin: 48px 0; border: 0; box-shadow: 0 1px 0 0 var(--line); }

/* ---------- footer ---------- */
.foot {
  margin-top: 96px;
  padding-top: 24px;
  box-shadow: 0 -1px 0 0 var(--line);
  font-size: 13px;
  color: var(--faint);
}

@media (max-width: 640px) {
  body { padding: 48px 18px 80px; }
  .masthead h1 { font-size: 34px; letter-spacing: -1.6px; }
  .detail h1 { font-size: 30px; letter-spacing: -1.2px; }
  .masthead { margin-bottom: 48px; }
  .topnav { gap: 16px; margin-bottom: 36px; }
  .topnav-brand { display: none; }
}
""".strip()


# --------------------------------------------------------------------------- #
# styling -- tab 2: warm paper, with night blocks for the evening
# --------------------------------------------------------------------------- #

TRIP_STYLE = """
/* Tab 2: ivory paper + terracotta; graphite night reserved for the evenings. */
body.trip {
  --ink: #241f1c;
  --muted: #6b5f57;
  --faint: #7d6f66;
  --faint-strong: #74675e;
  --line: rgba(36, 31, 28, 0.12);
  --surface: #ffffff;
  --canvas: #fbf8f3;
  --wash: #f5efe7;
  --wash-deep: #f1eae0;
  --accent-bg: #f4e7e0;
  --accent-fg: #9c4a32;
  --night: #14161a;
  --night-ink: #f4efe7;
  --night-muted: #b9afa2;
  --gold: #c9a96a;
  background: var(--canvas);
  color: var(--ink);
  font-family: 'Inter', system-ui, -apple-system, 'Segoe UI', sans-serif;
  padding: 64px 24px 110px;
}
body.trip .wrap { max-width: 880px; }
body.trip .topnav { margin-bottom: 44px; }
body.trip .back { margin-bottom: 28px; }
body.trip .foot { margin-top: 64px; }

/* ---------- hero ---------- */
.trip-hero { margin: 0 0 40px; padding-bottom: 38px; box-shadow: 0 1px 0 0 var(--line); }
.eyebrow {
  margin-bottom: 18px;
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--accent-fg);
}
.trip-hero h1 {
  margin: 0 0 18px;
  font-family: 'Cormorant Garamond', Georgia, 'Times New Roman', serif;
  font-weight: 400;
  font-size: 64px;
  line-height: 1.02;
  letter-spacing: -0.02em;
}
.trip-hero h1 em { font-style: italic; color: var(--accent-fg); }
.trip-hero .lead {
  margin: 0;
  max-width: 600px;
  font-size: 16px;
  line-height: 1.62;
  color: var(--muted);
}
.trip-facts { display: flex; flex-wrap: wrap; gap: 34px; margin-top: 30px; }
.trip-facts div { display: flex; flex-direction: column; gap: 2px; }
.trip-facts b {
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-size: 27px;
  font-weight: 400;
  line-height: 1.1;
}
.trip-facts span {
  font-size: 10px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--faint);
}

/* ---------- letter ---------- */
.trip-letter {
  margin: 0 0 40px;
  padding: 30px 34px 28px;
  border-radius: 12px;
  background: var(--surface);
  box-shadow: inset 0 0 0 1px var(--line), 0 1px 0 rgba(36, 31, 28, 0.04);
}
.trip-letter .letter-body {
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-size: 19px;
  line-height: 1.72;
  color: var(--ink);
}
.trip-letter .letter-body p { margin: 0 0 14px; }
.trip-letter .letter-body p:last-child { margin-bottom: 0; }
.trip-letter .letter-body a { color: var(--accent-fg); }
.trip-letter .sign {
  margin-top: 20px;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-style: italic;
  font-size: 18px;
  color: var(--muted);
}
.day-mood {
  margin: -4px 0 24px;
  max-width: 560px;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-style: italic;
  font-size: 20px;
  line-height: 1.45;
  color: var(--muted);
}

/* ---------- day cards ---------- */
.days-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(330px, 1fr));
  align-items: start;   /* a short card must not stretch to its tall neighbour */
  gap: 18px;
}
.day-card {
  position: relative;
  display: flex;
  flex-direction: column;
  padding: 22px 22px 18px;
  border-radius: 10px;
  background: var(--surface);
  color: inherit;
  text-decoration: none;
  box-shadow: inset 0 0 0 1px var(--line), 0 1px 0 rgba(36, 31, 28, 0.04);
  transition: box-shadow .2s ease, transform .2s ease;
}
/* full-card link sits above the card, real links sit above the link */
.day-hit { position: absolute; inset: 0; z-index: 1; border-radius: inherit; }
.day-card .steps a, .day-card .excerpt a { position: relative; z-index: 2; }
.day-hit:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 3px; }
.day-card:hover {
  box-shadow: inset 0 0 0 1px var(--line), 0 12px 26px rgba(36, 31, 28, 0.11);
  transform: translateY(-2px);
}
.day-card .num {
  margin-bottom: 10px;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-size: 12.5px;
  font-weight: 500;
  letter-spacing: 0.15em;
  text-transform: uppercase;
  color: var(--accent-fg);
}
.day-card h2 {
  margin: 0 0 8px;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-weight: 400;
  font-size: 27px;
  line-height: 1.14;
  letter-spacing: -0.01em;
}
.day-card .excerpt {
  margin: 0 0 16px;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-style: italic;
  font-size: 16px;
  line-height: 1.45;
  color: var(--muted);
}

/* ---------- photographs ---------- */
.card-photo {
  position: relative;
  margin: -22px -22px 16px;
}
.card-photo::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 72px;
  background: linear-gradient(to top, rgba(0, 0, 0, 0.62), rgba(0, 0, 0, 0.28) 45%, rgba(0, 0, 0, 0));
  pointer-events: none;
}
.day-card .card-img {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 9;
  object-fit: cover;
  border-radius: 10px 10px 0 0;
  background: var(--wash);
}
.card-credit {
  position: absolute;
  right: 12px;
  bottom: 9px;
  font-size: 10px;
  letter-spacing: 0.02em;
  color: rgba(255, 255, 255, 0.88);
  text-shadow: 0 1px 3px rgba(0, 0, 0, 0.6);
}
.card-credit a { color: inherit; }
.day-cover {
  display: block;
  width: 100%;
  aspect-ratio: 21 / 9;
  object-fit: cover;
  border-radius: 12px;
  margin: 0 0 10px;
  background: var(--wash);
}
.photo-credit {
  margin: 0 0 30px;
  font-size: 11px;
  letter-spacing: 0.02em;
  color: var(--faint);
}
.photo-credit a, .card-credit a { color: inherit; }

/* ---------- slot lists ---------- */
.steps {
  list-style: none;
  margin: auto 0 0;
  padding: 14px 0 0;
  box-shadow: 0 -1px 0 0 var(--line);
}
.steps li.row { display: flex; gap: 12px; padding: 4px 0; font-size: 13px; color: var(--muted); }
.steps time {
  flex: none;
  min-width: 54px;
  padding-top: 2px;
  font-size: 13px;
  letter-spacing: 0.02em;
  color: var(--faint);
  font-variant-numeric: tabular-nums;
}
/* a soft hint ("днём", "после обеда") is a word, not a clock: render it as one */
.steps time.soft {
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-style: italic;
  font-size: 13px;
  letter-spacing: 0;
  line-height: 1.25;
}
.steps li.evening {
  display: block;
  margin: 10px -12px -4px;
  padding: 12px 14px;
  border-radius: 9px;
  background: var(--night);
}
.steps li.evening .row { display: flex; gap: 12px; padding: 3px 0; font-size: 13px; }
.steps li.evening time { color: var(--gold); }
.steps li.evening .row span { color: var(--night-ink); }
.steps li.evening .row span a { color: var(--gold); text-decoration: none; }
.steps li.alone {
  display: block;
  margin: 10px -12px -4px;
  padding: 12px 14px;
  border-radius: 9px;
  background: var(--wash);
  box-shadow: inset 0 0 0 1px var(--line);
}
.steps li.alone .row { display: flex; gap: 12px; padding: 3px 0; font-size: 13px; }
.steps li.alone time { color: var(--faint); }
.steps li.alone .row span {
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-style: italic;
  font-size: 15px;
  color: var(--muted);
}
.steps li.alone .row span a { color: var(--accent-fg); text-decoration: none; }

/* ---------- day page ---------- */
.day-page .eyebrow { margin-bottom: 14px; }
.day-page h1 {
  margin: 0 0 14px;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-weight: 400;
  font-size: 46px;
  line-height: 1.08;
  letter-spacing: -0.02em;
}
.day-page .badges { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 28px; }
.day-page .badges .badge a { color: inherit; text-decoration: none; }
.day-page .badges .badge a:hover { text-decoration: underline; }
.timeline { list-style: none; margin: 0 0 40px; padding: 0; }
.timeline li {
  display: flex;
  gap: 18px;
  padding: 15px 0;
  box-shadow: 0 1px 0 0 var(--line);
}
.timeline time {
  flex: none;
  width: 96px;
  padding-top: 2px;
  text-align: right;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-size: 17px;
  color: var(--faint);
  font-variant-numeric: tabular-nums;
}
.timeline time.exact { white-space: nowrap; }
/* a soft hint ("днём", "к вечеру") is a word, not a clock: right-aligned axis,
   slightly larger and darker than a caption so it reads as a scale */
.timeline time.soft {
  width: 96px;
  font-style: italic;
  font-size: 15.5px;
  line-height: 1.3;
  color: var(--faint-strong);
  white-space: normal;
}
.evening-block time.soft,
.alone-block time.soft {
  width: 96px;
  font-style: italic;
  font-size: 15.5px;
  line-height: 1.3;
  white-space: normal;
}
.evening-block time.exact,
.alone-block time.exact { white-space: nowrap; }
.timeline .what { font-size: 15.5px; line-height: 1.55; }
.timeline .what a { color: var(--accent-fg); text-decoration: none; }
.timeline .what a:hover { text-decoration: underline; }

.evening-block {
  margin: 0 0 40px;
  padding: 20px 24px 22px;
  border-radius: 12px;
  background: var(--night);
  color: var(--night-muted);
}
.evening-block h2 {
  margin: 0 0 12px;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-weight: 500;
  font-size: 13px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--gold);
}
.evening-block .row { display: flex; gap: 18px; padding: 7px 0; }
.evening-block time {
  flex: none;
  width: 96px;
  text-align: right;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-size: 17px;
  color: var(--gold);
  font-variant-numeric: tabular-nums;
}
.evening-block .row span { font-size: 15.5px; line-height: 1.5; color: var(--night-ink); }
.evening-block .row span a { color: var(--gold); text-decoration: none; }
.evening-block .row span a:hover { text-decoration: underline; }

.alone-block {
  margin: 0 0 40px;
  padding: 20px 24px 22px;
  border-radius: 12px;
  background: var(--wash-deep);
  box-shadow: inset 0 0 0 1px var(--line);
  color: var(--muted);
}
.alone-block h2 {
  margin: 0 0 12px;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-weight: 500;
  font-size: 13px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--faint-strong);
}
.alone-block .row { display: flex; gap: 18px; padding: 7px 0; }
.alone-block time {
  flex: none;
  width: 96px;
  text-align: right;
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-size: 17px;
  color: var(--faint-strong);
  font-variant-numeric: tabular-nums;
}
.alone-block .row span {
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-style: italic;
  font-size: 18px;
  line-height: 1.5;
  color: var(--muted);
}
.alone-block .row span a { color: var(--accent-fg); text-decoration: none; }

.day-page .specs { margin-bottom: 40px; }
.day-page .specs > div { background: var(--surface); }
.day-page .prose { margin-bottom: 8px; }
.day-page .prose h2 {
  font-family: 'Cormorant Garamond', Georgia, serif;
  font-weight: 500;
  font-size: 26px;
  letter-spacing: -0.01em;
}
.day-nav {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  margin-top: 44px;
  padding-top: 20px;
  box-shadow: 0 -1px 0 0 var(--line);
  font-size: 14px;
}
.day-nav a { color: var(--faint); text-decoration: none; }
.day-nav a:hover { color: var(--ink); }
.day-nav .next { margin-left: auto; text-align: right; }

@media (max-width: 640px) {
  body.trip { padding: 40px 18px 80px; }
  .trip-hero h1 { font-size: 40px; }
  .day-page h1 { font-size: 32px; }
  .timeline time, .evening-block time, .alone-block time { width: 84px; font-size: 15px; }
  .timeline time.soft, .evening-block time.soft, .alone-block time.soft { width: 84px; font-size: 14px; }
  .timeline li, .evening-block .row, .alone-block .row { gap: 12px; }
}

/* ---- closing page: «Как это было» -------------------------------------- */
.after-hero { max-width: 720px; margin: 0 auto 34px; text-align: center; }
.after-hero .eyebrow {
  font-family: "Inter", sans-serif; font-size: 12px; letter-spacing: .16em;
  text-transform: uppercase; color: var(--faint-strong); margin-bottom: 14px;
}
.after-hero h1 {
  font-family: "Cormorant Garamond", Georgia, serif; font-weight: 400;
  font-size: 54px; line-height: 1.05; margin: 0 0 16px; color: var(--ink);
}
.after-hero .lead {
  font-family: "Cormorant Garamond", Georgia, serif; font-style: italic;
  font-size: 21px; line-height: 1.5; color: var(--faint-strong); margin: 0;
}
.after-page {
  max-width: 720px; margin: 0 auto; padding: 34px 40px 40px;
  background: var(--paper); box-shadow: 0 1px 0 0 var(--line), 0 0 0 1px var(--line);
}
.after-page h2 {
  font-family: "Cormorant Garamond", Georgia, serif; font-weight: 500;
  font-size: 27px; line-height: 1.2; margin: 34px 0 10px; color: var(--ink);
}
.after-page h2:first-child { margin-top: 0; }
.after-page p {
  font-family: "Lora", Georgia, "Times New Roman", serif;
  font-size: 17px; line-height: 1.66; color: var(--ink-soft); margin: 0 0 14px;
}
.after-page blockquote {
  margin: 0 0 18px; padding: 2px 0 2px 18px; box-shadow: inset 2px 0 0 0 var(--accent);
  font-family: "Cormorant Garamond", Georgia, serif; font-style: italic;
  font-size: 21px; line-height: 1.5; color: var(--ink);
}
.after-page ul { margin: 0 0 14px; padding-left: 20px; }
.after-page li { font-size: 17px; line-height: 1.7; color: var(--ink-soft); margin-bottom: 6px; }
.after-photo {
  display: block; width: 100%; height: auto; margin: 22px 0;
  box-shadow: 0 0 0 1px var(--line);
}
.after-page .sign {
  font-family: "Cormorant Garamond", Georgia, serif; font-style: italic;
  font-size: 22px; color: var(--faint-strong); margin-top: 26px; text-align: right;
}
.after-link {
  display: block; max-width: 720px; margin: 44px auto 0; padding: 22px 26px;
  text-decoration: none; color: inherit; background: var(--wash-deep, #f1eae0);
  box-shadow: 0 0 0 1px var(--line);
}
.after-link:hover { box-shadow: 0 0 0 1px var(--accent); }
.after-link .after-kicker {
  display: block; font-family: "Inter", sans-serif; font-size: 11px;
  letter-spacing: .16em; text-transform: uppercase; color: var(--faint-strong);
  margin-bottom: 6px;
}
.after-link .after-title {
  display: block; font-family: "Cormorant Garamond", Georgia, serif;
  font-size: 26px; line-height: 1.2; color: var(--ink); margin-bottom: 4px;
}
.after-link .after-hint {
  display: block; font-family: "Cormorant Garamond", Georgia, serif;
  font-style: italic; font-size: 17px; color: var(--faint-strong);
}
/* ---- closing page: sections, figures and the three layout variants ------ */
.after-day { margin: 46px 0 0; }
.after-part { margin: 34px 0 0; }
.day-head { margin: 0 0 16px; }
.day-head h2 { margin: 0; }
.day-kicker {
  display: block; font-family: "Inter", sans-serif; font-size: 11px; letter-spacing: .16em;
  text-transform: uppercase; color: var(--accent-fg); margin-bottom: 7px;
}
.after-figure { margin: 18px 0; }
.after-figure .after-photo { margin: 0; }
.after-figure figcaption {
  margin-top: 7px; font-family: "Cormorant Garamond", Georgia, serif; font-style: italic;
  font-size: 16px; line-height: 1.42; color: var(--muted);
}
.fig-row { display: grid; gap: 12px; margin: 18px 0; align-items: start; }
.fig-row .after-figure { margin: 0; }
.fig-row[data-n="2"] { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.fig-row[data-n="3"] { grid-template-columns: repeat(3, minmax(0, 1fr)); }

/* Журнал: крупный заголовок дня, первый кадр во всю ширину, россыпь полосами */
.after-page.v-journal { max-width: 760px; }
.v-journal .after-day { border-top: 1px solid var(--line); padding-top: 28px; }
.v-journal .day-head h2 { font-size: 40px; }
.v-journal .after-day > .after-figure { margin: 24px 0; }
.v-journal .fig-row[data-n="3"] { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.v-journal .fig-row .after-photo { aspect-ratio: 3 / 2; object-fit: cover; }

/* Открытка: каждый день — карточка, кадры — сеткой миниатюр */
.after-page.v-card { max-width: 880px; background: transparent; box-shadow: none; padding: 0 8px; }
.v-card .after-day, .v-card .after-part {
  background: var(--surface); border-radius: 18px; padding: 26px 28px 22px;
  box-shadow: 0 0 0 1px var(--line), 0 18px 36px -28px rgba(36, 31, 28, .45);
}
.v-card .day-head h2 { font-size: 30px; }
.v-card .fig-row { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.v-card .fig-row .after-photo { aspect-ratio: 1 / 1; object-fit: cover; }
.v-card .fig-row figcaption { font-size: 14px; }
.v-card .after-day > .after-figure .after-photo { aspect-ratio: 4 / 3; object-fit: cover; }

/* Альбом: кадры главные — во всю ширину, текст набором под ними */
.after-page.v-album { max-width: 900px; padding: 30px 32px 42px; }
.v-album p { max-width: 640px; margin-left: auto; margin-right: auto; }
.v-album .after-day .day-head { text-align: center; max-width: 640px; margin: 0 auto 14px; }
.v-album .after-day .day-head h2 { font-size: 34px; }
.v-album .after-day > .after-figure, .v-album .after-day > .fig-row {
  margin-left: -32px; margin-right: -32px;
}
.v-album .fig-row { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; }
.v-album .fig-row .after-photo { aspect-ratio: 3 / 2; object-fit: cover; }
.v-album .after-poem { background: var(--wash-deep); margin: 44px -32px 0; padding: 44px 32px; }
.v-album .after-poem p { text-align: left; }
.v-album .after-figure figcaption { max-width: 640px; margin-left: auto; margin-right: auto; }

/* ---- photo zoom + lightbox ------------------------------------------- */
.photo-link {
  display: block; overflow: hidden; cursor: zoom-in;
  background: var(--wash); -webkit-tap-highlight-color: transparent;
}
.photo-link .after-photo { transition: transform .35s ease; transform-origin: center; }
.photo-link:hover .after-photo,
.photo-link:focus-visible .after-photo { transform: scale(1.06); }
.photo-link:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: 2px; }
body.no-scroll { overflow: hidden; }
.lightbox {
  position: fixed; inset: 0; z-index: 1000; display: none;
  align-items: center; justify-content: center; padding: 24px;
}
.lightbox.open { display: flex; }
.lightbox-backdrop {
  position: absolute; inset: 0; background: rgba(16, 13, 11, .94);
  -webkit-backdrop-filter: blur(3px); backdrop-filter: blur(3px);
}
.lightbox-figure {
  position: relative; z-index: 1; margin: 0; display: flex; flex-direction: column;
  align-items: center; max-width: 94vw; max-height: 90vh;
}
.lightbox-figure img {
  display: block; width: auto; height: auto; max-width: 90vw; max-height: 78vh;
  object-fit: contain; box-shadow: 0 24px 70px rgba(0, 0, 0, .45);
}
.lightbox-caption {
  margin-top: 14px; max-width: 68ch; text-align: center;
  font-family: "Cormorant Garamond", Georgia, serif; font-style: italic;
  font-size: 18px; line-height: 1.4; color: #f4efe7;
}
.lightbox-caption:empty { display: none; }
.lightbox-close, .lightbox-nav {
  position: fixed; z-index: 2; display: flex; align-items: center; justify-content: center;
  width: 44px; height: 44px; padding: 0; border: 0; border-radius: 50%;
  background: rgba(255, 255, 255, .1); color: #fff; cursor: pointer;
  font: 300 28px/1 "Inter", system-ui, sans-serif;
  transition: background .2s ease;
}
.lightbox-close:hover, .lightbox-nav:hover { background: rgba(255, 255, 255, .24); }
.lightbox-close { top: 18px; right: 18px; }
.lightbox-prev { left: 18px; top: 50%; transform: translateY(-50%); }
.lightbox-next { right: 18px; top: 50%; transform: translateY(-50%); }
.lightbox-count {
  position: fixed; z-index: 2; left: 50%; bottom: 18px; transform: translateX(-50%);
  font-family: "Inter", sans-serif; font-size: 12px; letter-spacing: .12em;
  color: rgba(255, 255, 255, .65);
}
@media (max-width: 640px) {
  .lightbox { padding: 12px; }
  .lightbox-figure img { max-height: 72vh; }
  .lightbox-caption { font-size: 15px; }
  .lightbox-close { top: 10px; right: 10px; }
  .lightbox-prev { left: 8px; }
  .lightbox-next { right: 8px; }
}
@media print {
  .photo-link { display: block; overflow: visible; background: none; }
  .photo-link .after-photo { transform: none !important; }
  .lightbox, .no-scroll { display: none !important; }
}

@media (max-width: 640px) {
  .after-hero h1 { font-size: 38px; }
  .after-page { padding: 24px 20px 28px; }
  .v-journal .day-head h2 { font-size: 32px; }
  .v-journal .fig-row[data-n="3"], .v-journal .fig-row[data-n="2"] {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .fig-row { gap: 8px; }
  .after-page.v-card { padding: 0 2px; }
  .v-card .after-day, .v-card .after-part { padding: 18px 16px 14px; border-radius: 14px; }
  .v-card .fig-row { gap: 5px; }
  .v-card .fig-row figcaption { font-size: 12px; }
  .after-page.v-album { padding: 20px 16px 28px; }
  .v-album .after-day > .after-figure, .v-album .after-day > .fig-row {
    margin-left: -16px; margin-right: -16px;
  }
  .v-album .after-poem { margin: 32px -16px 0; padding: 28px 18px; }
  .v-album .fig-row { gap: 4px; grid-template-columns: 1fr; }
  .after-figure figcaption { font-size: 15px; }
  .after-page p { font-size: 16px; line-height: 1.62; }
  .v-album .after-figure figcaption { padding: 0 16px; }
}

/* ---------------------------------------------------------------------------
   Глава «Как это было»: редакционная раскладка. Один блок — «Её рассказ» и
   «Её итог», дальше отдельная карточка на каждый день, финал отдельно.
   Кадры ограничены по высоте (не вылезают за экран) и при наведении
   выезжают за рамку-паспарту, а не обрезаются внутри неё.
   Только экран: PDF печатает свой CSS из export_pdf.py.
   --------------------------------------------------------------------------- */
@media screen {
  .after-page.v-album {
    max-width: 980px; padding: 0; background: transparent; box-shadow: none;
  }
  .after-page.v-album > .after-voice-block,
  .after-page.v-album > .after-closing-block,
  .after-page.v-album > .after-day,
  .after-page.v-album > .after-gallery {
    background: var(--surface);
    border-radius: 22px;
    padding: 34px 40px 38px;
    margin: 0 0 26px;
    box-shadow: 0 0 0 1px var(--line), 0 22px 44px -36px rgba(36, 31, 28, .55);
  }
  .after-voice-block > .after-part,
  .after-closing-block > .after-part { margin: 0; padding: 0; }
  .after-voice-block > .after-part + .after-part {
    margin-top: 22px; padding-top: 22px; border-top: 1px solid var(--line);
  }
  .after-voice-block > .after-part h2 { margin-top: 0; }
  .v-album .after-closing-block > .after-summary { margin: 0 0 24px; padding: 0; }
  .v-album .after-closing-block > .after-poem {
    margin: 0; padding: 30px 32px; border-radius: 16px; background: var(--wash-deep);
  }

  /* День: заголовок слева, текст — короткой строкой, кадры — по центру. */
  .v-album .after-day { display: flow-root; }
  .v-album .after-day .day-head {
    text-align: left; max-width: none; margin: 0 0 18px;
    padding-bottom: 16px; border-bottom: 1px solid var(--line);
  }
  .v-album .after-day .day-head h2 { font-size: 32px; }
  .v-album .after-day p,
  .after-voice-block p,
  .after-voice-block blockquote,
  .after-closing-block p,
  .after-page.v-album > .after-gallery p,
  .after-page.v-album > .after-gallery ul {
    max-width: 66ch; margin-left: 0; margin-right: auto;
  }

  /* Кадры: полный кадр, высота ограничена вьюпортом. */
  .v-album .after-photo {
    display: block; width: auto; max-width: 100%; height: auto;
    aspect-ratio: auto; object-fit: contain; margin: 0 auto; border-radius: 8px;
  }
  .v-album .after-day > .after-figure {
    float: right; width: min(320px, 38%);
    margin: 4px 0 18px 28px; text-align: center;
  }
  .v-album .after-day > .after-figure .after-photo { max-height: 64vh; }
  .v-album .fig-row {
    display: flex; flex-wrap: wrap; justify-content: center; align-items: flex-start;
    gap: 14px; margin: 26px 0 18px; clear: both;
  }
  .v-album .fig-row .after-figure { margin: 0; flex: 0 1 calc(50% - 7px); max-width: calc(50% - 7px); }
  .v-album .fig-row[data-n="3"] .after-figure {
    flex-basis: calc(33.333% - 10px); max-width: calc(33.333% - 10px);
  }
  .v-album .fig-row .after-photo { max-height: 56vh; }
  .after-page.v-album .after-figure figcaption {
    max-width: 48ch; margin: 10px auto 0; padding: 0; font-size: 15px; line-height: 1.35;
  }

  /* Рамка-паспарту остаётся, фото выдвигается из неё при наведении. */
  .v-album .after-figure { position: relative; z-index: 1; }
  .v-album .after-figure:hover, .v-album .after-figure:focus-within { z-index: 8; }
  .v-album .photo-link {
    display: inline-block; overflow: visible; padding: 8px; background: var(--surface);
    border: 1px solid var(--line); border-radius: 12px; cursor: zoom-in; max-width: 100%;
    box-shadow: 0 10px 24px -20px rgba(36, 31, 28, .55);
    transition: border-color .25s ease, box-shadow .25s ease;
  }
  .v-album .photo-link:hover, .v-album .photo-link:focus-visible {
    border-color: rgba(156, 74, 50, .4); z-index: 9;
    box-shadow: 0 16px 30px -22px rgba(36, 31, 28, .6);
  }
  .v-album .photo-link .after-photo {
    position: relative; z-index: 1; transform-origin: center;
    transition: transform .32s cubic-bezier(.2, .7, .2, 1), box-shadow .32s ease;
  }
  .v-album .photo-link:hover .after-photo,
  .v-album .photo-link:focus-visible .after-photo {
    transform: scale(1.12) translateY(-6px); z-index: 3;
    box-shadow: 0 30px 58px -22px rgba(36, 31, 28, .7);
  }
  .after-page.v-album .sign { margin-top: 10px; padding-right: 8px; }
}

@media screen and (max-width: 760px) {
  .after-page.v-album > .after-voice-block,
  .after-page.v-album > .after-closing-block,
  .after-page.v-album > .after-day,
  .after-page.v-album > .after-gallery {
    padding: 22px 20px 24px; border-radius: 18px; margin-bottom: 18px;
  }
  .v-album .after-closing-block > .after-poem { margin: 0; padding: 22px 18px; }
  .v-album .after-day .day-head { text-align: left; }
  .v-album .after-day .day-head h2 { font-size: 28px; }
  .v-album .after-day > .after-figure {
    float: none; width: auto; max-width: 100%; margin: 20px auto 8px;
  }
  .v-album .after-day > .after-figure .after-photo { max-height: 60vh; }
  .v-album .after-day > .fig-row { margin: 20px 0 12px; }
  .v-album .fig-row { gap: 10px; }
  .v-album .fig-row[data-n="3"] .after-figure,
  .v-album .fig-row .after-figure { flex: 1 1 100%; max-width: 100%; }
  .v-album .fig-row .after-photo { max-height: 58vh; }
  .v-album .after-day p, .after-voice-block p, .after-voice-block blockquote,
  .after-closing-block p { max-width: none; }
  .v-album .photo-link { padding: 6px; }
  .after-page.v-album .after-figure figcaption { font-size: 15px; }
}
"""


# --------------------------------------------------------------------------- #
# document shell
# --------------------------------------------------------------------------- #

FONTS_GEIST = (
    '<link href="https://fonts.googleapis.com/css2?'
    'family=Geist:wght@300;400;500;600&family=Geist+Mono:wght@400;500'
    '&display=swap" rel="stylesheet">'
)

FONTS_TRIP = (
    '<link href="https://fonts.googleapis.com/css2?'
    'family=Cormorant+Garamond:ital,wght@0,300;0,400;0,500;1,400'
    '&family=Inter:wght@300;400;500;600'
    '&family=Lora:ital,wght@0,400;0,500;1,400&display=swap" rel="stylesheet">'
)

# Поездка снята с публикации 25.11.2026: материалы уехали в архив хранилища,
# страницы не собираются, вкладка в меню не показывается. Вернуть — поставить True.
TRIP_PRESENT = True

NAV_ITEMS = (
    ("index.html", "Классные места", "places"),
)
if TRIP_PRESENT:
    NAV_ITEMS = NAV_ITEMS + (("lenochka.html", "Леночка приезжает", "trip"),)

# Closing page «Как это было»: the note is parked (no #public) until the guest
# sends her words and photos, so the build neither renders it nor links to it.
AFTER_NOTE = VAULT_TRIP / "Как-это-было" / "Как это было.md"
AFTER_HREF = "kak-eto-bylo.html"
AFTER_LABEL = "Как это было"
AFTER_PRESENT = False

# Печатные копии уходят в хранилище Obsidian (папка PDF проекта поездки), а не
# в сайт: ссылки на них не нужны, файл должен остаться, когда сайт погасят.


def nav_html(depth: int, active: str) -> str:
    """Two-tab navigation shared by both sections."""
    prefix = "../" * depth
    items = list(NAV_ITEMS)
    if AFTER_PRESENT:
        items.append((AFTER_HREF, AFTER_LABEL, "after"))
    links = []
    for href, label, key in items:
        cls = "topnav-link active" if key == active else "topnav-link"
        links.append('<a class="' + cls + '" href="' + prefix + href + '">' + label + "</a>")
    return (
        '<nav class="topnav">'
        '<a class="topnav-brand" href="' + prefix + 'index.html">Sightseeing</a>'
        + "".join(links) +
        "</nav>"
    )


def page(title: str, body: str, depth: int = 0, active: str = "places",
         css=("style.css",), fonts: str = FONTS_GEIST, body_class: str = "") -> str:
    """Wrap content in the shared document shell (nav + section styling)."""
    prefix = "../" * depth
    styles = "".join(
        '<link rel="stylesheet" href="' + prefix + "assets/" + name + '">'
        for name in css
    )
    cls = ' class="' + body_class + '"' if body_class else ""
    return (
        "<!DOCTYPE html>\n"
        '<html lang="ru">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>" + html.escape(title) + "</title>\n"
        '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
        + fonts + "\n"
        + styles + "\n"
        "</head>\n<body" + cls + ">\n<div class=\"wrap\">\n"
        + nav_html(depth, active) + "\n"
        + body +
        "\n</div>\n</body>\n</html>\n"
    )


ICON_MAP = (
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/>'
    '<circle cx="12" cy="10" r="3"/></svg>'
)

ICON_LINK = (
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>'
    '<polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>'
)

ICON_TICKET = (
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round"><path d="M3 9V7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v2a3 3 0 0 0 0 6v2'
    'a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-2a3 3 0 0 0 0-6z"/>'
    '<line x1="13" y1="5" x2="13" y2="19"/></svg>'
)

CHIP_FIELDS = (
    ("site", "Сайт", ICON_LINK),
    ("maps", "Карта", ICON_MAP),
    ("tickets", "Билеты", ICON_TICKET),
)


def link_chips(meta) -> str:
    """Masked, clickable link pills -- never a raw URL on the page."""
    links = meta.get("links") or {}
    if not isinstance(links, dict):
        return ""
    chips = []
    for key, label, icon in CHIP_FIELDS:
        value = clean(links.get(key))
        if not value:
            continue
        chips.append(
            '<a class="chip" href="' + value + '" target="_blank" rel="noopener">'
            + icon + "<span>" + label + "</span></a>"
        )
    if not chips:
        return ""
    return '<div class="actions">' + "".join(chips) + "</div>"


def spec_rows(meta, fields) -> str:
    """Objective facts, as a flat grid of cards.

    Unknown values are omitted rather than shown as a placeholder -- an empty
    cell carries no information and only makes the page look unfinished.
    """
    cells = []
    for label, key in fields:
        value = clean(meta.get(key))
        if value is None:
            continue
        cells.append("<div><dt>" + label + "</dt><dd>" + value + "</dd></div>")
    if not cells:
        return ""
    return '<dl class="specs">' + "".join(cells) + "</dl>"


# --------------------------------------------------------------------------- #
# tab 1 -- places
# --------------------------------------------------------------------------- #

FACT_FIELDS = (
    ("Локация", "location"),
    ("Перелёт", "flight_cost"),
    ("Сезон", "best_season"),
    ("Стоимость", "estimated_cost"),
)


def card_html(place) -> str:
    meta = place["meta"]
    title = clean(meta.get("title")) or html.escape(place["stem"])
    category = clean(meta.get("category"))
    location = clean(meta.get("location"))
    priority = clean(meta.get("priority"))
    season = clean(meta.get("best_season"))
    text = excerpt(place["body"])

    bits = []
    if location:
        bits.append("<span>" + location + "</span>")
    if season:
        bits.append("<span>" + season + "</span>")
    if priority:
        cls = PRIORITY_CLASS.get(str(meta.get("priority", "")).lower(), "")
        bits.append('<span class="' + cls + '">' + priority + "</span>")

    badge = ('<span class="badge">' + category + "</span>") if category else ""
    para = ('<p class="excerpt">' + text + "</p>") if text else '<p class="excerpt"></p>'

    return (
        '<a class="card" href="places/' + place["slug"] + '.html">'
        '<div class="card-top"><h2>' + title + "</h2>" + badge + "</div>"
        + para +
        '<div class="meta">' + "".join(bits) + "</div>"
        "</a>"
    )


def detail_page(place) -> str:
    meta = place["meta"]
    title = clean(meta.get("title")) or html.escape(place["stem"])
    category = clean(meta.get("category"))
    priority = clean(meta.get("priority"))

    badges = ""
    status = clean(meta.get("status"))
    if status:
        badges += '<span class="badge badge-quiet">' + status + "</span>"
    if category:
        badges += '<span class="badge">' + category + "</span>"
    if priority:
        badges += '<span class="badge badge-quiet">' + priority + "</span>"

    body = (
        '<a class="back" href="../index.html">\u2190 Все места</a>'
        '<article class="detail">'
        "<h1>" + title + "</h1>"
        '<div class="badges">' + badges + "</div>"
        + link_chips(meta)
        + spec_rows(meta, FACT_FIELDS) +
        '<div class="prose">' + to_html(place["body"]) + "</div>"
        "</article>"
    )
    return page(title + " \u2014 Классные места", body, depth=1, active="places")


# --------------------------------------------------------------------------- #
# tab 2 -- the trip
# --------------------------------------------------------------------------- #

TRIP_FACT_FIELDS = (
    ("Во сколько", "time"),
    ("Адрес", "address"),
    ("Стоимость", "cost"),
    ("Бронь", "booking"),
)

TRIP_LEAD = (
    "Восемь дней, из которых выкинуто всё лишнее — переезды, суета и вопросы "
    "«а что дальше». Остаются город, три вечера и двадцать лет дружбы, "
    "которым ничего не нужно доказывать."
)


def section_span(body: str, heading: str):
    """Line range [start, end) of a '## Heading' section, or None."""
    lines = body.splitlines()
    target = heading.strip().lower()
    start = None
    for i, line in enumerate(lines):
        if line.strip().lower() == target:
            start = i
            break
    if start is None:
        return None
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("## "):
            end = i
            break
    return start, end


def strip_section(body: str, heading: str) -> str:
    """Remove a heading and everything under it up to the next '## ' heading."""
    span = section_span(body, heading)
    if span is None:
        return body
    lines = body.splitlines()
    start, end = span
    return "\n".join(lines[:start] + lines[end:]).strip() + "\n"


def strip_table_section(body: str, heading: str) -> str:
    """Remove a '## Heading' plus the table under it, and nothing else.

    Cutting to the next '## ' heading would swallow whatever follows the table
    (a callout, a paragraph) -- and that content is day text, not schedule.
    """
    span = section_span(body, heading)
    if span is None:
        return body
    lines = body.splitlines()
    start, end = span
    i = start + 1
    table_end = start + 1
    while i < end:
        line = lines[i].strip()
        if line.startswith("|"):
            table_end = i + 1
            i += 1
            continue
        if not line:
            j = i + 1
            while j < end and not lines[j].strip():
                j += 1
            if j < end and lines[j].strip().startswith("|"):
                table_end = j
                i = j
                continue
            break
        break
    cut_from, cut_to = start, table_end
    while cut_to < end and not lines[cut_to].strip():
        cut_to += 1
    while cut_from > 0 and not lines[cut_from - 1].strip():
        cut_from -= 1
    return "\n".join(lines[:cut_from] + lines[cut_to:])


def strip_list_section(body: str, heading: str) -> str:
    """Remove a '## Heading' and the list right under it."""
    span = section_span(body, heading)
    if span is None:
        return body
    lines = body.splitlines()
    start, end = span
    i = start + 1
    while i < end and (not lines[i].strip() or lines[i].lstrip().startswith(("-", "*"))):
        i += 1
    cut_from, cut_to = start, i
    while cut_to < end and not lines[cut_to].strip():
        cut_to += 1
    while cut_from > 0 and not lines[cut_from - 1].strip():
        cut_from -= 1
    return "\n".join(lines[:cut_from] + lines[cut_to:])


def _table_rows(body: str, heading: str, label: str):
    """Parse one markdown table under `heading`, strictly.

    Returns a list of (cells, line_number) for data rows. Anything that is not
    a well-formed table row is a hard error: silently skipping a row would drop
    a plan item from the site.
    """
    span = section_span(body, heading)
    if span is None:
        raise NoteError(
            "нет раздела '" + heading + "' in " + label
            + " -- расписание дня живёт в теле заметки таблицей"
        )
    lines = body.splitlines()
    start, end = span
    data = []
    header = None
    separator = False
    for i in range(start + 1, end):
        raw_line = lines[i]
        line = raw_line.strip()
        if not line:
            continue
        if not line.startswith("|"):
            # a table ends at the first non-table line; only content *before*
            # the table is an error
            if header is not None and separator:
                break
            raise NoteError(
                label + ":" + str(i + 1) + ": внутри '" + heading
                + "' может быть только таблица, а тут: " + line[:60]
            )
        cells = [c.strip() for c in line.strip("|").split("|")]
        if header is None:
            header = cells
            continue
        if not separator:
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                raise NoteError(
                    label + ":" + str(i + 1)
                    + ": после шапки таблицы нужна строка-разделитель вида | --- | --- | --- |"
                )
            separator = True
            continue
        data.append((cells, i + 1))
    if header is None or not separator:
        raise NoteError(label + ": таблица в '" + heading + "' пустая или без строки-разделителя")
    return header, data


def parse_schedule(body: str, label: str):
    """Day schedule table -> slots. Strict: a bad row aborts the build."""
    header, data = _table_rows(body, SCHEDULE_HEADING, label)
    if len(header) != 3:
        raise NoteError(
            label + ": в шапке таблицы ожидаются три колонки "
            + " | ".join(SCHEDULE_COLUMNS) + ", а найдено " + str(len(header))
        )
    if [c.lower() for c in header] != [c.lower() for c in SCHEDULE_COLUMNS]:
        raise NoteError(
            label + ": шапка расписания должна быть '| "
            + " | ".join(SCHEDULE_COLUMNS) + " |', а тут: | " + " | ".join(header) + " |"
        )
    if not data:
        raise NoteError(label + ": в расписании нет ни одной строки")
    slots = []
    for cells, lineno in data:
        if len(cells) != 3:
            raise NoteError(
                label + ":" + str(lineno) + ": в строке расписания должно быть три ячейки "
                "(Время | Что | Тип), а их " + str(len(cells))
                + ". Символ '|' внутри текста недопустим"
            )
        when, what, period = cells
        if not what:
            raise NoteError(label + ":" + str(lineno) + ": пустая колонка 'Что'")
        if not when:
            raise NoteError(label + ":" + str(lineno) + ": пустая колонка 'Время'")
        key = period.lower()
        if key not in PERIOD_MAP:
            raise NoteError(
                label + ":" + str(lineno) + ": незнакомый тип '" + period
                + "'. Допустимо: день, вечер, без меня (или пусто)"
            )
        slots.append({
            "time": when,
            "what": what,
            "period": PERIOD_MAP[key],
            "exact": bool(EXACT_TIME_RE.match(when)),
        })
    return slots


def parse_body_links(body: str, label: str):
    """'## Ссылки' list -> {site|maps|tickets: url}, so links live in the body."""
    span = section_span(body, LINKS_HEADING)
    if span is None:
        return {}
    lines = body.splitlines()
    start, end = span
    links = {}
    for i in range(start + 1, end):
        line = lines[i].strip()
        if not line:
            continue
        match = re.match(r"^[-*]\s+\[([^\]]+)\]\(([^)\s]+)\)\s*$", line)
        if not match:
            raise NoteError(
                label + ":" + str(i + 1) + ": в '" + LINKS_HEADING
                + "' ожидается строка вида '- [Сайт](https://…)', а тут: " + line[:60]
            )
        label_text, url = match.group(1).strip(), match.group(2).strip()
        key = CHIP_LABELS.get(label_text.lower())
        if key is None:
            raise NoteError(
                label + ":" + str(i + 1) + ": подпись ссылки '" + label_text
                + "' не распознана. Допустимо: Сайт, Карта, Билеты"
            )
        if not url.startswith(("http://", "https://")):
            raise NoteError(label + ":" + str(i + 1) + ": ссылка должна начинаться с http(s): " + url[:60])
        if key in links:
            raise NoteError(label + ":" + str(i + 1) + ": ссылка '" + label_text + "' повторяется")
        links[key] = url
    return links


def group_slots(slots):
    """Split a timeline into day part, our evenings, and evenings without me."""
    day = [s for s in slots if s["period"] == "day"]
    evening = [s for s in slots if s["period"] == "evening"]
    alone = [s for s in slots if s["period"] == "alone"]
    return day, evening, alone


def _time_tag(when: str, exact: bool) -> str:
    return '<time class="' + ("exact" if exact else "soft") + '">' + when + "</time>"


def slot_row(slot, tag_name: str = "li", cls: str = "") -> str:
    when = clean(slot["time"]) or "&nbsp;"
    attr = ' class="' + cls + '"' if cls else ""
    return (
        "<" + tag_name + attr + ">" + _time_tag(when, slot.get("exact", True))
        + '<span class="what">' + linkify(slot["what"]) + "</span></" + tag_name + ">"
    )


def evening_row(slot) -> str:
    when = clean(slot["time"]) or "&nbsp;"
    return (
        '<div class="row">' + _time_tag(when, slot.get("exact", True))
        + '<span class="what">' + linkify(slot["what"]) + "</span></div>"
    )


def day_label(day) -> str:
    return (
        "День " + "%02d" % day["num"] + " \u00b7 "
        + day["weekday"].lower() + ", " + ru_date(day["date"])
    )


def day_card(day) -> str:
    text = (clean(day["meta"].get("mood")) or clean(day["meta"].get("lead"))
            or excerpt(day["body"], 120))
    para = ('<p class="excerpt">' + text + "</p>") if text else ""
    day_slots, evening, alone = group_slots(day["slots"])

    # The card is a div with a full-size overlay anchor: a real <a> wrapping the
    # whole card would make the inner wiki-links nested anchors, which the HTML
    # parser "fixes" by cloning the card anchor (the page then renders garbage).
    steps = "".join(slot_row(s, "li", "row") for s in day_slots)
    if evening:
        steps += '<li class="evening">' + "".join(evening_row(s) for s in evening) + "</li>"
    if alone:
        steps += '<li class="alone">' + "".join(evening_row(s) for s in alone) + "</li>"

    image = prepare_image(day["meta"].get("image"), day["stem"])
    photo = ""
    if image:
        photo = ('<div class="card-photo"><img class="card-img" src="' + image_src(image)
                 + '" alt="" decoding="async">'
                 + credit_html(day["meta"], "card-credit") + "</div>")

    return (
        '<div class="day-card">'
        '<a class="day-hit" href="' + LINK_PREFIX + day["slug"] + '.html"'
        ' aria-label="' + html.escape(day_label(day)) + '"></a>'
        + photo +
        '<div class="num">' + day_label(day) + "</div>"
        "<h2>" + (clean(day["meta"].get("title")) or html.escape(day["stem"])) + "</h2>"
        + para +
        '<ul class="steps">' + steps + "</ul>"
        "</div>"
    )


def trip_hero(days, venues, lead: str = "") -> str:
    first, last = days[0]["date"], days[-1]["date"]
    if (first.year, first.month) == (last.year, last.month):
        span = ru_date(first) + " \u2014 " + ru_date(last) + " " + str(last.year)
    else:
        span = (ru_date(first) + " " + str(first.year) + " \u2014 "
                + ru_date(last) + " " + str(last.year))

    events = [v for v in venues if raw(v["meta"].get("category")).lower() in EVENT_CATEGORIES]
    hotels = [v for v in venues if raw(v["meta"].get("category")).lower() in HOTEL_CATEGORIES]

    facts = (
        "<div><b>" + str(len(days)) + "</b><span>"
        + plural_word(len(days), "день вместе", "дня вместе", "дней вместе") + "</span></div>"
        "<div><b>" + str(len(events)) + "</b><span>"
        + plural_word(len(events), "вечер в городе", "вечера в городе", "вечеров в городе")
        + "</span></div>"
        "<div><b>" + str(len(hotels)) + "</b><span>"
        + plural_word(len(hotels), "адрес в Москве", "адреса в Москве", "адресов в Москве")
        + "</span></div>"
    )

    text = lead or TRIP_LEAD
    return (
        '<header class="trip-hero">'
        '<div class="eyebrow">' + span + " \u00b7 Москва</div>"
        "<h1>Леночка <em>приезжает</em></h1>"
        '<p class="lead">' + linkify(text) + "</p>"
        '<div class="trip-facts">' + facts + "</div>"
        "</header>"
    )


def trip_index(days, venues, intro=None, after=None) -> str:
    lead = raw((intro or {}).get("meta", {}).get("lead"))
    letter = ""
    if intro is not None:
        sign = raw(intro["meta"].get("signature"))
        letter = (
            '<section class="trip-letter">'
            '<div class="letter-body">' + to_html(intro["body"]) + "</div>"
            + ('<div class="sign">' + html.escape(sign) + "</div>" if sign else "")
            + "</section>"
        )
    cards = "".join(day_card(d) for d in days)
    closing = ""
    if after is not None:
        hint = raw(after["meta"].get("hint")) or (
            "что понравилось, что удивило, куда хочется вернуться"
        )
        closing = (
            '<a class="after-link" href="' + AFTER_HREF + '">'
            '<span class="after-kicker">Вторая часть</span>'
            '<span class="after-title">' + AFTER_LABEL + "</span>"
            '<span class="after-hint">' + html.escape(hint) + "</span>"
            "</a>"
        )
    body = (
        trip_hero(days, venues, lead) + letter +
        '<div class="days-grid">' + cards + "</div>" + closing +
        '<footer class="foot">Собрано для Леночки \u00b7 ноябрь 2026 '
        "\u00b7 всё, что меняется, меняется здесь же</footer>"
    )
    return page("Леночка приезжает \u2014 Москва, ноябрь", body, depth=0, active="trip",
                css=("style.css", "trip.css"), fonts=FONTS_TRIP, body_class="trip")


def trip_place_page(venue) -> str:
    meta = dict(venue["meta"])
    title = clean(meta.get("title")) or html.escape(venue["stem"])
    category = clean(meta.get("category"))
    status = clean(meta.get("status"))

    badges = ""
    if status:
        badges += '<span class="badge badge-quiet">' + status + "</span>"
    if category:
        badges += '<span class="badge">' + category + "</span>"

    address = raw(meta.get("address"))
    meta = dict(meta)
    links = dict(meta.get("links")) if isinstance(meta.get("links"), dict) else {}
    links.update(parse_body_links(venue["body"], venue["stem"]))
    if address and not links.get("maps"):
        links["maps"] = maps_url(address)
    meta["links"] = links

    body = (
        '<a class="back" href="../lenochka.html">\u2190 Все дни</a>'
        '<article class="day-page">'
        "<h1>" + title + "</h1>"
        '<div class="badges">' + badges + "</div>"
        + cover_html(meta, venue["stem"])
        + link_chips(meta)
        + spec_rows(meta, TRIP_FACT_FIELDS) +
        '<div class="prose">' + to_html(strip_list_section(venue["body"], LINKS_HEADING)) + "</div>"
        "</article>"
    )
    return page(title + " \u2014 Леночка приезжает", body, depth=1, active="trip",
                css=("style.css", "trip.css"), fonts=FONTS_TRIP, body_class="trip")


def trip_day_page(day, total) -> str:
    day_slots, evening, alone = group_slots(day["slots"])
    meta = day["meta"]

    badges = ""
    if raw(meta.get("hotel")):
        badges += '<span class="badge">' + linkify(raw(meta.get("hotel"))) + "</span>"

    parts = ['<article class="day-page">']
    parts.append('<div class="eyebrow">' + day_label(day) + "</div>")
    parts.append("<h1>" + (clean(meta.get("title")) or html.escape(day["stem"])) + "</h1>")
    if raw(meta.get("mood")):
        parts.append('<p class="day-mood">' + linkify(raw(meta.get("mood"))) + "</p>")
    parts.append('<div class="badges">' + badges + "</div>")
    parts.append(cover_html(meta, day["stem"]))

    facts = []
    if raw(meta.get("time")):
        facts.append(("Когда", raw(meta.get("time"))))
    if raw(meta.get("hotel")):
        facts.append(("Гостиница", raw(meta.get("hotel")).strip("[]")))
    if facts:
        cells = "".join(
            "<div><dt>" + label + "</dt><dd>" + html.escape(value) + "</dd></div>"
            for label, value in facts
        )
        parts.append('<dl class="specs">' + cells + "</dl>")

    if day_slots:
        parts.append('<ul class="timeline">')
        parts.append("".join(slot_row(s, "li") for s in day_slots))
        parts.append("</ul>")

    if evening:
        parts.append('<div class="evening-block"><h2>Вечер</h2>')
        parts.append("".join(evening_row(s) for s in evening))
        parts.append("</div>")

    if alone:
        parts.append('<div class="alone-block"><h2>Вечер без меня</h2>')
        parts.append("".join(evening_row(s) for s in alone))
        parts.append("</div>")

    day_body = strip_table_section(day["body"], SCHEDULE_HEADING)
    # План отвечает на «что будет», кадры без истории ему не нужны — они уходят
    # в закрывающую страницу, где под каждым снимком стоит рассказ.
    day_body = strip_section(day_body, PHOTOS_HEADING)
    body_html = to_html(day_body)
    if body_html.strip():
        parts.append('<div class="prose">' + body_html + "</div>")

    prev_link = ""
    if day["num"] > 1:
        prev = day["prev"]
        prev_link = ('<a href="' + prev["slug"] + '.html">\u2190 День '
                     + "%02d" % prev["num"] + "</a>")
    next_link = ""
    if day["num"] < total:
        nxt = day["next"]
        next_link = ('<a class="next" href="' + nxt["slug"] + '.html">День '
                     + "%02d" % nxt["num"] + " \u2192</a>")
    parts.append('<div class="day-nav">' + prev_link + next_link + "</div>")
    parts.append("</article>")

    return page(day_label(day) + " \u2014 Леночка приезжает", "".join(parts),
                depth=1, active="trip",
                css=("style.css", "trip.css"), fonts=FONTS_TRIP, body_class="trip")


# --------------------------------------------------------------------------- #
# loading
# --------------------------------------------------------------------------- #

def load_after():
    """The closing note «Как это было», or None when absent or unpublished."""
    if not AFTER_NOTE.is_file():
        return None
    return read_note(AFTER_NOTE)


_AFTER_IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")


def _after_images(markup: str) -> str:
    """Publish photos referenced from the closing note and inline them."""
    def repl(match):
        alt, src = match.group(1), match.group(2)
        name = prepare_image(src, "photo in " + AFTER_NOTE.name, max_w=680, quality=66, suffix="-l")
        if not name:
            return ""
        return ('<img class="after-photo" src="' + image_src(name) + '" alt="'
                + html.escape(alt) + '" loading="eager" decoding="async">')

    return _AFTER_IMG_RE.sub(repl, markup)


def _embed_after(match) -> str:
    """![[файл.jpg]] на странице главы — своя, облегчённая копия кадра."""
    target = match.group(1).strip()
    if not target.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")):
        return match.group(0)
    if re.match(r"^[a-z]+://|^[a-z]+:", target, flags=re.I):
        return match.group(0)
    src = (VAULT_TRIP / target)
    if not src.is_file():
        found = sorted(VAULT_TRIP.rglob(Path(target).name))
        if not found:
            return match.group(0)
        src = found[0]
    rel = src.resolve().relative_to(VAULT_TRIP.resolve()).as_posix()
    name = prepare_image(rel, "embed " + target, max_w=680, quality=66, suffix="-l")
    if not name:
        return match.group(0)
    return ('<img class="after-photo" src="' + image_src(name) + '" alt="" '
            'loading="eager" decoding="async">')


AFTER_VARIANT = os.environ.get("AFTER_VARIANT", "album")
AFTER_VARIANTS = {"journal": "Журнал", "card": "Открытка", "album": "Альбом"}

_AFTER_PHOTO_P = re.compile(
    r'<p><img class="after-photo" src="([^"]+)" alt="" loading="eager" decoding="async">'
    r'<br />\s*<em>(.*?)</em></p>', re.S)
_AFTER_FIG = re.compile(r'<figure class="after-figure">.*?</figure>', re.S)


def _after_figure(m) -> str:
    return ('<figure class="after-figure"><img class="after-photo" src="' + m.group(1)
            + '" alt="" loading="eager" decoding="async"><figcaption>'
            + m.group(2) + '</figcaption></figure>')


def _after_rows(markup: str) -> str:
    """Идущие подряд кадры — одной полосой (2–3 в ряд), одиночные — как были."""
    figs = list(_AFTER_FIG.finditer(markup))
    if not figs:
        return markup
    out, pos, i = [], 0, 0
    while i < len(figs):
        j = i
        while (j + 1 < len(figs)
               and not markup[figs[j].end():figs[j + 1].start()].strip()):
            j += 1
        n = j - i + 1
        out.append(markup[pos:figs[i].start()])
        if n > 1:
            out.append('<div class="fig-row" data-n="' + str(min(n, 3)) + '">')
            out.append("".join(f.group(0) for f in figs[i:j + 1]))
            out.append("</div>")
        else:
            out.append(figs[i].group(0))
        pos = figs[j].end()
        i = j + 1
    out.append(markup[pos:])
    return "".join(out)


def _after_layout(prose: str) -> str:
    """Обёртки для вариантов вёрстки: дни — секциями, кадр с подписью — figure.

    Разметка одна для всех вариантов; различает их CSS по классу v-<вариант>.
    """
    prose = _AFTER_PHOTO_P.sub(_after_figure, prose)
    parts = re.split(r'(<h2>.*?</h2>)', prose, flags=re.S)
    if len(parts) < 2:
        return _after_rows(prose)
    blocks = []
    if parts[0].strip():
        blocks.append(("", parts[0]))
    for k in range(1, len(parts), 2):
        head = parts[k]
        body = parts[k + 1] if k + 1 < len(parts) else ""
        blocks.append((html.unescape(re.sub(r"<[^>]+>", "", head)).strip(), body))
    outp = []
    day_no = 0
    for text, body in blocks:
        if not text:
            outp.append(_after_rows(body))
            continue
        body = _after_rows(body)
        if text.startswith("День"):
            day_no += 1
            title, _, kicker = text.partition(" \u00b7 ")
            outp.append(
                '<section class="after-day day-' + str(day_no) + '">'
                '<header class="day-head">'
                + ('<span class="day-kicker">' + html.escape(kicker) + '</span>' if kicker else "")
                + '<h2>' + html.escape(title) + '</h2></header>'
                + body + '</section>')
            continue
        cls = "after-part"
        if text == "Итог":
            cls += " after-summary"
        elif text == "Наваждение":
            cls += " after-poem"
        elif text == "Фотографии":
            cls += " after-gallery"
        elif text in ("Её рассказ", "Её итог"):
            cls += " after-voice"
        outp.append('<section class="' + cls + '"><h2>' + html.escape(text) + '</h2>'
                    + body + '</section>')
    return "\n".join(outp)


_AFTER_IMG_TAG = re.compile(r'<img class="after-photo" src="([^"]+)" alt="([^"]*)"[^>]*>')


def _link_after_photos(prose: str) -> str:
    """Каждый кадр главы — ссылка на полноразмерный файл: по клику JS
    открывает его в лайтбоксе, без JS работает обычный переход к картинке."""
    def repl(m):
        src, alt = m.group(1), m.group(2)
        return ('<a class="photo-link" href="' + src + '" data-photo>'
                + m.group(0) + '</a>')
    return _AFTER_IMG_TAG.sub(repl, prose)


LIGHTBOX_HTML = (
    '<div class="lightbox" id="lightbox" aria-hidden="true">'
    '<div class="lightbox-backdrop" data-close></div>'
    '<figure class="lightbox-figure">'
    '<img alt="">'
    '<figcaption class="lightbox-caption"></figcaption>'
    '</figure>'
    '<button type="button" class="lightbox-close" aria-label="Закрыть">&#215;</button>'
    '<button type="button" class="lightbox-nav lightbox-prev" aria-label="Предыдущее фото">&#8249;</button>'
    '<button type="button" class="lightbox-nav lightbox-next" aria-label="Следующее фото">&#8250;</button>'
    '<div class="lightbox-count"></div>'
    '</div>'
    '<script>(function(){'
    'var lb=document.getElementById("lightbox");if(!lb)return;'
    'var links=Array.prototype.slice.call(document.querySelectorAll("a.photo-link"));'
    'if(!links.length)return;'
    'var img=lb.querySelector("img"),cap=lb.querySelector(".lightbox-caption"),'
    'cnt=lb.querySelector(".lightbox-count"),cur=0,last=null;'
    'function capOf(a){var f=a.closest("figure"),c=f?f.querySelector("figcaption"):null;'
    'return c?c.textContent.trim():"";}'
    'function show(n){cur=(n+links.length)%links.length;var a=links[cur];'
    'img.src=a.getAttribute("href");img.alt=capOf(a);cap.textContent=capOf(a);'
    'cnt.textContent=(cur+1)+" / "+links.length;'
    'lb.classList.add("open");lb.setAttribute("aria-hidden","false");'
    'document.body.classList.add("no-scroll");}'
    'function close(){lb.classList.remove("open");lb.setAttribute("aria-hidden","true");'
    'document.body.classList.remove("no-scroll");if(last)last.focus();}'
    'links.forEach(function(a,n){a.addEventListener("click",function(e){'
    'e.preventDefault();last=a;show(n);});});'
    'lb.querySelector(".lightbox-close").addEventListener("click",close);'
    'lb.querySelector(".lightbox-prev").addEventListener("click",function(e){'
    'e.stopPropagation();show(cur-1);});'
    'lb.querySelector(".lightbox-next").addEventListener("click",function(e){'
    'e.stopPropagation();show(cur+1);});'
    'lb.addEventListener("click",function(e){if(e.target===lb||'
    'e.target.classList.contains("lightbox-backdrop"))close();});'
    'document.addEventListener("keydown",function(e){if(!lb.classList.contains("open"))return;'
    'if(e.key==="Escape")close();else if(e.key==="ArrowLeft")show(cur-1);'
    'else if(e.key==="ArrowRight")show(cur+1);});'
    '})();</script>'
)


def _group_after_blocks(prose: str) -> str:
    """Один блок на «Её рассказ» + «Её итог» и один на «Итог» + стих."""
    prose = re.sub(
        r'(<section class="after-part after-voice">.*?</section>\s*'
        r'<section class="after-part after-voice">.*?</section>)',
        r'<div class="after-voice-block">\1</div>', prose, count=1, flags=re.S)
    prose = re.sub(
        r'(<section class="after-part after-summary">.*?</section>\s*'
        r'<section class="after-part after-poem">.*?</section>)',
        r'<div class="after-closing-block">\1</div>', prose, count=1, flags=re.S)
    return prose


def trip_after_page(note) -> str:
    """Render «Как это было»: the guest's own words and photos."""
    meta = note["meta"]
    title = clean(meta.get("title")) or AFTER_LABEL
    lead = raw(meta.get("lead"))
    sign = raw(meta.get("signature"))
    prose = _link_after_photos(
        _group_after_blocks(
            _after_layout(to_html(_after_images(note["body"]), embed=_embed_after))))
    variant = AFTER_VARIANT if AFTER_VARIANT in AFTER_VARIANTS else "journal"
    hero = (
        '<header class="after-hero">'
        '<div class="eyebrow">Москва \u00b7 ноябрь 2026</div>'
        "<h1>" + html.escape(title) + "</h1>"
        + ('<p class="lead">' + linkify(lead) + "</p>" if lead else "")
        + "</header>"
    )
    sign_html = ('<div class="sign">' + html.escape(sign) + "</div>" if sign else "")
    body = (
        '<a class="back" href="lenochka.html">\u2190 План поездки</a>'
        + hero
        + '<article class="after-page v-' + variant + '">' + prose + sign_html + "</article>"
        + LIGHTBOX_HTML
    )
    return page(title + " \u2014 Леночка приезжает", body, depth=0, active="after",
                css=("style.css", "trip.css"), fonts=FONTS_TRIP, body_class="trip")


def load_places():
    """Parse every published note of tab 1."""
    if not VAULT_PLACES.is_dir():
        raise NoteError("Vault not found: " + str(VAULT_PLACES))
    places = []
    skipped = []
    for note in sorted(VAULT_PLACES.glob("*.md")):
        parsed = read_note(note)
        if parsed is None:
            skipped.append(note.name)
            continue
        parsed["slug"] = slugify(raw(parsed["meta"].get("slug")) or parsed["stem"])
        places.append(parsed)
    return places, skipped


def load_trip():
    """Parse days and venues of tab 2, days in calendar order."""
    for folder in (TRIP_DAYS, TRIP_PLACES):
        if not folder.is_dir():
            raise NoteError("Trip folder not found: " + str(folder))

    venues = []
    for note in sorted(TRIP_PLACES.glob("*.md")):
        parsed = read_note(note)
        if parsed is None:
            continue
        parsed["slug"] = slugify(raw(parsed["meta"].get("slug")) or parsed["stem"])
        venues.append(parsed)

    days = []
    for note in sorted(TRIP_DAYS.glob("*.md")):
        parsed = read_note(note)
        if parsed is None:
            continue
        when = as_date(parsed["meta"].get("date"))
        if when is None:
            raise NoteError("day note without a valid 'date': " + note.name)
        parsed["date"] = when
        parsed["weekday"] = WEEKDAYS[when.weekday()]
        if parsed["meta"].get("slots"):
            raise NoteError(
                "slots в шапке заметки " + note.name
                + ": расписание переехало в тело, в раздел '" + SCHEDULE_HEADING + "'"
            )
        parsed["slots"] = parse_schedule(parsed["body"], note.name)
        days.append(parsed)

    days.sort(key=lambda d: d["date"])
    seen = set()
    for index, day in enumerate(days, start=1):
        if day["date"] in seen:
            raise NoteError("two day notes for " + str(day["date"]))
        seen.add(day["date"])
        day["num"] = index
        day["slug"] = raw(day["meta"].get("slug")) or "den-%02d" % index

    for index, day in enumerate(days):
        day["prev"] = days[index - 1] if index > 0 else None
        day["next"] = days[index + 1] if index + 1 < len(days) else None

    return days, venues


def load_intro():
    """The intro letter in the trip project root: hero lead + the letter on tab 2.

    The note may carry a numeric prefix (01-Intro.md) — the vault numbering moves
    files around, and looking only for the bare name silently dropped the letter.
    """
    path = VAULT_TRIP / "Intro.md"
    if not path.is_file():
        found = sorted(VAULT_TRIP.glob("*Intro*.md"))
        found = [p for p in found if p.parent == VAULT_TRIP]
        if not found:
            return None
        path = found[0]
    note = read_note(path)
    tags = [str(t) for t in (note["meta"].get("tags") or [])]
    return note if "public" in tags else None


def assign_wiki_links(entries) -> None:
    """note stem and title -> published slug, for wiki-link resolution."""
    WIKI_LINKS.clear()
    for entry in entries:
        WIKI_LINKS[entry["stem"]] = entry["slug"]
        title = entry["meta"].get("title")
        if title:
            WIKI_LINKS[str(title).strip()] = entry["slug"]


def dedupe_slugs(entries) -> None:
    """Guard against two notes producing the same page path."""
    seen = {}
    for entry in entries:
        base = entry["slug"]
        if base in seen:
            seen[base] += 1
            entry["slug"] = base + "-" + str(seen[base])
        else:
            seen[base] = 1


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def main() -> int:
    # Parse and validate EVERYTHING before touching the output directory, so a
    # broken note aborts the build instead of silently dropping content from
    # the published site.
    try:
        places, skipped = load_places()
        days, venues = load_trip() if TRIP_PRESENT else ([], [])
    except NoteError as exc:
        print("BUILD ABORTED -- nothing was written.")
        print("  ! " + str(exc))
        return 2
    intro = load_intro()
    after = load_after()
    global AFTER_PRESENT
    AFTER_PRESENT = after is not None

    if not places:
        print("BUILD ABORTED -- no published places found.")
        return 2
    if TRIP_PRESENT and not days:
        print("BUILD ABORTED -- no published trip days found.")
        return 2

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "places").mkdir(parents=True)
    if TRIP_PRESENT:
        (OUT / "lenochka").mkdir(parents=True)
    (OUT / "assets").mkdir(parents=True)

    (OUT / "assets" / "style.css").write_text(STYLE, encoding="utf-8")
    (OUT / "assets" / "trip.css").write_text(TRIP_STYLE, encoding="utf-8")
    (OUT / ".nojekyll").write_text("", encoding="utf-8")

    # ---- tab 1: places -------------------------------------------------- #
    dedupe_slugs(places)
    assign_wiki_links(places)
    set_prefix("")

    order = {"must visit": 0, "nice to have": 1}
    places.sort(key=lambda p: (
        order.get(str(p["meta"].get("priority", "")).lower(), 2),
        str(p["meta"].get("title") or p["stem"]).lower(),
    ))

    cards = "\n".join(card_html(p) for p in places)
    masthead = (
        '<header class="masthead">'
        "<h1>\U0001f5fa\ufe0f Классные места</h1>"
        "<p>Курируемый список направлений для будущих путешествий</p>"
        '<span class="count">' + str(len(places)) + " " + plural(len(places)) + "</span>"
        "</header>"
    )
    index_body = (
        masthead +
        '<div class="grid">' + cards + "</div>" +
        '<footer class="foot">Сгенерировано из Obsidian \u00b7 только заметки с тегом #public</footer>'
    )
    (OUT / "index.html").write_text(page("Классные места", index_body), encoding="utf-8")

    for place in places:
        target = OUT / "places" / (place["slug"] + ".html")
        target.write_text(detail_page(place), encoding="utf-8")

    if not TRIP_PRESENT:
        print("Tab 2 -- trip: снята с публикации")
        print("Output: " + str(OUT))
        try:
            import export_pdf
            export_pdf.export_all(OUT)
        except Exception as exc:
            print("  ! PDF не напечатался: " + str(exc))
        return 0

    # ---- tab 2: the trip ------------------------------------------------- #
    dedupe_slugs(days + venues)
    assign_wiki_links(days + venues)

    # on lenochka.html the day/venue pages live one folder down
    set_prefix("lenochka/")
    (OUT / "lenochka.html").write_text(trip_index(days, venues, intro, after), encoding="utf-8")
    set_prefix("")

    if after is not None:
        # страница лежит в корне, а картинки дней — в lenochka/img
        set_prefix("lenochka/")
        (OUT / AFTER_HREF).write_text(trip_after_page(after), encoding="utf-8")
        set_prefix("")

    for venue in venues:
        target = OUT / "lenochka" / (venue["slug"] + ".html")
        target.write_text(trip_place_page(venue), encoding="utf-8")

    for day in days:
        target = OUT / "lenochka" / (day["slug"] + ".html")
        target.write_text(trip_day_page(day, len(days)), encoding="utf-8")

    print("Tab 1 -- places: " + str(len(places)))
    for place in places:
        print("  - " + place["stem"] + "  ->  places/" + place["slug"] + ".html")
    if skipped:
        print("  not published (no #public tag): " + ", ".join(skipped))
    print("Tab 2 -- trip: " + str(len(days)) + " day(s), " + str(len(venues)) + " venue(s)")
    for day in days:
        print("  - " + day_label(day) + "  ->  lenochka/" + day["slug"] + ".html")
    print("Output: " + str(OUT))

    # PDF уходит в хранилище при каждой сборке — отдельного шага помнить не нужно.
    try:
        import export_pdf
        export_pdf.export_all(OUT)
    except Exception as exc:  # сборка сайта важнее печати
        print("  ! PDF не напечатался: " + str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
