#!/usr/bin/env python3
"""Click-to-edit wording editor for a static HTML site (Python 3.9+, no installs).

Usage:
    python3 edit.py [SITE_FOLDER] [--port 8765] [--no-browser]

Opens the site in your browser. Click any text to change it, then Save (or Ctrl+S).
  - Bold, italic and links from the toolbar; Shift+Enter for a line break.
  - Double-click a picture to replace it (the new file is copied into img/).
  - Change the footer on one page and Save offers to apply it to every page.
  - Before each save, the old page is copied to SITE_FOLDER/.backup/.
Runs only on this computer (127.0.0.1). Keep this file outside the folder you
upload to your web host, and don't upload the .backup folder.
"""
import argparse, datetime, json, mimetypes, re, sys, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(".")
FOOTER_RE = re.compile(r"<footer\b.*?</footer>", re.S | re.I)
IMG_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"}

EDITOR = r"""<style data-editor>
html.__editing [data-ed]:hover{outline:1px dashed #e8251a;outline-offset:2px}
html.__editing [data-ed]:focus{outline:2px solid #e8251a;outline-offset:2px}
html.__editing main img{cursor:copy}
body{padding-bottom:64px!important}
#__ed{position:fixed;left:0;right:0;bottom:0;z-index:2147483647;display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:8px 12px;background:#0c0e10;color:#f2f4f6;font:14px/1.3 system-ui,sans-serif;box-shadow:0 -1px 0 #333}
#__ed button{font:inherit;min-height:36px;padding:0 12px;border:1px solid #555;background:#1b1f23;color:#f2f4f6;cursor:pointer}
#__ed button:hover{border-color:#aaa}
#__ed .msg{flex:1;min-width:12em;padding:0 8px;color:#a9b2ba}
#__ed.dirty .msg{color:#ffb4ae}
#__ed .save{background:#e8251a;border-color:#e8251a;font-weight:700}
#__ed .t{font-weight:700;padding-right:6px}
</style><div data-editor id="__ed"><span class="t">Edit mode</span><button data-cmd="bold" title="Bold"><b>B</b></button><button data-cmd="italic" title="Italic"><i>I</i></button><button data-act="link">Link</button><button data-act="unlink">Unlink</button><button data-cmd="undo">Undo</button><button data-cmd="redo">Redo</button><span class="msg">Click any text to edit. Double-click a picture to replace it. Ctrl+S saves.</span><button data-act="toggle">Preview</button><button data-act="save" class="save">Save</button></div><script data-editor>
(() => {
  const SEL = 'main h1,main h2,main h3,main p,main li,main td:not(.barcell),main th:not(.barcell),main figcaption,main small,main .figs b,main .figs span,main a.btn,main .key,footer p';
  const bar = document.getElementById('__ed'), msg = bar.querySelector('.msg'), tog = bar.querySelector('[data-act=toggle]');
  const eds = [];
  let dirty = false, footerDirty = false, on = true, target = null;

  document.querySelectorAll(SEL).forEach(el => {
    if (el.closest('svg') || (el.parentElement && el.parentElement.closest('[data-ed]'))) return;
    el.setAttribute('data-ed', ''); eds.push(el);
  });

  const status = t => { msg.textContent = t || (dirty ? 'Unsaved changes' : 'All changes saved'); bar.classList.toggle('dirty', dirty); };
  const mark = node => { dirty = true; if (node && node.closest && node.closest('footer')) footerDirty = true; status(); };
  const inEd = n => n && n.closest && n.closest('[data-ed]');

  function setOn(v) {
    on = v;
    eds.forEach(el => { if (v) { el.contentEditable = 'true'; el.spellcheck = true; } else { el.removeAttribute('contenteditable'); el.removeAttribute('spellcheck'); } });
    document.documentElement.classList.toggle('__editing', v);
    tog.textContent = v ? 'Preview' : 'Edit';
    bar.querySelector('.t').textContent = v ? 'Edit mode' : 'Preview';
  }

  document.addEventListener('input', e => { if (inEd(e.target)) mark(e.target); });
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); return; }
    if (e.key === 'Enter' && on && inEd(e.target)) {
      e.preventDefault();
      if (e.shiftKey && !document.execCommand('insertLineBreak')) document.execCommand('insertHTML', false, '<br>');
    }
  });
  document.addEventListener('paste', e => {
    if (!on || !inEd(e.target)) return;
    e.preventDefault();
    const t = (e.clipboardData || window.clipboardData).getData('text/plain').replace(/\s*\n\s*/g, ' ');
    document.execCommand('insertText', false, t);
  });
  document.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a');
    if (on && a && inEd(a)) e.preventDefault();
  }, true);
  window.addEventListener('beforeunload', e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });

  bar.addEventListener('mousedown', e => { if (e.target.closest('button')) e.preventDefault(); });
  bar.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    const sel = window.getSelection(), node = sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement);
    if (b.dataset.cmd) { document.execCommand(b.dataset.cmd); if (inEd(node)) mark(node); return; }
    const act = b.dataset.act;
    if (act === 'toggle') setOn(!on);
    else if (act === 'save') save();
    else if (act === 'link' || act === 'unlink') {
      if (!inEd(node) || sel.isCollapsed && act === 'link') { status('First select the words to link.'); return; }
      if (act === 'unlink') { document.execCommand('unlink'); mark(node); return; }
      const url = prompt('Link address (https://..., mailto:..., or a page such as data.html):', 'https://');
      if (url && url !== 'https://') { document.execCommand('createLink', false, url.trim()); mark(node); }
    }
  });

  const pick = document.createElement('input');
  pick.type = 'file'; pick.accept = 'image/*';
  document.querySelectorAll('main img').forEach(img => img.addEventListener('dblclick', () => {
    if (!on) return; target = img; pick.value = ''; pick.click();
  }));
  pick.addEventListener('change', async () => {
    const f = pick.files[0]; if (!f || !target) return;
    status('Uploading ' + f.name + '...');
    try {
      const r = await fetch('/__upload?name=' + encodeURIComponent(f.name), { method: 'POST', body: f });
      const j = await r.json(); if (!r.ok) throw new Error(j.error);
      const depth = location.pathname.split('/').length - 2;
      target.addEventListener('load', () => { target.setAttribute('width', target.naturalWidth); target.setAttribute('height', target.naturalHeight); }, { once: true });
      target.removeAttribute('srcset');
      target.src = '../'.repeat(depth) + j.src;
      const alt = prompt('Describe the new picture in a few words (for search engines and screen readers):', target.alt);
      if (alt !== null) target.alt = alt.trim();
      mark(target);
    } catch (err) { status('Picture not replaced: ' + err.message); }
  });

  function cleanHTML() {
    const c = document.documentElement.cloneNode(true);
    c.querySelectorAll('[data-editor]').forEach(n => n.remove());
    c.querySelectorAll('[data-ed]').forEach(n => { n.removeAttribute('data-ed'); n.removeAttribute('contenteditable'); n.removeAttribute('spellcheck'); });
    c.classList.remove('__editing'); if (!c.getAttribute('class')) c.removeAttribute('class');
    const b = c.querySelector('body'); if (b && b.getAttribute('style') === '') b.removeAttribute('style');
    return c;
  }

  async function save() {
    if (!dirty) { status('Nothing to save'); return; }
    const c = cleanHTML();
    let footer = null;
    if (footerDirty && c.querySelector('footer') && confirm('You changed the footer. Apply the same footer to every page?')) footer = c.querySelector('footer').outerHTML;
    const page = decodeURIComponent(location.pathname.replace(/^\/+/, '')) || 'index.html';
    status('Saving...');
    try {
      const r = await fetch('/__save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ page, html: '<!DOCTYPE html>\n' + c.outerHTML + '\n', footer }) });
      const j = await r.json(); if (!r.ok) throw new Error(j.error);
      dirty = false; footerDirty = false; status('Saved ' + j.saved.join(', '));
    } catch (err) { status('Save failed: ' + err.message); }
  }

  setOn(true);
})();
</script>"""


def stamp():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def backup(f: Path):
    bdir = ROOT / ".backup"
    bdir.mkdir(exist_ok=True)
    rel = f.relative_to(ROOT).as_posix().replace("/", "__")
    dest, n = bdir / f"{rel}.{stamp()}", 2
    while dest.exists():
        dest, n = bdir / f"{rel}.{stamp()}-{n}", n + 1
    dest.write_bytes(f.read_bytes())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def json(self, code, obj):
        self.reply(code, json.dumps(obj).encode())

    def local(self, rel: str):
        f = (ROOT / unquote(rel).lstrip("/")).resolve()
        if f != ROOT and ROOT not in f.parents:
            return None
        return f / "index.html" if f.is_dir() else f

    def do_GET(self):
        f = self.local(urlparse(self.path).path)
        if f is None or not f.is_file():
            return self.reply(404, b"Not found", "text/plain")
        data = f.read_bytes()
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if f.suffix.lower() in (".html", ".htm"):
            html = data.decode("utf-8")
            i = html.lower().rfind("</body>")
            html = html[:i] + EDITOR + html[i:] if i >= 0 else html + EDITOR
            data, ctype = html.encode("utf-8"), "text/html; charset=utf-8"
        elif ctype.startswith("text/") or ctype.endswith(("javascript", "svg+xml")):
            ctype += "; charset=utf-8"
        self.reply(200, data, ctype)

    def do_POST(self):
        u = urlparse(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            if u.path == "/__save":
                self.save(json.loads(body))
            elif u.path == "/__upload":
                self.upload(parse_qs(u.query).get("name", ["picture"])[0], body)
            else:
                self.json(404, {"error": "unknown request"})
        except Exception as e:  # report any problem to the browser's status bar
            self.json(500, {"error": str(e)})

    def save(self, req):
        f = self.local(req.get("page", ""))
        if f is None or f.suffix.lower() not in (".html", ".htm") or not f.is_file():
            return self.json(400, {"error": "not a page in the site folder"})
        html = re.sub(r"(<html[^>]*>)<head>", r"\1\n<head>", req["html"], count=1)
        html = re.sub(r"\s*</body>\s*</html>\s*$", "\n</body>\n</html>\n", html)
        backup(f)
        f.write_text(html, encoding="utf-8")
        saved = [f.relative_to(ROOT).as_posix()]
        footer = req.get("footer")
        if footer:
            for g in sorted(ROOT.rglob("*.htm*")):
                if g == f or ".backup" in g.parts:
                    continue
                text = g.read_text(encoding="utf-8")
                new = FOOTER_RE.sub(lambda m: footer, text, count=1)
                if new != text:
                    backup(g)
                    g.write_text(new, encoding="utf-8")
                    saved.append(g.relative_to(ROOT).as_posix())
        print("Saved:", ", ".join(saved))
        self.json(200, {"saved": saved})

    def upload(self, name, data):
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).name).strip("-.") or "picture.jpg"
        stem, ext = Path(name).stem, Path(name).suffix.lower()
        if ext not in IMG_EXT:
            return self.json(400, {"error": "use a JPG, PNG, GIF, WebP or SVG file"})
        (ROOT / "img").mkdir(exist_ok=True)
        dest, n = ROOT / "img" / f"{stem}{ext}", 2
        while dest.exists():
            dest, n = ROOT / "img" / f"{stem}-{n}{ext}", n + 1
        dest.write_bytes(data)
        print("Added picture:", dest.relative_to(ROOT).as_posix())
        self.json(200, {"src": dest.relative_to(ROOT).as_posix()})


def main():
    global ROOT
    ap = argparse.ArgumentParser(description="Click-to-edit wording editor for a static HTML site.")
    ap.add_argument("folder", nargs="?", default=".", help="site folder (default: current folder)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    a = ap.parse_args()
    ROOT = Path(a.folder).resolve()
    if not (ROOT / "index.html").is_file():
        sys.exit(f"No index.html in {ROOT}. Pass the site folder, e.g.  python3 edit.py ~/tbmnav/site")
    for port in range(a.port, a.port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    else:
        sys.exit("No free port found.")
    url = f"http://127.0.0.1:{port}/"
    print(f"Editing {ROOT}\nOpen {url}  (Ctrl+C here to stop)")
    if not a.no_browser:
        threading.Timer(0.6, webbrowser.open, [url]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
