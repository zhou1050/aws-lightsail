import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'
const source=await readFile(new URL('../src/utils/columnWidths.ts',import.meta.url),'utf8')
const {outputText}=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}})
const {clampWidth,parseWidths}=await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)
test('drag widths are bounded and action controls keep their minimum',()=>{
 assert.equal(clampWidth(20),80);assert.equal(clampWidth(1000),800);assert.equal(clampWidth(170.4),170);assert.equal(clampWidth(90,235),235)
})
test('persisted widths reject malformed data and remain keyed across added columns',()=>{
 assert.deepEqual(parseWidths('{broken'),{});assert.deepEqual(parseWidths('null'),{});assert.deepEqual(parseWidths('[]'),{})
 assert.deepEqual(parseWidths('{"name":210,"policy":400,"used":-2,"ip":"220","bad key":200}'),{name:210,policy:400,used:80})
 assert.deepEqual(parseWidths(null),{})
})
