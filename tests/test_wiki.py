import json
import struct
import sys, tempfile, unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock
from urllib.parse import unquote, urljoin

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import wiki

PAGE = "---\ncategory: Animales\npicture: cat 0 0 50 50\nalt: Un gato\nsee: pez\n---\n| Come | [peces|pez]\n\nEl *gato* bebe [agua]. ¿Duerme? ¡Sí!\n\n## Casa\nVive en [casas|casa].\n"
SMALL = PAGE.replace("see: pez\n", "").replace("[peces|pez]", "carne").replace("[agua]", "agua").replace("[casas|casa]", "[gatos|gato]")


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.found, self.ids = [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.ids += [a["id"]] if "id" in a else []
        for key in ("href", "src", "action"):
            if key in a:
                self.found.append((a[key], a.get("class")))


class Project:
    """A throwaway project, so tests never touch the real content or audio."""
    def __init__(self, **pages):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for d in ("content", "audio", "site"):
            (self.root / d).mkdir()
        for slug, text in pages.items():
            self.write(slug, text)
        self.patch = mock.patch.multiple(wiki, CONTENT=self.root / "content", AUDIO=self.root / "audio", SITE=self.root / "site",
                                         PROGRESS=self.root / "progress.csv")

    def write(self, slug, text):
        (self.root / "content" / f"{slug}.md").write_text(text, encoding="utf-8")

    def html(self, name):
        return (self.root / "site" / name).read_text(encoding="utf-8")

    def __enter__(self):
        self.patch.start()
        return self

    def __exit__(self, *_):
        self.patch.stop()
        self.tmp.cleanup()


class ParseTests(unittest.TestCase):
    def test_names_keep_their_capitals(self):
        self.assertEqual(wiki.title_of("estados_unidos"), "Estados Unidos")
        self.assertEqual(wiki.title_of("traje_de_baño"), "Traje de baño")

    def test_reads_a_page(self):
        page = wiki.parse_page("gato", PAGE)
        self.assertEqual(wiki.spoken(page), ["Gato.", "El gato bebe agua.", "¿Duerme?", "¡Sí!", "Vive en casas."])
        self.assertEqual(page["see"], ["pez"])

    def test_mistakes_are_explained(self):
        for bad, hint in [("hola", "---"), (PAGE.replace("alt: Un gato\n", ""), "alt"), (PAGE + "Sin punto\n", "end with")]:
            with self.subTest(hint), self.assertRaisesRegex(wiki.PageError, hint):
                wiki.parse_page("gato", bad)

    def test_ene_is_kept_in_page_names(self):
        self.assertNotEqual(wiki.slugify("año"), wiki.slugify("ano"))
        self.assertEqual(wiki.slugify("pa\u0301jaro"), wiki.slugify("pájaro"))


class BuildTests(unittest.TestCase):
    def test_red_link_turns_blue_when_the_page_is_added(self):
        with Project(gato=PAGE) as p:
            wiki.build()
            red = {u for u, c in Links(p.html("wiki/gato/index.html")).found if c == "new"}
            self.assertEqual(red, {"../../wiki/agua/", "../../wiki/casa/", "../../wiki/pez/"})
            self.assertIn("todavía no existe", p.html("wiki/agua/index.html"))
            p.write("agua", SMALL)
            wiki.build()
            red = {u for u, c in Links(p.html("wiki/gato/index.html")).found if c == "new"}
            self.assertEqual(red, {"../../wiki/casa/", "../../wiki/pez/"})
            self.assertNotIn("todavía no existe.", p.html("wiki/agua/index.html"))

    def test_removed_pages_leave_no_files(self):
        with Project(gato=SMALL, pez=SMALL) as p:
            wiki.build()
            (p.root / "content/pez.md").unlink()
            wiki.build()
            self.assertFalse((p.root / "site/wiki/pez").exists())

    def test_text_is_escaped(self):
        with Project(gato=SMALL + "\n## <script>\nUno <b> dos.\n") as p:
            wiki.build()
            self.assertNotIn("<h2><script>", p.html("wiki/gato/index.html"))

    def test_unknown_drawing_names_the_file(self):
        with Project(gato=SMALL.replace("cat 0", "no-such-drawing 0")):
            with self.assertRaisesRegex(wiki.PageError, "gato.md.*no-such-drawing"):
                wiki.build()

    def test_listening_appears_only_when_every_clip_exists(self):
        with Project(gato=SMALL) as p:
            folder = p.root / "audio/gato"
            folder.mkdir()
            page = wiki.load_pages()["gato"]
            names = [wiki.clip_name(t, wiki.VOICE, s) for s in wiki.SPEEDS for t in wiki.spoken(page)]
            for name in names[1:]:
                (folder / name).write_bytes(b"x")
            wiki.build()
            self.assertNotIn('id="listen"', p.html("wiki/gato/index.html"))
            (folder / names[0]).write_bytes(b"x")
            wiki.build()
            self.assertIn('id="listen"', p.html("wiki/gato/index.html"))


class ExploreTests(unittest.TestCase):
    def test_finds_pages_no_link_leads_to(self):
        with Project(gato=PAGE, pez=SMALL, esqui=SMALL):
            self.assertEqual(wiki.unreachable(wiki.load_pages(), "gato"), ["esqui"])

    def test_topic_links_go_through_the_whole_topic(self):
        with Project(**{f"p{n:02}": SMALL for n in range(30)}):
            site = wiki.Site()
            seen, queue = {"p00"}, ["p00"]
            while queue:
                new = set(site.neighbours(site.pages[queue.pop()])) - seen
                seen |= new
                queue += new
            self.assertEqual(seen, set(site.pages))


class RealContentTests(unittest.TestCase):
    def test_every_page_can_be_reached_by_clicking_links(self):
        self.assertEqual(wiki.unreachable(wiki.load_pages(), wiki.FEATURED), [])

    def test_every_link_on_the_real_site_works(self):
        files = wiki.Site().files()
        html = {k: Links(v) for k, v in files.items() if k.endswith(".html")}
        for name, page in html.items():
            for link, _ in page.found:
                path, _, anchor = unquote(urljoin("http://x/" + name, link)).removeprefix("http://x/").partition("#")
                path += "index.html" if path == "" or path.endswith("/") else ""
                self.assertIn(path, files, f"{name} links to {link}")
                if anchor:
                    self.assertIn(anchor, html[path].ids, f"{name} links to {link}")



class Progress(unittest.TestCase):
    def test_a_row_is_added_only_when_the_page_count_changes(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(wiki, "PROGRESS", Path(d) / "p.csv"):
            for counts in ((2, 5), (2, 5), (2, 4), (3, 9)):
                wiki.record_progress(*counts)
            self.assertEqual([r[1:] for r in wiki.read_progress()], [(2, 4), (3, 9)])

    def test_added_per_page_turns_negative_when_the_list_shrinks(self):
        rows = [("d", 10, 100), ("d", 50, 180), ("d", 90, 160)]
        self.assertEqual(wiki.added_per_page(rows[:1]), None)
        self.assertEqual(wiki.added_per_page(rows[:2]), 2)
        self.assertEqual(wiki.added_per_page(rows), -0.5)

    def test_question_inside_a_sentence_does_not_split_it(self):
        text = "«¿Qué haces?» es una pregunta. En peligro, gritamos: «¡Ayuda!». [Vamos|ir] a [casa]."
        self.assertEqual(len(wiki.sentences(text)), 3)


class Topics(unittest.TestCase):
    def test_every_page_is_on_its_topic_page_and_home_lists_every_topic(self):
        site = wiki.Site()
        files, home = site.files(), Links(site.home()).found
        for category, slugs in site.groups():
            name = f"tema/{wiki.topic_slug(category)}/"
            self.assertIn(name, [href for href, _ in home])
            shown = [unquote(href) for href, _ in Links(files[name + "index.html"]).found]
            for slug in slugs:
                self.assertIn(f"../../wiki/{slug}/", shown)
                self.assertIn(f"../../{name}", [h for h, _ in Links(files[f"wiki/{slug}/index.html"]).found])


class AppIcon(unittest.TestCase):
    def test_every_page_names_the_icon_and_the_files_exist_at_the_stated_size(self):
        files = wiki.Site().files()
        for name in ("index.html", "wiki/gato/index.html", "tema/animales/index.html"):
            root = "../" * name.count("/") or "./"
            self.assertIn(f'href="{root}manifest.webmanifest"', files[name])
            self.assertIn(f'href="{root}assets/icons/apple-touch-icon.png"', files[name])
        sizes = {i["src"]: i["sizes"] for i in json.loads(files["manifest.webmanifest"])["icons"]}
        for path, size in {**sizes, "assets/icons/apple-touch-icon.png": "180x180"}.items():
            width, height = struct.unpack(">II", files[path][16:24])
            self.assertEqual(f"{width}x{height}", size)


if __name__ == "__main__":
    unittest.main()
