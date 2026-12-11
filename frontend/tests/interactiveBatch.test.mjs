import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source = await readFile(new URL('../src/utils/interactiveBatch.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 } })
const { interactiveEligible, interactiveKey, appendOutput, interactiveJob } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
const row = { name: 'server', region: 'ap-east-1', credential_id: 2, state: 'running', public_ip: '192.0.2.1', blueprint_id: 'debian_12' }
let created
class FakeSocket {
 static OPEN = 1
 constructor(url) { this.url=url;this.readyState=0;this.sent=[];created.push(this) }
 open() { this.readyState=1;this.onopen() }
 receive(data) { this.onmessage({data:JSON.stringify(data)}) }
 send(data) { this.sent.push(JSON.parse(data)) }
 close() { this.readyState=3;this.onclose?.() }
}
const setup = () => {
 created=[];global.WebSocket=FakeSocket;global.location={protocol:'http:',host:'test.local'};
 global.localStorage={getItem:()=> 'test-token'};global.window={setTimeout:()=>1,clearTimeout:()=>{}};
}
const options={command:'read answer',timeout_seconds:600,mode:'saved'}

test('eligibility uses live IP and Linux running state, not last-known display IP',()=>{
 assert(interactiveEligible(row));assert(!interactiveEligible({...row,public_ip:null,last_known_public_ip:'192.0.2.2'}));
 assert(!interactiveEligible({...row,state:'stopped'}));assert(!interactiveEligible({...row,blueprint_id:'windows_2022'}));
 assert.notEqual(interactiveKey(row),interactiveKey({...row,credential_id:1}));
})
test('output keeps only the newest bounded buffer',()=>{
 assert.equal(appendOutput('old','x'.repeat(70000)).length,65536);
 assert(appendOutput('old','new').endsWith('new'));
})
test('token and command travel in first frame, output arrives before completion',async()=>{
 setup();let output='',ready=false;
 const result=interactiveJob(row,options,{socket:()=>{},ready:()=>ready=true,output:s=>output+=s});
 const socket=created[0];assert(!socket.url.includes('test-token'));socket.open();
 assert.equal(socket.sent[0].command,'read answer');assert.equal(socket.sent[0].token,'test-token');
 socket.receive({type:'ready'});socket.receive({type:'output',data:'Question? '});assert(ready);assert.equal(output,'Question? ');
 socket.receive({type:'result',exit_status:0,timed_out:false,interrupted:false});
 assert.equal((await result).state,'success');
})
test('disconnect never silently replays a possibly executed command',async()=>{
 setup();const result=interactiveJob(row,options,{socket:()=>{},ready:()=>{},output:()=>{}});
 created[0].open();created[0].close();assert.equal((await result).state,'unknown');assert.equal(created.length,1);
})
test('interruption is distinct from success even when a script exits with zero',async()=>{
 setup();const result=interactiveJob(row,options,{socket:()=>{},ready:()=>{},output:()=>{}});
 created[0].open();created[0].receive({type:'result',exit_status:0,timed_out:false,interrupted:true});assert.equal((await result).state,'cancelled');
})
