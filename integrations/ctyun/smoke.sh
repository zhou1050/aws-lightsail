#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/api"
export PATH="$(pg_config --bindir):$PATH"
tmp=$(mktemp -d)
chown postgres "$tmp"
cleanup() {
  if [[ -n ${pid:-} ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" || true; fi
  runuser -u postgres -- pg_ctl -D "$tmp/db" -m fast stop >/dev/null || true
  [[ "$tmp" == /tmp/tmp.* ]] && rm -rf -- "$tmp"
}
trap cleanup EXIT
export INIT_ACCOUNT=test_ops INIT_PASSWORD="Xy9$(openssl rand -hex 15)" ADMIN_PHONES=test_ops
export HOST=127.0.0.1 PORT=37181 CTYUN_OFFLINE=true MASTER_KEY=$(openssl rand -base64 32)
export DATABASE_URL="postgres://postgres:$INIT_PASSWORD@127.0.0.1:37182/postgres"
printf '%s\n' "$INIT_PASSWORD" > "$tmp/pw"
chown postgres "$tmp/pw"
runuser -u postgres -- initdb -D "$tmp/db" --auth=scram-sha-256 --pwfile="$tmp/pw" >/dev/null
runuser -u postgres -- pg_ctl -D "$tmp/db" -o "-k $tmp -p 37182 -h 127.0.0.1" -l "$tmp/db.log" start
node prepare.mjs
node dist/runtime.js >"$tmp/app.log" 2>&1 &
pid=$!
for i in {1..40}; do
  kill -0 "$pid" || { tail -c 800 "$tmp/app.log"; exit 1; }
  if curl -fs http://127.0.0.1:37181/api/health; then break; fi
  sleep .25
done
kill -0 "$pid"
node --input-type=module <<'JS'
import assert from 'node:assert/strict'
const base='http://127.0.0.1:37181/api'
let cookie=''
async function call(path, body, code=200) {
 const res=await fetch(base+path,{method:body?'POST':'GET',headers:{cookie,'x-app':'1',...(body?{'content-type':'application/json'}:{})},body:body?JSON.stringify(body):undefined})
 console.log(path,res.status)
 assert.equal(res.status,code)
 if(res.headers.has('set-cookie')) cookie=res.headers.get('set-cookie').split(';')[0]
 return res.json()
}
await call('/cloud/state',null,401)
await call('/auth/login',{phone:process.env.INIT_ACCOUNT,password:process.env.INIT_PASSWORD})
assert.deepEqual(await call('/cloud/state'),{accounts:[],servers:[]})
const tasks = await call('/tasks')
const scope='*', action='save', mode='strict'
await call('/nk/proxy',{scope,action,mode:'direct'},400)
await call('/nk/proxy',{scope,action,mode,primary:'socks5://127.0.0.1:1080'},400)
await call('/nk/proxy',{scope,action,mode,primary:'socks5://mock:private@8.8.8.8:1080'})
const state=await call('/nk/proxy')
assert.equal(state.routes['*'].mode,'strict')
assert.ok(!JSON.stringify(state).includes('private'))
await call('/nk/proxy',{scope,action:'check'},400)
await call('/cloud/accounts/demo/ctyun-multi-ip/regions',null,403)
await call('/cloud/accounts',{},400)
await call('/cloud/accounts/demo/ctyun-multi-ip/quote',{},400)
await call('/cloud/accounts/demo/ctyun-multi-ip',{},400)
assert.deepEqual(await call('/tasks'),tasks)
await call('/cloud/servers/action',{ids:[],action:'start'},400)
await call('/auth/logout',{})
await call('/nk/proxy',null,401)
await call('/cloud/state',null,401)
JS
