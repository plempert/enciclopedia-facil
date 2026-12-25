#!/usr/bin/env python3
"""Record wiki pages with Google Chirp 3 HD voices, one MP3 per sentence.

  python3 record.py --set-key          save your API key (typed input stays hidden)
  python3 record.py gato --dry-run     show what would be recorded, without calling Google
  python3 record.py gato               record it, then reload the wiki to hear it

The site plays a page once all its clips exist. audio/<page>/index.html compares voices.
"""
import argparse, base64, getpass, html, json, os, sys, time
import urllib.error, urllib.request
from pathlib import Path

from wiki import AUDIO, LOCALE, SPEEDS, VOICE, clip_name, load_pages, plain, spoken

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".env"
URL = "https://texttospeech.googleapis.com/v1/text:synthesize"


def set_key():
    key = getpass.getpass("Paste your Google API key (it stays hidden), then press Return: ").strip()
    if not key:
        sys.exit("No key entered. Nothing was saved.")
    fd = os.open(ENV, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"GOOGLE_TTS_KEY={key}\n")
    ENV.chmod(0o600)
    print("Saved. Only your Mac account can read it, and git ignores it.")


def get_key():
    key = os.environ.get("GOOGLE_TTS_KEY", "")
    if not key and ENV.exists():
        for line in ENV.read_text().splitlines():
            if line.startswith("GOOGLE_TTS_KEY="):
                key = line.split("=", 1)[1].strip()
    if not key:
        sys.exit("No key found. Run: python3 record.py --set-key")
    return key


def synthesize(text, voice, rate, key):
    body = {
        "input": {"text": text},
        "voice": {"languageCode": LOCALE, "name": f"{LOCALE}-Chirp3-HD-{voice}"},
        "audioConfig": {"audioEncoding": "MP3", "speakingRate": rate},
    }
    req = urllib.request.Request(URL, json.dumps(body).encode(), {
        "Content-Type": "application/json", "x-goog-api-key": key})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return base64.b64decode(json.load(r)["audioContent"])
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < 3:
                time.sleep(2 ** (attempt + 1))
                continue
            try:
                message = json.load(e)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = e.reason
            sys.exit(f"Google refused the request ({e.code}): {message}")
        except urllib.error.URLError as e:
            sys.exit(f"Could not reach Google: {e.reason}")


def player(page, voices, out):
    """A self-contained page: the clips are embedded, so it plays anywhere it is opened."""
    def embed(name):
        return "data:audio/mpeg;base64," + base64.b64encode((out / name).read_bytes()).decode()
    tracks = {f"{v}-{s}": [embed(clip_name(t, v, s)) for t in spoken(page)] for v in voices for s in SPEEDS}
    buttons = "".join(
        f'<p><b>{html.escape(v)}</b> ' + " ".join(
            f'<button data-t="{html.escape(v)}-{s}">{s.capitalize()}</button>' for s in SPEEDS) + "</p>"
        for v in voices)
    i, body = 1, f'<h1><span data-i="0">{html.escape(page["title"])}</span></h1>'
    for sec in page["sections"]:
        if sec["heading"]:
            body += f'<h2>{html.escape(sec["heading"])}</h2>'
        body += "<p>"
        for t in (plain(s) for par in sec["paragraphs"] for s in par):
            body += f'<span data-i="{i}">{html.escape(t)}</span> '
            i += 1
        body += "</p>"
    return f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{html.escape(page["title"])}: voices</title>
<style>body{{font:17px/1.6 system-ui,sans-serif;color:#202122;background:#fff;max-width:760px;margin:32px auto;padding:0 20px}}
h1,h2{{font-family:Georgia,serif;font-weight:400;border-bottom:1px solid #a2a9b1}}button{{font:inherit;min-height:44px;padding:0 16px;margin-right:6px}}
[aria-pressed=true]{{background:#36c;color:#fff}}span{{cursor:pointer}}.on{{background:#fff0b3}}#pick{{background:#f8f9fa;border:1px solid #a2a9b1;padding:4px 16px}}</style>
<div id="pick" lang="en"><p>Pick a voice to hear the page. Click any sentence to hear it alone. <button id="stop">Stop</button></p>{buttons}</div>
{body}
<script>
const T={json.dumps(tracks)},A=new Audio(),S=[...document.querySelectorAll('[data-i]')],B=[...document.querySelectorAll('[data-t]')];
let t=B[0].dataset.t,all=false,i=0;
function mark(n){{S.forEach((s,k)=>s.classList.toggle('on',k===n))}}
function play(n){{i=n;mark(n);A.src=T[t][n];A.play()}}
A.onended=()=>all&&i+1<S.length?play(i+1):mark(-1);
B.forEach(b=>b.onclick=()=>{{t=b.dataset.t;all=true;B.forEach(x=>x.setAttribute('aria-pressed',x===b));play(0)}});
S.forEach((s,n)=>s.onclick=()=>{{all=false;play(n)}});
document.getElementById('stop').onclick=()=>{{A.pause();mark(-1)}};
</script></html>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("page", nargs="?", help="a page name from content/, such as gato")
    ap.add_argument("--voices", nargs="+", default=[VOICE])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--set-key", action="store_true")
    a = ap.parse_args()
    if a.set_key:
        return set_key()
    if not a.page:
        ap.error("give a page name, such as gato")
    pages = load_pages()
    if a.page not in pages:
        sys.exit(f"There is no page called {a.page}.")
    page = pages[a.page]
    out = AUDIO / a.page
    jobs = [(t, v, s, out / clip_name(t, v, s)) for v in a.voices for s in SPEEDS for t in spoken(page)]
    todo = [j for j in jobs if not j[3].exists()]
    print(f"{len(todo)} clips to record, {sum(len(j[0]) for j in todo)} characters. {len(jobs) - len(todo)} already done.")
    if a.dry_run:
        return
    key = get_key() if todo else ""
    out.mkdir(parents=True, exist_ok=True)
    for n, (text, voice, speed, path) in enumerate(todo, 1):
        audio = synthesize(text, voice, SPEEDS[speed], key)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(audio)
        tmp.replace(path)
        print(f"  {n}/{len(todo)} {voice} {speed}: {text}")
    (out / "index.html").write_text(player(page, a.voices, out))
    print(f"Done. Open {out / 'index.html'}")


if __name__ == "__main__":
    main()
