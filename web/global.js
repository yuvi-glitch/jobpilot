'use strict'
const scopes = {
 worldwide:'Worldwide, including India', india:'India only', international:'International, excluding India',
 countries:'Selected countries', remote_worldwide:'Remote worldwide', remote_india:'Remote from India'
}
const qualifications = {
 sponsorship:'Visa sponsorship', relocation:'Relocation support', permit:'Work permit help',
 authorization:'Existing work authorization required', international:'International applicants',
 remote_worldwide:'Remote worldwide', remote_india:'Remote from India'
}
const states=['yes','no','conditional','unknown']
const currencies=['INR','USD','EUR','GBP','CAD','AUD','CHF','SGD','AED','SAR','QAR','SEK','NOK','DKK','ISK','NZD','JPY','PLN','MYR','BRL','MXN','ZAR','CNY','HKD','KRW','TWD']
let sourceRows=[]
const stampText=value=>value?new Date(value*1000).toLocaleString():'—'
function safeHref(value){
 try{
  if(typeof value!=='string'||/[\x00-\x1f\\]/.test(value))return ''
  const url=new URL(value),host=url.hostname.replace(/\.$/,'')
  if(url.protocol!=='https:'||url.username||url.password||url.port)return ''
  if(!host.includes('.')||/^[0-9.]+$/.test(host)||/\.(localhost|local|internal|home\.arpa)$/.test(host))return ''
  return url.href
 }catch{return ''}
}
const external=(url,label,style='subtle')=>safeHref(url)?'<a class="'+style+'" href="'+esc(url)+'" rel="noopener noreferrer" target="_blank">'+esc(label)+'</a>':''
const codesText=codes=>(codes||[]).map(code=>code==='*'?'Global':S.countries.find(c=>c.code===code)?.name||code).join(', ')
const selectField=(name,label,choices,value,placeholder='Any')=>'<label class="field">'+label+'<select name="'+name+'">'+
 (placeholder?'<option value="">'+placeholder+'</option>':'')+
 Object.entries(choices).map(([key,text])=>'<option value="'+esc(key)+'" '+(key===value?'selected':'')+'>'+esc(text)+'</option>').join('')+'</select></label>'
const eligibilityField=(name,label,value)=>selectField(name,label,Object.fromEntries(states.map(x=>[x,x[0].toUpperCase()+x.slice(1)])),value)
const countryInput=(name,value='')=>field(name,'Countries or regions',value,'placeholder="e.g. IN, DE, United Arab Emirates" autocomplete="off"')
function countryDialog(){
 const picked=new Set(Q.countries||[])
 const toggleMarkup='<label class="field">Find a country<input id="countryFind" placeholder="Name or ISO code" autocomplete="off"></label><div id="countryList" class="country-list" aria-label="Countries"></div>'
 modal('Search scope',selectField('scope','Scope',scopes,Q.scope||'worldwide','')+'<div id="chooseCountries">'+toggleMarkup+'</div>'+
  '<div class="grid">'+eligibilityField('sponsorship','Visa sponsorship',Q.sponsorship)+eligibilityField('relocation','Relocation support',Q.relocation)+
  eligibilityField('remote_worldwide','Remote worldwide eligibility',Q.remote_worldwide)+eligibilityField('remote_india','Remote from India eligibility',Q.remote_india)+'</div>'+
  check('unknown_location','Include jobs with unknown location',Q.unknown_location)+
  check('unknown_eligibility','Include jobs with unknown eligibility',Q.unknown_eligibility)+
  check('early_career','Include internships, apprenticeships and hiring challenges',Q.early_career),'Set search scope',v=>{
   if(v.scope==='countries'&&!picked.size)throw Error('Select at least one country.')
   if(!['worldwide','india','international','countries'].includes(v.scope))$('#location').value=''
   Object.assign(Q,v,{countries:[...picked],unknown_location:!!v.unknown_location,
    unknown_eligibility:!!v.unknown_eligibility,early_career:!!v.early_career})
   labelQuery();portalBar();D.close()
  })
 const select=$('select[name=scope]')
 const refresh=()=>{
  $('#chooseCountries').hidden=select.value!=='countries'
  const query=$('#countryFind').value.toLowerCase()
  $('#countryList').innerHTML=S.countries.filter(c=>(c.name+' '+c.code).toLowerCase().includes(query)).map(c=>
   '<label class="check"><input type="checkbox" value="'+c.code+'" '+(picked.has(c.code)?'checked':'')+'>'+
    esc(c.name)+' <span class="muted">'+c.code+'</span></label>').join('')
 }
 select.onchange=refresh
 $('#countryFind').oninput=refresh
 $('#countryList').onchange=e=>e.target.checked?picked.add(e.target.value):picked.delete(e.target.value)
 refresh()
}
function jobPay(j){
 const pay=j.compensation
 if(!pay)return salary(j.salary)||j.pay||'Not disclosed'
 const label=({annual:'year',yearly:'year',monthly:'month',weekly:'week',fortnightly:'fortnight',hourly:'hour',daily:'day'})[pay.period]||''
 return (j.salary?.length&&pay.currency==='INR'&&label==='year'?salary(j.salary):
  pay.currency+' '+pay.amounts.map(n=>n.toLocaleString()).join('–')+(label?' / '+label:' · period unspecified'))
}
function jobEvidence(j){
 const lines=Object.entries(qualifications).map(([key,label])=>{
  const f=j.eligibility?.[key]
  return '<div class="qualification"><strong>'+label+'</strong><span>'+esc(f?.value||'unknown')+'</span>'+
   (f?.evidence?'<small>'+esc(f.evidence)+'</small>':'')+'</div>'
 }).join('')
 const match=j.match_parts?'<details><summary>Profile match '+j.score+' / 100</summary><p>'+
  Object.entries(j.match_parts).map(([key,n])=>esc(key)+' '+n+' / '+({role:40,skills:20,experience:15,location:15,sponsorship:10,pay:10}[key])).join(' · ')+
  '</p><p>Matched skills '+esc(j.matched_skills.join(', ')||'None listed')+'</p><p>Missing skills '+esc(j.missing_skills.join(', ')||'None listed')+'</p></details>':''
 const provenance=j.provenance?.length?'<details><summary>'+j.provenance.length+' source '+(j.provenance.length===1?'record':'records')+'</summary>'+
  j.provenance.map(p=>'<p>'+external(p.url,p.source)+' · '+esc(p.freshness)+' · '+esc(p.locations.length>6?p.locations.slice(0,5).join(' / ')+' +'+(p.locations.length-5)+' locations':p.locations.join(' / '))+
   '<br>Last checked '+stampText(p.last_checked)+'</p>').join('')+'</details>':''
 const estimate=j.inr_estimate?'<p class="note">Estimated '+esc(salary(['INR',...j.inr_estimate.annual]))+
  ' or ₹'+j.inr_estimate.monthly.map(n=>Math.round(n).toLocaleString('en-IN')).join('–')+' per month · Frankfurter '+esc(j.inr_estimate.date)+'</p>':''
 const locations=j.locations?.length>3?'<details><summary>All '+j.locations.length+' listed locations</summary><p>'+esc(j.locations.join(' · '))+'</p></details>':''
 return '<section class="job-evidence">'+locations+'<h3>Eligibility</h3><div class="qualifications">'+lines+'</div>'+match+estimate+provenance+
  (j.first_seen?'<p class="muted">First seen '+stampText(j.first_seen)+' · Last checked '+stampText(j.last_checked)+'</p>':'')+'</section>'
}
function dashboard(x){
 const labels={country:'Country',source:'Source',sponsorship:'Sponsorship',relocation:'Relocation',remote_india:'Remote from India',
  remote_worldwide:'Worldwide remote',match:'Profile match'}
 if(!x.dashboard||!x.jobs.length)return ''
 return '<details class="dash"><summary>Match breakdown</summary><div class="dash-grid">'+Object.entries(x.dashboard).map(([key,counts])=>
  '<section><h4>'+labels[key]+'</h4>'+Object.entries(counts).map(([value,count])=>'<div class="history"><span>'+
  esc(key==='country'?codesText([value]):value)+'</span><b>'+count+'</b></div>').join('')+'</section>').join('')+'</div></details>'
}
function addSource(){
 modal('Add a source',field('name','Source name','','required maxlength="120"')+
  field('url','Employer board or public homepage URL','','required type="url" placeholder="https://jobs.ashbyhq.com/company"')+
  countryInput('countries')+'<p>Greenhouse, Lever, Ashby and SmartRecruiters board URLs can search automatically. Remotive category API URLs use its shared public feed. Other public HTTPS sites open in your browser.</p>',
  'Add source',async v=>{
   await api('sources',{name:v.name,url:v.url,countries:v.countries.split(',').map(x=>x.trim()).filter(Boolean)})
   D.close();toast('Source added');if(page==='sources')await showSources()
  })
}
async function exportSources(){
 const r=await fetch('/api/sources.csv',{headers:{'x-jobpilot':'local'}})
 if(!r.ok)throw Error('Coverage export unavailable.')
 const href=URL.createObjectURL(await r.blob())
 const a=document.createElement('a')
 a.href=href;a.download='jobpilot-coverage.csv';a.click()
 setTimeout(()=>URL.revokeObjectURL(href),1000)
}
async function showSources(){
 $('#source-view').innerHTML='<h1>Sources</h1><p role="status">Loading source coverage…</p>'
 sourceRows=await api('sources')
 if(page!=='sources')return
 const summary=S.last.summary
 const employers=sourceRows.filter(r=>r.board)
 const boards=employers.filter(r=>r.verified).length
 const np=sourceRows.filter(r=>r.verified&&!r.board).length
 $('#source-view').innerHTML='<div class="source-head"><div><h1>Sources</h1><p>'+np+' verified feeds · '+boards+' verified employer boards of '+employers.length+' board records</p></div>'+
  '<div class="actions"><button class="outline small" data-action="settings">Settings</button><button class="outline small" data-action="exportSources">Export CSV</button><button class="primary small" data-action="addSource">Add source</button></div></div>'+
  (summary?'<div class="note">'+summary.eligible+' eligible · '+summary.attempted+' live attempts · '+summary.succeeded+' live successes · '+summary.cached+
   ' cache responses · '+summary.employers+' configured employer boards across '+summary.platforms+' platforms</div>':
   '<div class="note">Run a search to see current per-source counts. Source verification comes from public listing checks.</div>')+
  '<div class="source-filters"><input class="input" id="source-find" aria-label="Search source directory" placeholder="Find a source, country or brand">'+
  '<select class="input" id="source-status" aria-label="Filter source status"><option value="">All statuses</option>'+
  options([...new Set(sourceRows.map(sourceStatus))].sort(),'')+'</select></div>'+
  '<div class="source-rows" id="source-rows"></div>'
 $('#source-find').oninput=renderSources
 $('#source-status').onchange=renderSources
 renderSources()
}
function sourceStatus(r){
 return r.status||(r.method==='retired'?'retired':r.verified?'verified':r.method==='credentials'?'credentials needed':r.method==='platform'?'platform':
  r.method==='api'?(r.audit_error?'check failed':'untested'):r.method==='import'?'manual import':r.method==='unverified'?'unverified':'link only')
}
function renderSources(){
 const q=$('#source-find').value.trim().toLowerCase()
 const state=$('#source-status').value
 const rows=sourceRows.filter(r=>(!state||sourceStatus(r)===state)&&
  [r.name,r.original,r.brand,r.group,codesText(r.countries),...(r.countries||[])].join(' ').toLowerCase().includes(q))
 $('#source-rows').innerHTML=rows.map(r=>{
  const showToggle=['api','credentials'].includes(r.method)&&(!r.board||r.verified||r.custom)
  return '<details class="source-row"><summary><span><strong>'+esc(r.name)+'</strong><small>'+esc(codesText(r.countries)||'Countries unconfirmed')+'</small></span>'+
   '<span>'+esc(sourceStatus(r))+'</span><span>'+esc(r.retrieved??'—')+' / '+esc(r.matched??'—')+' / '+esc(r.unique??'—')+'</span></summary>'+
   '<div class="source-details"><p>'+esc(r.method)+(r.platform?' · '+esc(r.platform)+' / '+esc(r.board):'')+
   (r.enabled?' · Enabled':r.method==='api'||r.method==='credentials'?' · Disabled':'')+
   ' · '+(r.verified?'Verified listing':'No automated listing verified')+'</p>'+
   '<p>Last checked '+stampText(r.last_tested||r.link_tested)+' · Last successful retrieval '+stampText(r.last_success)+'</p>'+
   '<p>Retrieved / matched / unique '+esc(r.retrieved??'—')+' / '+esc(r.matched??'—')+' / '+esc(r.unique??'—')+'</p>'+
   (r.reason||r.error||r.link_status||r.audit_error?'<p>'+esc([...new Set([r.reason,r.error,r.link_status,r.example_status,r.audit_error].filter(Boolean))].join(' · '))+'</p>':'')+
   (r.observed_locations?.length?'<p>Observed locations '+esc(r.observed_locations.join(' · '))+'</p>':'')+
   '<div class="actions">'+external(r.url,'Official site')+external(r.example_search,'Example search')+external(r.sample_url,'Verified example')+
   external(r.docs,'Provider docs')+
   (showToggle?'<button class="outline small" data-source-toggle="'+esc(r.id)+'">'+(r.enabled?'Disable':'Enable')+'</button>':'')+
   '</div></div></details>'
 }).join('')||'<p>No sources match these filters.</p>'
 $('#source-rows').onclick=async e=>{
  const b=e.target.closest('[data-source-toggle]')
  if(!b)return
  b.disabled=true
  try{
   const r=sourceRows.find(row=>row.id===b.dataset.sourceToggle)
   await api('source-enabled',{source_id:r.id,enabled:!r.enabled})
   r.enabled=!r.enabled;b.textContent=r.enabled?'Disable':'Enable';toast('Source setting saved')
  }catch(e){toast(e.message)}finally{b.disabled=false}
 }
}
function searchProfile(){
 const p=S.searchProfile
 const listField=(k,label)=>field(k,label,(p[k]||[]).join(', '))
 const years=(k,label)=>field(k,label,p[k], 'type="number" step="0.5" min="0" max="70"')
 modal('Search profile',field('location','Preferred location',p.location)+
  '<div class="grid">'+years('years','Years of experience')+years('target_min','Target minimum years')+years('target_max','Target maximum years')+'</div>'+
  listField('roles','Roles, separated by commas')+listField('skills','Skills, separated by commas')+
  listField('certifications','Certifications, separated by commas')+listField('work_modes','Preferred work modes')+
  selectField('relocation','Open to relocation',{yes:'Yes',no:'No'},p.relocation===true?'yes':p.relocation===false?'no':'','Unspecified')+
  '<p>Search preferences are stored locally and are separate from your application profile.</p>'+
  '<button type="button" class="outline small" data-action="profileRoles">Use saved roles in search</button>','Save search profile',async v=>{
   for(const k of ['roles','skills','certifications','work_modes'])v[k]=v[k].split(',').map(x=>x.trim()).filter(Boolean)
   for(const k of ['years','target_min','target_max'])v[k]=v[k]===''?null:Number(v[k])
   v.relocation=v.relocation===''?null:v.relocation==='yes'
   S.searchProfile=await api('search-profile',v);D.close();toast('Search profile saved locally')
  })
}
function currentQuery(){
 return {...Q,role:$('#role').value.trim(),location:$('#location').value.trim()}
}
function editSaved(id=''){
 const item=S.savedSearches[id]
 modal(item?'Edit saved search':'Save search',field('name','Search name',item?.name||currentQuery().role,'required maxlength="100"')+
  selectField('hours','Check for new matches',{'0':'Off','3':'Every 3 hours','6':'Every 6 hours','12':'Every 12 hours','24':'Every 24 hours'},String(item?.hours??0),'')+
  '<p>Checks run locally while Jobpilot is open. The first successful result establishes a baseline.</p>'+
  ((item?.query||Q).resume_only?'<p>Uses the latest reviewed resume keywords. Alerts pause when a replacement needs review.</p>':''),
  'Save search',async v=>{
   S.savedSearches=await api('saved-searches',{id,name:v.name,query:item?.query||currentQuery(),hours:Number(v.hours)})
   D.close();toast('Saved search updated')
  })
}
async function savedSearches(){
 const data=await api('notices')
 S.alerts=data.alerts;S.savedSearches=data.savedSearches
 const rows=Object.values(S.savedSearches)
 modal('Saved searches & alerts','<button type="button" class="primary small" data-action="saveSearch">Save current search</button>'+
  (rows.length?rows.map(r=>'<div class="saved-search"><div><strong>'+esc(r.name)+'</strong><small>'+
   (r.hours?'Every '+r.hours+' hours':'Alerts off')+(r.query.resume_only?(S.resumeInfo?.version?' · Resume match':' · Resume review needed'):'')+'</small></div><button type="button" class="outline small" data-id="'+esc(r.id)+
   '" data-action="loadSearch">Load</button><button type="button" class="outline small" data-id="'+esc(r.id)+
   '" data-action="editSearch">Edit</button></div>').join(''):'<p>No saved searches yet.</p>')+
  '<h3>New match alerts</h3>'+(S.alerts.length?S.alerts.map(a=>'<div class="history"><span>'+external(a.url,a.title)+
   '<br>'+esc(a.company)+' · '+esc(a.location)+'</span><small>'+stampText(a.stamp)+'</small></div>').join(''):'<p>No alerts yet.</p>'))
}
function loadSearch(id){
 Q={...S.savedSearches[id].query}
 if(Q.resume_only)Q.resume_version=S.resumeInfo?.version||''
 $('#role').value=Q.role;$('#location').value=Q.location;labelQuery();D.close();go('find')
 if(Q.resume_only&&!Q.resume_version)matchResume()
}
