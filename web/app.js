'use strict'
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)]
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const icon=name=>`<svg aria-hidden="true"><use href="/web/icons.svg#${name}"></use></svg>`
$$('[data-icon]').forEach(el=>el.outerHTML=icon(el.dataset.icon))
let S,Q,page='find',selected='',order='Recommended',picking=false,chosen=new Set(),filters={},shown=[],limit=40,pending=[],timer,poll,searching=false
const D=$('#dialog'),desc={},mobile=()=>matchMedia('(max-width:850px)').matches
async function api(path,data,binary=false){
 const r=await fetch('/api/'+path,{headers:{'x-jobpilot':'local',...(data instanceof FormData?{}:{'content-type':'application/json'})},method:data===undefined?'GET':'POST',body:data instanceof FormData?data:JSON.stringify(data)})
 if(r.ok&&binary)return r.blob()
 const json=await r.json().catch(()=>({detail:'Jobpilot is busy or disconnected. Please try again.'}))
 if(!r.ok)throw Error(typeof json.detail==='string'?json.detail:json.detail?.map?.(x=>x.loc.at(-1)+' — '+x.msg).join(' · ')||'Request failed. Try again.')
 return json
}
function toast(msg){clearTimeout(timer);$('#toast').hidden=false;$('#toast').textContent=msg;timer=setTimeout(()=>$('#toast').hidden=true,4200)}
function date(s){if(!s)return 'Date unavailable';const d=Math.floor((Date.now()/1000-s)/86400);return d<=0?'Today':d===1?'Yesterday':d<31?d+' days ago':new Date(s*1000).toLocaleDateString('en-GB',{day:'numeric',month:'short',year:'numeric'})}
function postedAt(job){
 return job.date_kind!=='updated'&&job.date>0&&job.date<=Date.now()/1000?job.date:0
}
function postedLabel(job,exact=false){
 if(!job.date||job.date>Date.now()/1000)return 'Posting date unavailable'
 const label=job.date_kind==='updated'?'Updated ':'Posted '
 const hours=Math.floor((Date.now()/1000-job.date)/3600)
 const relative=hours<1?'under an hour ago':hours<24?hours+'h ago':Math.floor(hours/24)+'d ago'
 const full=new Date(job.date*1000).toLocaleDateString('en-GB',{day:'numeric',month:'short',year:'numeric'})
 return label+(exact||hours>=720?full:relative)
}
function salary(s){
 if(!s?.length)return ''
 const [currency,...values]=s
 return currency==='INR'?'₹'+values.map(n=>+(n/100000).toFixed(2)).join('–')+' LPA':values.map(n=>new Intl.NumberFormat('en-US',{style:'currency',currency,maximumFractionDigits:0}).format(n)).join(' – ')
}
function labelQuery(){
 resumeLabel()
 $('#scopeLabel').textContent=scopes[Q.scope||'worldwide']+(Q.scope==='countries'?' · '+Q.countries.join(', '):'')
 $('#expLabel').textContent=Q.years==null?'Experience':Q.years+' yrs'
 $('#payLabel').textContent=Q.salary?salary([Q.currency,Q.salary])+'+':'Salary'
}
function avatar(){
 $('#avatar').innerHTML=S.profile.first?esc((S.profile.first[0]+S.profile.last[0]).toUpperCase()):icon('user-round')
}
function begin(){
 Q={scope:"worldwide",countries:[],unknown:true,...S.last.query,cached_only:false}
 $("#locations").innerHTML=[...new Set([...S.countries.map(c=>c.name),...Object.values(S.cities).flatMap(list=>list.split("|"))])].map(x=>'<option value="'+esc(x)+'">').join("")
 $('#role').value=Q.role;$('#location').value=Q.location
 labelQuery();avatar();render()
 if(S.running)watch()
}
function jobs(){
 let rows=page==='saved'?[...S.saved].reverse():page==='apps'?Object.values(S.apps).sort((a,b)=>b.stamp-a.stamp).map(a=>a.job):S.last.jobs
 return rows
}
const oldListing=j=>j.date>0&&Date.now()/1000-j.date>86400*180
function recommended(rows){
 // Rotate employers for variety, preserving feed priority within each round.
 const grouped=new Map()
 for(const j of rows){
  if(!grouped.has(j.company))grouped.set(j.company,[])
  grouped.get(j.company).push(j)
 }
 const rounds=[]
 for(const items of grouped.values())items.forEach((j,n)=>(rounds[n]??=[]).push(j))
 const out=rounds.flat()
 if(!rows.some(j=>j.score))return out
 return out.sort((a,b)=>Number(oldListing(a))-Number(oldListing(b))||(b.score||0)-(a.score||0)||b.date-a.date)
}
function filterJobs(){
 let rows=jobs().filter(j=>(!filters.source||j.source===filters.source)&&(!filters.remote||j.mode==='Remote')&&(!filters.auto||j.apply)&&(!filters.since||postedAt(j)>=Date.now()/1000-86400*filters.since)&&(!filters.company||j.company.toLowerCase().includes(filters.company.toLowerCase()))&&(!filters.status||S.apps[j.id]?.status===filters.status))
 rows=rows.filter(j=>(!filters.role||j.role.toLowerCase().includes(filters.role.toLowerCase()))&&
  (!filters.city||(j.locations||[j.location]).some(place=>place.toLowerCase().includes(filters.city.toLowerCase())))&&
  (!filters.country||(j.countries||[]).includes(filters.country)||filters.country==='unknown'&&!j.countries?.length)&&
  (!filters.mode||j.mode===filters.mode)&&(!filters.score||j.score>=Number(filters.score))&&
  ['sponsorship','relocation','remote_india','remote_worldwide'].every(key=>!filters[key]||(j.eligibility?.[key]?.value||'unknown')===filters[key]))
 if(order==='Highest match')rows.sort((a,b)=>(b.score||0)-(a.score||0)||b.date-a.date)
 if(order==='Newest')rows.sort((a,b)=>postedAt(b)-postedAt(a))
 if(order==='Company')rows.sort((a,b)=>a.company.localeCompare(b.company))
 if(order==='Recommended')rows=recommended(rows)
 return rows
}
const isSaved=j=>S.saved.some(i=>i.id===j.id)
const canPick=j=>!!j.apply&&eligible(j)
const eligible=j=>!S.apps[j.id]||['Failed','Stopped'].includes(S.apps[j.id].status)
function logo(j,big=false){
 let b=j.brand==='grafanalabs'?'grafana':j.brand
 return `<div class="brand ${big?'big':''} ${esc(b)}">${S.brands.includes(b)?'<img alt="" src="/web/icons/'+b+'.svg">':esc(j.company.slice(0,2).toUpperCase())}</div>`
}
function heading(j,big=false){
 let saved=isSaved(j)
 const place=j.locations?.length>3?j.locations.slice(0,2).join(' · ')+' +'+(j.locations.length-2)+' locations':j.location||'Location not listed'
 return `<div class="row">${picking&&!big&&canPick(j)?'<input aria-label="Select job" type="checkbox" data-pick="'+j.id+'" '+(chosen.has(j.id)?'checked':'')+'>':''}
 ${logo(j,big)}<div class="grow"><h${big?2:3}>${esc(j.role)}</h${big?2:3}><div class="company">${esc(j.company)}<span>·</span>${esc(place)}</div></div>
 <button class="bookmark iconbtn ${saved?'on':''}" data-save="${j.id}" aria-pressed="${saved}" aria-label="${saved?'Unsave':'Save'} ${esc(j.role)}">${icon('bookmark')}</button></div>`
}
function chips(j,big=false){
 let exp=j.exp.length?j.exp.join('–')+(j.exp.length===1?'+':'')+' yrs':''
 return '<div class="chips">'+[['briefcase',exp],['wallet',jobPay(j)],['building-2',j.mode],['clock-3',j.kind],['calendar-days',big?postedLabel(j,true):'']].filter(([i,t])=>t).map(([i,t])=>'<span class="chip">'+icon(i)+esc(t)+'</span>').join('')+'</div>'
}
function status(a){return '<span class="tracked '+(['Applied','Interview'].includes(a.status)?'done':'')+'">'+esc(a.status)+'</span>'}
function why(j){
 return j.why&&page==='find'?'<div class="why">'+icon('circle-check')+esc(j.why)+'</div>':''
}
function card(j){
 const a=S.apps[j.id]
 const flags=['sponsorship','relocation','remote_india'].filter(key=>j.eligibility?.[key]?.value==='yes')
 return `<div class="card ${selected===j.id?'selected':''}" tabindex="0" data-job="${j.id}">${heading(j)}${chips(j)}${why(j)}${resumeEvidence(j)}
 ${flags.length?'<div class="eligibility-preview">'+flags.map(k=>esc(qualifications[k])).join(' · ')+'</div>':''}
 <div class="meta">${page==='apps'?status(a):'<span class="source">'+esc(j.source)+(j.imported?' · Imported':'')+'</span>'}
 <span class="auto"></span>${page!=='apps'&&a?status(a):''}${icon('clock-3')}${page==='apps'?date(a.stamp):postedLabel(j)}${external(j.url,'Original posting')}</div></div>`
}
function render(){
 $('#resume-view').hidden=page!=='resume'
 $('#source-view').hidden=page!=='sources'
 for(const selector of ['#toolbar','#layout'])$(selector).hidden=['sources','resume'].includes(page)
 $$('nav button').forEach(b=>b.classList.toggle('active',b.dataset.nav===page))
 if(page==='resume'){
  for(const selector of ['#hero','#portals','#insights','#batch'])$(selector).hidden=true
  document.title='Resume · Jobpilot'
  showStudio()
  return
 }
 if(page==='sources'){
  for(const selector of ['#hero','#portals','#insights','#batch'])$(selector).hidden=true
  document.title='Sources · Jobpilot'
  showSources().catch(e=>toast(e.message))
  return
 }
 shown=filterJobs()
 if(!shown.some(j=>j.id===selected))selected=shown[0]?.id
 if(!selected)document.body.classList.remove('focused')
 $('#hero').hidden=page!=='find'
 portalBar()
 $$('nav button').forEach(b=>b.classList.toggle('active',b.dataset.nav===page))
 const title={find:'Job matches',saved:'Saved jobs',apps:'Applications'}[page]
 document.title=title+' · Jobpilot'
 let active=Object.values(filters).filter(Boolean).length
 $('#toolbar').innerHTML=`<h2>${title}</h2><span class="count">${shown.length}</span>
 ${page==='find'?'<button class="subtle" data-nav="sources">'+icon('layers-3')+(S.last.sample?'Starter results':(S.last.summary?.succeeded??S.last.report.filter(r=>r[4]).length)+' live sources')+'</button>':''}
 <span class="push"></span>
 ${page==='apps'?(S.running?'<button class="danger small" data-action="stop">Stop batch</button>':''):'<button class="outline small" data-action="pick">'+icon('square-check-big')+(picking?'Cancel':'Select jobs')+'</button>'}
 <button class="outline small" data-action="filters">${icon('sliders-horizontal')}Filters${active?' ('+active+')':''}</button>
 <label class="sort outline small">${icon('arrow-down-up')}${order}${icon('chevron-down')}<select aria-label="Sort jobs" id="sort">${options(page==='apps'?['Recent activity','Newest','Company']:['Recommended','Highest match','Newest','Company'],order)}</select></label>`
 $('#sort').onchange=e=>{order=e.target.value;selected='';render()}
 const insights=$('#insights'),x=S.last
 insights.hidden=page!=='find'||!x.expanded
 if(!insights.hidden){
  const terms=x.expanded.slice(1),lost=x.rejected?.unknown||0
  const summary=x.summary
  const portals=x.report.filter(r=>(x.portals||[]).includes(r[0])&&r[4]).length
  const label=terms.length?'Also matching '+terms.slice(0,4).join(', ')+(terms.length>4?' +'+(terms.length-4):''):'Matching titles and descriptions'
  insights.innerHTML='<div class="explain">'+icon('search')+'<span>'+esc(label)+'</span>'+(summary?'<b>'+summary.succeeded+' live successes / '+summary.attempted+' attempts · '+summary.cached+' cached</b>':x.portals?.length?'<b>'+portals+' of '+x.portals.length+' Indian portals</b>':'')+'<button class="subtle" data-nav="sources">Search report '+icon('chevron-right')+'</button></div>'+
   (x.localCount||x.unreadable?'<div class="explain"><span>'+x.localCount+' imported listings checked'+(x.unreadable?' · '+x.unreadable+' unreadable alert files':'')+'</span></div>':'')+
   searchEvidence(x)+dashboard(x)+
   (lost?'<div class="explain missing"><span>'+lost+' related jobs excluded for missing pay or experience.</span><button class="subtle" data-action="relax">Include and search again</button></div>':'')
 }
 renderBatch()
 if(!shown.length){
 const msg=active?['No jobs match these filters','Try removing a filter.','Clear filters','reset']:page==='saved'?['No saved jobs yet','Use the bookmark on any job to save it here.','Discover jobs','discover']:page==='apps'?['No applications yet','Jobs you send to your local agent will appear here.','Discover jobs','discover']:['No matching jobs','Try a broader location or include missing salary and experience details.','Search more portals','portals']
 $('#list').innerHTML=`<div class="blank empty">${icon('inbox')}<h2>${msg[0]}</h2><p class="muted">${msg[1]}</p><button class="primary" data-action="${msg[3]}">${msg[2]}</button></div>`
 $('#detail').hidden=true;return
 }
 $('#list').innerHTML=shown.slice(0,limit).map(card).join('')+(limit<shown.length?'<button class="outline" data-action="more">Show more jobs</button>':'')+(page==='find'?'<button class="subtle" data-action="portals">Search more job portals '+icon('external-link')+'</button>':'')
 $('#detail').hidden=false
 detail().catch(e=>toast(e.message))
}
function renderBatch(){
 $('#batch').hidden=!picking
 if(!picking)return
 const available=shown.filter(canPick),all=available.slice(0,100)
 $('#batch').innerHTML=`<label class="check"><input type="checkbox" id="all" ${all.length&&chosen.size===all.length&&all.every(j=>chosen.has(j.id))?'checked':''}>Select supported (${all.length})</label><span class="muted">${chosen.size} selected</span>
 <button class="primary push small" data-action="bulk" ${chosen.size?'':'disabled'}>${icon('sparkles')}Quick apply</button>`
 $('#all').onchange=e=>{chosen=new Set(e.target.checked?all.map(j=>j.id):[]);render()}
}
function prose(text){
 let out='',list=false
 for(const line of text.split('\n').filter(Boolean)){
 let bullet=/^[•●–-] /.test(line)
 if(list&&!bullet)out+='</ul>'
 if(!list&&bullet)out+='<ul>'
 list=bullet
 const tag=bullet?'li':line.length<62&&!/[.!]$/.test(line)?'h4':'p'
 out+='<'+tag+'>'+esc(bullet?line.slice(2):line)+'</'+tag+'>'
 }
 return out+(list?'</ul>':'')
}
async function detail(){
 const j=shown.find(j=>j.id===selected)
 if(!j)return
 const a=S.apps[j.id],d=$('#detail')
 const linkedIn=j.source==='LinkedIn'&&safeHref(j.url)&&/(^|\.)linkedin\.com$/i.test(new URL(j.url).hostname)
 let y=d.dataset.id===j.id?d.scrollTop:0
 d.dataset.id=j.id
 d.innerHTML=`<button class="mobile" data-action="back">${icon('arrow-left')}Back to jobs</button>${heading(j,true)}${chips(j,true)}
 <div class="actions">
 ${eligible(j)&&j.apply?'<button class="primary" data-action="apply">'+icon('sparkles')+'Quick apply</button>':!a&&!j.apply?'<button class="primary" data-action="track">Track manually</button>':!eligible(j)&&page!=='apps'?'<button class="primary" data-nav="apps">View applications</button>':''}
 <a class="outline" href="${esc(safeHref(j.url))}" rel="noopener noreferrer" target="_blank">${linkedIn?'Apply on LinkedIn':'View original'} ${icon('external-link')}</a></div>
 ${!j.apply?'<p class="note">'+(linkedIn?'Use Easy Apply on LinkedIn if available, then update Applications.':'Apply manually through the original listing.')+'</p>':''}
 ${a?'<div class="note">'+status(a)+' &nbsp; '+esc(a.note)+(page==='apps'&&!['Queued','Filling','Submitting'].includes(a.status)?'<select class="input" aria-label="Update status" id="mark">'+options(['Update status','Applied','Interview','Rejected','Review','Failed'], 'Update status')+'</select>':'')+'</div>':''}
 ${why(j)}
 <button class="outline small compare-resume" data-action="compareResume">${icon('file-text')}Check resume against this job</button>
 ${resumeEvidence(j,true)}${jobEvidence(j)}
 ${j.score&&oldListing(j)?'<div class="note old">Posted over six months ago. Check the original listing to confirm this job is still open.</div>':''}
 <div class="section-title"><h3>${['skills','snippet'].includes(j.summary)?'Listing summary':'Job description'}</h3><a class="push subtle" href="${esc(safeHref(j.attribution_url||j.url))}" target="_blank" rel="noopener noreferrer">${esc(j.source==="Adzuna"?"Jobs by Adzuna":j.source)}${icon('arrow-up-right')}</a></div><div class="copy"></div>`
 if($('#mark'))$('#mark').onchange=async e=>{if(e.target.selectedIndex){S.apps=await api('mark/'+j.id+'/'+e.target.value,{});render()}}
 const text=desc[j.id]??=(await api('jobs/'+j.id)).body
 if(selected!==j.id||!$('.copy'))return
 $('.copy').innerHTML=prose(text||'See original listing for the job description.')
 if(page==='find'&&j.score===2&&j.why?.includes(' · ')){
  const needle=j.why.split(' · ')[1].toLowerCase()
  const walk=document.createTreeWalker($('.copy'),NodeFilter.SHOW_TEXT)
  while(walk.nextNode()){
   const node=walk.currentNode,i=node.data.toLowerCase().indexOf(needle)
   if(i<0)continue
   const hit=node.splitText(i);hit.splitText(needle.length)
   const mark=document.createElement('mark');hit.replaceWith(mark);mark.appendChild(hit);break
  }
 }
 d.scrollTop=y
}
function go(p){
 page=p;order=p==='apps'?'Recent activity':'Recommended'
 limit=40;filters={};chosen.clear();picking=false;selected=''
 document.body.classList.remove('focused');render();window.scrollTo(0,0)
}
$('#search').onsubmit=async e=>{
 e.preventDefault()
 if(searching)return
 Q.role=$('#role').value.trim();Q.location=$('#location').value.trim()
 if(!Q.role)return toast('Enter a role to search.')
 if(Q.resume_only&&(!Q.resume_version||Q.resume_version!==S.resumeInfo?.version))return matchResume()
 searching=true
 let polling=false,finished=false
 $('#matchResume').disabled=$('#clearResume').disabled=$('#quickSearch').disabled=true
 const cached=e.submitter?.id==='quickSearch'
 const b=$('#find');b.disabled=true;b.textContent=cached?'Checking cache…':'Searching…'
 const part=$('#partial-results')
 part.hidden=false
 part.textContent=cached?'Checking local listings and imports…':'Checking job boards. Matches will appear here as they arrive.'
 delete Q.cached_only
 const interval=setInterval(async()=>{
  if(polling||finished)return
  polling=true
  try{
   const r=await api('progress')
   if(finished||!r.running)return
   if(r.total)b.textContent=r.done+' / '+r.total
   const matches=r.items?.map(j=>'<div>'+external(j.url,j.role+' · '+j.company)+
     '<small>'+esc([j.location,postedLabel(j)].filter(Boolean).join(' · '))+'</small></div>').join('')
   part.innerHTML='<b>'+r.done+' of '+r.total+' sources checked</b>'+
    (matches?'<span>Early matches · Open original posting</span><div class="early-results">'+matches+'</div>':'<span>Waiting for matching listings…</span>')
  }catch{}finally{polling=false}
 },450)
 try{
  S.last=await api('search',{...Q,cached_only:cached})
  for(const id of Object.keys(desc))delete desc[id]
  if(page==='find')go('find')
  const review=S.last.summary
  toast(S.last.jobs.length+' matches · '+(cached?'Local search · ':review.succeeded+' live sources · ')+review.cached+' cached sources')
 }catch(err){toast(err.message)}
 finally{finished=true;$('#matchResume').disabled=$('#clearResume').disabled=$('#quickSearch').disabled=false;clearInterval(interval);b.disabled=false;b.textContent='Search jobs';searching=false;$('#partial-results').hidden=true}
}
function options(arr,value){return arr.map(t=>'<option '+(t===value?'selected':'')+'>'+esc(t)+'</option>').join('')}
function modal(title,body,save,handler){
 D.innerHTML=`<div class="modal-head"><h2>${title}</h2><button class="iconbtn" data-action="close" aria-label="Close">${icon('x')}</button></div><form id="edit">${body}<div id="error" role="alert"></div>${save?'<div class="actions"><button type="button" class="outline" data-action="close">Cancel</button><button class="primary" type="submit">'+save+'</button></div>':''}</form>`
 if(!D.open)D.showModal()
 D.scrollTop=0
 $('#edit').onsubmit=async e=>{
 e.preventDefault()
 if(!handler||e.target.querySelector('[type=submit]')?.disabled)return
 const submit=e.target.querySelector('[type=submit]')
 submit.disabled=true
 try{await handler(Object.fromEntries(new FormData(e.target)))}
 catch(e){if(D.open&&submit.isConnected){$('#error').textContent=e.message;$('#error').className='note'}else toast(e.message)}finally{submit.disabled=false}
 }
}
function field(k,name,value='',attrs=''){return `<label class="field">${name}<input name="${k}" ${attrs} value="${esc(value)}"></label>`}
const check=(name,text,on)=>`<label class="check note"><input type="checkbox" name="${name}" ${on?'checked':''}>${text}</label>`
function criteria(k){
 const years=k==='years'
 modal(years?'Experience':'Minimum annual salary',(years?field('years','Your experience in years',Q.years,'type="number" min="0" step="0.5" max="70" placeholder="Any experience"')+'<p>We check whether your experience fits the years stated in the posting.</p>':
 '<div class="grid"><label class="field">Currency<select name="currency">'+options([...new Set([...currencies,Q.currency])],Q.currency)+'</select></label>'+field('salary','Amount',Q.salary?Q.salary/(Q.currency==='INR'?100000:1):'','type="number" step="0.01" min="0" placeholder="Any salary"')+'</div><p>For ₹4.5 LPA enter 4.5 or 450000. INR amounts from 10,000 are treated as annual rupees. Use full yearly amounts for other currencies. The top of the posted range must meet your minimum.</p>')+
 check('unknown','Include jobs with missing experience or pay when filtering',Q.unknown)+'<button type="button" class="subtle" data-action="clear-'+k+'">Clear this criterion</button>','Set preference',v=>{
 Q.unknown=!!v.unknown
 if(years)Q.years=v.years===''?null:+v.years
 else{Q.currency=v.currency;Q.salary=v.salary?Math.round(+v.salary*(v.currency==='INR'&&+v.salary<10000?100000:1)):null}
 D.close();labelQuery()
 })
}
function filtersDialog(){
 const list=[...new Set(jobs().map(j=>j.source))]
 const market=Object.fromEntries([['unknown','Unknown location'],...S.countries.map(c=>[c.code,c.name])])
 const modes=Object.fromEntries([...new Set(jobs().map(j=>j.mode).filter(Boolean))].map(x=>[x,x]))
 modal('Filter results',field('role','Role contains',filters.role)+field('city','City or location contains',filters.city)+
 selectField('country','Country',market,filters.country)+selectField('mode','Work mode',modes,filters.mode)+
 '<div class="grid">'+eligibilityField('sponsorship','Sponsorship',filters.sponsorship)+eligibilityField('relocation','Relocation',filters.relocation)+
 eligibilityField('remote_india','Remote from India',filters.remote_india)+eligibilityField('remote_worldwide','Remote worldwide',filters.remote_worldwide)+'</div>'+
 field('score','Minimum profile match',filters.score,'type="number" min="0" max="100"')+field('company','Company',filters.company,'placeholder="Company name"')+
 '<label class="field">Source<select name="source"><option value="">All sources</option>'+options(list,filters.source)+'</select></label>'+
 '<label class="field">Posted within<select name="since"><option value="">Any time</option>'+[1,3,7,14,30].map(d=>'<option value="'+d+'" '+(filters.since==d?'selected':'')+'>'+d+(d===1?' day (24 hours)':' days')+'</option>').join('')+'</select></label>'+
 (page==='apps'?'<label class="field">Application status<select name="status"><option value="">All statuses</option>'+options([...new Set(Object.values(S.apps).map(a=>a.status))],filters.status)+'</select></label>':'')+
 '<p class="muted">Posted within uses the original posting date. Listings with only an update date or no date are excluded.</p>'+check('remote','Remote jobs only',filters.remote)+check('auto','Quick apply supported',filters.auto)+'<button class="subtle" type="button" data-action="reset">Reset filters</button>','Apply filters',v=>{filters=v;chosen.clear();selected='';D.close();render()})
}
function profile(){
 const p=S.profile
 const f=(k,t,attrs='')=>field(k,t,p[k],attrs)
 modal('Profile & resume','<p>Saved on this computer. Your original resume is attached without changes.</p>'+
 '<div class="grid">'+f('first','First name *','required')+f('last','Last name *','required')+f('email','Email *','required type="email"')+f('phone','Phone *','required type="tel"')+f('city','City')+f('country','Country')+f('employer','Current employer')+f('title','Current title')+f('years','Experience in years','type="number" min="0" step="0.5"')+f('linkedin','LinkedIn URL','type="url"')+f('github','GitHub URL','type="url"')+f('portfolio','Portfolio URL','type="url"')+'</div>'+
 '<label class="field">Resume · PDF or DOCX, up to 10 MB '+(p.file?'<div class="note">'+icon('file-text')+' '+esc(p.file)+'</div>':'')+'<input name="resume" type="file" accept=".pdf,.docx" '+(pending.length&&!p.file?'required':'')+'></label>'+
 '<label class="field">Career notes for Codex (optional)<textarea name="notes" rows="4" maxlength="5000" placeholder="Skills, projects, results and what you want in your next role">'+esc(p.notes)+'</textarea></label><p class="muted">Codex uses only these notes for your background. Keep contact details and sensitive information out. Sharing is off until you enable it for a batch.</p>'+
 '<label class="field">Saved answers (optional)<textarea rows="3" name="answers" placeholder="What is your notice period? = 30 days">'+esc(p.answers)+'</textarea></label><p class="muted">Use one exact question = answer per line. Only include answers you want shared with every selected employer.</p>',
 pending.length?'Save & continue':'Save profile',async v=>{
 const form=new FormData()
 if(v.resume?.name&&!v.resume.size)throw Error('Choose a nonempty resume.')
 if(v.resume?.size)form.append('resume',v.resume)
 delete v.resume
 v.revision=p.revision||''
 form.append('fields',JSON.stringify(v))
 const {resumeInfo,...saved}=await api('profile',form)
 S.profile=saved;S.resumeInfo=resumeInfo;avatar();labelQuery()
 if(form.has('resume')&&page==='find')render()
 if(pending.length)await confirmBatch()
 else if(form.has('resume')){
  modal('Profile saved','<div class="note resume-file">'+esc(saved.file)+'</div>'+
   (resumeInfo.message?'<p>'+esc(resumeInfo.message)+'</p>':'<p>Jobpilot detected '+resumeInfo.skills.length+' skills. Review the keywords to use this resume for searches and resume-based alerts.</p>'+
   '<button type="button" class="primary" data-action="matchResume">Match resume</button>')+
   '<button type="button" class="subtle" data-action="close">Done</button>')
 }else{D.close();toast('Profile saved locally')}
 })
}
async function confirmBatch(){
 if(S.running)throw Error('A batch is already running. Check Applications.')
 if(!['first','last','email','phone','file'].every(k=>S.profile[k]))return profile()
 const keys=[...pending]
 const preview=await api('apply/preview',{keys})
 if(preview.revision!==(S.profile.revision||''))throw Error('Your saved profile changed. Reload the page before applying.')
   if(!keys.length||pending.join()!==keys.join())return
 modal('Quick apply',
  '<p>Jobpilot will open these forms in Edge, fill your saved details and attach <b class="resume-file">'+esc(preview.file)+'</b>. An employer may receive your information as soon as its form is filled.</p>'+
  '<details open><summary>'+keys.length+' selected '+(keys.length===1?'job':'jobs')+'</summary><div class="targets">'+preview.targets.map(j=>
  '<div class="history">'+external(j.apply,j.company+' · '+j.role)+'<small>'+esc(j.location)+' · '+esc(new URL(j.apply).hostname)+'</small></div>').join('')+'</div></details>'+
  '<button class="subtle" type="button" data-action="editprofile">Review profile and resume</button>'+
  (preview.canSubmit?check('submit','Auto-apply · Submit complete forms automatically for these jobs only',false):
   '<p class="note">Search again to refresh these listings before using auto-apply.</p>')+
  '<p class="muted">By default, you submit each form. Verification, sensitive questions, missing answers and drafted text always need your review. Close reviewed tabs to continue after six open tabs.</p>'+
  check('codex','Use Codex to draft open-ended answers',false)+
  '<div id="sharing" hidden><p class="muted">Sends your career notes, job details and relevant questions to OpenAI using your ChatGPT allowance. Review all drafts in Edge.</p>'+
  (S.profile.notes?'<details><summary>Preview career notes</summary><p class="note">'+esc(S.profile.notes)+'</p></details>':'<button type="button" class="outline" data-action="editprofile">Add career notes</button>')+'</div>',
  'Fill for review',async v=>{
   S.apps=await api('apply',{keys,review:preview.review,submit:!!v.submit,codex:!!v.codex})
   S.running=true;pending=[];D.close();go('apps');watch()
  })
 $('input[name=codex]').onchange=e=>$('#sharing').hidden=!e.target.checked
 if(preview.canSubmit)$('input[name=submit]').onchange=e=>$('#edit button[type=submit]').textContent=e.target.checked?'Start auto-apply':'Fill for review'
}

function watch(){
 clearInterval(poll)
 poll=setInterval(async()=>{
 try{
 const r=await api('history'),changed=JSON.stringify(S.apps)!==JSON.stringify(r.apps)||S.running!==r.running
 S.apps=r.apps;S.running=r.running
 if(changed&&page==='apps'&&document.activeElement?.id!=='mark')render()
 if(!S.running){clearInterval(poll);toast('Batch finished. Check Applications for results.')}
 }catch{clearInterval(poll);toast('Connection lost. Reopen Jobpilot to see progress.')}
 },1500)
}
function settings(){
 modal('Search settings','<div class="actions"><button type="button" class="outline" data-action="addSource">Add a source</button>'+
 '<button type="button" class="outline" data-action="searchProfile">Search profile</button></div>'+
 '<label class="field">Additional employer boards<textarea name="boards" rows="4" placeholder="gh:company&#10;ash:company&#10;lever:company&#10;sr:company">'+esc(S.boards.join('\n'))+'</textarea></label>'+
 '<p>Use one board identifier per line. Visit Sources to see coverage and manage enabled sources.</p>'+
 check('exchangeRates','Show dated INR estimates for foreign pay using Frankfurter rates',S.exchangeRates),
 'Save settings',async v=>{
 S.boards=await api('boards',v.boards.split('\n'));S.exchangeRates=await api('exchange-rates',{enabled:!!v.exchangeRates})
 D.close();toast('Search settings saved');if(page==='sources')await showSources()
 })
}
function portalTerms(){
 const raw=$('#role').value.trim(),parts=raw.split(/[,;|]/).map(x=>x.trim()).filter(Boolean)
 const terms=parts.map(x=>x.replace(/performance marketer\b/i,'Performance marketing'))
 if(S.last.query.role.toLowerCase()===raw.toLowerCase())terms.push(...(S.last.expanded||[]))
 if(parts.some(x=>/performance market|ppc|paid (media|search)/i.test(x)))terms.push('PPC','Paid media','Google Ads','Digital marketing')
 return [...new Map(terms.map(x=>[x.toLowerCase(),x])).values()]
}
function directLinks(term){
 const location=$('#location').value.trim()
 const city=location||(Q.scope==='india'||Q.scope==='remote_india'?'India':'')
 const r=encodeURIComponent(term),l=encodeURIComponent(city)
 const indiaFirst=['india','remote_india'].includes(Q.scope)||/india|chennai|bangalore|bengaluru|mumbai|pune|hyderabad|delhi/i.test(city)
 const indeed=indiaFirst?'https://in.indeed.com/jobs':'https://www.indeed.com/jobs'
 const slug=v=>v.toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'')
 const citySlug=slug(city.split(',')[0])
 return {
  [indiaFirst?'Indeed India':'Indeed']:indeed+'?q='+r+'&l='+l,
  ...(Q.scope!=='international'?{Naukri:'https://www.naukri.com/'+slug(term)+'-jobs'+(citySlug&&citySlug!=='india'?'-in-'+citySlug:'')}:{}),
  LinkedIn:'https://www.linkedin.com/jobs/search/?keywords='+r+'&location='+l,
  'Google Jobs':'https://www.google.com/search?q='+r+'%20jobs%20'+l+'&udm=8'
 }
}
const portalAnchor=([name,url])=>'<a class="outline small" target="_blank" rel="noopener noreferrer" href="'+esc(url)+'">'+esc(name)+icon('external-link')+'</a>'
function portalBar(){
 const bar=$('#portals')
 bar.hidden=page!=='find'
 if(bar.hidden)return
 const term=portalTerms()[0]||''
 bar.innerHTML='<b>Open on</b>'+Object.entries(directLinks(term)).slice(0,3).map(portalAnchor).join('')+
 '<button class="subtle" data-action="portals">More portals '+icon('chevron-down')+'</button>'+
 '<button class="subtle" data-action="imports">'+icon('inbox')+'Import jobs'+(S.importCount?' ('+S.importCount+')':'')+'</button>'
}
$('#role').addEventListener('input',portalBar)
$('#location').addEventListener('input',portalBar)
function portals(){
 const terms=portalTerms(),city=$('#location').value.trim()
 modal('Search job portals','<label class="field">Keyword for '+esc(city||'all locations')+'<select id="keyword">'+options(terms,terms[0])+'</select></label>'+
 '<div class="portalGrid" id="direct"></div><p>LinkedIn requires a browser search. Bring results back using linked job cards or a saved alert.</p>'+
 '<button type="button" class="primary" data-action="imports">'+icon('inbox')+'Import jobs</button>'+
 '<div class="portalGrid" id="extra"></div>')
 const update=()=>{
  const term=$('#keyword').value
  $('#direct').innerHTML=Object.entries(directLinks(term)).map(portalAnchor).join('')
  $('#extra').innerHTML='<button data-nav="sources" type="button" class="outline">Browse the source directory</button>'
 }
 $('#keyword').onchange=update
 update()
}
function imports(){
 let rich=''
 modal('Import jobs','<p>Copy several results from LinkedIn, Naukri or Indeed, including the linked job titles, company names and locations. Paste them below.</p>'+
 '<label class="field">Job cards<textarea id="cards" rows="3" placeholder="Paste here with Ctrl+V"></textarea></label>'+
 '<label class="field">Or choose saved pages or email alerts<input id="alerts" type="file" accept=".eml,.html,.htm" multiple></label>'+
 '<div class="note">These jobs stay on this PC and use your search filters. Some alerts omit pay or experience. Enable missing details to include them.</div>'+
 '<details><summary>Read local alerts on every search</summary><p>Save HTML job alerts as .eml or .html files in <b>Jobpilot → private → job-alerts</b>. Jobpilot reads the newest 20 files from the past 30 days. Only direct job links are recognized.</p></details>'+
 '<p id="importTotal">'+S.importCount+' manually imported jobs in the last 30 days. '+(S.importCount?'<button type="button" class="subtle" data-action="clearImports">Clear imports</button>':'')+'</p>',
 'Import & search',async()=>{
  const data=new FormData()
  if(!$('#role').value.trim())throw Error('Enter a search role in Discover first.')
  if($('#cards').value.trim()&&!rich)throw Error('Copy the linked titles directly from the page with Ctrl+C, or choose a saved HTML file.')
  if(rich)data.append('files',new Blob([rich],{type:'text/html'}),'clipboard.html')
  for(const f of $('#alerts').files)data.append('files',f)
  if(!data.has('files'))throw Error('Paste job cards or choose a saved file first.')
  if(data.getAll('files').reduce((n,f)=>n+f.size,0)>10000000)throw Error('Choose less than 10 MB at a time.')
  const result=await api('imports',data)
  S.importCount=result.count
  D.close();portalBar()
  toast(result.read+' jobs read'+(result.skipped?' · '+result.skipped+' files skipped':'')+'. Searching…')
  $('#search').requestSubmit()
 })
 $('#cards').onpaste=e=>{
  e.preventDefault()
  rich=e.clipboardData.getData('text/html')
  $('#cards').value=e.clipboardData.getData('text/plain')|| (rich?'Linked results pasted':'')
 }
 $('#cards').oninput=()=>{rich=''}
}
async function clearImports(){
 if(!confirm('Remove manually imported jobs from future searches? Saved jobs, current results, alert files and application history stay in place.'))return
 await api('imports/clear',{})
 S.importCount=0;portalBar();$('#importTotal').textContent='Imports cleared. Search again to refresh matches.'
}
async function checkConnection(test=false){
 const output=$('#connection'),btn=$('#sample'),check=$('#detectCodex')
 if(!output||check.disabled)return
 output.textContent=test?'Waiting for a sample answer…':'Checking the local installation and sign-in…'
 btn.disabled=check.disabled=true
 try{
  const result=test?await api('codex/test',{}):await api('codex')
  output.textContent=result.message
  btn.disabled=!result.ready
 }catch(e){output.textContent=e.message}
 finally{check.disabled=false}
}
function agentDialog(){
 modal('Application settings',
 '<div class="note">'+icon('cpu')+' &nbsp; Local autofill is available</div>'+
 '<p>Search, resume tools and autofill work without an AI subscription. New jobs and employer forms need internet access. Jobpilot fills profile fields and saved answers locally.</p>'+
 '<button type="button" class="primary" data-action="profile">Profile &amp; resume</button>'+
 '<details class="codex-details"><summary>Optional Codex drafting</summary>'+
 '<p>Off by default. If you enable it in Quick apply, OpenAI receives your career notes, relevant questions and job details. Drafts always need your review.</p>'+
 '<div class="note" id="connection" role="status">Check your local Codex installation only if you want drafting help.</div>'+
 '<div class="flex"><button id="detectCodex" type="button" class="outline small" data-action="recheck">Check installation</button><button id="sample" class="outline small push" type="button" disabled data-action="sample">Test Codex</button></div>'+
 '<p class="muted">Test Codex sends one fictional question to OpenAI and may use your account allowance.</p></details>')
}

const actions={
 compareResume,matchResume,clearResume,countryDialog,addSource,exportSources,searchProfile,savedSearches,
 profileRoles:()=>{$('#role').value=S.searchProfile.roles.join(', ');D.close();go('find')},
 saveSearch:()=>editSaved(),editSearch:b=>editSaved(b.dataset.id),loadSearch:b=>loadSearch(b.dataset.id),
 relax:()=>{Q.unknown=true;$('#search').requestSubmit()},
 close:()=>D.close(),agent:agentDialog,recheck:()=>checkConnection(),sample:()=>checkConnection(true),
 profile:()=>{pending=[];profile()},editprofile:profile,settings,portals,imports,clearImports,
 years:()=>criteria('years'),salary:()=>criteria('salary'),
 'clear-years':()=>{Q.years=null;labelQuery();D.close()},'clear-salary':()=>{Q.salary=null;labelQuery();D.close()},
 filters:filtersDialog,reset:()=>{filters={};chosen.clear();D.close();render()},discover:()=>go('find'),
 pick:()=>{picking=!picking;chosen.clear();render()},
 track:async()=>{S.apps=await api('mark/'+selected+'/Review',{});go('apps')},
 bulk:()=>{pending=[...chosen];return confirmBatch()},apply:()=>{pending=[selected];return confirmBatch()},
 back:()=>{document.body.classList.remove('focused');$('.card.selected')?.scrollIntoView({block:'center'})},
 stop:async()=>{await api('stop',{});toast('Stopping the batch. Check any open forms.')},
 more:()=>{limit+=40;render()}
}
document.addEventListener('click',async e=>{
 try{
 if(e.target.closest('a'))return
 const b=e.target.closest('[data-nav],[data-action],[data-save],[data-pick],[data-job]')
 if(!b)return
 const {nav,action,save,pick,job}=b.dataset
 if(nav){if(D.open)D.close();return go(nav)}
 if(action)return await actions[action]?.(b)
 if(save){
  const j=shown.find(i=>i.id===save),yes=await api('save/'+save,{})
  S.saved=S.saved.filter(i=>i.id!==save)
  if(yes)S.saved.push(j)
  toast(yes?'Job saved':'Removed from saved jobs');render();return
 }
 if(pick){
  if(b.checked&&chosen.size>=100){b.checked=false;return toast('Choose up to 100 jobs per batch.')}
  b.checked?chosen.add(pick):chosen.delete(pick);renderBatch();return
 }
 if(job){
  selected=job;$$('.card').forEach(c=>c.classList.toggle('selected',c.dataset.job===job))
  if(mobile()){document.body.classList.add('focused');window.scrollTo(0,0)}
  await detail()
 }
 }catch(err){toast(err.message)}
})
document.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.matches('.card'))e.target.click()})
api('state').then(data=>{S=data;begin()}).catch(e=>toast('Cannot load local data. '+e.message))
