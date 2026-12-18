// Optional pure checks for JS-capable agents. No network, runtime imports or persistent service.
const requireEvidence = (condition, message) => { if (!condition) throw Error(message); };
const canonical = value => JSON.stringify(value, (_,v) => v && typeof v==='object' && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])) : v);
const same = (a,b) => canonical(a) === canonical(b);
export async function sha256(bytes) {
  const digest = await crypto.subtle.digest('SHA-256',bytes);
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2,'0')).join('');
}

export function workspace(existing, provided, scope) {
  const plan = {};
  for (const role of ['Inbox','Processing','Output','Partial Deliveries','_system','Catalog']) {
    const matches = existing.filter(r => provided[role] ? r.id === provided[role] : r.role === role);
    requireEvidence(matches.length <= 1 && (!provided[role] || matches.length), 'ambiguous or missing resource');
    const resource = matches[0];
    if (resource) {
      requireEvidence(resource.worker === scope.worker && resource.root === scope.root_id &&
        resource.role === role && resource.writable && !resource.central, 'outside worker scope');
    }
    plan[role] = resource?.id ?? null; // Only null entries need creation after complete discovery.
  }
  const ids = Object.values(plan).filter(Boolean);
  requireEvidence(new Set(ids).size === ids.length, 'overlapping resources');
  return plan;
}

export function next(jobs, capabilities, {busy=false, on_empty='monitor'}={}) {
  if (busy) return {action:'observe'};
  const waiting = [];
  for (const j of [...jobs].sort((a,b) => Number(a.stage==='queued')-Number(b.stage==='queued'))) {
    if (['delivered','partial_delivery'].includes(j.stage)) continue;
    const needs = {
      queued:['read','save'], processing:['read','save',...(j.scanned ? ['readImage'] : [])],
      pending_review:['independentReview'], pending_qa:['independentQA',...(j.translated ? ['screen','print'] : [])],
      delivery_pending:['move','catalog','readback']
    }[j.stage];
    if (needs?.every(key => capabilities[key] === true)) return {book:j.book_version_id,action:j.stage};
    waiting.push(j.book_version_id);
  }
  return {action: waiting.length ? 'wait_for_change' : on_empty, waiting};
}

export function schedule(config, observed) {
  const matches=observed.filter(s => s.worker===config.worker && s.root_id===config.root_id);
  requireEvidence(matches.length<=1,'multiple watchdogs');
  if (config.schedule_id) requireEvidence(matches[0]?.id===config.schedule_id,'unresolved schedule');
  return !matches.length ? 'create' :
    matches[0].enabled && matches[0].minutes===config.watchdog_interval_minutes ? 'reuse' : 'update';
}

export function merge(parts,first,last) {
  let page=first;
  const ordered=[...parts].sort((a,b)=>a.first-b.first);
  for (const p of ordered) {
    requireEvidence(p.first===page && Number.isInteger(p.last) && p.last>=page &&
      p.glossary && p.glossary===ordered[0].glossary && p.style && p.style===ordered[0].style &&
      p.content?.trim() && (page===first || p.boundary_evidence?.trim()),'gap, overlap or unresolved boundary');
    page=p.last+1;
  }
  requireEvidence(page===last+1 && ordered.length,'incomplete merge');
  return ordered.map(p=>p.content).join('\n\n');
}

// read(id) must retrieve actual durable bytes. Page records bind each physical page to its content.
export async function resume(p,source,read,translated) {
  requireEvidence(p.source_file_id===source.id && p.source_sha256===await sha256(source.bytes) &&
    p.total_pages===source.pages && p.book_version_id && p.revision>0,'wrong source');
  const pages=new Map();
  for (const ref of p.artifacts) {
    const bytes=await read(ref.id);
    requireEvidence(bytes?.byteLength && await sha256(bytes)===ref.sha256,'recovery_failed');
    const chunk=JSON.parse(new TextDecoder().decode(bytes));
    requireEvidence(chunk.book_version_id===p.book_version_id && chunk.source_sha256===p.source_sha256,'foreign checkpoint');
    for (const row of chunk.pages) {
      requireEvidence(Number.isInteger(row.page) && row.page>=1 && row.page<=p.total_pages &&
        !pages.has(row.page) && row.original?.trim() && (!translated || row.translation?.trim()),'invalid page content');
      pages.set(row.page,row);
    }
  }
  const completed=[];
  for(const [a,b] of p.completed_ranges) {
    requireEvidence(Number.isInteger(a) && Number.isInteger(b) && a>0 && a<=b && b<=source.pages && a>(completed.at(-1)??0),'invalid coverage');
    for(let i=a;i<=b;i++) completed.push(i);
  }
  requireEvidence(completed.length>0 && same(completed,[...pages.keys()].sort((a,b)=>a-b)),'unverified coverage');
  const seen=new Set(completed);
  for(const e of [...p.blank_pages,...p.gaps]) {
    requireEvidence(Number.isInteger(e.page) && e.page>=1 && e.page<=source.pages && !seen.has(e.page) &&
      e.reason && e.evidence,'unverified exception');
    seen.add(e.page);
  }
  let cursor=1;
  while(seen.has(cursor)) cursor++;
  requireEvidence(cursor===p.next_page && cursor-1===p.last_contiguous_page,'wrong cursor');
  return {next_page:cursor,verified_pages:completed.length};
}

export function roles(contract,policy) {
  requireEvidence(contract.policies.includes(policy),'unknown language policy');
  return contract.base.concat(policy==='source_persian'?[]:contract.translated);
}

// Eligibility only. The controller must still move, reopen, register and verify a receipt.
export async function check(contract,job,files,review,qa) {
  const names=roles(contract,job.policy);
  requireEvidence(same(Object.keys(files).sort(),[...names].sort()),'unexpected inventory');
  const hashes={};
  for (const name of names) {
    requireEvidence(files[name].bytes?.byteLength && files[name].name===job.prefix+' — '+name,'wrong file');
    hashes[name]=await sha256(files[name].bytes);
  }
  requireEvidence(hashes['original.pdf']===job.source_sha256 && job.revision && job.producer && job.book_version_id,'identity');
  const valid=(r,criteria)=>r?.worker_ref && r.worker_ref!==job.producer && r.revision===job.revision &&
    r.book_version_id===job.book_version_id && r.evidence?.length && r.scope && names.every(k=>r.hashes?.[k]===hashes[k]) &&
    criteria.every(k=>r.checks?.[k]===true) && (job.gaps.length ?
      r.verdict==='pass_with_limitations' && same(r.accepted_gaps,job.gaps) :
      ['pass','pass_with_limitations'].includes(r.verdict));
  if(!valid(review,contract.review)) return 'pending_review';
  if(!valid(qa,contract.qa.concat(job.policy==='source_persian'?[]:contract.reading)) ||
    qa.worker_ref===review.worker_ref) return 'pending_qa';
  if(job.gaps.length && (!job.allow_partial || !Number.isInteger(job.total_pages) || job.gaps.some(g=>!g.reason || !g.evidence ||
    !Number.isInteger(g.page) || g.page<1 || g.page>job.total_pages))) return 'blocked';
  return 'delivery_pending';
}

export function record(config,receipt,existing,contract) {
  const expected=roles(contract,receipt.policy);
  requireEvidence(receipt.folder_id && receipt.source_file_id && Number.isFinite(Date.parse(receipt.verified_at)) &&
    same(Object.keys(receipt.hashes).sort(),expected.sort()) &&
    expected.every(k=>/^[a-f0-9]{64}$/.test(receipt.hashes[k])),'incomplete receipt');
  requireEvidence(receipt.worker===config.worker && receipt.catalog_id===config.catalog_id &&
    config.catalog_id && receipt.receipt_id && receipt.verified_at && receipt.revision &&
    receipt.book_version_id && receipt.review_ref && receipt.qa_ref && receipt.review_ref!==receipt.qa_ref &&
    receipt.status===(receipt.gaps.length?'partial_delivery':'delivered') &&
    (!receipt.gaps.length || config.allow_partial) && receipt.hashes['original.pdf'] &&
    receipt.hashes['original.pdf']===receipt.source_sha256 && receipt.hashes['original.md'] &&
    Object.keys(receipt.hashes).every(k=>receipt.links[k]),'unverified or foreign receipt');
  const prior=existing.filter(r=>r.receipt_id===receipt.receipt_id ||
    (r.book_version_id===receipt.book_version_id && r.revision===receipt.revision));
  requireEvidence(!prior.length || (prior.length===1 && Object.keys(receipt).every(key=>same(prior[0][key],receipt[key]))),'receipt conflict');
  return prior.length?'reuse':'register_once';
}

// One reconciled row per book version, after destination and catalog readback.
export function report(rows, now=Date.now()) {
  const ids=new Set();
  for(const row of rows) {
    requireEvidence(row.book_version_id && !ids.has(row.book_version_id),'unreconciled catalog');
    ids.add(row.book_version_id);
  }
  const count=status=>rows.filter(r=>r.status===status).length;
  const full=rows.filter(r=>r.status==='delivered' && r.receipt_id);
  const elapsed=full.map(r=>(Date.parse(r.delivered_at)-Date.parse(r.started_at))/1000);
  const recent=days=>full.filter(r=>{
    const age=now-Date.parse(r.delivered_at);
    return age>=0 && age<days*86400000;
  }).length;
  const total=key=>rows.every(r=>Number.isFinite(r[key]) && r[key]>=0)
    ? rows.reduce((sum,r)=>sum+r[key],0) : null;
  return {total:rows.length, delivered:full.length,
    partial:rows.filter(r=>r.status==='partial_delivery' && r.receipt_id).length,
    queued:count('queued'), processing:count('processing'), review:count('pending_review'),
    qa:count('pending_qa'), blocked:count('blocked'), verified_pages:total('verified_pages'),
    delivery_seconds:elapsed.map(v=>v>=0?v:null),
    mean_seconds:elapsed.length && elapsed.every(v=>v>=0)?elapsed.reduce((a,b)=>a+b)/elapsed.length:null,
    last_24h:recent(1),last_7d:recent(7),
    ...Object.fromEntries(['setup','admin','stopped','review','qa'].map(k=>[k+'_seconds',total(k+'_seconds')]))};
}
