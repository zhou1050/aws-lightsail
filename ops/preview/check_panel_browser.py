import pathlib, mimetypes, sys
from datetime import datetime, timezone
from playwright.sync_api import sync_playwright, expect
root=pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else 'frontend/dist')
base=dict(type='v2node',protocol='vless',parent_known=True,visible=False,legacy_settings=[],local_assets=[],groups=[])
nodes=[dict(base,id=1,name='Parent',host='a-very-long-example-hostname.fixture.example',children=[2],visible=True,available_status=2,groups=[5,6,7,8,9],group_names={'5':'试用','6':'Base','7':'台湾定制','8':'Micro','9':'Pro'},tags=['internal'],last_check_at='1797994097',port=443,server_port=8443,inspections=[dict(setting_id=8,ssh='healthy',service='confirmed',certificate='stale')]),dict(base,id=2,name='Child',parent_id=1,available_status=1),dict(base,id=1,type='trojan',protocol='trojan',name='Legacy',available_status=0)]
calls=[]
saved=False
configured_url=''
def handle(r):
 global saved, configured_url
 req=r.request
 path=req.url.split('mock.test')[1].split('?')[0]
 if not path.startswith('/api/'):
  target=root/(path.lstrip('/') if path.startswith('/assets/') else 'index.html')
  return r.fulfill(path=str(target),content_type=mimetypes.guess_type(target)[0])
 method=req.method
 calls.append((method,path))
 if path=='/api/auth/me': data=dict(id=1,username='fixture',is_admin=True)
 elif path=='/api/komari/connection' and method=='GET': data=dict(url=configured_url,has_key=saved)
 elif path in ['/api/komari/connection/test','/api/komari/connection']:
  if req.post_data_json['api_key']=='bad': return r.fulfill(status=502,json={'detail':'连接失败'})
  if method=='PUT':
   saved=True
   configured_url=req.post_data_json['url']
  data={'count':3}
 elif path=='/api/komari/discovery': data=dict(version='mock',nodes=[dict(uuid='fixture-node',name='未绑定测试主机'),dict(uuid='fixture-node-2',name='第二台主机')],tasks=[],candidates={})
 elif path=='/api/komari/nodes/fixture-node/latest': data=dict(status='recent',metrics=dict(cpu_pct=12.5))
 elif path=='/api/komari/nodes/fixture-node-2/latest':
  if calls.count(('GET', path)) == 1: return r.fulfill(status=502,json={'detail':'模拟失败'})
  data=dict(status='recent',metrics=dict(cpu_pct=25))
 elif path=='/api/assets': data=dict(assets=[],paths=[])
 elif path=='/api/panel-inventory': data=dict(nodes=nodes,unconfirmed=[],synced_at=datetime.now(timezone.utc).isoformat())
 elif path=='/api/panel-inventory/sync': data={'received':3}
 else: data={}
 r.fulfill(json=data)
with sync_playwright() as p:
 b=p.chromium.launch(channel='msedge')
 page=b.new_page(viewport={'width':1366,'height':850})
 page.set_default_timeout(5000)
 errors=[]
 page.on('pageerror',lambda err:errors.append(str(err)))
 page.add_init_script("localStorage.setItem('token','fixture')")
 page.route('**/*',lambda r:handle(r) if r.request.url.startswith('http://mock.test/') else r.abort())
 page.goto('http://mock.test/komari')
 page.get_by_text('Komari 连接设置').click()
 key=page.get_by_label('Komari API Key')
 address=page.get_by_label('Komari 站点地址')
 expect(address).to_have_value('')
 address.fill('https://fixture.example')
 expect(page.get_by_role('button',name='测试连接',exact=True)).to_be_disabled()
 key.fill('bad')
 page.get_by_role('button',name='测试连接',exact=True).click()
 expect(page.get_by_text('连接失败',exact=True)).to_be_visible()
 assert not saved
 key.fill('mock-key')
 page.get_by_role('button',name='测试连接',exact=True).click()
 expect(page.get_by_text('读取到 3 台设备',exact=True)).to_be_visible()
 assert not saved
 page.get_by_role('button',name='测试并保存').click()
 expect(key).to_have_value('')
 assert saved
 address.fill('https://second.example')
 expect(page.get_by_role('button',name='测试并保存')).to_be_disabled()
 key.fill('second-key')
 page.get_by_role('button',name='测试并保存').click()
 expect(key).to_have_value('')
 assert configured_url=='https://second.example'
 page.get_by_role('button',name='检查 Komari 连接').click()
 host_row=page.get_by_role('row').filter(has_text='未绑定测试主机')
 expect(host_row).to_contain_text('未关联')
 expect(host_row).to_contain_text('未读取指标')
 host_row.get_by_role('button',name='读取指标').click()
 expect(host_row).to_contain_text('12.5')
 expect(host_row).to_contain_text('近期上报')
 host_row.get_by_role('checkbox').check()
 page.get_by_role('button',name='读取所选（1）').click()
 expect(page.get_by_text('已处理 1 / 1 台',exact=True)).to_be_visible()
 page.get_by_role('button',name='读取全部（2）').click()
 expect(page.get_by_text('已处理 2 / 2 台 · 失败 1 台')).to_be_visible()
 page.get_by_role('button',name='重试失败（1）').click()
 expect(page.get_by_role('row').filter(has_text='第二台主机')).to_contain_text('25.0')
 page.goto('http://mock.test/panel-inventory')
 page.get_by_role('button',name='读取面板并保存快照').click()
 row=page.locator('tr[data-row-key="v2node:1"]').first
 expect(row).to_contain_text('试用')
 for column in ['节点序号', '父节点序号', '连接端口', '服务端口', '上报时间', '在线状态', '本地关联', '资产巡检']:
  expect(page.get_by_role('columnheader', name=column, exact=True)).to_be_visible()
 expect(row.get_by_role('cell', name='443', exact=True)).to_be_visible()
 expect(row.get_by_role('cell', name='8443', exact=True)).to_be_visible()
 assert page.get_by_role('columnheader', name='权限组', exact=True).evaluate('el => el.offsetWidth') >= 200
 expect(row.get_by_text('台湾定制', exact=True)).to_be_visible()
 headers = page.locator('.ant-table-thead th').all_text_contents()
 assert headers.index('父节点序号') == headers.index('节点序号') + 1
 assert row.evaluate('row => row.getBoundingClientRect().height') <= 52
 assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')

 expect(row.locator('.ant-tag-success').filter(has_text='可见')).to_be_visible()
 expect(row.locator('.ant-tag-success').filter(has_text='近期在线')).to_have_text('近期在线')
 expect(row.locator('.ant-tag-error').filter(has_text='有异常')).to_be_visible()
 expect(page.locator('tr[data-row-key="v2node:2"]').get_by_role('cell', name='#1', exact=True)).to_be_visible()
 legacy = page.get_by_role('row').filter(has_text='Legacy')
 expect(legacy.get_by_text('隐藏', exact=True)).to_be_visible()
 expect(legacy.locator('.ant-tag-error').filter(has_text='无近期拉取')).to_have_text('无近期拉取')
 expect(page.locator('tr[data-row-key="v2node:2"] .ant-tag-warning').filter(has_text='待上报')).to_have_text('待上报')
 row.locator('button.ant-table-row-expand-icon').click()
 expect(page.get_by_text('父节点 — · 子节点 #2')).to_be_visible()
 expect(page.get_by_text('权限组 试用、Base、台湾定制、Micro、Pro · 标签 internal')).to_be_visible()
 expect(page.locator('.ant-table-expanded-row .ant-tag-success')).to_have_text('SSH 正常')
 expect(page.locator('.ant-table-expanded-row .ant-tag-error')).to_have_text('服务 异常')
 expect(page.locator('.ant-table-expanded-row .ant-tag-warning')).to_have_text('证书 过期')
 row.get_by_role('checkbox').check()
 page.get_by_role('row').filter(has_text='Legacy').get_by_role('checkbox').check()
 page.get_by_role('button',name='历史节点删除预检（2）').click()
 dialog=page.get_by_role('dialog')
 expect(dialog).to_contain_text('订阅可见')
 expect(dialog).to_contain_text('存在父子关系')
 expect(dialog).to_contain_text('待核对外部引用')
 expect(dialog.get_by_role('button',name='确认删除')).to_have_count(0)
 expect(page.get_by_role('columnheader', name='权限组')).to_be_visible()
 expect(page.get_by_role('columnheader', name='标签')).to_be_visible()
 page.get_by_role('dialog').get_by_role('button',name='Close').click()
 page.locator('.ant-select').filter(has_text='节点类型').click()
 page.locator('.ant-select-item-option').filter(has_text='v2node').click()
 expect(page.get_by_role('row').filter(has_text='Legacy')).to_have_count(0)
 page.locator('.ant-select').filter(has_text='权限组筛选').click()
 page.locator('.ant-select-item-option').filter(has_text='试用').click()
 expect(page.get_by_role('row').filter(has_text='Child')).to_have_count(0)
 expect(row).to_contain_text('internal')
 expect(row).not_to_contain_text('1797994097')
 assert all(m!='DELETE' for m,_ in calls)
 assert not errors,errors
 print('mock browser interactions passed')
 b.close()
