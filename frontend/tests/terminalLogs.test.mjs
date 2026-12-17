import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source=await readFile(new URL('../src/utils/terminalLogs.ts',import.meta.url),'utf8')
const js=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText
const {terminalLogSnapshot,terminalLogFilename,TERMINAL_LOG_LINES}=await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)
const buffer=lines=>({length:lines.length,getLine:i=>({translateToString:trim=>trim?lines[i].trimEnd():lines[i]})})
test('snapshot preserves unicode, blank lines and rendered rows without trailing empty screen rows',()=>{
 assert.deepEqual(terminalLogSnapshot(buffer(['提示 中文','第一行   ','','第二行','',''])),{text:'提示 中文\n第一行\n\n第二行',lines:4})
 assert.deepEqual(terminalLogSnapshot(buffer(['',''])),{text:'',lines:0})
})
test('snapshot includes last 10000 rows and discards oldest rows',()=>{
 const result=terminalLogSnapshot(buffer([...Array.from({length:12000},(_,i)=>'line-'+i),'','','']))
 assert.equal(TERMINAL_LOG_LINES,10000)
 assert.equal(result.lines,10000)
 assert(result.text.startsWith('line-2000\n'))
 assert(result.text.endsWith('line-11999'))
 assert(!result.text.includes('line-1999\n'))
})
test('export filename cannot introduce directories or Windows special characters',()=>{
 const name=terminalLogFilename('../server:bad\\name*?',new Date('2026-12-17T10:20:30Z'))
 assert(!/[\\/:*?<>|]/.test(name))
 assert(name.endsWith('.txt'))
})
