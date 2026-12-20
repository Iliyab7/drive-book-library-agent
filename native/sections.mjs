// Inputs are trusted host observations. Keep per-section revisions independent of the book revision.
import {sha256, ownership, measured} from './checks.mjs';

const requireThat=(ok,message)=>{if (!ok) throw Error(message);};
const id=x=>typeof x==='string' && x.trim().length>0;
const digest=x=>typeof x==='string' && /^[a-f0-9]{64}$/.test(x);
const positive=x=>Number.isSafeInteger(x)&&x>0;
const fingerprint=value=>sha256(new TextEncoder().encode(JSON.stringify(value)));
const scope=j=>[j.worker,j.root_id,j.book_version_id,j.source_file_id,j.source_sha256];
const independent=(who,job)=>id(who) && who!==job.producer && job.sections.every(s=>who!==s.owner);

function validate(job) {
  requireThat(scope(job).every(id) && digest(job.source_sha256) && positive(job.total_pages) &&
    id(job.producer) && id(job.style) && id(job.glossary_ref) && digest(job.glossary_sha256) &&
    positive(job.revision) && job.sections?.length,'missing book identity');
  let first=1;
  for (const s of job.sections) {
    requireThat(s.first===first && positive(s.last) && s.last>=first && positive(s.revision) &&
      id(s.owner) && digest(s.input_sha256) && Array.isArray(s.assets) && s.assets.every(digest),
      'invalid section or coverage');
    first=s.last+1;
  }
  requireThat(first===job.total_pages+1,'incomplete section plan');
}

async function inputKey(job,s) {
  return fingerprint([...scope(job),job.policy,job.style,job.glossary_ref,job.glossary_sha256,
    s.first,s.last,s.owner,s.revision,s.input_sha256,s.assets]);
}
async function binding(job,s) {
  requireThat(digest(s.output_sha256),'missing stable bytes');
  return fingerprint([await inputKey(job,s),s.output_sha256]);
}
const reviewed=(r,key,job)=>r?.key===key && independent(r.reviewer,job) &&
  id(r.evidence) && r.verdict==='pass';

// Store callbacks are immutable, worker-confined and idempotent by key. No shared delivery here.
export async function runSections(job,context,host) {
  validate(job);
  const guard=async()=>{
    const now=await host.current();
    for(const c of [context,now]) requireThat(ownership(c)==='VERIFIED_OWNER' &&
      (!c.scheduled || c.auto_continue===true) && c.worker===job.worker && c.root_id===job.root_id &&
      c.fence===context.fence && c.run_id===context.run_id,'lost section ownership');
  };
  const limit=host.parallel_sections===true && positive(host.capacity_sections)?host.capacity_sections:1;
  const results=[], reviews=[];
  let reviewTail=Promise.resolve();
  const lanes=new Map();
  let stopped=false;
  async function produce(s,i) {
    if (stopped || !await host.capacity()) { stopped=true; return; }
    await guard();
    const key=await inputKey(job,s);
    const task={...s,key,scope:scope(job),glossary_ref:job.glossary_ref,
      glossary_sha256:job.glossary_sha256,style:job.style,policy:job.policy};
    let stable=await host.openSection(key);
    if (!stable) {
      const bytes=await measured(host,job,'translation',()=>host.produce(task));
      requireThat(bytes?.byteLength,'empty section');
      await guard();
      const hash=await sha256(bytes);
      await host.saveSection(key,{bytes,sha256:hash,ready_at:new Date().toISOString()},context);
      stable=await host.openSection(key);
      requireThat(stable?.sha256===hash,'section write mismatch');
    }
    requireThat(stable.bytes?.byteLength && stable.sha256===await sha256(stable.bytes),'section readback');
    requireThat(!s.output_sha256 || stable.sha256===s.output_sha256,'changed stable section');
    const section={...s,output_sha256:stable.sha256};
    const ready=new Date().toISOString();
    const proofKey=await binding(job,section);
    results[i]=section;
    // A single independent reviewer lane overlaps the producer lanes.
    reviewTail=reviewTail.then(async()=>{
      let proof=await host.openReview(proofKey);
      if (!reviewed(proof,proofKey,job) && host.review && await host.capacity()) {
        await guard();
        const report=await measured(host,job,'review_wait',()=>host.review({...task,
          bytes:stable.bytes,output_sha256:stable.sha256,input_key:key,key:proofKey}),stable.ready_at??ready);
        if (report) {
          requireThat(report.key===proofKey && independent(report.reviewer,job) && id(report.evidence),
            'foreign or dependent section review');
          await guard();
          await host.saveReview(proofKey,report,context);
          proof=await host.openReview(proofKey);
        }
      }
      reviews[i]=proof;
    });
    // Observe rejections immediately even while production is still running.
    reviewTail.catch(()=>{stopped=true;});
  }
  job.sections.forEach((s,i)=>{
    if (!lanes.has(s.owner)) lanes.set(s.owner,[]);
    lanes.get(s.owner).push([s,i]);
  });
  const queue=[...lanes.values()];
  async function lane(){
    while(queue.length && !stopped) {
      for(const args of queue.shift()) {
        if (stopped) return;
        try { await produce(...args); } catch(error) {stopped=true; throw error;}
      }
    }
  }
  const done=await Promise.allSettled(Array.from({length:Math.min(limit,queue.length)},lane));
  await reviewTail;
  for(const entry of done) if(entry.status==='rejected') throw entry.reason;
  await guard();
  let stage=stopped?'processing':'merge';
  for(let i=0;i<job.sections.length && !stopped;i++) {
    if(!reviewed(reviews[i],await binding(job,results[i]),job)) stage='pending_review';
  }
  return {stage,sections:results,reviews};
}

// Recompute from the reopened inputs. QA also binds the actual print and screen artifacts.
export async function finalKeys(job,hashes) {
  validate(job);
  const keys=await Promise.all(job.sections.map(s=>binding(job,s)));
  const review=await fingerprint([...scope(job),job.revision,job.total_pages,job.gaps,keys,
    Object.entries(hashes).sort(),job.section_reviews?.map(r=>[r?.key,r?.reviewer,r?.evidence])]);
  const {css,font,links,pagination}=job.render??{};
  const {desktop,mobile,print,pages}=job.browser??{};
  const qa=await fingerprint([review,css,font,links,pagination,desktop,mobile,print,pages]);
  return {keys,review,qa};
}

export async function sectionGate(job,hashes,review,qa) {
  const keys=await finalKeys(job,hashes);
  if (!independent(review?.worker_ref,job) || review.binding!==keys.review ||
      job.section_reviews?.length!==keys.keys.length || review.coverage!==true || review.boundaries!==true ||
      !keys.keys.every((key,i)=>reviewed(job.section_reviews?.[i],key,job))) return 'pending_review';
  if (!independent(qa?.worker_ref,job) || qa.binding!==keys.qa ||
      job.section_reviews.some(r=>r.reviewer===qa.worker_ref)) return 'pending_qa';
  if (job.policy!=='source_persian') {
    const b=job.browser, r=job.render;
    if (![b?.desktop,b?.mobile,b?.print,r?.css,r?.font,r?.links,r?.pagination].every(digest) ||
        b.html!==hashes['translation.fa.html'] || !positive(b.pages) ||
        !Array.isArray(qa.visual_pages) || qa.visual_pages.length!==b.pages ||
        !qa.visual_pages.every((n,i)=>n===i+1)) return 'pending_qa';
  }
  return 'delivery_pending';
}
