import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source=await readFile(new URL('../src/utils/commandMode.ts',import.meta.url),'utf8')
const {outputText}=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}})
const {suggestsInteractive}=await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
test('shell installers and explicit reads trigger an optional interactive suggestion',()=>{
 for(const command of ['bash <(curl -fLSs https://example.com/install.sh) product "-t secret"','bash <(wget -qO- https://example.com/setup.sh)','bash /tmp/installer.sh','echo start; read -r answer'])assert(suggestsInteractive(command))
})
test('ordinary diagnostics keep the non-interactive path',()=>{
 for(const command of ['uname -a','systemctl is-active nyanpass','curl -I https://example.com','printf "read value"'])assert(!suggestsInteractive(command))
})
