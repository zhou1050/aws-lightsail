import sys
sys.stdout.reconfigure(encoding='utf-8')
from playwright.sync_api import sync_playwright
from pathlib import Path
from urllib.parse import urlsplit
import mimetypes
with sync_playwright() as pw:
 b=pw.chromium.launch(channel="chrome")
 p=b.new_page()
 p.set_default_timeout(4500)
 errors=[]
 p.on('pageerror',lambda e: errors.append(str(e)))
 def handler(r):
  u=urlsplit(r.request.url)
  if u.hostname!="localhost":return r.abort()
  ct=u.port==18443
  if u.path=="/parent.js":return r.fulfill(body='window.nkParent="https://localhost:8443"',content_type='application/javascript')
  if u.path.startswith('/api/'):
   data={'username':'admin','is_admin':True} if not ct else {'user':{'phone':'demo','isAdmin':True,'ipTools':True}}
   if u.path.endswith('/cloud/state'):data={'accounts':[],'servers':[dict(accountId='demo',provider='ctyun',instanceId='demo-123',region='r1',publicIp='192.0.2.1',name='demo',secret='never_export')]}
   if u.path.endswith('/tasks'):data={'tasks':[]}
   if not ct and not u.path.endswith('/me'):data={'assets':[],'paths':[]} if 'assets' in u.path else []
   if 'import' in u.path:
    assert 'never_export' not in r.request.post_data
    assert not r.request.post_data_json['apply']
    data=[dict(instance_id='demo-123',action='create')]
   return r.fulfill(json=data)
  f=Path('integrations/ctyun/web' if ct else 'frontend/dist')/(u.path[1:] if '.' in u.path else 'index.html')
  if not f.is_file():return r.abort()
  r.fulfill(path=str(f),content_type='application/javascript' if f.suffix=='.js' else mimetypes.guess_type(f.name)[0] or 'text/plain')
 p.route('**/*',handler)
 p.add_init_script("if(location.port==='8443')localStorage.setItem('token','test')")
 p.goto('https://localhost:8443/ctyun')
 p.locator('iframe').wait_for()
 for label in ['概览与续费','账号与批量开通','实例运维','任务日志','IP 黑名单']:
  p.get_by_text(label,exact=True).first.click()
  p.wait_for_timeout(400)
  print(p.frames[-1].url,p.frames[-1].locator('body').inner_text()[:45])
 p.get_by_text('导入到资产').click()
 p.wait_for_timeout(600)
 print(p.url,p.locator('body').inner_text()[-200:])
 p.locator('.ant-modal:visible .ant-modal-footer button').first.click()
 p.wait_for_timeout(400)
 print(p.url,p.locator('.ant-modal').last.inner_text()[:180])
 assert not errors,errors
 assert 'demo-123' in p.locator('.ant-modal').last.inner_text()
 b.close()
