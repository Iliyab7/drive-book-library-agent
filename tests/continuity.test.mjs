import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,writeFileSync,mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {
  sha256,ownership,next,continuous,immutableReader,draftRun,saveDraft,consolidate,resume,recover,merge,check,
  schedule,scheduleStatus,progress,record,report,reconcile,workspace,upgradePlan
} from '../native/checks.mjs';

const read=name=>readFileSync(new URL('../'+name,import.meta.url));
const template=JSON.parse(read('templates/config.example.json'));
const contract=JSON.parse(read('standards/output.json'));
const config={...template,worker:'test',root_id:'library',catalog_id:'catalog',private_drafts:true,
  instruction:'AUTO_CONTINUE v3.2.0 follow active method',timezone:'UTC'};
const scope={worker:config.worker,root_id:config.root_id};
const ctx=ownership=>({...scope,ownership});
const owner=ctx('VERIFIED_OWNER');
const caps={read:true,save:true,move:true,readback:true,catalog:true,private_drafts:true,
  create_only:true,independentReview:true,independentQA:true,print:true,screen:true};
const source={id:'fixture',book_version_id:'a',bytes:read('tests/fixtures/v2/nonfa.pdf'),pages:3};
const hash=await sha256(source.bytes);
const job={book_version_id:'a',source_file_id:source.id,source_sha256:hash,stage:'processing',
  total_pages:3,translated:true,source_language:'en',revision:1,policy:'translate_to_fa',
  style:'formal',glossary_ref:'terms-1',worker:'test',root_id:'library',blank_pages:[],gaps:[],
  pending_operations:[],last_content_progress_at:'2026-01-03T00:00:00Z'};
const queued={...job,book_version_id:'b',source_sha256:'other-hash',source_file_id:'other',stage:'queued'};
const encode=v=>Buffer.from(JSON.stringify(v));
const memory=()=>{
  const objects=new Map();
  return {objects,read:id=>objects.get(id),
    createOnly(id,bytes){assert(!objects.has(id),'overwrite'); objects.set(id,bytes); return id;}};
};
const row=page=>({page,original:'Source '+page,translation:'متن '+page});
async function save(store,pages,patch={},run) {
  run??=await draftRun(config,source);
  return saveDraft(config,run,source,{...job,pages,boundary_evidence:'compared both sides',
    status:'draft',...patch},store);
}
const adopt=async(store,artifacts,patch={},context=owner)=>consolidate({...job,...await draftRun(config,source),
  artifacts,...patch},source,store.read,true,context);

for (const options of [{},{busy:null},{busy:false},ctx('UNKNOWN'),ctx('invalid')]) {
  test('unverified ownership '+JSON.stringify(options),()=>{
    assert.equal(ownership(options),'UNKNOWN');
    assert.equal(next([job],{read:true,save:true},{...scope,...options}).action,'wait_for_change');
    assert.deepEqual(next([job],caps,{...scope,...options}),{action:'independent_draft',book:'a',first:1});
    for(const stage of ['delivery_pending','pending_qa','recovery_pending'])
      assert.equal(next([{...job,stage}],caps,{...scope,...options}).action,'wait_for_change');
  });
}
test('active and conflict never take over, idle must acquire',()=>{
  assert.equal(next([job],caps,ctx('VERIFIED_ACTIVE')).action,'observe');
  assert.equal(next([job],caps,{...owner,busy:true}).action,'observe');
  assert.equal(next([job],caps,ctx('CONFLICT')).action,'preserve_conflict');
  assert.equal(next([job],caps,ctx('VERIFIED_IDLE')).action,'acquire');
  assert.equal(next([job],caps,ctx('RECOVERY_REQUIRED')).action,'acquire_and_recover');
  assert.equal(next([job],caps,owner).action,'processing');
});
test('fresh native, no Python, Node, Chromium, OCR, CLI, ADC or GitHub capabilities requested',()=>{
  const limited=new Proxy({read:true,move:true,save:true},{get(obj,k){assert(k in obj,k);return obj[k];}});
  assert.equal(next([queued],limited,owner).action,'queued');
  assert.equal(next([job],limited,owner).action,'processing');
});
test('unknown writer, no overlap with already visible private work',()=>{
  const j={...job,total_pages:7,completed_ranges:[[1,2]],draft_ranges:[[3,4],[6,7]]};
  assert.equal(next([j],caps,scope).first,5);
  assert.equal(next([{...j,authorized:false}],caps,scope).action,'wait_for_change');
  for(const key of ['read','private_drafts','create_only','readback'])
    assert.equal(next([j],{...caps,[key]:false},scope).action,'wait_for_change');
  assert.equal(next([queued],{...caps,move:false},owner).action,'independent_draft');
  assert.equal(next([{...job,stage:'pending_review'}],caps,scope).action,'private_review');
});
test('per-book limits do not consume the queue; check pending stages even with empty inbox',()=>{
  for (const unavailable of [{stage:'blocked'},{stage:'pending_review'},{stage:'pending_qa'},
    {stage:'delivery_pending'},{scanned:true},{capabilities:{read:false}}])
    assert.equal(next([{...job,...unavailable},queued],{...caps,independentReview:false,print:false,catalog:false},owner).book,'b');
  assert.equal(next([{...job,stage:'pending_qa'}],caps,owner).action,'pending_qa');
  assert.equal(next([{...job,stage:'delivery_pending',destination_verified:true}],{...caps,move:false},owner).action,'register');
  assert.equal(next([{...job,stage:'pending_qa'}],{...caps,print:false},{...owner,on_empty:'stop'}).action,'wait_for_change');
});
test('real private bytes saved exclusively and denied outside scope',async()=>{
  const store=memory(), run=await draftRun(config,source);
  const a=await save(store,[row(1)],{},run);
  await assert.rejects(save(store,[row(1)],{},run),/overwrite/);
  const b=await save(store,[row(1)]);
  assert.notEqual(a.id,b.id);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(store.read(a.id))).pages,[row(1)]);
  assert.equal((await sha256(source.bytes)),hash);
  await assert.rejects(draftRun({...config,private_drafts:false},source));
  await assert.rejects(save(store,[row(1)],{},{...run,root_id:'other'}));
  await assert.rejects(adopt(store,[a],{},ctx('UNKNOWN')),/owner/);
  await assert.rejects(adopt(store,[a],{worker:'other'},{...owner,worker:'other'}),/foreign/);
});
test('controlled merge through sentence and table boundaries, no double count',async()=>{
  const store=memory();
  const a={page:1,original:'The parcel weighs',translation:'وزن بسته'};
  const b={page:2,original:'3.2 kg.\n|Before|After|\n|20|2|',translation:'۳٫۲ کیلوگرم است.\n|قبل|بعد|\n|۲۰|۲|'};
  const c={page:3,original:'|5|5|',translation:'|۵|۵|'};
  const parts=[await save(store,[b,c]),await save(store,[a,b])];
  const {checkpoint,pages}=await adopt(store,parts);
  assert.deepEqual(pages,[a,b,c]);
  assert.deepEqual(checkpoint.verified_ranges,[[1,3]]);
  assert.equal(checkpoint.next_page,4);
  assert.equal((await resume(checkpoint,source,store.read,true)).verified_pages,3);
  assert.equal(pages.map(r=>r.translation).join('\n').match(/۳٫۲/g).length,1);
});
test('unresolved or conflicting drafts retain all originals',async()=>{
  const store=memory(),a=await save(store,[row(1)]);
  for (const b of [await save(store,[{...row(1),translation:'اختلاف'}]),await save(store,[row(2)],{boundary_evidence:''}),
    await save(store,[row(2)],{glossary_ref:'other'}),await save(store,[row(2)],{style:'other'})]) {
    const before=store.objects.size;
    await assert.rejects(adopt(store,[a,b]),/conflict|boundary|foreign/);
    assert.equal(store.objects.size,before);
  }
  const p={first:1,last:1,glossary:'g',style:'s',content:'x',book_version_id:'a'};
  assert.throws(()=>merge([p,{...p,first:2,last:2,boundary_evidence:'ok',book_version_id:'other'}],1,2));
});
test('incomplete and noncontiguous pages remain distinct from verified pages',async()=>{
  const store=memory(),part=await save(store,[row(1),{...row(2),translation:'',incomplete:true},row(3)],{status:'incomplete'});
  const {checkpoint:p}=await adopt(store,[part]);
  assert.deepEqual(p.processed_ranges,[[1,3]]);
  assert.deepEqual(p.translated_ranges,[[1,1],[3,3]]);
  assert.deepEqual(p.incomplete_ranges,[[2,2]]);
  assert.equal(p.next_page,2);
  await assert.rejects(resume({...p,verified_ranges:[[1,3]]},source,store.read,true));
});
test('reopen in a fresh store, roll back damaged newest artifact only, reject source changes',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'verified-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  const store=memory();
  const a=await save(store,[row(1)]),b=await save(store,[row(2)]);
  const old=(await adopt(store,[a])).checkpoint;
  const latest=(await adopt(store,[a,b],{revision:2})).checkpoint;
  writeFileSync(join(dir,'history'),encode([latest,old]));
  for(const [id,value] of store.objects) writeFileSync(join(dir,encodeURIComponent(id)),value);
  store.objects.clear();
  const history=JSON.parse(readFileSync(join(dir,'history')));
  const reopen=id=>readFileSync(join(dir,encodeURIComponent(id)));
  assert.equal((await recover(history,source,reopen,true)).coverage.next_page,3);
  writeFileSync(join(dir,encodeURIComponent(b.id)),Buffer.from('bad bytes'));
  const r=await recover(history,source,reopen,true);
  assert.equal(r.coverage.next_page,2);
  assert.deepEqual(r.pages,[row(1)]);
  assert.equal(r.failed[0].revision,2);
  await assert.rejects(recover(history,{...source,bytes:Buffer.from('new PDF')},reopen,true),/wrong source/);
  await assert.rejects(recover(history,{...source,id:'other'},reopen,true),/wrong source/);
  await assert.rejects(recover(history,source,()=>null,true),/recovery_failed/);
});
test('missing image blocks recovery, hidden gaps cannot advance cursor',async()=>{
  const store=memory(), bytes=Buffer.from('image');
  store.createOnly('fig',bytes);
  const ref=await save(store,[row(1)],{assets:[{id:'fig',sha256:await sha256(bytes)}]});
  const p=(await adopt(store,[ref])).checkpoint;
  await assert.rejects(resume({...p,gaps:[{page:2}]},source,store.read,true));
  store.objects.delete('fig');
  await assert.rejects(resume(p,source,store.read,true),/asset/);
});
test('capacity stop and verified recovery, immediate next step then immediate book two',async()=>{
  let state=ctx('RECOVERY_REQUIRED'),remaining=1;
  const a={...job},b={...queued},trace=[];
  const host={capacity:()=>remaining>0,current:()=>state,
    snapshot:()=>({context:state,jobs:[b,a],capabilities:caps}),
    acquire:plan=>{trace.push(plan.action);state=owner;return true;},
    ownedStep:({book,action})=>{
      trace.push(book+' '+action);remaining--;
      if (a.revision===1) a.revision++;
      else if (book==='a') a.stage={processing:'pending_review',pending_review:'pending_qa',
        pending_qa:'delivery_pending',delivery_pending:'delivered'}[action];
      else b.stage='processing';
      return {changed:true};
    }};
  assert.equal((await continuous(host)).action,'capacity');
  remaining=5;
  await continuous(host);
  assert.deepEqual(trace,['acquire_and_recover','a processing','a processing','a pending_review','a pending_qa','a delivery_pending','b queued']);
});
test('loss of ownership or snapshot stuck with no progress cannot spin or write',async()=>{
  let calls=0;
  const host={capacity:()=>true,current:()=>ctx('UNKNOWN'),
    snapshot:()=>({jobs:[job],capabilities:caps,context:owner}),
    ownedStep:()=>{calls++;return {changed:true};}};
  assert.equal((await continuous(host)).action,'observe');
  assert.equal(calls,0);
  assert.equal((await continuous({...host,current:()=>owner})).action,'wait_for_change');
  assert.equal(calls,1);
});
test('private callback is separate from shared writes even on repeated wakes',async()=>{
  const privateJobs=[];
  await continuous({capacity:()=>true,current:()=>ctx('UNKNOWN'),
    snapshot:()=>({jobs:[job,queued],capabilities:caps,context:ctx('UNKNOWN')}),
    privateStep:plan=>{privateJobs.push(plan.book);return {changed:false};},
    ownedStep:()=>assert.fail('shared mutation')});
  assert.deepEqual(privateJobs,['a','b']);
});
const timer={worker:config.worker,root_id:config.root_id,id:'one',enabled:true,minutes:30,
  auto_continue:true,next_run_at:new Date(Date.now()+1800000).toISOString(),
  timezone:config.timezone,instruction:config.instruction,instruction_version:config.instruction_version,
  can_produce:true,ownership_safe:true,can_recover:true};
test('active 30-minute monitor does not satisfy automatic production',()=>{
  const only={...timer,auto_continue:false,instruction:'MONITOR_ONLY no production'};
  const r=scheduleStatus(config,[only]);
  assert.equal(r.plan,'update');
  assert(r.states.includes('MONITOR_ONLY'));
  assert(!r.states.includes('AUTO_PRODUCTION_ENABLED'));
  assert.equal(schedule({...config,auto_continue:false,instruction:only.instruction},[only]),'reuse');
  assert.equal(schedule(config,[{...timer,prompt:'monitor-only'}]),'UNKNOWN');
});
test('outdated version, changed body, disabled, wrong zone or interval requires in-place update',()=>{
  for (const patch of [{instruction_version:'3.0.0'},{instruction:'AUTO_CONTINUE v3.2.0 report only'},
    {enabled:false},{timezone:'other'},{minutes:60}]) assert.equal(schedule(config,[{...timer,...patch}]),'update');
});
test('incomplete readback, missing ID or unverifiable production cannot be reused',()=>{
  for (const key of Object.keys(timer)) {
    const item={...timer};delete item[key];
    assert.equal(schedule(config,[item]),'UNKNOWN',key);
  }
  for(const key of ['can_produce','ownership_safe','can_recover'])
    assert.equal(schedule(config,[{...timer,[key]:false}]),'UNKNOWN');
  assert.equal(schedule(config,null),'UNKNOWN');
  assert.equal(schedule(config,[{...timer,id:null}]),'UNKNOWN');
});
test('never create a replacement for an unresolved bound or duplicate watchdog',()=>{
  const c={...config,schedule_id:'one'};
  assert.equal(schedule(c,[timer]),'reuse');
  for(const observed of [[],[{...timer,worker:'foreign'}],[{...timer,id:'other'}],[timer,timer]])
    assert.throws(()=>schedule(c,observed));
});
const before={ref:'p1',book_version_id:'a',source_sha256:hash,run_id:'r1',revision:1,
  content_sha256:await sha256(encode([row(1)]))};
const after={...before,ref:'segment',run_id:'r2',revision:2,
  content_sha256:await sha256(encode([row(1),row(2)]))};
test('verified schedule, wake, new bytes and verified recovery have separate evidence',()=>{
  const wake={...scope,instruction_version:timer.instruction_version,trigger:'scheduled',schedule_id:'one',run_id:'r2',instruction:timer.instruction,evidence:'trace'};
  const states=w=>scheduleStatus(config,[timer],w).states;
  assert.deepEqual(states(),['SCHEDULE_CONFIGURED','SCHEDULE_VERIFIED','AUTO_PRODUCTION_ENABLED']);
  assert.equal(states(wake).at(-1),'WAKE_OBSERVED');
  assert.deepEqual(states({...wake,schedule_id:'wrong'}),states());
  const wrote={...wake,before,after,new_content_ref:'segment',readback:true};
  assert.equal(states(wrote).at(-1),'AUTO_PRODUCTION_OBSERVED');
  assert.equal(states({...wrote,recovered_ref:'p1',prior_stopped:true,ownership_verified:true,
    previous_run_id:'r1'}).at(-1),'AUTO_RECOVERY_VERIFIED');
});
test('three empty attempts diagnose once, no repetitive owner reports',()=>{
  let state={};
  for(let i=1;i<=5;i++){
    const run={run_id:'run'+i,actionable:true,reason:'permission',owner_action:'authorize transfer',
      events:['heartbeat','scan','setup','status','github','checkpoint_read'].map(kind=>({kind,id:kind+i,evidence:'log'}))};
    state=progress(state,run);
    assert.equal(state.streak,i);
    assert.equal(state.notify,i===1);
    assert.equal(state.diagnose,i===3);
    assert.equal(progress(state,run).streak,i);
  }
  const done={run_id:'6',actionable:true,events:[{kind:'registration',id:'version-r2',evidence:'receipt'}]};
  const reset=progress(state,done);
  assert.equal(reset.streak,0);
  assert.equal(progress(reset,{...done,run_id:'7'}).streak,1);
  assert.equal(progress(state,{run_id:'idle',actionable:false}).streak,0);
});
test('unknown writer over repeated wakes adds distinct private work without shared writes',async()=>{
  const s=memory(),refs=[],shared={...job,draft_ranges:[]};
  const host={capacity:()=>true,current:()=>ctx('UNKNOWN'),
    snapshot:()=>({context:ctx('UNKNOWN'),jobs:[shared],capabilities:caps}),
    async privateStep({first}){refs.push(await save(s,[row(first)]));shared.draft_ranges.push([first,first]);return {changed:true};},
    ownedStep:()=>assert.fail()};
  await continuous(host);
  await continuous(host);
  assert.deepEqual(refs.map(r=>r.first),[1,2,3]);
  assert.equal(shared.stage,'processing');
  assert.equal((await adopt(s,refs)).checkpoint.next_page,4);
});

const operation={worker:'test',root_id:'library',event_id:'event',book_version_id:'a',revision:1,target:'catalog'};
function adapter(){
  const db=new Map();
  return {worker:'test',root_id:'library',targets:['catalog'],current:()=>owner,
    db,stage:op=>db.set(op.event_id,op),ack:op=>db.delete(op.event_id),
    inspect:()=>db.has('receipt')?'verified':'absent',apply:op=>db.set('receipt',op),
    wait:()=>true};
}
test('Sheets 429 retry respects server interval and leaves translations intact',async()=>{
  const host=adapter(),waits=[];
  const keep=Buffer.from('پیشرفت');host.db.set('content',keep);
  let attempts=0;
  host.apply=op=>{
    if(++attempts<3) throw {status:429,retry_after:attempts===1?'6':'0'};
    host.db.set('receipt',op);
  };
  host.wait=ms=>{waits.push(ms);return true;};
  assert.equal(await reconcile(operation,host),'verified');
  assert.equal(attempts,3);
  assert(waits[0]>=6000 && waits[1]>=1000);
  assert.equal(host.db.get('content'),keep);
  assert(!host.db.has('event'));
});
for (const target of ['move','receipt']) test('lost '+target+' response reconciles without repeat',async()=>{
  const host=adapter();host.targets=[target];
  const op={...operation,target};
  let calls=0;
  host.apply=o=>{calls++;host.db.set('receipt',o);throw {network:true};};
  host.wait=()=>false;
  assert.equal(await reconcile(op,host),'pending');
  assert.deepEqual(host.db.get('event'),op);
  assert.equal(await reconcile(op,host),'verified');
  assert.equal(calls,1);
});
test('ambiguous readback, foreign scope or expired ownership never applies changes',async()=>{
  const host=adapter();let writes=0;host.apply=()=>{writes++;};
  await assert.rejects(reconcile({...operation,target:'central'},host));
  await assert.rejects(reconcile({...operation,root_id:'foreign'},host));
  const inspect=host.inspect;
  host.inspect=()=> 'unknown';
  assert.equal(await reconcile(operation,host),'pending');
  host.inspect=inspect;let count=0;
  host.current=()=>count++===0?owner:ctx('UNKNOWN');
  await assert.rejects(reconcile(operation,host),/owner/);
  assert.equal(writes,0);
});
test('independent scopes reject a parent catalog, support existing aliases',()=>{
  for(let i=0;i<4;i++){
    const scope={worker:'test-'+i,root_id:'root-'+i};
    const old={worker:scope.worker,root:scope.root_id,role:'Catalog',id:'sheet-'+i,writable:true,title:'Custom'};
    assert.equal(workspace([old],{Catalog:old.id},scope).Catalog,old.id);
    assert.throws(()=>workspace([{...old,central:true}],{},scope));
    assert.throws(()=>workspace([{...old,root:'foreign'}],{},scope));
  }
});
test('upgrade is staged, preserves pending and historical IDs, no automatic switch',async()=>{
  const store=memory(),ref=await save(store,[row(1)]);
  const progress=(await adopt(store,[ref])).checkpoint;
  const before={...config,package_version:'3.0.0',schedule_id:'one',progress,history:['closed'],pending:[operation],custom:'keep'};
  const snapshot=structuredClone(before);
  assert.equal(upgradePlan(before,template).action,'keep');
  const staged=upgradePlan(before,template,true);
  assert.equal(staged.action,'stage');assert.equal(staged.schedule,'UNKNOWN');
  for (const k of ['worker','root_id','catalog_id','schedule_id','history','progress','pending','custom'])
    assert.deepEqual(staged.config[k],before[k]);
  assert.deepEqual(before,snapshot);
  assert.equal((await resume(staged.config.progress,source,store.read,true)).next_page,2);
  assert.equal(upgradePlan(staged.config,template,true).action,'keep');
  assert.equal(upgradePlan({...before,execution_mode:'codex_scheduled_worker'},template,true).action,'advanced_upgrade');
});
test('100 synthetic versions finish serially; an idle wake notices new work',async()=>{
  const jobs=Array.from({length:100},(_,i)=>({...queued,book_version_id:'b'+i,source_sha256:'sha'+i,source_file_id:'file'+i}));
  let closed=0, calls=0;
  const host={capacity:()=>calls<600,current:()=>owner,snapshot:()=>({jobs,capabilities:caps,context:owner}),
    ownedStep:({book,action})=>{
      calls++;assert.equal(book,jobs[closed].book_version_id);
      jobs[closed].stage={queued:'processing',processing:'pending_review',pending_review:'pending_qa',
        pending_qa:'delivery_pending',delivery_pending:'delivered'}[action];
      if(action==='delivery_pending')closed++;
      return {changed:true};
    }};
  assert.equal((await continuous(host)).action,'monitor');
  assert.equal(closed,100);assert.equal(calls,500);
  jobs.push({...queued,book_version_id:'fresh',source_sha256:'fresh-sha'});
  await continuous(host);assert.equal(closed,101);
});
test('actual metrics keep partial, draft, verified, costs and missing data separate',()=>{
  const a={book_version_id:'a',status:'delivered',receipt_id:'r',started_at:'2026-01-01T00:00Z',
    first_page_at:'2026-01-01T00:01Z',last_content_at:'2026-01-01T00:56Z',delivered_at:'2026-01-01T01:00Z',
    processed_pages:100,translated_pages:100,verified_pages:100,tokens:300,cost:4,currency:'USD',
    first_review:'fail',first_qa:'pass',corrections:1,recoveries:1,interventions:0};
  const b={...a,book_version_id:'b',status:'partial_delivery',receipt_id:'p',first_review:'pass',
    delivered_at:'2026-01-01T00:30Z',verified_pages:50,translated_pages:70};
  const now=Date.parse('2026-01-01T02:00Z');
  const r=report([a,b],now);
  assert.deepEqual([r.delivered,r.partial,r.processed_pages,r.translated_pages,r.verified_pages],[1,1,200,170,150]);
  assert.deepEqual([r.first_page_seconds,r.first_delivery_seconds,r.pages_per_hour],[60,3600,100]);
  assert.deepEqual([r.first_review_pass_rate,r.first_qa_pass_rate,r.corrections,r.recoveries],[0.5,1,2,2]);
  assert.deepEqual([r.tokens_per_100_verified,r.cost_per_delivery],[400,8]);
  const unknown=report([a,{...b,tokens:null,currency:'EUR'}],now);
  assert.equal(unknown.tokens_per_100_verified,null);assert.equal(unknown.cost,null);
  assert.equal(report([],now).tokens,null);
});
test('a PDF replaced under the same ID cannot inherit the draft',async()=>{
  const store=memory(), run=await draftRun(config,source);
  await assert.rejects(saveDraft(config,run,{...source,bytes:Buffer.from('different source')},
    {...job,pages:[row(1)],status:'draft'},store),/identity/);
  for(const patch of [{source_sha256:'old'},{source_file_id:'old'},{book_version_id:'other'}])
    await assert.rejects(save(store,[row(1)],patch,run),/identity/);
  assert.equal(store.objects.size,0);
});
test('refuse unknown formats, masked modern artifacts and unauthorized adoption',async()=>{
  const store=memory(),a=await save(store,[row(1)]);
  const {checkpoint:p}=await adopt(store,[a]);
  for(const format of [undefined,'2',3]) await assert.rejects(resume({...p,format},source,store.read,true));
  await assert.rejects(resume(p,{...source,book_version_id:'b'},store.read,true));
  await assert.rejects(adopt(store,[a],{},{...owner,worker:'foreign'}));
});
test('quota and access errors are not corruption, fallback carries newer pending operations',async()=>{
  const store=memory(),a=await save(store,[row(1)]),b=await save(store,[row(2)]);
  const first=(await adopt(store,[a])).checkpoint;
  const second=(await adopt(store,[a,b],{revision:2,pending_operations:[operation]})).checkpoint;
  for(const status of [403,429,503]){
    await assert.rejects(recover([second,first],source,id=>{
      if(id===b.id)throw {status};
      return store.read(id);
    },true),/pending/);
  }
  store.objects.delete(b.id);
  const result=await recover([second,first],source,store.read,true);
  assert.equal(result.checkpoint.revision,1);
  assert.deepEqual(result.pending_operations,[operation]);
});
test('run identity changes and missing destination evidence block writes',async()=>{
  const context={...owner,worker:'test',root_id:'library',run_id:'r1',fence:10};
  for(const field of ['worker','root_id','run_id','fence']){
    const result=await continuous({capacity:()=>true,snapshot:()=>({context,jobs:[job],capabilities:caps}),
      current:()=>({...context,[field]:'changed'}),ownedStep:()=>assert.fail()});
    assert.equal(result.action,'observe');
  }
  assert.equal(next([{...job,stage:'register'}],caps,owner).action,'wait_for_change');
  assert.equal(next([{...job,worker:'other'}],caps,context).action,'wait_for_change');
});
test('private review, explicit monitor and exhausted host never trigger shared production',async()=>{
  const task={snapshot:()=>({context:{...owner,scheduled:true,auto_continue:false},jobs:[job],capabilities:caps}),
    capacity:()=>true,ownedStep:()=>assert.fail()};
  assert.equal((await continuous(task)).action,'observe');
  assert.equal((await continuous({...task,capacity:()=>false})).action,'capacity');
  assert.equal(next([{...job,stage:'pending_review'}],caps,scope).action,'private_review');
});
test('wake observations must match the configured worker, root and version',()=>{
  const wake={...scope,instruction_version:timer.instruction_version,trigger:'scheduled',schedule_id:'one',run_id:'r2',instruction:timer.instruction,evidence:'trace',
    before,after,new_content_ref:after.ref,readback:true,recovered_ref:'p1',prior_stopped:true,ownership_verified:true,previous_run_id:'r1'};
  for(const key of ['root_id','worker','instruction_version']){
    const {states}=scheduleStatus(config,[timer],{...wake,[key]:'other'});
    assert(!states.includes('AUTO_RECOVERY_VERIFIED'));
    assert(!states.includes('WAKE_OBSERVED'));
  }
});
test('one blocker notification even if the request is omitted on intermediate wakes',()=>{
  const e={actionable:true,reason:'scope',owner_action:'authorize'};
  const a=progress({},{...e,run_id:'one'});
  const b=progress(a,{...e,owner_action:null,run_id:'two'});
  assert.equal(progress(b,{...e,run_id:'three'}).notify,false);
});
test('staged migration cannot mutate original operational history',()=>{
  const original={...config,package_version:'3.0.0',pending:[{event_id:'preserve'}]};
  const staged=upgradePlan(original,template,true);
  staged.config.pending[0].event_id='changed';
  assert.equal(original.pending[0].event_id,'preserve');
});
const files={},hashes={},links={};
const final={...job,prefix:'Synthetic — Test — a',producer:'writer'};
for(const role of [...contract.base,...contract.translated]){
  const bytes=role==='original.pdf'?source.bytes:Buffer.from('متن و جدول، ۳٫۲ کیلوگرم '+role);
  files[role]={bytes,name:final.prefix+' — '+role};
  hashes[role]=await sha256(bytes);
  links[role]='fixture/'+role;
}
const proof=worker_ref=>({worker_ref,revision:1,book_version_id:'a',hashes,scope:'all',evidence:['mock'],
  verdict:'pass',checks:Object.fromEntries([...contract.review,...contract.qa,...contract.reading].map(k=>[k,true]))});
const receipt={...operation,catalog_id:config.catalog_id,receipt_id:'r1',hashes,links,folder_id:'out',gaps:[],
  review_ref:'R',qa_ref:'Q',source_file_id:source.id,policy:job.policy,source_sha256:hash,
  status:'delivered',verified_at:'2026-01-03T01:00Z'};
test('text revision in Sheets cannot create a duplicate receipt and new registrations require ownership',()=>{
  const current={...receipt,revision:'1',formula:'=1+2',catalog_number:'004'};
  assert.equal(record(config,receipt,[current],contract),'reuse');
  assert.throws(()=>record(config,{...receipt,receipt_id:'r2'},[current],contract,owner),/conflict/);
  assert.throws(()=>record(config,receipt,[],contract),/owner/);
  assert.equal(current.formula,'=1+2');assert.equal(current.catalog_number,'004');
});
test('no quality criterion may be dropped to allow delivery',async()=>{
  const r=proof('R'),q=proof('Q');
  assert.equal(await check(contract,final,files,r,q),'delivery_pending');
  for(const key of contract.review)
    assert.equal(await check(contract,final,files,{...r,checks:{...r.checks,[key]:false}},q),'pending_review');
  for(const key of [...contract.qa,...contract.reading])
    assert.equal(await check(contract,final,files,r,{...q,checks:{...q.checks,[key]:false}}),'pending_qa');
  assert.equal(await check(contract,final,files,r,{...q,revision:2}),'pending_qa');
  const removed=structuredClone(files);
  removed['translation.fa.md'].bytes=Buffer.from('متن بدون جدول');
  assert.equal(await check(contract,final,removed,r,q),'pending_review');
});
test('partial applies to documented damage only after independent control',async()=>{
  const gaps=[{page:2,id:'g2',impact:'unreadable label',evidence:'source image',reason:'torn corner'}];
  const partial={...final,gaps,allow_partial:true};
  const limited=id=>({...proof(id),verdict:'pass_with_limitations',accepted_gaps:gaps});
  assert.equal(await check(contract,partial,files,limited('R'),null),'pending_qa');
  assert.equal(await check(contract,partial,files,limited('R'),proof('Q')),'pending_qa');
  assert.equal(await check(contract,partial,files,limited('R'),limited('Q')),'delivery_pending');
  assert.equal(await check(contract,{...partial,allow_partial:false},files,limited('R'),limited('Q')),'blocked');
});
test('a known scan without image access yields to selectable input',()=>{
  const scan={...job,stage:'queued',scanned:true};
  assert.equal(next([scan,queued],caps,owner).book,'b');
});
test('never repeat a closed version or an alias of its original bytes',()=>{
  for (const stage of ['delivered','partial_delivery']){
    const closed={...job,stage,receipt_id:'accepted'};
    const alias={...job,book_version_id:'new-name',source_file_id:'copy',stage:'queued'};
    assert.equal(next([alias,job,queued,closed],caps,owner).book,'b');
  }
});
test('scoped evidence cannot be replaced by an anonymous role or wake',async()=>{
  assert.equal(next([job],caps,{ownership:'VERIFIED_OWNER'}).action,'wait_for_change');
  assert.throws(()=>record(config,receipt,[],contract,{ownership:'VERIFIED_OWNER'}),/owner/);
  const wake={trigger:'scheduled',schedule_id:'one',run_id:'r2',instruction:timer.instruction,evidence:'trace'};
  assert(!scheduleStatus(config,[timer],wake).states.includes('WAKE_OBSERVED'));
  const scheduled={...owner,scheduled:true,auto_continue:true};
  const r=await continuous({capacity:()=>true,snapshot:()=>({context:scheduled,jobs:[job],capabilities:caps}),
    current:()=>({...scheduled,auto_continue:false}),ownedStep:()=>assert.fail()});
  assert.equal(r.action,'observe');
});
test('material conflict is not silently discarded during recovery',async()=>{
  const store=memory();
  const a=await save(store,[row(1)]);
  const b=await save(store,[{...row(1),translation:'متفاوت'}]);
  const {checkpoint}=await adopt(store,[a]);
  const bad={...checkpoint,revision:2,artifacts:[a,b]};
  await assert.rejects(recover([bad,checkpoint],source,store.read,true),/conflict/);
});
test('genuine 3.0 chunks survive staging and revalidation without any translation call',async()=>{
  const legacy={book_version_id:'a',source_sha256:hash,pages:[row(1),row(2)]};
  const store=memory(),data=encode(legacy);store.createOnly('old',data);
  const old={worker:'test',source_file_id:'fixture',book_version_id:'a',revision:4,
    total_pages:3,source_sha256:hash,artifacts:[{id:'old',sha256:await sha256(data)}],
    completed_ranges:[[1,1],[2,2]],last_contiguous_page:2,next_page:3,blank_pages:[],gaps:[],
    pending_operation:operation};
  const existing={...config,package_version:'3.0.0',progress:old};
  const staged=upgradePlan(existing,template,true).config;
  const r=await recover([staged.progress],source,store.read,true);
  assert.deepEqual(r.pending_operations,[operation]);
  const upgraded=await adopt(store,[await save(store,r.pages)],{revision:5,pending_operations:r.pending_operations});
  assert.equal(upgraded.checkpoint.next_page,3);
  assert.deepEqual(upgraded.pages,legacy.pages);
  assert.deepEqual(store.read('old'),data);
  assert.equal(existing.progress.revision,4);
});
test('sheet append and ACK loss preserve custom columns, formulas, IDs and history',async()=>{
  const host=adapter();
  const prior={catalog_number:'0004',formula:'=1+2',custom:'keep',book_version_id:'old'};
  const rows=[structuredClone(prior)];
  host.inspect=()=>record(config,receipt,structuredClone(rows),contract,owner)==='reuse'?'verified':'absent';
  host.apply=()=>{rows.push({...receipt,revision:'1'});throw {network:true};};
  assert.equal(await reconcile(operation,host),'verified');
  assert.equal(await reconcile(operation,host),'verified');
  assert.equal(rows.length,2);
  assert.deepEqual(rows[0],prior);
});
test('full and partial evidence cannot be reclassified by inconsistent reports or strings',async()=>{
  const gaps=[{id:'g',impact:'lost row',page:2,reason:'torn',evidence:'source image'}];
  const limited=id=>({...proof(id),verdict:'pass_with_limitations',accepted_gaps:gaps});
  assert.equal(await check(contract,final,files,limited('R'),limited('Q')),'pending_review');
  assert.equal(await check(contract,{...final,allow_partial:'false',gaps},files,limited('R'),limited('Q')),'blocked');
  assert.equal(await check(contract,final,files,{...proof('R'),issues:[{severity:'major'}]},proof('Q')),'pending_review');
  assert.throws(()=>record({...config,allow_partial:'false'},{...receipt,gaps,status:'partial_delivery'},[],contract,owner));
  assert.throws(()=>record({...config,allow_partial:true},{...receipt,gaps:[{page:2}],status:'partial_delivery'},[],contract,owner));
});
test('a monitor-only scheduler cannot mutate through lower-level entry points',async()=>{
  const context={...owner,scheduled:true,auto_continue:false};
  assert.equal(next([job],caps,context).action,'observe');
  await assert.rejects(draftRun({...config,...context},source));
  await assert.rejects(reconcile(operation,{...adapter(),current:()=>context}),/owner/);
  assert.throws(()=>record(config,receipt,[],contract,context),/owner/);
});
test('incremental recovery reads only changed immutable objects, no trust in bare IDs',async()=>{
  const store=memory(), reads=[];
  const versions=new Map();
  const cached=immutableReader(id=>{reads.push(id);return store.read(id);},id=>versions.get(id));
  const a=await save(store,[row(1)]);
  const b=await save(store,[row(2)]);
  versions.set(a.id,'v1');
  const first=(await adopt(store,[a])).checkpoint;
  const second=(await adopt(store,[a,b])).checkpoint;
  await resume(first,source,cached,true);
  await resume(second,source,cached,true);
  assert.deepEqual(reads,[a.id,b.id]);
  await resume(second,source,cached,true);
  assert.deepEqual(reads,[a.id,b.id,b.id]);
  versions.set(a.id,'v2');
  store.objects.set(a.id,Buffer.from('corrupt'));
  await assert.rejects(resume(second,source,cached,true),/recovery_failed/);
});
test('checkpoint caller cannot downgrade the stored language requirement',async()=>{
  const store=memory(),ref=await save(store,[row(1)]);
  const {checkpoint}=await adopt(store,[ref]);
  await assert.rejects(resume(checkpoint,source,store.read,false),/policy mismatch/);
});

test('matching missing, null, blank or non-string identities never authorize an operation',async()=>{
  for (const key of ['worker','root_id','both']) {
    for (const value of [undefined,null,'','  \t',false,42]) {
      const bad=key==='both'?{worker:value,root_id:value}:{[key]:value};
      const context={...owner,...bad}, task={...job,...bad};
      assert.equal(ownership(context),'UNKNOWN');
      assert.equal((await continuous({
        capacity:()=>true,current:()=>context,
        snapshot:()=>({context,jobs:[task],capabilities:caps}),
        ownedStep:()=>assert.fail('shared write'),privateStep:()=>assert.fail('unbound private storage')
      })).action,'wait_for_change');
      assert.throws(()=>workspace([],{},context));
      await assert.rejects(consolidate(task,source,()=>assert.fail(),true,context),/owner/);
      assert.throws(()=>record({...config,...bad},{...receipt,...bad},[],contract,context),/owner/);
      assert.equal(schedule({...config,...bad},[{...timer,...bad}]),'UNKNOWN');
    }
  }
});

test('missing, expired and invalid next occurrences never verify or enable a schedule',()=>{
  for (const next_run_at of [undefined,null,'',' ',42,'tomorrow','2020-01-01T00:00:00Z',
    '2099-01-01T12:00:00','2099-02-31T12:00:00Z']) {
    const result=scheduleStatus(config,[{...timer,next_run_at}]);
    assert.deepEqual(result,{plan:'UNKNOWN',states:['SCHEDULE_CONFIGURED','UNKNOWN']});
  }
});

test('observed mode must be an explicit Boolean consistent with the effective instruction',()=>{
  for (const auto_continue of [undefined,null,false,'true',1]) {
    const result=scheduleStatus(config,[{...timer,auto_continue}]);
    assert.equal(result.plan,'UNKNOWN');
    assert(!result.states.includes('SCHEDULE_VERIFIED'));
    assert(!result.states.includes('AUTO_PRODUCTION_ENABLED'));
  }
  assert.equal(schedule(config,[{...timer,instruction:'MONITOR_ONLY report'}]),'UNKNOWN');
});

test('authorized monitor migration updates one bound ID and requires fresh readback',()=>{
  const desired={...config,schedule_id:timer.id};
  const existing=[{...timer,auto_continue:false,instruction:'MONITOR_ONLY report'}];
  assert.equal(scheduleStatus(desired,existing).plan,'update');
  const stale=structuredClone(existing);
  Object.assign(existing[0],{auto_continue:true,instruction:desired.instruction});
  assert.equal(scheduleStatus(desired,stale).states.at(-1),'MONITOR_ONLY');
  assert.equal(existing.length,1);
  assert.equal(existing[0].id,desired.schedule_id);
  assert.equal(scheduleStatus(desired,structuredClone(existing)).states.at(-1),'AUTO_PRODUCTION_ENABLED');
});

test('A B A counts twice even after serialization, diagnosis needs C and history stays bounded',()=>{
  const step=(state,run_id)=>progress(JSON.parse(JSON.stringify(state)),{run_id,actionable:true});
  const two=['A','B','A'].reduce(step,{});
  assert.equal(two.streak,2);
  assert.equal(two.diagnose,false);
  const three=step(two,'C');
  assert.equal(three.streak,3);
  assert.equal(three.diagnose,true);
  const reset=progress(three,{run_id:'D',actionable:true,events:[{kind:'page',id:'1',evidence:'saved'}]});
  assert.equal(step(reset,'B').streak,0);
  assert.equal(step({run_id:'old',streak:1},'old').streak,1);
  const many=Array.from({length:300},(_,i)=>String(i)).reduce(step,{});
  assert.equal(many.recent_runs.length,64);
  assert.equal(step(many,'236').streak,300);
});

const recoveryWake={...scope,trigger:'scheduled',schedule_id:timer.id,run_id:'r2',
  instruction:timer.instruction,instruction_version:timer.instruction_version,evidence:'trace',
  new_content_ref:after.ref,recovered_ref:before.ref,previous_run_id:'r1',prior_stopped:true,
  ownership_verified:true,readback:true,before,after};
const observedStates=patch=>scheduleStatus(config,[timer],{...recoveryWake,...patch}).states;
test('readback flag, same reference, rename and metadata-only revisions cannot prove progress',()=>{
  for (const patch of [{before:undefined,after:undefined},{after:undefined,new_content_ref:'p1'},
    {after:{...after,content_sha256:before.content_sha256}},
    {after:{...after,ref:'p1',content_sha256:before.content_sha256},new_content_ref:'p1'},
    {after:{...after,content_sha256:'different'}},{readback:false},{recovered_ref:'foreign'},
    {after:{...after,book_version_id:'other'}},{after:{...after,source_sha256:'0'.repeat(64)}},
    {after:{...after,run_id:'r1'}},{after:{...after,revision:1}},{after:{...after,revision:'2'}}]) {
    assert.equal(observedStates(patch).at(-1),'WAKE_OBSERVED');
  }
});
test('a later revision of the same stable ID with genuinely different bytes proves recovery',()=>{
  assert.equal(observedStates({after:{...after,ref:before.ref},new_content_ref:before.ref}).at(-1),'AUTO_RECOVERY_VERIFIED');
  for(const patch of [{ownership_verified:false},{prior_stopped:false},{previous_run_id:'foreign'}])
    assert.equal(observedStates(patch).at(-1),'AUTO_PRODUCTION_OBSERVED');
});
test('first creation needs an explicit empty baseline and cannot imply recovery',async()=>{
  const initial={...before,revision:0,ref:null,content_sha256:await sha256(Buffer.alloc(0))};
  assert.equal(observedStates({before:initial,recovered_ref:null}).at(-1),'AUTO_PRODUCTION_OBSERVED');
  assert.equal(observedStates({before:initial}).at(-1),'WAKE_OBSERVED');
});
test('schedule status distinguishes contradictory evidence from a consistent monitor',()=>{
  const flags=patch=>scheduleStatus(config,[{...timer,...patch}]).states;
  assert(flags({auto_continue:false}).includes('SCHEDULE_CONFLICT'));
  assert(!flags({auto_continue:false,instruction:'MONITOR_ONLY observe'}).includes('SCHEDULE_CONFLICT'));
  assert(!observedStates({auto_continue:false}).includes('WAKE_OBSERVED'));
});
test('private grant must survive staging and be valid at execution time',async()=>{
  assert.equal(template.private_drafts,false);
  const old={...config,package_version:'3.0.0'};
  assert.equal(upgradePlan(old,template,true).config.private_drafts,true);
  delete old.private_drafts;
  assert.equal(upgradePlan(old,template,true).config.private_drafts,false);
  const context={...ctx('UNKNOWN'),private_drafts:true};
  const revoked={...context,private_drafts:false};
  assert.equal(next([job],caps,revoked).action,'wait_for_change');
  const result=await continuous({capacity:()=>true,snapshot:()=>({context,jobs:[job],capabilities:caps}),
    current:()=>revoked,privateStep:()=>assert.fail('grant withdrawn'),ownedStep:()=>assert.fail()});
  assert.equal(result.action,'observe');
});

import {runSections,finalKeys} from '../native/sections.mjs';
import {blocker,activate,daily} from '../native/checks.mjs';

const sectionJob=()=>({...final,package_version:'3.2.0',glossary_sha256:hash,
  sections:[1,2,3].map(n=>({first:n,last:n,revision:1,owner:'author',input_sha256:hash,assets:[]})),
  render:{css:hash,font:hash,links:hash,pagination:hash},
  browser:{desktop:hash,mobile:hash,print:hash,pages:2,html:hashes['translation.fa.html']}});
function sectionHost(){
  const storage=new Map(),reports=new Map(),trace=[];
  return {current:()=>owner,capacity:()=>true,storage,reports,trace,
    produce:s=>{trace.push('P'+s.first);return encode(row(s.first));},
    openSection:k=>storage.get(k),saveSection:(k,r)=>storage.set(k,r),
    openReview:k=>reports.get(k),saveReview:(k,r)=>reports.set(k,r),
    review:s=>{trace.push('R'+s.first);return {key:s.key,verdict:'pass',reviewer:'reader',evidence:'line '+s.first};}};
}
test('ordinary continuous path produces the next section while independent review is outstanding',async()=>{
  const j=sectionJob(), h=sectionHost();
  let unblock,started;
  const reviewing=new Promise(resolve=>{started=resolve;});
  const resumed=new Promise(resolve=>{unblock=resolve;});
  const produce=h.produce, review=h.review;
  h.produce=async s=>{if(s.first===2){await reviewing;unblock();}return produce(s);};
  h.review=async s=>{if(s.first===1){started();await resumed;}return review(s);};
  const r=await continuous({...h,snapshot:()=>({context:owner,jobs:[j],capabilities:caps}),
    finishSections:(_,batch)=>{assert.equal(batch.stage,'merge');return {stop:'merged'};}});
  assert.equal(r.action,'merged');assert.equal(h.reports.size,3);
});
test('stop and resume, unchanged section reuse and localized invalidation',async()=>{
  const j=sectionJob(),h=sectionHost();
  h.capacity=()=>h.storage.size<1;
  assert.equal((await runSections(j,owner,h)).stage,'processing');
  h.capacity=()=>true;
  assert.equal((await runSections(j,owner,h)).stage,'merge');
  assert.equal(h.trace.filter(x=>x==='P1').length,1);
  h.trace.length=0;
  j.revision++;
  await runSections(j,owner,h);
  assert.deepEqual(h.trace,[]);
  j.sections[1].assets.push(hash);
  await runSections(j,owner,h);
  assert.deepEqual(h.trace,['P2','R2']);
  j.glossary_sha256='1'.repeat(64);
  await runSections(j,owner,h);
  assert.equal(h.trace.length,8);
});
test('parallel owners run disjoint ranges only, ordered merge and no dependent reviewer',async()=>{
  const j=sectionJob(),h=sectionHost();
  j.sections[1].owner='author2';
  let active=0,peak=0;
  h.parallel_sections=true;h.capacity_sections=2;
  h.produce=async s=>{
    peak=Math.max(peak,++active);
    await new Promise(resolve=>setTimeout(resolve,5));active--;
    return encode(row(s.first));
  };
  assert.deepEqual((await runSections(j,owner,h)).sections.map(s=>s.first),[1,2,3]);
  assert.equal(peak,2);
  h.reports.clear();
  h.review=s=>({reviewer:'author2',evidence:'foo',key:s.key,verdict:'pass'});
  await assert.rejects(runSections(j,owner,h),/dependent/);
  j.sections[1].first=1;
  await assert.rejects(runSections(j,owner,h),/coverage/);
});
test('final proof binds exact scope, boundaries, dependencies, revision, print and every viewed page',async()=>{
  const j=sectionJob(),h=sectionHost();
  const batch=await runSections(j,owner,h);
  j.sections=batch.sections;j.section_reviews=batch.reviews;
  const keys=await finalKeys(j,hashes);
  const review={...proof('reader'),binding:keys.review,coverage:true,boundaries:true};
  const qa={...proof('auditor'),binding:keys.qa,visual_pages:[1,2]};
  const gate=(job=j,r=review,q=qa)=>check(contract,job,files,r,q);
  assert.equal(await gate(),'delivery_pending');
  for(const field of Object.keys(j.render))
    assert.equal(await gate({...j,render:{...j.render,[field]:'2'.repeat(64)}}),'pending_qa');
  for(const patch of [{worker:'other'},{root_id:'other'},{revision:2},{section_reviews:[]},
    {glossary_ref:'new'},{sections:j.sections.map(s=>({...s,output_sha256:'3'.repeat(64)}))}])
    assert.equal(await gate({...j,...patch}),'pending_review');
  assert.equal(await gate(j,{...review,boundaries:false}),'pending_review');
  assert.equal(await gate(j,review,{...qa,visual_pages:[1]}),'pending_qa');
  assert.equal(await gate(j,review,{...qa,worker_ref:'author'}),'pending_qa');
  const changed=structuredClone(files);
  changed['translation.fa.md'].bytes=Buffer.from('ویرایش');
  assert.equal(await check(contract,j,changed,review,qa),'pending_review');
});
test('close before resume before inbox, retain blocker until its condition changes',async()=>{
  const open={...job,book_version_id:'open',source_sha256:'open'};
  const close={...job,stage:'pending_qa'};
  const jobs=[queued,open,close], calls=[];
  const h={current:()=>owner,capacity:()=>true,snapshot:()=>({context:owner,jobs,capabilities:caps}),
    ownedStep:plan=>{calls.push(plan.book);return plan.book==='a'?
      {blocker:{reason:'printer unavailable',recheck:'print',condition:'v1'}}:{stop:'work'};},
    saveBlocker:(_,b)=>{close.blocker=b;}};
  await continuous(h);await continuous(h);
  assert.deepEqual(calls,['a','open','open']);
  assert.deepEqual(close.blocker,blocker(close,'printer unavailable','print','v1'));
  assert.equal(next(jobs,caps,{...owner,conditions:{print:'v2'}}).book,'a');
  assert.equal(next([queued,open,{...job,stage:'correction'}],caps,owner).book,'a');
});
for (const v of ['3.0.0','3.1.0']) test('safe activation and fallback from '+v,async()=>{
  const cfg={...config,package_version:v,mapping_id:'map',schedule_id:'timer',pending:['one'],
    checkpoint:{cursor:65},history:['ok'],ownership:'VERIFIED_OWNER'};
  const candidate={action:'stage',tag:'v3.2.0',pin:{version:'3.2.0',commit:'a'.repeat(40),manifest:hash},zip_sha256:hash};
  let pointer=cfg;
  const host={current:()=>owner,safeBoundary:()=>true,verifyAssets:()=>true,
    readActive:()=>pointer,restorePrevious:(_,old)=>{pointer=old;},
    renderInstruction:()=>config.instruction,verifyState:()=>true,switchVerified:(_,next)=>{pointer=next;return true;}};
  for (const key of ['safeBoundary','verifyAssets','verifyState','switchVerified'])
    assert.equal((await activate(cfg,template,candidate,{...host,[key]:()=>false})).action,'keep');
  const lost={...host,switchVerified:(_,next)=>{pointer=next;throw Error('response lost');}};
  assert.equal((await activate(cfg,template,candidate,lost)).action,'keep');
  assert.equal(pointer,cfg);
  const result=await activate(cfg,template,candidate,host);
  assert.equal(result.action,'activated');assert.equal(result.previous,cfg);
  for(const key of ['mapping_id','schedule_id','pending','checkpoint','history','ownership','root_id','worker'])
    assert.deepEqual(result.config[key],cfg[key]);
});
test('daily report separates unique deliveries, pages, five clocks and documented cost',()=>{
  const now=Date.parse('2026-03-01T00:00:00Z');
  const base={book_version_id:'a',at:new Date(now).toISOString(),readback:true};
  const events=['translation','review_wait','qa','transfer_wait','receipt'].map((kind,i)=>({...base,kind,
    event_id:kind,started_at:new Date(now-1000*(i+1)).toISOString(),receipt_id:'1',status:'delivered'}));
  const page={...base,event_id:'p',kind:'text',pages:[1,2,1],tokens:10,cost:1,currency:'USD',usage_ref:'log'};
  const r=daily([...events,...events,page,page,{...events[4],event_id:'partial',book_version_id:'b',
    receipt_id:'2',status:'partial_delivery'},{...page,at:new Date(now-86400000).toISOString(),event_id:'old',pages:[3]}],now);
  assert.deepEqual(r,{delivered:1,partial:1,text_pages:2,seconds:{translation:1,review_wait:2,qa:3,transfer_wait:4,receipt:10},
    documented_tokens:10,documented_cost:1,currency:'USD'});
  assert.equal(daily([]).seconds.qa,null);
  assert.equal(daily([]).documented_tokens,null);
});
test('collect section timings without replaying work on telemetry outage',async()=>{
  const h=sectionHost(), events=[];
  h.appendMetric=e=>events.push(e);
  await runSections(sectionJob(),owner,h);
  assert.deepEqual(events.map(e=>e.kind).sort(),[...Array(3).fill('review_wait'),...Array(3).fill('translation')]);
  const j={...job,stage:'delivery_pending'};
  let moved=0;
  Object.assign(h,{snapshot:()=>({context:owner,jobs:[j],capabilities:caps}),
    appendMetric:()=>{throw Error('offline');},ownedStep:()=>{moved++;return {stop:'done'};}});
  await continuous(h);
  assert.equal(moved,1);assert(h.metricsIncomplete);
});
