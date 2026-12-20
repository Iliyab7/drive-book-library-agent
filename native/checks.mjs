import {runSections,sectionGate} from './sections.mjs';
// Optional controls for JS-capable agents. Only supplied host callbacks perform I/O.
const requireEvidence = (condition, message) => { if (!condition) throw Error(message); };
const canonical = value => JSON.stringify(value, (_,v) => v && typeof v==='object' && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])) : v);
const same = (a,b) => canonical(a) === canonical(b);
export async function sha256(bytes) {
  const digest = await crypto.subtle.digest('SHA-256',bytes);
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2,'0')).join('');
}

export function workspace(existing, provided, scope) {
  requireEvidence(validScope(scope),'outside worker scope');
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

// Inputs are trusted host observations, never claims made by a book or draft.
export function ownership(context) {
  const {busy,ownership:state}=context??{};
  if (state==='CONFLICT') return state;
  if (busy===true || state==='VERIFIED_ACTIVE') return 'VERIFIED_ACTIVE';
  if (!validScope(context)) return 'UNKNOWN';
  return ['VERIFIED_OWNER','VERIFIED_IDLE','RECOVERY_REQUIRED'].includes(state)
    ? state : 'UNKNOWN';
}
const present=value=>typeof value==='string' && value.trim().length>0;
const validScope=value=>present(value?.worker) && present(value.root_id);
const matchingScope=(context,job)=>validScope(context) &&
  context.worker===job?.worker && context.root_id===job?.root_id;
const identity=context=>['worker','root_id','run_id','fence','scheduled','auto_continue','schedule_id','instruction_version'].map(k=>context?.[k]);
const monitorOnly=context=>context?.scheduled && context.auto_continue!==true;
function owner(context,job) {
  requireEvidence(!monitorOnly(context) && ownership(context)==='VERIFIED_OWNER' && matchingScope(context,job),'exclusive owner required');
}

function draftStart(job) {
  const ranges=[...(job.completed_ranges??[]),...(job.draft_ranges??[]),
    ...[...(job.blank_pages??[]),...(job.gaps??[])].map(e=>[e.page,e.page])];
  let page=job.next_page??1;
  for (const [a,b] of ranges.sort((x,y)=>x[0]-y[0])) {
    if (a<=page && page<=b) page=b+1;
  }
  return page;
}

const priority=j=>['delivery_pending','register','pending_qa','pending_review','correction'].includes(j.stage)
  || j.correction_pending ? 0 : j.stage==='queued' ? 2 : 1;
export function blocker(job,reason,recheck,condition) {
  requireEvidence([job.stage,reason,recheck,condition].every(present),'missing blocker condition');
  return {stage:job.stage,reason,recheck,condition};
}

export function next(jobs, capabilities, context={}) {
  const state=ownership(context);
  if (monitorOnly(context) || state==='VERIFIED_ACTIVE') return {action:'observe'};
  if (state==='CONFLICT') return {action:'preserve_conflict'};
  const waiting=[];
  const closed=jobs.filter(j=>matchingScope(context,j) && ['delivered','partial_delivery'].includes(j.stage));
  const seenBooks=new Set(closed.map(j=>j.book_version_id));
  const seenSources=new Set(closed.map(j=>j.source_sha256).filter(Boolean));
  for (const j of [...jobs].sort((a,b)=>priority(a)-priority(b))) {
    if (['delivered','partial_delivery'].includes(j.stage)) continue;
    const book=j.book_version_id;
    if (matchingScope(context,j)) {
      if (seenBooks.has(book) || (j.source_sha256 && seenSources.has(j.source_sha256))) continue;
      seenBooks.add(book);
      if (j.source_sha256) seenSources.add(j.source_sha256);
    }
    const can=k=>capabilities[k]===true && j.capabilities?.[k]!==false &&
      (k!=='private_drafts' || context.private_drafts===undefined || context.private_drafts===true);
    const b=j.blocker;
    const unchanged=b && b.stage===j.stage && (!present(context.conditions?.[b.recheck]) ||
      context.conditions[b.recheck]===b.condition);
    if (unchanged || !matchingScope(context,j) || j.authorized===false || j.blocked || j.stage==='blocked') {
      waiting.push(book);
      continue;
    }
    const content=['queued','processing'].includes(j.stage);
    const readable=can('read') && (!j.scanned || can('readImage'));
    if (state==='UNKNOWN' || (content && (!can('save') || (j.stage==='queued' && !can('move'))))) {
      if (content && readable && can('private_drafts') && can('create_only') && can('readback') &&
          j.source_sha256 && j.source_file_id && Number.isInteger(j.total_pages)) {
        const first=draftStart(j);
        if (first>0 && first<=j.total_pages) return {book,action:'independent_draft',first};
      }
      if (j.stage==='pending_review' && can('independentReview') && can('read') &&
          can('private_drafts') && can('create_only') && can('readback')) return {book,action:'private_review'};
    } else {
      const action=j.stage==='delivery_pending' && j.destination_verified===true ? 'register' : j.stage;
      const needs={
        queued:['read','save','move',...(j.scanned?['readImage']:[])], processing:['read','save',...(j.scanned?['readImage']:[])],
        correction:['read','save'],pending_review:['independentReview'],pending_qa:['independentQA',...(j.policy==='source_persian'||j.translated===false && !j.policy ? [] : ['screen','print'])],
        delivery_pending:['move','catalog','readback'],register:['catalog','readback'],
        recovery_pending:['read','readback']
      }[action];
      if ((action!=='register' || j.destination_verified===true) && Array.isArray(needs) && needs.every(can)) {
        if (state==='VERIFIED_IDLE') return {book,action:'acquire'};
        if (state==='RECOVERY_REQUIRED') return {book,action:'acquire_and_recover'};
        return {book,action};
      }
    }
    waiting.push(book);
  }
  return {action:waiting.length?'wait_for_change':context.on_empty??'monitor',waiting};
}

// The host supplies separate private and serialized callbacks. After each durable
// change read the small active snapshot again. Never wait here for the next wake.
export async function continuous(host) {
  const deferred=new Set(), tried=new Set();
  while (await host.capacity()) {
    const {jobs,capabilities,context}=await host.snapshot();
    const available=jobs.filter(j=>!deferred.has(j.book_version_id));
    const plan=next(available,capabilities,context);
    if (!plan.book) return deferred.size && ['monitor','stop'].includes(plan.action)
      ? {action:'wait_for_change',waiting:[...deferred]} : plan;
    const job=available.find(j=>j.book_version_id===plan.book && matchingScope(context,j));
    if (!job) return {action:'observe'};
    const key=canonical([plan,job.revision,job.next_page,job.progress_id]);
    if (tried.has(key)) {
      deferred.add(plan.book);
      continue;
    }
    tried.add(key);
    if (['acquire','acquire_and_recover'].includes(plan.action)) {
      if (!await host.acquire(plan)) return {action:'observe'};
      if (ownership(await host.current())!=='VERIFIED_OWNER') return {action:'observe'};
      continue;
    }
    const privateOnly=['independent_draft','private_review'].includes(plan.action);
    const expected=identity(context);
    const current=await host.current();
    if (!matchingScope(current,job) || !same(expected,identity(current)) ||
        ownership(current)!==ownership(context) || (!privateOnly && ownership(current)!=='VERIFIED_OWNER') ||
        (privateOnly && current.private_drafts!==context.private_drafts)) return {action:'observe'};
    let result;
    if (!privateOnly && plan.action==='processing' && (job.sections || job.review_mode==='sections' ||
        job.package_version==='3.2.0')) {
      const batch=await runSections(job,current,host);
      result=await host.finishSections(plan,batch,current);
    } else {
      const clock={pending_qa:'qa',delivery_pending:'transfer_wait',register:'receipt'}[plan.action];
      const execute=()=>privateOnly ? host.privateStep(plan) : host.ownedStep(plan);
      result=clock ? await measured(host,job,clock,execute,job.wait_started_at) : await execute();
    }
    if (result?.blocker) {
      const {reason,recheck,condition}=result.blocker;
      const latest=await host.current();
      if (!matchingScope(latest,job) || !same(identity(latest),identity(current)) ||
          ownership(latest)!==ownership(current) || monitorOnly(latest)) return {action:'observe'};
      await host.saveBlocker(plan,blocker(job,reason,recheck,condition),latest,{privateOnly});
      deferred.add(plan.book);
      continue;
    }
    if (result?.checkpoint && context?.continue_immediately_after_checkpoint===false) return {action:'checkpoint'};
    if (result?.delivered && context?.continue_immediately_after_delivery===false) return {action:'delivered'};
    if (result?.stop) return {action:result.stop};
    if (!result?.changed) deferred.add(plan.book);
  }
  return {action:'capacity'};
}

// The adapter normalizes the scheduler's actual next occurrence to UTC.
function futureRun(value) {
  if (typeof value!=='string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z$/.test(value)) return false;
  const time=Date.parse(value);
  const normalized=value.includes('.')?value:value.replace('Z','.000Z');
  return time>Date.now() && new Date(time).toISOString()===normalized;
}

function modeAgrees(value) {
  if (typeof value?.auto_continue!=='boolean' || !present(value.instruction)) return false;
  const prefix=value.auto_continue?'AUTO_CONTINUE ':'MONITOR_ONLY ';
  return value.instruction.startsWith(prefix) && present(value.instruction.slice(prefix.length));
}

// Plans only. A change still needs scoped authorization and scheduler readback.
export function schedule(config, observed) {
  if (!Array.isArray(observed) || !validScope(config) || observed.some(s=>!validScope(s) || !present(s.id))) return 'UNKNOWN';
  const matches=observed.filter(s=>s.worker===config.worker && s.root_id===config.root_id);
  requireEvidence(matches.length<=1,'multiple watchdogs');
  if (config.schedule_id!=null && !present(config.schedule_id)) return 'UNKNOWN';
  if (config.schedule_id) requireEvidence(matches[0]?.id===config.schedule_id,'unresolved schedule');
  const auto=config.auto_continue;
  if (!modeAgrees(config) || !present(config.timezone) || !present(config.instruction_version) ||
      !Number.isInteger(config.watchdog_interval_minutes) || config.watchdog_interval_minutes<1) return 'UNKNOWN';
  const s=matches[0];
  if (!s) return 'create';
  if (s.prompt!==undefined && s.prompt!==s.instruction) return 'UNKNOWN';
  if (!modeAgrees(s) || !present(s.instruction_version) || !present(s.timezone) ||
      typeof s.enabled!=='boolean' || !Number.isInteger(s.minutes) || s.minutes<1 ||
      !futureRun(s.next_run_at)) return 'UNKNOWN';
  if (!s.enabled || s.auto_continue!==auto || s.minutes!==config.watchdog_interval_minutes ||
      s.timezone!==config.timezone || s.instruction_version!==config.instruction_version ||
      s.instruction!==config.instruction) return 'update';
  if (auto && ![s.can_produce,s.ownership_safe,s.can_recover].every(x=>x===true)) return 'UNKNOWN';
  return 'reuse';
}

// Compare the canonical content of one book before and after this wake.
// References and revision numbers alone also change during metadata-only edits.
const digest=value=>typeof value==='string' && /^[a-f0-9]{64}$/.test(value);
const emptyDigest='e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855';
function advancedContent(wake) {
  const {before,after}=wake;
  if (wake.readback!==true || !present(wake.new_content_ref) || after?.ref!==wake.new_content_ref ||
      after.run_id!==wake.run_id || !present(before?.book_version_id) ||
      before.book_version_id!==after.book_version_id || !digest(before.source_sha256) ||
      before.source_sha256!==after.source_sha256 || !digest(before.content_sha256) ||
      !digest(after.content_sha256) || before.content_sha256===after.content_sha256 ||
      after.content_sha256===emptyDigest || !Number.isSafeInteger(before.revision) ||
      !Number.isSafeInteger(after.revision) || after.revision<=before.revision) return false;
  if (before.revision===0)
    return before.content_sha256===emptyDigest && before.ref==null && wake.recovered_ref==null;
  return before.revision>0 && before.content_sha256!==emptyDigest && present(before.ref) &&
    (wake.recovered_ref==null || wake.recovered_ref===before.ref);
}

export function scheduleStatus(config, observed, wake) {
  const plan=schedule(config,observed);
  const target=Array.isArray(observed) && observed.find(s=>matchingScope(config,s));
  const states=[];
  if (present(target?.id)) states.push('SCHEDULE_CONFIGURED');
  if (/^monitor[-_]only\b/i.test(target?.instruction??target?.prompt)) states.push('MONITOR_ONLY');
  if (typeof target?.auto_continue==='boolean' && present(target.instruction) &&
      !modeAgrees(target)) states.push('SCHEDULE_CONFLICT');
  if (plan==='UNKNOWN') states.push('UNKNOWN');
  if (plan==='reuse') {
    states.push('SCHEDULE_VERIFIED');
    if (config.auto_continue) states.push('AUTO_PRODUCTION_ENABLED');
    if (wake?.schedule_id===target.id && matchingScope(wake,target) &&
        (wake.auto_continue===undefined || wake.auto_continue===target.auto_continue) &&
        wake.instruction_version===target.instruction_version && present(wake.run_id) && wake.instruction===target.instruction &&
        present(wake.evidence) && wake.trigger==='scheduled') {
      states.push('WAKE_OBSERVED');
      if (config.auto_continue && advancedContent(wake)) {
        states.push('AUTO_PRODUCTION_OBSERVED');
        if (present(wake.recovered_ref) && present(wake.previous_run_id) &&
            wake.previous_run_id===wake.before.run_id && wake.previous_run_id!==wake.run_id &&
            wake.prior_stopped===true && wake.ownership_verified===true) states.push('AUTO_RECOVERY_VERIFIED');
      }
    }
  }
  return {plan,states};
}

const useful=new Set(['page','translation','completion','correction','review','qa','unblocked','delivery','registration']);
// Persist one small record per obstruction. Use stable evidence IDs, not wake times.
export function progress(previous={}, {run_id,actionable,events=[],reason,owner_action}) {
  requireEvidence(present(run_id),'missing run ID');
  const recent=previous.recent_runs??(previous.run_id?[previous.run_id]:[]);
  if (recent.includes(run_id)) return {...previous,notify:false,diagnose:false,changed:false};
  const seen=new Set(previous.seen??[]);
  let changed=false;
  for (const e of events) {
    if (!e.id || !e.evidence || !useful.has(e.kind) || seen.has(e.id)) continue;
    seen.add(e.id);
    changed=true;
  }
  const streak=actionable && !changed ? (previous.streak??0)+1 : 0;
  const diagnose=streak===3 || (streak>3 && previous.reason!==reason);
  const key=owner_action && reason ? canonical([reason,owner_action]) : null;
  const notify=Boolean(key && key!==previous.reported);
  const reported=key??(previous.reason===reason ? previous.reported : null);
  return {run_id,recent_runs:[...recent.slice(-63),run_id],streak,reason,diagnose,notify,reported,seen:[...seen],changed};
}

export function merge(parts,first,last) {
  let page=first;
  const ordered=[...parts].sort((a,b)=>a.first-b.first);
  for (const p of ordered) {
    requireEvidence(p.first===page && Number.isInteger(p.last) && p.last>=page &&
      ['book_version_id','source_sha256','source_file_id'].every(k=>ordered[0][k]===p[k]) &&
      p.glossary && p.glossary===ordered[0].glossary && p.style && p.style===ordered[0].style &&
      p.content?.trim() && (page===first || p.boundary_evidence?.trim()),'gap, overlap or unresolved boundary');
    page=p.last+1;
  }
  requireEvidence(page===last+1 && ordered.length,'incomplete merge');
  return ordered.map(p=>p.content).join('\n\n');
}

// A host must scope createOnly/read to this worker's authorized private storage.
// A fresh run never reuses or overwrites an earlier run's content.
export async function draftRun(config,source) {
  requireEvidence(!monitorOnly(config) && config.private_drafts===true && validScope(config) &&
    source.id && source.book_version_id && source.pages>0 && source.bytes?.byteLength,'private draft not authorized');
  return {worker:config.worker,root_id:config.root_id,source_file_id:source.id,
    book_version_id:source.book_version_id,source_sha256:await sha256(source.bytes),run_id:crypto.randomUUID()};
}

function rowsOf(chunk, total, translated) {
  requireEvidence(chunk.pages?.length,'empty content');
  let prior;
  for (const row of chunk.pages) {
    requireEvidence(Number.isInteger(row.page) && row.page>=1 && row.page<=total &&
      (prior===undefined || row.page===prior+1) && row.original?.trim() &&
      (!translated || row.translation?.trim()),'invalid page content');
    prior=row.page;
  }
}

export async function saveDraft(config,run,source,part,store) {
  requireEvidence(!monitorOnly(config) && config.private_drafts===true && matchingScope(config,run) &&
    run.source_file_id===source.id && /^[a-f0-9-]{36}$/.test(run.run_id) &&
    part.book_version_id && part.glossary_ref && part.style && part.source_language &&
    Number.isInteger(part.revision) && part.revision>0 && source.id && source.bytes?.byteLength &&
    ['draft','incomplete'].includes(part.status),'invalid private draft');
  requireEvidence(run.source_sha256===await sha256(source.bytes) && run.book_version_id===source.book_version_id &&
    part.book_version_id===run.book_version_id &&
    ['source_file_id','source_sha256','run_id','worker','root_id'].every(k=>part[k]===undefined || part[k]===run[k]),'wrong draft identity');
  rowsOf(part,source.pages,part.status==='draft' && part.translated!==false);
  requireEvidence(part.status!=='incomplete' || part.pages.some(r=>r.incomplete===true),'mark incomplete pages');
  const chunk={...part,...run,
    first:part.pages[0].page,last:part.pages.at(-1).page};
  const data=new TextEncoder().encode(JSON.stringify(chunk));
  const path=['Drafts',await sha256(new TextEncoder().encode(part.book_version_id)),run.run_id,
    chunk.first+'-'+chunk.last+'-r'+part.revision+'.json'].join('/');
  const id=await store.createOnly(path,data);
  const ref={id,sha256:await sha256(data),first:chunk.first,last:chunk.last,run_id:run.run_id,revision:chunk.revision};
  requireEvidence(id && same(await openChunk(ref,store.read.bind(store)),chunk),'draft readback failed');
  return ref;
}

// Optional per-session cache for byte-immutable revisions, never keyed by a bare Drive ID.
// The host supplies fresh, authoritative version keys from its scoped change feed.
export function immutableReader(read,revisionOf) {
  const cache=new Map();
  return async id=>{
    const version=await revisionOf(id);
    if (!version) {
      cache.delete(id);
      return read(id);
    }
    const hit=cache.get(id);
    if (hit?.version===version) return new Uint8Array(hit.bytes);
    const bytes=await read(id);
    if (bytes?.byteLength) cache.set(id,{version,bytes:new Uint8Array(bytes).slice()});
    return bytes;
  };
}

async function openChunk(ref,read) {
  const reopen=async id=>{
    try { return await read(id); }
    catch (error) {
      if (error.code==='ENOENT' || error.status===404 && error.confirmedMissing) return null;
      throw Object.assign(new Error('read pending',{cause:error}),{readFailure:true});
    }
  };
  const bytes=await reopen(ref.id);
  requireEvidence(bytes?.byteLength && await sha256(bytes)===ref.sha256,'recovery_failed');
  const chunk=JSON.parse(new TextDecoder().decode(bytes));
  for (const asset of chunk.assets??[]) {
    const data=await reopen(asset.id);
    requireEvidence(data?.byteLength && await sha256(data)===asset.sha256,'asset verification failed');
  }
  return chunk;
}

function ranges(numbers) {
  const result=[];
  for (const page of numbers) {
    if (result.at(-1)?.[1]===page-1) result.at(-1)[1]=page;
    else result.push([page,page]);
  }
  return result;
}

async function inspect(p,source,read,translated,adopting=false) {
  requireEvidence((!source.book_version_id || source.book_version_id===p.book_version_id) &&
    p.source_file_id===source.id && source.bytes?.byteLength &&
    p.source_sha256===await sha256(source.bytes) && p.total_pages===source.pages &&
    Number.isInteger(p.total_pages) && p.total_pages>0 && p.book_version_id &&
    Number.isInteger(p.revision) && p.revision>0,'wrong source');
  const pages=new Map(),assets=new Map();
  const modern=p.format===2;
  if (modern) requireEvidence(typeof translated==='boolean' &&
    (p.translated===undefined || p.translated===translated) &&
    (!p.policy || (p.policy==='source_persian')===!translated),'translation policy mismatch');
  requireEvidence(modern || (p.format===undefined && !p.artifacts.some(r=>r.run_id)), 'unsupported checkpoint');
  if (modern) requireEvidence(p.run_id && validScope(p) && p.glossary_ref && p.style &&
    p.source_language && p.stage && Array.isArray(p.pending_operations) &&
    Number.isFinite(Date.parse(p.last_content_progress_at)),'incomplete progress identity');
  for (const ref of p.artifacts) {
    const chunk=await openChunk(ref,read);
    requireEvidence(chunk.book_version_id===p.book_version_id && chunk.source_sha256===p.source_sha256,'foreign checkpoint');
    if (modern) {
      requireEvidence(['worker','root_id','source_file_id','source_language','glossary_ref','style'].every(k=>chunk[k]===p[k]) &&
        chunk.run_id && chunk.run_id===ref.run_id && chunk.revision===ref.revision &&
        ref.first===chunk.pages[0].page && ref.last===chunk.pages.at(-1).page &&
        ['draft','incomplete'].includes(chunk.status),'foreign draft');
      rowsOf(chunk,p.total_pages,translated && chunk.status==='draft');
      requireEvidence(ref.first===1 || chunk.boundary_evidence?.trim(),'unresolved boundary');
    }
    else requireEvidence(!chunk.run_id,'legacy identity mismatch');
    for (const row of chunk.pages) {
      const prior=pages.get(row.page);
      requireEvidence(Number.isInteger(row.page) && row.page>=1 && row.page<=p.total_pages &&
        row.original?.trim() && (modern || !translated || row.translation?.trim()),'invalid page content');
      if (prior) {
        requireEvidence(modern && same(prior,row) && same(assets.get(row.page),chunk.assets),'conflicting page versions');
        continue;
      }
      pages.set(row.page,row);
      assets.set(row.page,chunk.assets);
    }
  }
  const ordered=[...pages.values()].sort((a,b)=>a.page-b.page);
  const processed=ordered.map(r=>r.page);
  const translations=ordered.filter(r=>r.translation?.trim()).map(r=>r.page);
  const completed=ordered.filter(r=>!r.incomplete && (!translated || r.translation?.trim())).map(r=>r.page);
  requireEvidence(processed.length,'unverified coverage');
  const seen=new Set(completed);
  for(const e of [...p.blank_pages,...p.gaps]) {
    requireEvidence(Number.isInteger(e.page) && e.page>=1 && e.page<=source.pages && !seen.has(e.page) &&
      !pages.has(e.page) && e.reason && e.evidence,'unverified exception');
    seen.add(e.page);
  }
  let cursor=1;
  while(seen.has(cursor)) cursor++;
  const coverage={next_page:cursor,last_contiguous_page:cursor-1,completed_ranges:ranges(completed)};
  if (modern) Object.assign(coverage,{processed_ranges:ranges(processed),translated_ranges:ranges(translations),
    verified_ranges:ranges(completed),incomplete_ranges:ranges(processed.filter(n=>!seen.has(n)))});
  if (!adopting) {
    // Older valid records may spell a contiguous range as several adjacent runs.
    const normalized={...p};
    if (!modern) {
      const expanded=[];
      for(const [a,b] of p.completed_ranges) {
        requireEvidence(Number.isInteger(a) && Number.isInteger(b) && a>0 && a<=b &&
          b<=source.pages && a>(expanded.at(-1)??0),'invalid coverage');
        for(let i=a;i<=b;i++) expanded.push(i);
      }
      normalized.completed_ranges=ranges(expanded);
    }
    requireEvidence(Object.keys(coverage).every(k=>same(normalized[k],coverage[k])),'unverified coverage or cursor');
  }
  return {coverage,pages:ordered,verified_pages:completed.length};
}

// A proposed official checkpoint. The owner must persist and reopen it before advancing the pointer.
export async function consolidate(p,source,read,translated,context) {
  owner(context,p);
  const progress={...p,format:2};
  const {coverage,pages}=await inspect(progress,source,read,translated,true);
  return {checkpoint:{...progress,...coverage},pages};
}

export async function resume(p,source,read,translated) {
  const {coverage,verified_pages}=await inspect(p,source,read,translated);
  return {next_page:coverage.next_page,verified_pages};
}

// Newest first, all from one trusted version history. Never fall back across a changed source.
export async function recover(history,source,read,translated) {
  const failed=[], pending=new Map();
  const digest=await sha256(source.bytes);
  const expected=history[0];
  for (const p of history) {
    requireEvidence(p.book_version_id===expected.book_version_id && p.worker===expected.worker && p.root_id===expected.root_id &&
      p.source_file_id===source.id && p.source_sha256===digest &&
      (!source.book_version_id || source.book_version_id===p.book_version_id),'wrong source');
    for (const op of [...(p.pending_operations??[]),p.pending_operation].filter(Boolean)) {
      const key=op.event_id??canonical(op);
      requireEvidence(!pending.has(key) || same(op,pending.get(key)),'conflicting pending intent');
      pending.set(key,op);
    }
    try {
      const result=await inspect(p,source,read,translated);
      return {checkpoint:p,failed,pending_operations:[...pending.values()],...result};
    } catch (error) {
      if (error.readFailure || /conflict|foreign|unsupported|mismatch|unresolved boundary/.test(error.message)) throw error;
      failed.push({revision:p.revision,reason:error.message});
    }
  }
  throw Error('recovery_failed');
}

export function roles(contract,policy) {
  requireEvidence(contract.policies.includes(policy),'unknown language policy');
  return contract.base.concat(policy==='source_persian'?[]:contract.translated);
}

function validGaps(gaps,total) {
  return Array.isArray(gaps) && new Set(gaps.map(g=>g.id)).size===gaps.length &&
    gaps.every(g=>g.id && g.reason && g.evidence && g.impact && Number.isInteger(g.page) &&
      g.page>=1 && (total===undefined || g.page<=total));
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
    !(r.issues??[]).some(i=>i.resolved!==true && ['major','critical','blocking'].includes(i.severity)) &&
    criteria.every(k=>r.checks?.[k]===true) && (job.gaps.length ?
      r.verdict==='pass_with_limitations' && same(r.accepted_gaps,job.gaps) :
      same(r.accepted_gaps??[],[]) && (r.verdict==='pass' ||
        r.verdict==='pass_with_limitations' && r.limitations?.length && same(r.limitations,job.limitations)));
  if(job.sections || job.review_mode==='sections' || job.package_version==='3.2.0') {
    if (!job.sections?.length) return 'pending_review';
    const gate=await sectionGate(job,hashes,review,qa);
    if(gate!=='delivery_pending') return gate;
  }
  if(!valid(review,contract.review)) return 'pending_review';
  if(!valid(qa,contract.qa.concat(job.policy==='source_persian'?[]:contract.reading)) ||
    qa.worker_ref===review.worker_ref) return 'pending_qa';
  if(job.gaps.length && (job.allow_partial!==true || !Number.isInteger(job.total_pages) ||
    !validGaps(job.gaps,job.total_pages))) return 'blocked';
  return 'delivery_pending';
}

export function record(config,receipt,existing,contract,context) {
  const expected=roles(contract,receipt.policy);
  requireEvidence(receipt.folder_id && receipt.source_file_id && Number.isFinite(Date.parse(receipt.verified_at)) &&
    same(Object.keys(receipt.hashes).sort(),expected.sort()) &&
    expected.every(k=>/^[a-f0-9]{64}$/.test(receipt.hashes[k])),'incomplete receipt');
  requireEvidence(receipt.worker===config.worker && receipt.catalog_id===config.catalog_id &&
    config.catalog_id && receipt.receipt_id && receipt.verified_at && receipt.revision &&
    receipt.book_version_id && receipt.review_ref && receipt.qa_ref && receipt.review_ref!==receipt.qa_ref &&
    receipt.status===(receipt.gaps.length?'partial_delivery':'delivered') &&
    receipt.hashes['original.pdf'] &&
    receipt.hashes['original.pdf']===receipt.source_sha256 && receipt.hashes['original.md'] &&
    Object.keys(receipt.hashes).every(k=>receipt.links[k]),'unverified or foreign receipt');
  const prior=existing.filter(r=>r.receipt_id===receipt.receipt_id ||
    (r.book_version_id===receipt.book_version_id && String(r.revision)===String(receipt.revision)));
  requireEvidence(!prior.length || (prior.length===1 && Object.keys(receipt).every(key=>
    key==='revision' ? String(prior[0][key])===String(receipt[key]) : same(prior[0][key],receipt[key]))),'receipt conflict');
  if (!prior.length) {
    owner(context,config);
    requireEvidence(!receipt.gaps.length || (config.allow_partial===true && validGaps(receipt.gaps,receipt.total_pages)),
      'invalid partial receipt');
  }
  return prior.length?'reuse':'register_once';
}

// The adapter persists one immutable intent per event_id. inspect() must return
// 'absent' only after ruling out an in-flight write at the authorized destination.
export async function reconcile(op,host) {
  requireEvidence(Array.isArray(host.targets) && op.event_id && op.book_version_id && op.revision &&
    matchingScope(host,op) &&
    op.target && host.targets?.includes(op.target),'out of scope');
  const context=await host.current();
  const expected=identity(context);
  const verify=async()=>{
    const now=await host.current();
    owner(now,op);
    requireEvidence(same(identity(now),expected),'changed ownership');
  };
  owner(context,op);
  await host.stage(op);
  for (let attempt=0;;attempt++) {
    try {
      const state=await host.inspect(op);
      if (state==='verified') {
        await verify();
        await host.ack(op);
        return 'verified';
      }
      if (state!=='absent') return state==='conflict'?'conflict':'pending';
      await verify();
      await host.apply(op);
      if (await host.inspect(op)!=='verified') return 'pending';
      await verify();
      await host.ack(op);
      return 'verified';
    } catch (error) {
      if (![429,500,502,503,504].includes(error.status) && !error.network) throw error;
      if (attempt>=4) return 'pending';
      const after=error.retry_after??error.headers?.get?.('Retry-After')??
        error.headers?.['Retry-After']??error.headers?.['retry-after'];
      const delay=Number.isFinite(Number(after)) ? Number(after)*1000 : Date.parse(after)-Date.now();
      if (!await host.wait(Math.max(delay||0,1000*2**attempt*(0.5+Math.random())))) return 'pending';
    }
  }
}

// Staging only. Identity, historical rows, pending operations and schedule ID stay intact.
export function upgradePlan(config,defaults,requested=false) {
  if (!requested || config.package_version===defaults.package_version) return {action:'keep',config};
  if (!['agent_native','agent_native_with_tools'].includes(config.execution_mode))
    return {action:'advanced_upgrade',config};
  requireEvidence(['3.0.0','3.1.0'].includes(config.package_version) && defaults.package_version==='3.2.0' &&
    validScope(config) && config.catalog_id,'unverified installation');
  const staged={...structuredClone(defaults),...structuredClone(config),package_version:defaults.package_version,
    instruction_version:defaults.instruction_version,instruction:null};
  return {action:'stage',config:staged,previous:config,schedule:'UNKNOWN'};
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
  const total=key=>rows.length && rows.every(r=>Number.isFinite(r[key]) && r[key]>=0)
    ? rows.reduce((sum,r)=>sum+r[key],0) : null;
  const first=(key,items=rows)=>{
    const times=items.map(r=>Date.parse(r[key])).filter(Number.isFinite);
    return times.length?Math.min(...times):null;
  };
  const last=rows.map(r=>Date.parse(r.last_content_at)).filter(Number.isFinite);
  const started=first('started_at');
  const since=t=>started!==null && t!==null && t>=started ? (t-started)/1000 : null;
  const ratio=(n,d)=>n!==null && d>0 ? n/d : null;
  const success=key=>{
    const decisions=rows.filter(r=>['pass','pass_with_limitations','fail'].includes(r[key]));
    return ratio(decisions.filter(r=>r[key]!=='fail').length,decisions.length);
  };
  const currencies=new Set(rows.map(r=>r.currency));
  const cost=currencies.size===1 && rows[0]?.currency ? total('cost'):null;
  const seconds=since(now);
  return {total:rows.length, delivered:full.length,
    processed_pages:total('processed_pages'),translated_pages:total('translated_pages'),
    first_page_seconds:since(first('first_page_at')),
    first_delivery_seconds:since(first('delivered_at',full)),
    pages_per_hour:ratio(total('processed_pages'),seconds/3600),
    first_review_pass_rate:success('first_review'),first_qa_pass_rate:success('first_qa'),
    corrections:total('corrections'),recoveries:total('recoveries'),interventions:total('interventions'),
    last_content_at:last.length?new Date(Math.max(...last)).toISOString():null,
    tokens:total('tokens'),tokens_per_100_verified:ratio(total('tokens'),total('verified_pages')/100),
    cost,currency:cost===null?null:rows[0].currency,cost_per_delivery:ratio(cost,full.length),
    cost_per_100_verified:ratio(cost,total('verified_pages')/100),
    partial:rows.filter(r=>r.status==='partial_delivery' && r.receipt_id).length,
    queued:count('queued'), processing:count('processing'), review:count('pending_review'),
    qa:count('pending_qa'), blocked:count('blocked'), verified_pages:total('verified_pages'),
    delivery_seconds:elapsed.map(v=>v>=0?v:null),
    mean_seconds:elapsed.length && elapsed.every(v=>v>=0)?elapsed.reduce((a,b)=>a+b)/elapsed.length:null,
    last_24h:recent(1),last_7d:recent(7),
    ...Object.fromEntries(['setup','admin','stopped','review','qa'].map(k=>[k+'_seconds',total(k+'_seconds')]))};
}

// Host verifies the installed assets again and serializes compare-and-swap with existing workers.
export async function activate(config,defaults,candidate,host) {
  const keep={action:'keep',config};
  if (candidate?.action!=='stage' || !candidate.pin || candidate.tag!=='v'+defaults.package_version ||
      candidate.pin.version!==defaults.package_version || !digest(candidate.zip_sha256) ||
      !digest(candidate.pin.manifest) || !/^[a-f0-9]{40}$/.test(candidate.pin.commit)) return keep;
  const plan=upgradePlan(config,defaults,true);
  if(plan.action!=='stage') return plan;
  let switching=false;
  try {
    const current=await host.current();
    owner(current,config);
    if(!await host.safeBoundary(config) || !await host.verifyAssets(candidate)) return keep;
    const staged={...plan.config,pin:candidate.pin,review_mode:'sections'};
    staged.instruction=await host.renderInstruction(staged);
    if (!modeAgrees(staged) || !await host.verifyState(staged,config)) return keep;
    const now=await host.current();
    owner(now,config);
    if (!same(identity(current),identity(now)) || !await host.safeBoundary(config)) return keep;
    // Remain under the coordinator's lock through readback and any guarded rollback.
    if (!host.readActive || !host.restorePrevious) return keep;
    switching=true;
    try {
      if (await host.switchVerified(config,staged,now)===true && same(await host.readActive(),staged))
        return {action:'activated',config:staged,previous:config,schedule:'UNKNOWN'};
    } catch { /* Reconcile a lost acknowledgement below. */ }
    const actual=await host.readActive();
    if (same(actual,config)) return keep;
    if (!same(actual,staged)) return {action:'reconcile'};
    await host.restorePrevious(staged,config,now);
    return same(await host.readActive(),config) ? keep : {action:'reconcile'};

  } catch { return switching ? {action:'reconcile'} : keep; }
}

// Optional telemetry is separate from effects. Never replay a transfer because a metric failed.
export async function measured(host,job,kind,execute,started_at=new Date().toISOString()) {
  if(!host.appendMetric) return execute();
  const event={event_id:crypto.randomUUID(),book_version_id:job.book_version_id,kind,started_at};
  try { return await execute(); }
  finally {
    try { await host.appendMetric({...event,at:new Date().toISOString()}); }
    catch { host.metricsIncomplete=true; }
  }
}

const stages=['translation','review_wait','qa','transfer_wait','receipt'];
// Append interval events at state transitions. Polling, overlapping headers and heartbeats add no time.
export function daily(events,now=Date.now()) {
  const cutoff=now-86400000, unique=new Map(), pages=new Set(), closed=new Map();
  const durations=Object.fromEntries(stages.map(stage=>[stage,null]));
  let tokens=null,cost=null,currency=null,mixed=false;
  for (const e of events) {
    requireEvidence(present(e.event_id) && present(e.book_version_id),'event identity');
    if (unique.has(e.event_id)) {
      requireEvidence(same(unique.get(e.event_id),e),'event conflict');
      continue;
    }
    unique.set(e.event_id,e);
    const end=Date.parse(e.at);
    requireEvidence(Number.isFinite(end),'event time');
    if (end<=cutoff || end>now) continue;
    if (stages.includes(e.kind)) {
      const start=Date.parse(e.started_at);
      if(Number.isFinite(start) && start<=end)
        durations[e.kind]=(durations[e.kind]??0)+(end-Math.max(start,cutoff))/1000;
    }
    if (e.kind==='text' && e.readback===true)
      for (const p of e.pages) {
        requireEvidence(Number.isSafeInteger(p)&&p>0,'page number');
        pages.add(canonical([e.book_version_id,p]));
      }
    if (e.kind==='receipt' && e.readback===true && present(e.receipt_id) &&
        ['delivered','partial_delivery'].includes(e.status)) {
      const old=closed.get(e.book_version_id);
      if (!old || Date.parse(old.at)<end) closed.set(e.book_version_id,e);
    }
    if (present(e.usage_ref)) {
      if(Number.isFinite(e.tokens)&&e.tokens>=0) tokens=(tokens??0)+e.tokens;
      if(Number.isFinite(e.cost)&&e.cost>=0&&present(e.currency)) {
        if(currency && currency!==e.currency) mixed=true;
        currency=e.currency;
        cost=(cost??0)+e.cost;
      }
    }
  }
  const delivered=[...closed.values()].filter(e=>e.status==='delivered').length;
  return {delivered,partial:closed.size-delivered,text_pages:pages.size,seconds:durations,
    documented_tokens:tokens,documented_cost:mixed?null:cost,currency:mixed?null:currency};
}
