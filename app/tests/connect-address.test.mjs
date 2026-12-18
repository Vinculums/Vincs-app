import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFile} from 'node:fs/promises';
import ts from 'typescript';
const js=ts.transpileModule(await readFile(new URL('../src/connect-address.ts',import.meta.url),'utf8'),
 {compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText;
const {connectMode,spaceMcpAddress,guideLinks}=await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`);
const T='01a1e451-e392-75d1-ba43-aa3cfaab39f3';
test('the personal space uses the plain address',()=>{
 assert.equal(spaceMcpAddress('https://mcp.vincs.io/mcp',''),'https://mcp.vincs.io/mcp');
});
test('a team space uses its own /t/<team>/mcp address',()=>{
 assert.equal(spaceMcpAddress('https://mcp.vincs.io/mcp',T),`https://mcp.vincs.io/t/${T}/mcp`);
 assert.equal(spaceMcpAddress('https://hub.example/mcp',T),`https://hub.example/t/${T}/mcp`);
});
test('a community space keeps the plain address',()=>{
 assert.equal(spaceMcpAddress('https://mcp.vincs.io/mcp','community:'+T),'https://mcp.vincs.io/mcp');
});
test('only the desktop app without an account is local mode',()=>{
 assert.equal(connectMode(true,false),'local');
 assert.equal(connectMode(true,true),'hosted');
 assert.equal(connectMode(false,false),'hosted');
});
test('guides point at existing site pages and the team section only in a team',()=>{
 const keys=(m,t)=>guideLinks(m,t).map(g=>g.key);
 assert.deepEqual(keys('hosted',''),['mcp','signIn','markdown']);
 assert.deepEqual(keys('hosted',T),['mcp','signIn','team','markdown']);
 assert.deepEqual(keys('local',''),['mcp','desktop','markdown']);
 for(const g of guideLinks('hosted',T))assert.match(g.href,/^https:\/\/vincs\.io\/docs\//);
});
