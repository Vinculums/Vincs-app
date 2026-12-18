import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFile} from 'node:fs/promises';
import ts from 'typescript';
const js=ts.transpileModule(await readFile(new URL('../src/credential-scope.ts',import.meta.url),'utf8'),
 {compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText;
const {ScopedCredentials,keyReach}=await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`);
const A='user:00000000-0000-4000-8000-000000000001',B='user:00000000-0000-4000-8000-000000000002';
const T='00000000-0000-4000-8000-000000000003',U='00000000-0000-4000-8000-000000000004',X='00000000-0000-4000-8000-000000000005';
const identity=(subject,team=null,status='active')=>({subject,credential_team:team,key_scope:team||'personal',teams:team?[{id:team,status}]:[]});
function setup(){
 const state={personal:'personal-A',proof:{'personal-A':identity(A),'personal-B':identity(B),'team-A':identity(A,T),'other-team':identity(A,U),'other-user':identity(B,T)},stored:new Map(),saved:[],failSave:false};
 const vault=new ScopedCredentials({personal:async()=>state.personal,team:async(s,t)=>state.stored.get(s+t)||'',
 save:async(s,t,k)=>{if(state.failSave)throw Error('team_key_vault_unavailable');state.saved.push([s,t,k]);state.stored.set(s+t,k);},inspect:async k=>state.proof[k]});
 return {state,vault};
}
test('without a team key a team opens with the personal key while the account allows it',async()=>{const {state,vault}=setup();assert.equal(await vault.personal(),'personal-A');assert.equal(await vault.boundTo(T),'');assert.equal(await vault.forTeam(T),'personal-A');
 state.proof['personal-A']={...identity(A),personal_key_teams:true};vault.forget();assert.equal(await vault.forTeam(T),'personal-A');});
test('a strict account never lets a team fall back to the personal key',async()=>{const {state,vault}=setup();state.proof['personal-A']={...identity(A),personal_key_teams:false};assert.equal(await vault.forTeam(T),'');await vault.bind(T,'team-A');assert.equal(await vault.forTeam(T),'team-A');assert.equal(await vault.forTeam(U),'');});
test('an account that does not bind keys opens teams with the personal key and binds nothing',async()=>{const {state,vault}=setup();state.proof['personal-A']={teams:[{id:T,status:'active'}]};assert.equal(await vault.forTeam(T),'personal-A');assert.equal(await vault.forTeam(U),'personal-A');await assert.rejects(vault.bind(T,'team-A'));assert.deepEqual(state.saved,[]);});
test('a separately issued key is bound to the confirmed account and team',async()=>{const {state,vault}=setup();await vault.bind(T,'team-A');assert.deepEqual(state.saved,[[A,T,'team-A']]);assert.equal(await vault.forTeam(T),'team-A');assert.equal(await vault.personal(),'personal-A');assert.equal(await vault.boundTo(U),'');});
test('personal, different team and different account keys cannot be bound',async()=>{for(const key of ['personal-A','other-team','other-user']){const {state,vault}=setup();await assert.rejects(vault.bind(T,key),/key_graph_scope_mismatch/);assert.deepEqual(state.saved,[]);}});
test('inactive teams and unavailable identity protocols fail closed',async()=>{const {state,vault}=setup();state.proof['team-A']=identity(A,T,'suspended');await assert.rejects(vault.bind(T,'team-A'));state.proof['personal-A']={subject:'nobody',credential_team:null,teams:[]};vault.forget();await assert.rejects(vault.forTeam(T),/credential_identity_unavailable/);});
test('switching signed-in accounts cannot read the old account team key',async()=>{const {state,vault}=setup();await vault.bind(T,'team-A');state.personal='personal-B';vault.forget();assert.equal(await vault.boundTo(T),'');assert.equal(await vault.personal(),'personal-B');});
test('vault save failure leaves no usable cached credential',async()=>{const {state,vault}=setup();state.failSave=true;await assert.rejects(vault.bind(T,'team-A'),/vault_unavailable/);assert.equal(await vault.boundTo(T),'');});
test('an old identity response cannot bind a key after account change',async()=>{let finish;const saved=[];let first=true;const vault=new ScopedCredentials({personal:async()=>'personal',team:async()=>'',save:async(...args)=>saved.push(args),inspect:async()=>first?(first=false,identity(A)):new Promise(r=>finish=r)});const pending=vault.bind(T,'team');await new Promise(r=>setTimeout(r,0));vault.forget();finish(identity(A,T));await assert.rejects(pending,/credential_changed/);assert.deepEqual(saved,[]);});
test('stored revoked or rebound keys fail validation on the next session',async()=>{const {state,vault}=setup();await vault.bind(T,'team-A');vault.forget();state.proof['team-A']=identity(A,U);await assert.rejects(vault.forTeam(T),/key_graph_scope_mismatch/);});
const active=(...ids)=>ids.map(id=>({id,status:'active'}));
const shapes={
 all:{subject:A,credential_team:null,key_scope:'personal',personal_key_teams:true,key_spaces:'all',teams:active(T,U)},
 teamKey:{subject:A,credential_team:T,key_scope:T,personal_key_teams:true,key_spaces:[T],teams:active(T)},
 personalAndTeam:{subject:A,credential_team:null,key_scope:'personal',personal_key_teams:false,key_spaces:['personal',T],teams:active(T)},
 twoTeams:{subject:A,credential_team:null,key_scope:'spaces',personal_key_teams:false,key_spaces:[T,U],teams:active(T,U)},
 legacy:{subject:A,credential_team:null,key_scope:'personal',teams:active(T,U)},
 unknownTeam:{subject:A,credential_team:null,key_scope:'spaces',personal_key_teams:true,key_spaces:[T,X],teams:active(T)},
};
const reachOf=shape=>{const r=keyReach(shape);return r&&{personal:r.personal,teams:[...r.teams].sort()};};
function desktop(shape){const {state,vault}=setup();state.proof['personal-A']=shape;return {state,vault};}
test('key_spaces decides what each key shape reaches',()=>{
 assert.deepEqual(reachOf(shapes.all),{personal:true,teams:[T,U]});
 assert.deepEqual(reachOf(shapes.teamKey),{personal:false,teams:[T]});
 assert.deepEqual(reachOf(shapes.personalAndTeam),{personal:true,teams:[T]});
 assert.deepEqual(reachOf(shapes.twoTeams),{personal:false,teams:[T,U]});
 assert.equal(keyReach(shapes.legacy),undefined);
 assert.deepEqual(reachOf(shapes.unknownTeam),{personal:false,teams:[T]});
 assert.deepEqual(reachOf({...shapes.all,teams:[{id:T,status:'suspended'},...active(U)]}),{personal:true,teams:[U]});
 for(const bad of [null,'personal',[T,7],{}])assert.equal(keyReach({...shapes.all,key_spaces:bad}),null);});
test('an all key opens personal and every active team it belongs to',async()=>{const {state,vault}=desktop(shapes.all);
 assert.equal(await vault.forTeam(T),'personal-A');assert.equal(await vault.forTeam(U),'personal-A');assert.equal(await vault.forTeam(X),'');
 state.proof['all-B']={...shapes.all,subject:A};await vault.bind(T,'all-B');assert.equal(await vault.forTeam(T),'all-B');await assert.rejects(vault.bind(X,'all-B'),/key_graph_scope_mismatch/);});
test('a team key used on the desktop reaches only its team',async()=>{const {vault}=desktop(shapes.teamKey);
 assert.equal(await vault.forTeam(T),'personal-A');assert.equal(await vault.forTeam(U),'');});
test('a team key with key_spaces binds to its team and to no other',async()=>{const {state,vault}=setup();state.proof['team-A']=shapes.teamKey;
 await vault.bind(T,'team-A');assert.equal(await vault.forTeam(T),'team-A');await assert.rejects(vault.bind(U,'team-A'),/key_graph_scope_mismatch/);assert.deepEqual(state.saved,[[A,T,'team-A']]);});
test('a personal and team key reaches that team despite a strict account',async()=>{const {state,vault}=desktop(shapes.personalAndTeam);
 assert.equal(await vault.forTeam(T),'personal-A');assert.equal(await vault.forTeam(U),'');
 state.proof['pt']=shapes.personalAndTeam;await vault.bind(T,'pt');await assert.rejects(vault.bind(U,'pt'),/key_graph_scope_mismatch/);});
test('a two team key is accepted on the desktop and reaches both teams only',async()=>{const {state,vault}=desktop(shapes.twoTeams);
 assert.equal(await vault.forTeam(T),'personal-A');assert.equal(await vault.forTeam(U),'personal-A');assert.equal(await vault.forTeam(X),'');
 state.proof['tu']=shapes.twoTeams;await vault.bind(U,'tu');assert.equal(await vault.forTeam(U),'tu');await assert.rejects(vault.bind(X,'tu'),/key_graph_scope_mismatch/);});
test('without key_spaces the account of today keeps the old rule',async()=>{let {state,vault}=desktop(shapes.legacy);
 assert.equal(await vault.forTeam(T),'personal-A');await assert.rejects(vault.bind(U,'personal-A'),/key_graph_scope_mismatch/);
 ({state,vault}=desktop({...shapes.twoTeams,key_spaces:undefined}));delete state.proof['personal-A'].key_spaces;await assert.rejects(vault.forTeam(T),/credential_identity_unavailable/);
 ({state,vault}=desktop({...shapes.legacy,personal_key_teams:false}));assert.equal(await vault.forTeam(T),'');});
test('a team listed in key_spaces but not an active membership stays unreachable',async()=>{const {state,vault}=desktop(shapes.unknownTeam);
 assert.equal(await vault.forTeam(T),'personal-A');assert.equal(await vault.forTeam(X),'');assert.equal(await vault.forTeam(U),'');
 state.proof['tx']=shapes.unknownTeam;await assert.rejects(vault.bind(X,'tx'),/key_graph_scope_mismatch/);assert.deepEqual(state.saved,[]);});
test('key_spaces never widens past what it lists',async()=>{const {state,vault}=setup();
 state.proof['narrow']={subject:A,credential_team:U,key_scope:U,personal_key_teams:true,key_spaces:[T],teams:active(T,U)};
 await assert.rejects(vault.bind(U,'narrow'),/key_graph_scope_mismatch/);
 state.proof['broken']={...shapes.teamKey,key_spaces:'personal'};await assert.rejects(vault.bind(T,'broken'),/key_graph_scope_mismatch/);
 state.proof['personal-A']={...shapes.legacy,key_spaces:[]};vault.forget();assert.equal(await vault.forTeam(T),'');
 state.proof['personal-A']={...shapes.legacy,key_spaces:null};vault.forget();await assert.rejects(vault.forTeam(T),/credential_identity_unavailable/);});
