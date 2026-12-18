import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFile} from 'node:fs/promises';
import ts from 'typescript';
const load=async name=>{
  const js=ts.transpileModule(await readFile(new URL(`../src/${name}`,import.meta.url),'utf8'),
    {compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText;
  return import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`);
};
const {graphReadPlan}=await load('view-graph-read.ts');
const {loadPrefs,savePrefs,shellRailW,RAIL_MIN}=await load('view-prefs.ts');

test('the plan asks for the hub layout with the sorted scope key the retained entries use',()=>{
  const plan=graphReadPlan(['b','a']);
  assert.equal(plan.scopeKey,JSON.stringify({domains:['a','b'],layout:'hub',cone:1}));
  assert.deepEqual(plan.options,{domains:['b','a'],layout:'hub'});
});
test('the same request in any domain order shares one key and no scope sends no domains',()=>{
  assert.equal(graphReadPlan(['x','y']).scopeKey,graphReadPlan(['y','x']).scopeKey);
  assert.deepEqual(graphReadPlan([]).options,{layout:'hub'});
  assert.equal(graphReadPlan([]).scopeKey,'{"domains":[],"layout":"hub","cone":1}');
});

const withStorage=(body)=>{
  const saved=new Map();
  globalThis.localStorage={getItem:k=>saved.get(k)??null,setItem:(k,v)=>saved.set(k,String(v))};
  try { body(saved); } finally { globalThis.localStorage=undefined; }
};
const KEY='vinc.view.prefs';
test('no stored value and an unreadable one leave the reader width to the shell side panel token',()=>withStorage(saved=>{
  assert.deepEqual(loadPrefs(),{railW:null,cardOpen:null});
  for (const bad of ['{not json','null','5','[]']) {
    saved.set(KEY,bad);
    assert.deepEqual(loadPrefs(),{railW:null,cardOpen:null},bad);
  }
}));
test('a stored value of every earlier version still loads',()=>withStorage(saved=>{
  const v4={view:'3d',size:'links',nodeScale:0.7,cone:0.7,edgeScale:1,labels:'hover',arrows:true,edges:'always',
    spread:1,unlinked:'show',layout:'temporalRoots',railW:33,timeBasis:'recorded',when:1,edgeOff:[],pv:4};
  for (const [stored,want] of [
    [v4,{railW:33,cardOpen:null}],
    [{...v4,view:'compass',railW:31.5,pv:5,layout:'hub'},{railW:31.5,cardOpen:null}],
    [{view:'2d',layout:'hub',edges:'focus',edgeOff:['directed'],railW:500,pv:2},{railW:120,cardOpen:null}],
    [{view:'3d',nodeScale:1,cone:1,edges:'bring',layout:'rank',railW:27,timelineBasis:'content'},{railW:27,cardOpen:null}],
    [{view:'timeline',railW:4},{railW:16,cardOpen:null}],
    [{view:'bundle',railW:'wide'},{railW:null,cardOpen:null}],
    [{railW:0,pv:4},{railW:null,cardOpen:null}],
  ]) {
    saved.set(KEY,JSON.stringify(stored));
    assert.deepEqual(loadPrefs(),want,JSON.stringify(stored));
  }
}));
test('a saved value carries its version and only its fields, and loads back unchanged',()=>withStorage(saved=>{
  saved.set(KEY,JSON.stringify({view:'3d',railW:33,edges:'always',edgeOff:[],nodeScale:0.7,pv:4}));
  savePrefs({...loadPrefs(),railW:42});
  assert.deepEqual(JSON.parse(saved.get(KEY)),{railW:42,cardOpen:null,pv:6});
  assert.deepEqual(loadPrefs(),{railW:42,cardOpen:null});
}));
test('a layer stored by the old switch is dropped on load and save, and the version stays 6',()=>withStorage(saved=>{
  saved.set(KEY,JSON.stringify({railW:30,layer:'data',pv:6}));
  assert.deepEqual(loadPrefs(),{railW:30,cardOpen:null});
  savePrefs(loadPrefs());
  assert.deepEqual(JSON.parse(saved.get(KEY)),{railW:30,cardOpen:null,pv:6});
}));
test('the shell width is read from the side panel token, and an unreadable token falls back to the minimum',()=>{
  const prev=[globalThis.document,globalThis.getComputedStyle];
  try {
    for (const [value,want] of [[' 24rem',24],['30rem',30],['',RAIL_MIN],['clamp(1rem, 2vw, 3rem)',RAIL_MIN],['500rem',120]]) {
      globalThis.document={documentElement:{}};
      globalThis.getComputedStyle=()=>({getPropertyValue:k=>k==='--side-panel-w'?value:''});
      assert.equal(shellRailW(),want,value);
    }
  } finally { [globalThis.document,globalThis.getComputedStyle]=prev; }
});
