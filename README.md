# Enciclopedia Fácil

A Wikipedia-style encyclopedia in simple Spanish, for people learning the language. It needs only Python 3.

```bash
python3 wiki.py serve
```

Then open http://localhost:8000. Edits show up when you reload.

## Adding a page

Create `content/<concept>.md`, named after the concept (`agua.md`). Copy an existing page for the format:

- `[agua]` links to a page. `[peces|pez]` shows "peces" and links to `pez`.
- Link every noun, verb and adjective, every time. Leave only grammar words plain, such as *es*, *tiene*, *puede* and *está*, set phrases like *a veces*, and the page's own word.
- Links to pages that don't exist are red. They turn blue once the file is added.
- `*gato*` is bold. Every sentence ends with `.`, `!` or `?`.
- `| Come | [carne]` is a row in the fact box.
- `picture: cat 14 4 62 90` places a drawing from `assets/drawings.svg`: left, bottom, width and height, in percent.
- `@ cat 10 4 50 90 | Un gato.` adds a captioned picture to a section. End it with `| night` for a dark sky.

`python3 wiki.py missing` lists the red links, most wanted first, and any page that no link leads to.

Readers explore by clicking, so **every page must be linked from another article**. When you add one (`esquí`), mention it somewhere that fits (`deporte`, `nieve`). The tests fail if a page can't be reached.

## Progress

`progress.csv` gets a row each time the number of pages changes. The **Progreso** page (`/progreso/`) charts written pages against linked pages that are still missing, so you can see when the missing list starts to shrink.

## Audio

Nothing is recorded unless you run `record.py`, which calls Google and may cost money. Pages show **Escuchar** only when all their clips exist.

## Publishing

Every push to `main` runs the tests, rebuilds the site and publishes it to GitHub Pages (`.github/workflows/publish.yml`).

`python3 wiki.py build` writes the same plain files to `site/`, which any static web host can serve.

## Tests

```bash
python3 -m unittest discover tests
```
