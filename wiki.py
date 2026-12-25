#!/usr/bin/env python3
"""Enciclopedia Fácil: turns the text files in content/ into a website.

  python3 wiki.py serve      preview at http://localhost:8000 (picks up edits when you reload)
  python3 wiki.py build      write the finished site to site/
  python3 wiki.py missing    list linked pages not written yet, and pages no link leads to
"""
import datetime, hashlib, json, re, sys, threading, unicodedata
from collections import defaultdict
from functools import partial
from html import escape
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
CONTENT, ASSETS, AUDIO, SITE = (ROOT / d for d in ("content", "assets", "audio", "site"))
PROGRESS = ROOT / "progress.csv"
NAME = "Enciclopedia Fácil"
SHORT_NAME = "Enciclopedia"  # under the icon on a phone
FEATURED = "gato"

# Recorded audio. record.py makes the clips; the site only plays the ones that already exist.
VOICE, LOCALE = "Kore", "es-US"
SPEEDS = {"normal": 0.95, "slow": 0.7}

LINK = re.compile(r"\[([^\]|]+)(?:\|([^\]]+))?\]")
TOKEN = re.compile(r"(\[[^\]]+\]|\*[^*]+\*)")
# A sentence ends where the next one starts, so “«¿Qué haces?» es una pregunta.” stays whole.
SENTENCE = re.compile(r'.+?[.!?]+[»)"]*\.?(?=\s+[*«"¿¡(\[]*[A-ZÁÉÍÓÚÑ0-9]|\s*$)')


class PageError(Exception):
    pass


# ---------- Reading pages ----------

def slugify(text):
    slug = unicodedata.normalize("NFC", text).strip().lower().replace(" ", "_")
    if not re.fullmatch(r"[\w-]+", slug):
        raise PageError(f"“{text}” can't be used as a page name")
    return slug


def fold(text):
    """Lower case without accents, so a search for “raton” finds “Ratón”."""
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def manifest():
    """The name and icons a phone or computer uses when the site is added as an app."""
    def icon(name, size, purpose):
        return {"src": f"assets/icons/{name}", "sizes": size, "type": "image/png", "purpose": purpose}
    return json.dumps({
        "name": NAME, "short_name": SHORT_NAME, "lang": "es", "start_url": "./", "scope": "./",
        "display": "standalone", "display_override": ["minimal-ui", "standalone"],  # minimal-ui keeps a Back button
        "background_color": "#ffffff", "theme_color": "#ffffff",
        "icons": [icon("icon-192.png", "192x192", "any"), icon("icon-512.png", "512x512", "any"),
                  icon("maskable-512.png", "512x512", "maskable")],
    }, ensure_ascii=False, indent=2) + "\n"


def topic_slug(category):
    return re.sub(r"\W+", "-", fold(category)).strip("-")


def count_pages(n):
    return "1 página" if n == 1 else f"{n} páginas"


# Names of several words, where every word takes a capital
NAMES = {"costa_rica", "estados_unidos", "juegos_olímpicos", "reino_unido", "república_dominicana", "semana_santa",
         "año_nuevo"}


def title_of(slug):
    if slug in NAMES:
        return slug.replace("_", " ").title()
    text = slug.replace("_", " ")
    return text[0].upper() + text[1:]


def links_in(text):
    return [(shown, slugify(target or shown)) for shown, target in LINK.findall(text)]


def plain(text):
    return LINK.sub(r"\1", text).replace("*", "")


def sentences(text):
    parts = [p.strip() for p in SENTENCE.findall(text)]
    if "".join(parts).replace(" ", "") != text.replace(" ", ""):
        raise PageError(f"every sentence must end with . ! or ?: “{text}”")
    return parts


def parse_page(slug, source):
    head = re.match(r"---\n(.*?)\n---\n", source, re.S)
    if not head:
        raise PageError("the file must start with a --- block")
    meta = {}
    for line in head[1].splitlines():
        key, colon, value = line.partition(":")
        if not colon:
            raise PageError(f"expected “name: value”, found “{line}”")
        meta[key.strip()] = value.strip()
    for key in ("category", "picture", "alt"):
        if not meta.get(key):
            raise PageError(f"“{key}:” is missing")

    section = {"heading": "", "picture": None, "paragraphs": []}
    page = {
        "slug": slug, "title": title_of(slug), "category": meta["category"], "info": [], "sections": [section],
        "picture": {"scene": meta["picture"], "caption": meta["alt"], "night": meta.get("night") == "yes"},
        "see": [slugify(s) for s in meta.get("see", "").split(",") if s.strip()],
    }
    for line in filter(None, map(str.strip, source[head.end():].splitlines())):
        if line.startswith("## "):
            section = {"heading": line[3:], "picture": None, "paragraphs": []}
            page["sections"].append(section)
        elif line.startswith("|"):
            cells = [c.strip() for c in line[1:].split("|", 1)]
            if len(cells) != 2:
                raise PageError(f"fact rows look like “| Name | value”: “{line}”")
            page["info"].append(cells)
        elif line.startswith("@"):
            parts = [p.strip() for p in line[1:].split("|")]
            if len(parts) < 2:
                raise PageError(f"pictures look like “@ drawing | caption”: “{line}”")
            section["picture"] = {"scene": parts[0], "caption": parts[1], "night": parts[2:] == ["night"]}
        else:
            section["paragraphs"].append(sentences(line))
    if not page["sections"][0]["paragraphs"]:
        raise PageError("the page needs an introduction before its first ## heading")
    return page


def page_texts(page):
    out = [text for _, text in page["info"]]
    return out + [s for sec in page["sections"] for par in sec["paragraphs"] for s in par]


def spoken(page):
    """What gets read aloud: the title, then every sentence."""
    return [page["title"] + "."] + [
        plain(s) for sec in page["sections"] for par in sec["paragraphs"] for s in par]


def load_pages():
    pages = {}
    for path in sorted(CONTENT.glob("*.md")):
        try:
            slug = slugify(path.stem)
            pages[slug] = parse_page(slug, path.read_text(encoding="utf-8"))
            for text in page_texts(pages[slug]):
                links_in(text)
        except PageError as e:
            raise PageError(f"content/{path.name}: {e}") from None
    if not pages:
        raise PageError("content/ has no pages yet")
    return pages


def backlinks(pages):
    """Maps each linked page, written or not, to the pages that link to it."""
    found = defaultdict(set)
    for page in pages.values():
        targets = {t for text in page_texts(page) for _, t in links_in(text)} | set(page["see"])
        for target in targets - {page["slug"]}:
            found[target].add(page["slug"])
    return found


def missing_pages(pages):
    """Pages that are linked to but not written, most wanted first."""
    wanted = [(slug, sorted(by, key=fold)) for slug, by in backlinks(pages).items() if slug not in pages]
    return sorted(wanted, key=lambda w: (-len(w[1]), fold(w[0])))


def unreachable(pages, start):
    """Written pages you can't get to from the start page by clicking links inside articles."""
    seen, queue = {start}, [start]
    while queue:
        page = pages[queue.pop()]
        targets = {t for text in page_texts(page) for _, t in links_in(text)} | set(page["see"])
        new = (targets & pages.keys()) - seen
        seen |= new
        queue += new
    return sorted(pages.keys() - seen, key=fold)


# ---------- Pictures ----------

def load_drawings():
    source = (ASSETS / "drawings.svg").read_text(encoding="utf-8")
    return {name: (box, body) for name, box, body in
            re.findall(r'<symbol id="([^"]+)" viewBox="([^"]+)">(.*?)</symbol>', source, re.S)}


def draw(picture, drawings, width, height):
    """“cat 14 4 62 90” puts the cat 14% from the left and 4% from the bottom, 62% wide and 90% tall."""
    parts = []
    for item in picture["scene"].split(","):
        try:
            name, *numbers = item.split()
            x, y, w, h = map(float, numbers)
            box, body = drawings[name]
        except (ValueError, KeyError):
            raise PageError(f"unknown drawing “{item.strip()}”. Available: {', '.join(sorted(drawings))}") from None
        parts.append(f'<svg x="{x:g}%" y="{100 - y - h:g}%" width="{w:g}%" height="{h:g}%" viewBox="{box}">{body}</svg>')
    sky = "night" if picture["night"] else "day"
    return (f'<svg class="picture {sky}" viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{escape(picture["caption"])}">{"".join(parts)}</svg>')


# ---------- Progress ----------

def read_progress():
    """[date, pages written, pages missing] each time the number of written pages changed."""
    if not PROGRESS.exists():
        return []
    rows = [line.split(",") for line in PROGRESS.read_text(encoding="utf-8").splitlines()[1:] if line.strip()]
    return [(date, int(written), int(missing)) for date, written, missing in rows]


def record_progress(written, missing):
    """Adds today's counts. While the number of pages stays the same, only the last row is corrected."""
    rows = read_progress()
    if rows and rows[-1][1:] == (written, missing):
        return
    if rows and rows[-1][1] == written:
        rows.pop()
    rows.append((datetime.date.today().isoformat(), written, missing))
    PROGRESS.write_text("date,written,missing\n" + "".join(f"{d},{w},{m}\n" for d, w, m in rows), encoding="utf-8")


def added_per_page(rows, window=40):
    """How much the missing list grew for each page written lately. Below zero, it is shrinking."""
    if len(rows) < 2:
        return None
    _, written, missing = rows[-1]
    past = [r for r in rows[:-1] if r[1] <= written - window] or [r for r in rows[:-1] if r[1] < written][:1]
    return (missing - past[-1][2]) / (written - past[-1][1]) if past else None


def progress_chart(rows):
    left, right, top, bottom, width, height = 44, 26, 26, 40, 440, 280
    def ceiling(n):
        return next(s for e in range(9) for s in (10**e, 2 * 10**e, 4 * 10**e, 6 * 10**e, 8 * 10**e) if s >= n)
    xmax, ymax = ceiling(max(r[1] for r in rows)), ceiling(max(r[2] for r in rows))
    def x(n):
        return left + n / xmax * (width - left - right)
    def y(n):
        return height - bottom - n / ymax * (height - top - bottom)
    grid = "".join(f'<path d="M{left} {y(v):.1f}H{width - right}"/><text x="{left - 7}" y="{y(v) + 4:.1f}" text-anchor="end">{v:g}</text>'
                   for v in (ymax * i / 4 for i in range(5)))
    grid += "".join(f'<text x="{x(v):.1f}" y="{height - bottom + 17}" text-anchor="middle">{v:g}</text>' for v in (xmax * i / 4 for i in range(5)))
    line = " ".join(f"{x(w):.1f},{y(m):.1f}" for _, w, m in rows)
    dots = ""
    for i, (date, w, m) in enumerate(rows):
        px, py, last = x(w), y(m), i == len(rows) - 1
        tip = min(max(px, left + 72), width - right - 72)
        ty = py - 50 if py - 50 > 2 else py + 14
        falling = len(rows) > 1 and rows[-1][2] < rows[-2][2]  # keep the last label clear of the line
        dots += (f'<g class="point" tabindex="0" role="img" aria-label="{date}: {w} páginas escritas, {m} páginas que faltan">'
                 f'<circle cx="{px:.1f}" cy="{py:.1f}" r="13" fill="transparent"/>'
                 + (f'<circle class="dot" cx="{px:.1f}" cy="{py:.1f}" r="4.5"/>' if last or len(rows) <= 40 else "")
                 + (f'<text class="end" x="{px if falling else px - 9:.1f}" y="{py + (22 if falling else -9):.1f}" text-anchor="{"middle" if falling else "end"}">{m}</text>' if last else "")
                 + f'<g class="tip"><rect x="{tip - 72:.1f}" y="{ty:.1f}" width="144" height="38" rx="3"/>'
                 f'<text x="{tip:.1f}" y="{ty + 16:.1f}" text-anchor="middle">{w} escritas</text>'
                 f'<text x="{tip:.1f}" y="{ty + 31:.1f}" text-anchor="middle">{m} faltan</text></g></g>')
    return (f'<svg class="chart" viewBox="0 0 {width} {height}" role="group" aria-label="Páginas que faltan según las páginas escritas">'
            f'<g class="grid">{grid}<text x="{left - 36}" y="14">Páginas que faltan</text>'
            f'<text x="{width - right}" y="{height - 5}" text-anchor="end">Páginas escritas</text></g>'
            f'<polyline points="{line}"/>{dots}</svg>')


# ---------- Audio ----------

def clip_name(text, voice, speed):
    """The name changes with the text or settings, so only changed sentences are recorded again."""
    seed = "|".join([LOCALE, voice, str(SPEEDS[speed]), text])
    return f"{voice}-{speed}-{hashlib.sha256(seed.encode()).hexdigest()[:12]}.mp3"


def recorded_clips(page):
    """The page's clips at each speed, or None unless every one has been recorded."""
    clips = {s: [clip_name(t, VOICE, s) for t in spoken(page)] for s in SPEEDS}
    folder = AUDIO / page["slug"]
    return clips if all((folder / c).exists() for names in clips.values() for c in names) else None


# ---------- HTML ----------

NEIGHBOURS = 8  # how many pages of the same topic to offer under an article

SPEAKER = ('<svg aria-hidden="true" class="speaker" viewBox="0 0 18 16"><path d="M1 5H4L9 1V15L4 11H1Z" fill="currentColor"/>'
           '<path d="M12 5Q14 8 12 11M14.5 2.5Q18.5 8 14.5 13.5" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>')


class Site:
    def __init__(self):
        self.pages = load_pages()
        self.drawings = load_drawings()
        self.missing = missing_pages(self.pages)

    def link(self, slug, text, root):
        new = "" if slug in self.pages else ' class="new" title="Esta página todavía no existe"'
        return f'<a href="{root}wiki/{quote(slug)}/"{new}>{escape(text)}</a>'

    def rich(self, text, root):
        out = []
        for part in filter(None, TOKEN.split(text)):
            if part[0] == "[":
                [(shown, target)] = links_in(part)
                out.append(self.link(target, shown, root))
            elif part[0] == "*":
                out.append(f"<b>{escape(part[1:-1])}</b>")
            else:
                out.append(escape(part))
        return "".join(out)

    def links(self, slugs, root):
        return ", ".join(self.link(s, title_of(s), root) for s in slugs)

    def layout(self, title, main, root, toc="", index=True, extra="", slug=""):
        paw = "<svg aria-hidden='true' viewBox='{}'>{}</svg>".format(*self.drawings["paw"])
        robots = "" if index else '\n<meta name="robots" content="noindex">'
        nav = f'<nav class="toc" aria-labelledby="toc"><h2 id="toc">Contenidos</h2>{toc}</nav>' if toc else ""
        return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>{robots}
<link rel="icon" type="image/svg+xml" href="{root}assets/icons/icon.svg">
<link rel="icon" type="image/png" sizes="192x192" href="{root}assets/icons/icon-192.png">
<link rel="apple-touch-icon" href="{root}assets/icons/apple-touch-icon.png">
<link rel="manifest" href="{root}manifest.webmanifest">
<meta name="apple-mobile-web-app-title" content="{SHORT_NAME}">
<link rel="stylesheet" href="{root}assets/style.css">
<script src="{root}assets/pages.js" defer></script>
<script src="{root}assets/app.js" defer></script>
</head>
<body data-root="{root}"{f' data-page="{escape(slug)}"' if slug else ""}>
<header>
<a class="brand" href="{root}">{paw}<span><strong>{NAME}</strong><small>En español sencillo</small></span></a>
<form id="search" role="search" action="{root}todas/">
<label class="hidden" for="q">Buscar una página</label>
<input id="q" type="search" autocomplete="off" placeholder="Buscar en la enciclopedia">
<div id="hits" hidden></div>
</form>
<a id="random" href="{root}todas/">Página al azar</a>
</header>
<div class="columns">{nav}
<main>
{main}
</main>
</div>
<footer><a href="{root}todas/">Todas las páginas</a> <a href="{root}faltan/">Páginas que faltan</a> <a href="{root}progreso/">Progreso</a>
<p>{NAME} es para personas que aprenden español. No es parte de Wikipedia. Una IA escribió los textos y pueden tener errores.</p></footer>
{extra}</body>
</html>
"""

    def article(self, page):
        root, clips = "../../", recorded_clips(page)
        body, toc, n = [], ['<a href="#inicio"><b>Inicio</b></a>'], 0
        for i, sec in enumerate(page["sections"]):
            inner = ""
            if sec["heading"]:
                play = (f' <button type="button" class="play" data-section aria-label="Escuchar: {escape(sec["heading"])}">'
                        "[ escuchar ]</button>") if clips else ""
                inner += f'<div class="heading"><h2>{escape(sec["heading"])}</h2>{play}</div>\n'
                toc.append(f'<a href="#s{i}">{escape(sec["heading"])}</a>')
            if sec["picture"]:
                inner += (f'<figure>{draw(sec["picture"], self.drawings, 300, 200)}'
                          f'<figcaption>{escape(sec["picture"]["caption"])}</figcaption></figure>\n')
            for par in sec["paragraphs"]:
                spans = []
                for s in par:
                    n += 1
                    spans.append(f'<span data-s="{n}">{self.rich(s, root)}</span>')
                inner += f'<p>{" ".join(spans)}</p>\n'
            body.append(f'<section id="s{i}">\n{inner}</section>')
        facts = "".join(f"<div><dt>{escape(k)}</dt><dd>{self.rich(v, root)}</dd></div>" for k, v in page["info"])
        info = (f'<aside class="info"><h2>{escape(page["title"])}</h2>{draw(page["picture"], self.drawings, 400, 300)}'
                f"<dl>{facts}</dl></aside>")
        say = f' <button type="button" id="say" aria-label="Escuchar la palabra">{SPEAKER}</button>' if clips else ""
        tabs = f'<button type="button" id="listen">{SPEAKER}Escuchar</button>' if clips else ""
        see = f'<p class="box"><b>Véase también:</b> {self.links(page["see"], root)}</p>' if page["see"] else ""
        more = self.neighbours(page)
        more = f'<p class="box"><b>Más sobre {escape(page["category"].lower())}:</b> {self.links(more, root)}</p>' if more else ""
        category = f'<p class="box"><b>Categoría:</b> {self.topic_link(page["category"], root)}</p>'
        player = ""
        if clips:
            data = escape(json.dumps({s: [f"{root}audio/{quote(page['slug'])}/{c}" for c in names] for s, names in clips.items()}))
            player = f"""<div id="player" role="group" aria-label="Escuchar la página" data-clips="{data}" hidden>
<button type="button" data-do="prev" aria-label="Frase anterior">‹</button>
<button type="button" data-do="toggle">Pausa</button>
<button type="button" data-do="next" aria-label="Frase siguiente">›</button>
<button type="button" data-do="slow" aria-pressed="false">Más lento</button>
<span id="place"></span>
<button type="button" data-do="close">Cerrar</button>
<p id="problem" role="status" hidden>No se puede escuchar el audio ahora.</p>
</div>
"""
        main = f"""<h1 id="inicio">{escape(page["title"])}{say}</h1>
<div class="tabs"><span>Artículo</span>{tabs}</div>
<p class="tagline">De {NAME}, la enciclopedia para aprender español</p>
{info}
{chr(10).join(body)}
{see}{more}{category}"""
        return self.layout(f'{page["title"]} - {NAME}', main, root, "".join(toc), extra=player, slug=page["slug"])

    def not_written(self, slug, linked_from):
        root = "../../"
        main = f"""<h1>{escape(title_of(slug))}</h1>
<p class="tagline">Esta página todavía no existe.</p>
<p>Las páginas que hablan de <b>{escape(slug.replace("_", " "))}</b> son: {self.links(linked_from, root)}.</p>
<p><a href="{root}faltan/">Ver todas las páginas que faltan</a></p>"""
        return self.layout(f"{title_of(slug)} - {NAME}", main, root, index=False)

    def neighbours(self, page):
        """The next pages of the topic, in a circle, so following them always goes through the whole topic."""
        topic = dict(self.groups())[page["category"]]
        i = topic.index(page["slug"])
        return (topic[i + 1:] + topic[:i])[:NEIGHBOURS]

    def groups(self):
        found = defaultdict(list)
        for slug, page in self.pages.items():
            found[page["category"]].append(slug)
        return [(c, sorted(found[c], key=fold)) for c in sorted(found, key=fold)]

    def topic_link(self, category, root):
        return f'<a href="{root}tema/{topic_slug(category)}/">{escape(category)}</a>'

    def topic_list(self, root, skip=""):
        """Every topic with its number of pages. app.js adds how many of them the reader has visited."""
        return '<ul class="topics">' + "".join(
            f'<li>{self.topic_link(c, root)} <small data-topic="{topic_slug(c)}">{count_pages(len(slugs))}</small></li>'
            for c, slugs in self.groups() if c != skip) + "</ul>"

    def topic(self, category, slugs):
        root = "../../"
        words = "".join(f"<li>{self.link(s, title_of(s), root)}</li>" for s in slugs)
        main = f"""<h1>{escape(category)}</h1>
<p class="tagline"><span data-topic="{topic_slug(category)}">{count_pages(len(slugs))}</span></p>
<ul class="words">{words}</ul>
<h2>Otros temas</h2>
{self.topic_list(root, skip=category)}"""
        return self.layout(f"{category} - {NAME}", main, root)

    def home(self):
        page = self.pages.get(FEATURED) or next(iter(self.pages.values()))
        lead = " ".join(self.rich(s, "") for s in page["sections"][0]["paragraphs"][0])
        main = f"""<div class="welcome"><h1>Bienvenidos a {NAME}</h1>
<p>Aprende español con páginas cortas y fáciles. Hay {count_pages(len(self.pages))}.</p>
<p id="progress" hidden></p></div>
<div class="home"><section class="featured"><h2>Página destacada</h2>
{draw(page["picture"], self.drawings, 400, 300)}
<p>{lead}</p><p>{self.link(page["slug"], "Leer más", "")}</p></section>
<section><h2>Temas</h2>{self.topic_list("")}</section></div>"""
        return self.layout(NAME, main, "./")

    def all_pages(self):
        groups = "".join(f'<h2>{self.topic_link(c, "../")}</h2><ul class="words">'
                         + "".join(f"<li>{self.link(s, title_of(s), '../')}</li>" for s in slugs) + "</ul>"
                         for c, slugs in self.groups())
        return self.layout(f"Todas las páginas - {NAME}", f'<h1>Todas las páginas</h1><p id="progress" hidden></p>{groups}', "../")

    def wanted(self):
        rows = "".join(f"<li>{self.link(s, title_of(s), '../')} <small>desde {self.links(by, '../')}</small></li>"
                       for s, by in self.missing)
        body = ("<p>Estas páginas todavía no existen. Las más necesarias están primero.</p>"
                f"<ol>{rows}</ol>") if rows else "<p>No falta ninguna página. Todos los enlaces tienen su página.</p>"
        main = f"<h1>Páginas que faltan</h1>{body}"
        return self.layout(f"Páginas que faltan - {NAME}", main, "../", index=False)

    def progress(self):
        rows = read_progress()
        written, missing = len(self.pages), len(self.missing)
        if not rows or rows[-1][1:] != (written, missing):
            rows = [r for r in rows if r[1] != written] + [(datetime.date.today().isoformat(), written, missing)]
        peak = max(rows, key=lambda r: r[2])
        rate = added_per_page(rows)
        if not missing:
            turn = f"¡No falta ninguna página! El punto más alto fue de {peak[2]} páginas que faltan, con {peak[1]} páginas escritas."
            rate = None
        elif missing < peak[2]:
            turn = f"La lista ya baja. Su punto más alto fue de {peak[2]} páginas que faltan, con {peak[1]} páginas escritas."
        else:
            turn = "La lista todavía sube. El punto más alto es hoy."
        if rate is not None:
            turn += f" En las últimas páginas, cada página nueva cambia la lista en <b>{rate:+.1f}</b>.".replace(f"{rate:+.1f}", f"{rate:+.1f}".replace(".", ","))
        table = "".join(f"<tr><td>{d}</td><td>{w}</td><td>{m}</td></tr>" for d, w, m in reversed(rows))
        main = f"""<h1>Progreso</h1>
<dl class="counts"><div><dt>Páginas escritas</dt><dd>{written}</dd></div><div><dt>Páginas que faltan</dt><dd>{missing}</dd></div></dl>
<p>{turn}</p>
{progress_chart(rows)}
<table class="rows"><thead><tr><th>Fecha</th><th>Escritas</th><th>Faltan</th></tr></thead><tbody>{table}</tbody></table>
<p><a href="../faltan/">Ver las páginas que faltan</a></p>"""
        return self.layout(f"Progreso - {NAME}", main, "../", index=False)

    def search_index(self):
        """Each page with the words that link to it, so “duermen” finds “Dormir”."""
        words = {slug: {slug.replace("_", " ")} for slug in self.pages}
        for page in self.pages.values():
            for text in page_texts(page):
                for shown, target in links_in(text):
                    if target in words:
                        words[target].add(shown)
        rows = [[title_of(s), quote(s), sorted({fold(w) for w in words[s]}), topic_slug(self.pages[s]["category"])] for s in sorted(self.pages, key=fold)]
        return "const PAGES = " + json.dumps(rows, ensure_ascii=False) + ";\n"

    def files(self):
        out = {}
        for slug, page in self.pages.items():
            try:
                out[f"wiki/{slug}/index.html"] = self.article(page)
            except PageError as e:
                raise PageError(f"content/{slug}.md: {e}") from None
            for names in (recorded_clips(page) or {}).values():
                for name in names:
                    out[f"audio/{slug}/{name}"] = (AUDIO / slug / name).read_bytes()
        out |= {"index.html": self.home(), "todas/index.html": self.all_pages(), "faltan/index.html": self.wanted(),
                "progreso/index.html": self.progress(),
                "assets/pages.js": self.search_index()}
        for category, slugs in self.groups():
            out[f"tema/{topic_slug(category)}/index.html"] = self.topic(category, slugs)
        for slug, by in self.missing:
            out[f"wiki/{slug}/index.html"] = self.not_written(slug, by)
        for name in ("style.css", "app.js"):
            out[f"assets/{name}"] = (ASSETS / name).read_bytes()
        for path in (ASSETS / "icons").iterdir():
            if path.suffix in (".svg", ".png"):
                out[f"assets/icons/{path.name}"] = path.read_bytes()
        out["manifest.webmanifest"] = manifest()
        return out


# ---------- Commands ----------

def build():
    site = Site()
    record_progress(len(site.pages), len(site.missing))
    files = {SITE / name: data if isinstance(data, bytes) else data.encode() for name, data in site.files().items()}
    for path, data in files.items():
        if not path.exists() or path.read_bytes() != data:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    keep = {unicodedata.normalize("NFC", str(p)) for p in files}
    for path in sorted(SITE.rglob("*"), reverse=True):
        if path.is_file() and unicodedata.normalize("NFC", str(path)) not in keep:
            path.unlink()
        elif path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    return site


def snapshot():
    return {p: p.stat().st_mtime_ns for d in (CONTENT, ASSETS, AUDIO) for p in d.rglob("*") if p.is_file()}


class Preview(SimpleHTTPRequestHandler):
    lock, seen, error = threading.Lock(), None, None

    def do_GET(self):
        if self.path.split("?")[0].endswith("/"):
            with Preview.lock:
                now = snapshot()
                if now != Preview.seen:
                    try:
                        build()
                        Preview.error = None
                    except PageError as e:
                        Preview.error = str(e)
                        print(f"Problem: {e}")
                    Preview.seen = now
            if Preview.error:
                body = f"<!doctype html><meta charset=utf-8><h1>This page has a mistake</h1><p>{escape(Preview.error)}".encode()
                self.send_response(500)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, *args):
        pass


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    try:
        if command == "build":
            site = build()
            print(f"Built {len(site.pages)} pages in site/. {len(site.missing)} linked pages are not written yet.")
        elif command == "missing":
            pages = load_pages()
            for slug, by in missing_pages(pages):
                print(f"{len(by):3}  {slug}  (from {', '.join(by)})")
            lost = unreachable(pages, FEATURED if FEATURED in pages else next(iter(pages)))
            print(f"\nNo link leads to: {', '.join(lost)}" if lost else "\nEvery page can be reached by clicking links.")
        elif command == "serve":
            SITE.mkdir(exist_ok=True)
            server = ThreadingHTTPServer(("127.0.0.1", 8000), partial(Preview, directory=str(SITE)))
            print("Preview at http://localhost:8000 (Ctrl+C to stop)", flush=True)
            server.serve_forever()
        else:
            sys.exit(__doc__.strip())
    except PageError as e:
        sys.exit(f"Problem: {e}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
