import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,writeFileSync,mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {next,workspace,schedule,sha256,merge,resume,roles,check,record,report} from '../native/checks.mjs';

const read=path=>readFileSync(new URL('../'+path,import.meta.url));
const contract=JSON.parse(read('standards/output.json'));
const config={...JSON.parse(read('templates/config.example.json')),root_id:'root',catalog_id:'sheet'};
const scope={worker:config.worker,root_id:config.root_id};
const owner={...scope,ownership:'VERIFIED_OWNER'};
Object.assign(config,{timezone:'UTC',instruction:'AUTO_CONTINUE synthetic instruction'});
const scheduled={...config,id:'s',next_run_at:new Date(Date.now()+1800000).toISOString(),enabled:true,ownership_safe:true,can_produce:true,can_recover:true};
const caps={read:true,save:true,move:true,catalog:true,readback:true,independentReview:true,
  independentQA:true,screen:true,print:true};
const book=(id,stage='queued')=>({...scope,book_version_id:id,stage,translated:true});
const source={id:'pdf',bytes:read('tests/fixtures/v2/nonfa.pdf'),pages:3};
const hash=await sha256(source.bytes);
const bytes=s=>Buffer.from(JSON.stringify(s));
const chunk={book_version_id:'a',source_sha256:hash,pages:[
  {page:1,original:'Read',translation:'بخوانید'},{page:2,original:'Carefully',translation:'با دقت'}]};
// The previous unversioned shape must remain readable after a 3.1 upgrade.
const progress={blank_pages:[],gaps:[],book_version_id:'a',
  source_file_id:source.id,source_sha256:hash,total_pages:3,revision:1,completed_ranges:[[1,2]],
  last_contiguous_page:2,next_page:3,artifacts:[{id:'one',sha256:await sha256(bytes(chunk))}]};
const resources=Object.keys(workspace([],{},config)).map(role=>({role,id:role==='Catalog'?'sheet':role,
  root:'root',worker:config.worker,writable:true,title:'existing '+role}));
const plan=()=>workspace(resources,{Catalog:'sheet'},config);

for(const missing of ['Python','ADC','Codex CLI','Chromium']) test('startup without '+missing,()=>{
  const observed={read:true,save:true,move:true,[missing]:false};
  assert.equal(plan().Catalog,'sheet');
  assert.equal(next([book('a')],observed,owner).action,'queued');
});
test('selectable PDF proceeds without OCR, scan waits',()=>{
  assert.equal(source.bytes.subarray(0,4).toString(),'%PDF');
  assert.equal(next([{...book('scan','processing'),scanned:true},book('text','processing')],caps,owner).book,'text');
});
test('adopt existing workspace by ID and detect ambiguity',()=>{
  assert.equal(plan().Inbox,'Inbox');
  assert.throws(()=>workspace([...resources,resources[0]],{},config));
});
for(const role of ['Inbox','Catalog']) test('create missing '+role+' once',()=>{
  const existing=resources.filter(r=>r.role!==role);
  for(let turn=0;turn<2;turn++){
    const pending=Object.entries(workspace(existing,{},config)).filter(([,id])=>!id);
    assert.deepEqual(pending.map(([name])=>name),turn?[]:[role]);
    for(const [name] of pending) existing.push(resources.find(r=>r.role===name));
  }
});
test('no central writes',()=>assert.throws(()=>workspace(resources.map(r=>({...r,central:r.role==='Catalog'})),{},config)));
test('cross-worker isolation',()=>assert.throws(()=>workspace(resources,{}, {...config,worker:'other'})));
test('persisted content resumes, corrupt content cannot',async()=>{
  assert.equal((await resume(progress,source,()=>bytes(chunk),true)).next_page,3);
  await assert.rejects(resume(progress,source,()=>bytes({}),true));
  await assert.rejects(resume({...progress,next_page:2},source,()=>bytes(chunk),true));
});
test('workspace loss, fresh read from durable folder',async t=>{
  const dir=mkdtempSync(join(tmpdir(),'native-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  writeFileSync(join(dir,'one'),bytes(chunk));
  writeFileSync(join(dir,'state'),bytes(progress));
  const recovered=JSON.parse(readFileSync(join(dir,'state')));
  assert.equal((await resume(recovered,source,id=>readFileSync(join(dir,id)),true)).verified_pages,2);
});
test('minimal context, no historical objects read',async()=>{
  const reads=[];
  await resume(progress,source,id=>{reads.push(id);return bytes(chunk)},true);
  assert.deepEqual(reads,['one']);
});
test('controlled section merge',()=>{
  const a={first:1,last:1,content:'اول',style:'formal',glossary:'g'};
  const b={...a,first:2,last:3,content:'دوم',boundary_evidence:'joined table rows'};
  assert.equal(merge([b,a],1,3),'اول\n\nدوم');
  for(const patch of [{first:1},{first:3},{glossary:'x'},{boundary_evidence:''}])
    assert.throws(()=>merge([a,{...b,...patch}],1,3));
});
const job={book_version_id:'a',producer:'writer',source_sha256:hash,total_pages:3,
  policy:'translate_to_fa',prefix:'Reading — Test — a',revision:1,gaps:[]};
const files={}, hashes={},links={};
for(const role of roles(contract,job.policy)){
  const content=role==='original.pdf'?source.bytes:Buffer.from('نمونه '+role);
  files[role]={bytes:content,name:job.prefix+' — '+role};
  hashes[role]=await sha256(content);
  links[role]='mock/'+role;
}
const proof=worker_ref=>({worker_ref,revision:1,book_version_id:'a',hashes,scope:'all',evidence:['mock'],
  verdict:'pass',checks:Object.fromEntries([...contract.review,...contract.qa,...contract.reading].map(k=>[k,true]))});
const review=proof('review'), qa=proof('qa');
const receipt={...JSON.parse(read('templates/receipt.example.json')),worker:config.worker,catalog_id:'sheet',
  receipt_id:'r',book_version_id:'a',revision:1,source_file_id:source.id,source_sha256:hash,
  hashes,links,folder_id:'out',policy:job.policy,review_ref:'review',qa_ref:'qa',status:'delivered',
  verified_at:'2026-01-01T00:00:00Z'};
test('mock Drive move and reopen, reconcile interrupted upload',async()=>{
  const drive=new Map([[source.id,{parent:plan().Inbox,bytes:source.bytes}]]);
  let moves=0;
  for(const to of ['Processing','Output','Output']){
    const file=drive.get(source.id);
    if(file.parent!==plan()[to]){ drive.set(source.id,{...file,parent:plan()[to]}); moves++; }
    assert.equal(await sha256(drive.get(source.id).bytes),hash);
  }
  assert.equal(moves,2);
});
test('mock Sheets register and reopen without changing prior row',()=>{
  const rows=[{receipt_id:'old',number:'004'}];
  for(let i=0;i<2;i++) if(record(config,receipt,structuredClone(rows),contract,owner)==='register_once') rows.push({...receipt,verified_pages:3});
  assert.equal(rows.length,2);
  assert.equal(rows[0].number,'004');
  assert.deepEqual(rows[1],{...receipt,verified_pages:3});
});
test('receipt conflict and incomplete inventory rejected',()=>{
  assert.throws(()=>record(config,receipt,[{...receipt,folder_id:'other'}],contract,owner));
  assert.throws(()=>record(config,{...receipt,hashes:{'original.pdf':hash}},[],contract,owner));
});
test('independent review and QA',async()=>{
  assert.equal(await check(contract,job,files,review,qa),'delivery_pending');
  assert.equal(await check(contract,job,files,proof('writer'),qa),'pending_review');
  assert.equal(await check(contract,job,files,review,review),'pending_qa');
});
test('missing print stays pending',async()=>{
  assert.equal(await check(contract,job,files,review,{...qa,checks:{...qa.checks,a4:false}}),'pending_qa');
  assert.equal(next([book('a','pending_qa')],{...caps,print:false},owner).action,'wait_for_change');
});
test('no false delivery after edit',async()=>{
  assert.equal(await check(contract,{...job,revision:2},files,review,qa),'pending_review');
  await assert.rejects(check(contract,job,{},review,qa));
  const changed=structuredClone(files);
  changed['original.md'].bytes=Buffer.from('edited');
  assert.equal(await check(contract,job,changed,review,qa),'pending_review');
});
test('partial needs explicit permission and identical gaps',async()=>{
  const gaps=[{page:2,id:'g2',impact:'lost chart',reason:'torn',evidence:'image 2'}];
  const limited=r=>({...r,verdict:'pass_with_limitations',accepted_gaps:gaps});
  assert.equal(await check(contract,{...job,gaps},files,limited(review),limited(qa)),'blocked');
  assert.equal(await check(contract,{...job,gaps,allow_partial:true},files,limited(review),limited(qa)),'delivery_pending');
  assert.equal(record({...config,allow_partial:true},{...receipt,gaps,status:'partial_delivery'},[],contract,owner),'register_once');
});
for(const size of [1,5,10,11,50,100]) test('continuous execution simulation '+size,()=>{
  const jobs=Array.from({length:size},(_,i)=>book(String(i)));
  for(const j of jobs) for(const [stage,after] of Object.entries({queued:'processing',processing:'pending_review',
    pending_review:'pending_qa',pending_qa:'delivery_pending',delivery_pending:'delivered'})){
    assert.deepEqual(next(jobs,caps,owner),{book:j.book_version_id,action:stage});
    j.stage=after;
  }
  assert.equal(next(jobs,caps,owner).action,'monitor');
});
test('new PDF after empty Inbox, open book priority',()=>{
  assert.equal(next([],caps,owner).action,'monitor');
  assert.equal(next([book('new')],caps,owner).book,'new');
  assert.equal(next([book('new'),book('open','pending_qa')],caps,owner).book,'open');
});
test('30 minute watchdog',()=>{
  assert.equal(config.watchdog_interval_minutes,30);
  assert.equal(schedule(config,[]),'create');
  assert.equal(schedule(config,[{...scheduled,minutes:60}]),'update');
});
test('no duplicate schedule or active writer',()=>{
  const s={...scheduled,minutes:30};
  assert.equal(schedule(config,[s]),'reuse');
  assert.throws(()=>schedule(config,[s,s]));
  assert.equal(next([book('a')],caps,{busy:true}).action,'observe');
});
test('no setup-only loop',()=>{
  assert.equal(next([book('a','blocked')],caps,owner).action,'wait_for_change');
  assert.equal(next([book('a','blocked'),book('b')],caps,owner).book,'b');
});
test('dashboard excludes partial and missing receipts',()=>{
  const rows=[{...receipt,verified_pages:3,started_at:'2025-12-31T23:00Z',delivered_at:receipt.verified_at},
    {book_version_id:'b',status:'partial_delivery',receipt_id:'b',verified_pages:1},
    {book_version_id:'c',status:'delivered',verified_pages:2}];
  const r=report(rows,Date.parse('2026-01-02T03:00Z'));
  assert.deepEqual([r.delivered,r.partial,r.last_24h,r.last_7d,r.mean_seconds,r.verified_pages,r.qa_seconds],[1,1,0,1,3600,6,null]);
});
