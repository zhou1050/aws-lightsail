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

# Populate the vendor's own edit form in the same-origin build.
bundle, = sorted((root/'web'/'assets').glob('CloudKeys-*.js'))
generated = out/'assets'/bundle.name
source = generated.read_text()
def replace_once(old, new):
    global source
    if source.count(old) != 1:
        raise RuntimeError('Review the cloud account editor before publishing')
    source = source.replace(old,new)

replace_once(
    'function de(e){k.value=e,Object.assign(A,{remark:e.remark,ak:``,sk:``}),E.value=!0}',
    """let nkEditRequest=0,nkOriginal=null;async function de(e){
      const request=++nkEditRequest;
      try{
        const response=await fetch('/api/cloud/credentials/'+encodeURIComponent(e.id));
        if(!response.ok)throw Error('读取密钥失败');
        const keys=await response.json();
        if(request!==nkEditRequest)return;
        nkOriginal=keys;
        k.value=e;
        Object.assign(A,{remark:e.remark,ak:keys.accessKeyId,sk:keys.accessKeySecret});
        E.value=true;
      }catch(error){if(request===nkEditRequest)C.error(error.message)}
    }"""
)
replace_once('function ue(){k.value=null,','function ue(){++nkEditRequest;nkOriginal=null;k.value=null,')
replace_once('credentials:e?{accessKeyId:e,accessKeySecret:A.sk}:void 0',
             'credentials:e&&(e!==nkOriginal?.accessKeyId||A.sk!==nkOriginal?.accessKeySecret)?{accessKeyId:e,accessKeySecret:A.sk}:void 0')
replace_once('q(at,{modelValue:A.sk', 'q(p,{type:`text`,modelValue:A.sk')
renamed = generated.with_name(generated.stem+'-editor.js')
renamed.write_text(source)
generated.unlink()
for entry in (out/'assets').glob('index-*.js'):
    entry.write_text(entry.read_text().replace(bundle.name,renamed.name))

# Extend the existing instance selection toolbar in the embedded build.
bundle, = sorted((root/'web'/'assets').glob('Servers-*.js'))
generated = out/'assets'/bundle.name
source = generated.read_text()
replace_once('async function Re(e){', '''async function nkCopySelected(mode){
  const ips = new Set();
  for (const server of Z.value) {
    const primary = je(server);
    if (mode !== 'secondary' && primary) ips.add(primary);
    if (mode !== 'primary') for (const ip of Ae(server)) {
      if (ip.kind !== 'primary' && ip.publicIp !== primary) ips.add(ip.publicIp);
    }
  }
  if (!ips.size) return b.warning('所选实例没有可复制的公网 IP');
  if (await he([...ips].join('\\n'))) b.success('已复制 '+ips.size+' 个公网 IP');
  else b.error('复制失败，请检查浏览器剪贴板权限');
}
async function Re(e){''')
replace_once('R(r,{size:`small`,link:``,class:`batch-cancel`',
    '''R(r,{size:`small`,onClick:()=>nkCopySelected('primary')},{default:E(()=>[d('复制主 IP')]),_:1}),
    R(r,{size:`small`,onClick:()=>nkCopySelected('secondary')},{default:E(()=>[d('复制副 IP')]),_:1}),
    R(r,{size:`small`,onClick:()=>nkCopySelected('all')},{default:E(()=>[d('复制主副 IP')]),_:1}),
    R(r,{size:`small`,link:``,class:`batch-cancel`''')
renamed = generated.with_name(generated.stem+'-batch-copy.js')
renamed.write_text(source)
generated.unlink()
for entry in (out/'assets').glob('index-*.js'):
    entry.write_text(entry.read_text().replace(bundle.name,renamed.name))
