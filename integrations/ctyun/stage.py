"""Build the same-origin console without editing vendor bundles."""
from pathlib import Path
from shutil import copytree

root = Path(__file__).resolve().parent
out = root/'dist'
copytree(root/'web',out,dirs_exist_ok=True,ignore=lambda *_: ['Dockerfile','default.conf.template','50x.html'])
for path in out.rglob('*'):
    if path.suffix not in ('.js','.html','.css'):
        continue
    src = path.read_text().replace('/clouds/', '/wing/clouds/').replace('"/assets/', '"/wing/assets/')
    src = src.replace('ua=function(e){return`/`+e}', 'ua=function(e){return`/wing/`+e}')
    if path.suffix == '.html':
        if path.name == "index.html":
            src = src.replace("</head>", '<link rel="stylesheet" href="/wing/embedded.css"></head>')
        src = src.replace('<head>', '<head><script src="/wing/session.js"></script>').replace('src="/parent.js"','src="/wing/parent.js"').replace('src="/bridge.js"', 'src="/wing/bridge.js"').replace('src="/proxy.js"', 'src="/wing/proxy.js"')
    path.write_text(src)
(out/'parent.js').write_text('window.nkParent=location.origin')
(out/'session.js').write_bytes((root/'session.js').read_bytes())

(out/'embedded.css').write_bytes((root/'embedded.css').read_bytes())
