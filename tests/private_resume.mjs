// Test adapter only. Each invocation sees only the files on disk.
import assert from 'node:assert/strict';
import {readFileSync as read, writeFileSync, mkdirSync, readdirSync} from 'node:fs';
import {dirname} from 'node:path';
import {continuous, scheduleStatus, sha256, draftRun, saveDraft, resume, consolidate,
        check, record} from '../native/checks.mjs';

const last=Number(process.argv[2]);
const load=path=>JSON.parse(read(path));
const create=(path,data)=>writeFileSync(path,data,{flag:'wx'});
const text=load('pages.json');
const source={id:'synthetic',book_version_id:'trial',bytes:read('source.pdf'),pages:text.length};
const config={worker:'worker',root_id:'library',catalog_id:'catalog',private_drafts:true,
  auto_continue:true,schedule_id:'timer',instruction:'AUTO_CONTINUE synthetic',instruction_version:'3.1.0',
  timezone:'UTC',watchdog_interval_minutes:30};
const timer={...config,id:config.schedule_id,enabled:true,minutes:30,can_produce:true,
  ownership_safe:true,can_recover:true,next_run_at:new Date(Date.now()+1800000).toISOString()};
assert.equal(scheduleStatus(config,[timer]).plan,'reuse');
const context={...config,scheduled:true,ownership:'UNKNOWN'};
const run=await draftRun(context,source);
const job={...run,stage:'processing',total_pages:318,source_language:'en',policy:'translate_to_fa',
  translated:true,glossary_ref:'litres-v1',style:'formal',blank_pages:[],gaps:[],
  last_content_progress_at:new Date().toISOString(),pending_operations:[]};
const store={read,createOnly(path,data){
  mkdirSync(dirname(path),{recursive:true});
  create(path,data);
  return path;
}};
const artifacts=readdirSync('.').filter(name=>name.endsWith('.ref')).sort().map(load);
const total=()=>artifacts.at(-1)?.last??0;
const first=total()+1;
const coverage=async()=>{
  const count=total(), ranges=[[1,count]];
  if (count) assert.deepEqual(await resume({...job,format:2,artifacts,revision:artifacts.length,
    processed_ranges:ranges,translated_ranges:ranges,verified_ranges:ranges,completed_ranges:ranges,
    incomplete_ranges:[],last_contiguous_page:count,next_page:count+1},source,read,true),
    {next_page:count+1,verified_pages:count});
  const rows=artifacts.flatMap(ref=>load(ref.id).pages);
  assert.equal(rows.length,count);
  rows.forEach(({page,original,translation},i)=>{
    assert.equal(page,i+1);
    assert.equal(original,text[i]);
    assert.equal(translation,'نمونهٔ '+page+'، '+(2*page)+' لیتر.');
  });
  return {ref:artifacts.at(-1)?.id,run_id:artifacts.at(-1)?.run_id,revision:artifacts.length,
    book_version_id:job.book_version_id,source_sha256:job.source_sha256,
    content_sha256:await sha256(Buffer.from(rows.length?JSON.stringify(rows):''))};
};
const before=await coverage();
const candidate={...job,revision:artifacts.length+1,artifacts};
await assert.rejects(consolidate(candidate,source,read,true,context),/owner/);

if (first<=318) {
  let stored=false;
  const result=await continuous({
    capacity:()=>!stored,current:()=>context,
    snapshot:()=>({context,capabilities:{read:true,private_drafts:true,create_only:true,readback:true},
      jobs:[{...job,draft_ranges:artifacts.map(ref=>[ref.first,ref.last])}]}),
    ownedStep:()=>assert.fail('shared write without ownership'),
    privateStep:async plan=>{
      assert.equal(plan.action,'independent_draft');
      assert.equal(plan.first,first);
      const pages=text.slice(plan.first-1,last).map((original,i)=>{
        const [,number,litres]=/^Sample (\d+): (\d+) litres\.$/.exec(original);
        return {page:first+i,original,translation:'نمونهٔ '+number+'، '+litres+' لیتر.'};
      });
      const ref=await saveDraft(context,run,source,{...candidate,artifacts:undefined,pages,status:'draft',
        boundary_evidence:'each measurement ends on its own page'},store);
      artifacts.push(ref);
      create(artifacts.length+'.ref',JSON.stringify(ref));
      stored=true;
      return {changed:true,checkpoint:true};
    }
  });
  assert.equal(result.action,'capacity');
  const after=await coverage();
  const {states}=scheduleStatus(config,[timer],{...context,trigger:'scheduled',run_id:run.run_id,
    evidence:'synthetic-trigger',before,after,readback:true,new_content_ref:after.ref});
  assert.equal(states.at(-1),'AUTO_PRODUCTION_OBSERVED');
  assert.equal(total(),last);
  console.log(JSON.stringify({first,last,status:states.at(-1)}));
} else {
  // Mock role attestations exercise the gate, not human or model quality.
  const owner={...context,ownership:'VERIFIED_OWNER'};
  const {checkpoint,pages}=await consolidate(candidate,source,read,true,owner);
  assert.equal(checkpoint.next_page,319);
  create('merged.json',JSON.stringify(checkpoint));
  assert.equal((await resume(load('merged.json'),source,read,true)).verified_pages,318);
  const contract=load(new URL('../standards/output.json',import.meta.url));
  const book={...checkpoint,prefix:'Samples',producer:'producer'};
  const output={'original.pdf':source.bytes,'original.md':pages.map(r=>r.original).join('\n\n'),
    'translation.fa.md':pages.map(r=>r.translation).join('\n\n'),
    'translation.fa.html':'<html lang="fa" dir="rtl"><meta charset="utf-8">'+
      pages.map(r=>'<p>'+r.translation+'</p>').join('')+'</html>'};
  const files={},hashes={},links={};
  for (const [name,data] of Object.entries(output)) {
    files[name]={name:book.prefix+' — '+name,bytes:Buffer.from(data)};
    hashes[name]=await sha256(files[name].bytes);
    links[name]='delivery/'+name;
  }
  const report=(worker_ref,keys)=>({worker_ref,hashes,scope:'318 pages',evidence:['simulation'],
    verdict:'pass',revision:book.revision,book_version_id:book.book_version_id,
    checks:Object.fromEntries(keys.map(k=>[k,true]))});
  const review=report('reviewer',contract.review);
  const qa=report('qa',[...contract.qa,...contract.reading]);
  assert.equal(await check(contract,book,files),'pending_review');
  assert.equal(await check(contract,book,files,review),'pending_qa');
  assert.equal(await check(contract,book,files,review,qa),'delivery_pending');
  const receipt={...book,catalog_id:config.catalog_id,folder_id:'delivery',links,hashes,receipt_id:'one',
    review_ref:'review',qa_ref:'qa',status:'delivered',verified_at:new Date().toISOString()};
  assert.throws(()=>record(config,receipt,[],contract,context),/owner/);
  mkdirSync('delivery');
  for (const [name,path] of Object.entries(links)) {
    create(path,files[name].bytes);
    assert.equal(await sha256(read(path)),hashes[name]);
  }
  assert.equal(record(config,receipt,load('catalog.json'),contract,owner),'register_once');
  writeFileSync('catalog.json',JSON.stringify([receipt]));
  assert.equal(record(config,receipt,load('catalog.json'),contract,owner),'reuse');
  console.log(JSON.stringify({first,last,status:receipt.status}));
}
