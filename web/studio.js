'use strict'

// Everything stays in this tab until an explicit save, download or local check.
const studio={mode:'check',revision:null,loading:false,dirty:false,target:null}
const draftFields=[
 ['summary','Summary',3,2400,'What you do, your experience and the kind of role you want.'],
 ['skills','Skills',2,2000,'List tools and methods you have used.'],
 ['experience','Experience',6,14000,'Job title · Company · Dates\n- Describe what you built or improved\n- Include a measurable result when you have one'],
 ['projects','Projects',4,6000,'Project name · Year\n- Explain your contribution and its impact'],
 ['education','Education',2,3000,'Degree · Institution · Year'],
 ['certifications','Certifications',2,2000,'Certification · Issuer · Year']
]
function compareResume(){
 const j=shown.find(row=>row.id===selected)
 if(!j)return
 studio.target={id:j.id,name:j.role+' · '+j.company}
 studio.mode='check'
 go('resume')
 $('#checkTarget').value='job'
 resetScore()
 syncTarget()
}
function studioMode(mode){
 studio.mode=mode
 $('#quality').hidden=mode!=='check'
 $('#builder').hidden=mode!=='build'
 for(const el of $$('[data-studio]'))el.setAttribute('aria-pressed',String(el.dataset.studio===mode))
 if(mode==='build')loadDraft()
}
function syncTarget(){
 const select=$('#checkTarget')
 const option=select.querySelector('[value=job]')
 option.hidden=!studio.target
 option.textContent=studio.target?.name||'Selected job'
 $('#pasteTarget').hidden=select.value!=='paste'
 $('#pasteTarget textarea').required=select.value==='paste'
}
function showStudio(){
 const host=$('#resume-view')
 if(!host.childElementCount){
  host.innerHTML=`<div class="studio-title"><div><h1>Resume</h1><p>Check your resume or build an editable Word document on this computer.</p></div>
  <div class="studio-switch"><button data-studio="check">ATS check</button><button data-studio="build">Resume builder</button></div></div>
  <div class="studio-columns" id="quality">
   <form class="studio-panel" id="qualityForm">
    <h2>Check your resume</h2>
    <p>See what Jobpilot can read from your file. Checking a file here leaves your saved application resume unchanged.</p>
    <label class="field">Resume file<input name="resume" accept=".docx,.pdf" type="file"></label>
    <p id="savedSource" class="muted"></p>
    <label class="field">Compare skills<select id="checkTarget">
     <option value="none">General quality check</option><option value="job" hidden>Selected job</option><option value="paste">Paste a job description</option>
    </select></label>
    <label id="pasteTarget" class="field" hidden>Job description<textarea rows="7" maxlength="30000" placeholder="Paste the role, responsibilities and qualifications."></textarea></label>
    <div class="studio-buttons"><button class="primary">Check resume</button><button type="button" class="subtle" id="clearUpload">Clear file</button></div>
    <div class="studio-error" role="alert"></div>
    <p class="muted">For a listing in Jobpilot, open its details and choose Check resume against this job.</p>
   </form>
   <div class="studio-panel" id="score" aria-live="polite"></div>
  </div>
  <div class="studio-columns" id="builder" hidden>
   <form class="studio-panel" id="draftForm" autocomplete="off">
    <div class="studio-row"><h2>Resume builder</h2><button type="button" class="subtle" id="fillProfile">Use profile details</button></div>
    <p>Use a new line for each job or project. Start each bullet with a dash and a space.</p>
    <fieldset disabled>
     <div class="grid">${field('name','Full name *','','required maxlength="160"')}${field('title','Professional title','','maxlength="160"')}</div>
     <div class="grid">${field('email','Email','','type="email" maxlength="320"')}${field('phone','Phone','','type="tel" maxlength="80"')}</div>
     ${field('location','City and country','','maxlength="160"')}
     <label class="field">Portfolio or profile links<textarea name="links" rows="2" maxlength="600"></textarea></label>
     ${draftFields.map(([key,label,rows,max,hint])=>'<label class="field">'+label+'<textarea name="'+key+'" rows="'+rows+'" maxlength="'+max+'" placeholder="'+esc(hint)+'"></textarea></label>').join('')}
    </fieldset>
    <div class="studio-buttons"><button type="button" class="outline" id="saveDraft">Save draft</button>
    <button type="button" class="subtle" id="clearDraft">Clear fields</button></div>
    <p id="draftStatus" class="muted" role="status"></p>
   </form>
   <aside class="studio-panel studio-preview">
    <div class="studio-row"><h2>Live preview</h2><span id="draftWords" class="muted"></span></div>
    <div id="paper"></div>
    <div class="studio-buttons">
     <button type="button" class="primary small" id="downloadDraft">Download DOCX</button>
     <button type="button" class="outline small" id="reviewDraft">Check draft</button>
     <button type="button" class="outline small" id="matchDraft">Use for search</button>
    </div>
    <div class="studio-error" role="alert"></div>
    <p class="muted">Save draft keeps a copy on this computer. To replace your application resume, choose Use for search and confirm the file after reviewing its keywords.</p>
   </aside>
  </div>`
  for(const el of $$('[data-studio]'))el.onclick=()=>studioMode(el.dataset.studio)
  $('#checkTarget').onchange=()=>{syncTarget();resetScore()}
  $('#clearUpload').onclick=()=>{$('#qualityForm input').value='';resetScore()}
  $('#qualityForm input').onchange=resetScore
  $('#pasteTarget textarea').oninput=resetScore
  $('#qualityForm').onsubmit=async e=>{
   e.preventDefault()
   const data=new FormData()
   const file=$('#qualityForm input').files[0]
   if(file)data.set('resume',file)
   await runStudio(e.submitter,()=>qualityReport(data))
  }
  $('#draftForm').oninput=()=>drawDraft(true)
  $('#draftForm').onsubmit=e=>e.preventDefault()
  $('#saveDraft').onclick=e=>runStudio(e.currentTarget,saveDraft)
  $('#fillProfile').onclick=()=>{
   if(studio.revision===null)return
   const p=S.profile
   const values={name:[p.first,p.last].filter(Boolean).join(' '),title:p.title,email:p.email,phone:p.phone,
    location:[p.city,p.country].filter(Boolean).join(', '),links:[p.linkedin,p.github,p.portfolio].filter(Boolean).join('\n'),
    skills:S.resumeInfo?.keywords?.join(', ')}
   let changed=false
   for(const [key,v] of Object.entries(values)){
    const input=$('#draftForm').elements.namedItem(key)
    if(v&&!input.value){input.value=v.slice(0,input.maxLength);changed=true}
   }
   if(changed)drawDraft(true)
   else toast('No saved profile details to add to the empty fields.')
  }
  $('#clearDraft').onclick=()=>{
   if(!confirm('Clear these fields? Save the blank draft to clear the saved copy too.'))return
   $('#draftForm').reset()
   drawDraft(true)
  }
  for(const id of ['downloadDraft','reviewDraft','matchDraft']){
   $('#'+id).onclick=e=>runStudio(e.currentTarget,()=>useDraft(id))
  }
  resetScore()
 }
 $('#savedSource').textContent=(S.profile.file?'Leave blank to check '+S.profile.file+'. ':'')+'Text PDF or DOCX, up to 10 MB.'
 $('#qualityForm input').required=!S.profile.file
 syncTarget()
 studioMode(studio.mode)
}
function resetScore(){
 $('#score').innerHTML=`<div class="check-intro">
  <span class="studio-icon">${icon('file-text')}</span><h2>How the score works</h2>
  <p>Ten checks add up to 100 points. Each one explains what was detected and how to improve your draft.</p>
  <div class="rubric"><span>Contact details</span><b>15 points</b></div>
  <div class="rubric"><span>Focus and skills</span><b>20 points</b></div>
  <div class="rubric"><span>Experience, dates and education</span><b>35 points</b></div>
  <div class="rubric"><span>Work examples and results</span><b>30 points</b></div>
  <p class="muted">Jobpilot uses an English-language checklist. It cannot predict a hiring decision or a particular employer’s ATS score. Skill comparisons are shown separately.</p></div>`
}
async function runStudio(button,task){
 const message=button.closest('.studio-panel').querySelector('.studio-error')||$('#draftStatus')
 button.disabled=true
 message.textContent=''
 try{await task()}catch(e){message.textContent=e.message}
 finally{button.disabled=false}
}
function studioTerms(terms,missing=false){
 return '<div class="term-list'+(missing?' absent':'')+'">'+terms.map(t=>'<span>'+esc(t)+'</span>').join('')+'</div>'
}
async function qualityReport(form){
 const source=$('#checkTarget').value
 if(source==='job')form.set('job_id',studio.target.id)
 if(source==='paste'){
  const text=$('#pasteTarget textarea').value.trim()
  if(!text)throw Error('Paste a job description first.')
  form.set('description',text)
 }
 const result=await api('resume/check',form)
 const count=result.matched.length+result.missing.length
 const target=source==='job'?studio.target?.name:'Pasted job description'
 const comparison=result.compared?`<div class="job-compare"><h3>${esc(target)}</h3>
  <p>${count?result.matched.length+' of '+count+' recognized job skills appear in this resume.':'No recognized skills in the available job text. Try pasting a fuller description.'}</p>
  ${studioTerms(result.matched)}
  ${result.missing.length?'<p>Missing from the resume. Include only skills you have used.</p>'+studioTerms(result.missing,true):''}</div>`:''
 $('#score').innerHTML=`<div class="result-heading">
  <div><h2>Resume quality</h2><p>${esc(result.file)} · ${result.word_count} words · ${result.bullet_count} work bullets</p></div>
  <strong>${result.score}<small>/100</small></strong></div>
  <progress max="100" value="${result.score}" aria-label="Resume quality"></progress>
  <p class="muted">Jobpilot’s English checklist is a guide. Employers use different screening criteria.</p>
  ${comparison}
  <div class="check-rows">${result.checks.sort((a,b)=>a.passed-b.passed).map(row=>
   '<div class="rubric"><span><b class="'+(row.passed?'pass':'improve')+'">'+(row.passed?'✓ ':'○ ')+esc(row.label)+'</b><small>'+esc(row.tip)+'</small></span><b>'+row.points+' / '+row.possible+'</b></div>'
   ).join('')}</div>
  <h3>Detected skills</h3>${result.skills.length?studioTerms(result.skills):'<p>None recognized. Check your Skills section.</p>'}`
 if(mobile()&&page==='resume'&&studio.mode==='check')$('#score').scrollIntoView({block:'start'})
}
async function loadDraft(){
 if(studio.revision!==null||studio.loading)return
 studio.loading=true
 try{
  const current=await api('resume/draft')
  const form=$('#draftForm')
  for(const [name,value] of Object.entries(current.draft))form.elements.namedItem(name).value=value
  form.querySelector('fieldset').disabled=false
  studio.revision=current.revision
  drawDraft(false)
 }catch(e){$('#draftStatus').textContent='Could not load the saved draft. Open Resume builder again to retry.'}
 finally{studio.loading=false}
}
function draftValues(){
 if(studio.revision===null)throw Error('Wait for the draft to load.')
 return Object.fromEntries(new FormData($('#draftForm')))
}
function drawDraft(dirty){
 const v=draftValues()
 studio.dirty=dirty
 $('#draftStatus').textContent=dirty?'Unsaved changes':studio.revision?'Saved locally':'Save your work before closing this tab.'
 const words=Object.values(v).join(' ').trim().match(/\S+/g)||[]
 $('#draftWords').textContent=words.length+' words'
 const contact=[v.email,v.phone,v.location].filter(Boolean).join('  |  ')
 $('#paper').innerHTML='<h2>'+esc(v.name||'Your name')+'</h2><h3>'+esc(v.title||'Professional title')+'</h3>'+
  '<p>'+esc(contact)+'</p><p>'+esc(v.links)+'</p>'+
  draftFields.map(([key,label])=>!v[key].trim()?'':'<h4>'+label+'</h4><p>'+esc(v[key].trim().replace(/^[-*] +/gm,'• '))+'</p>').join('')+
  (!words.length?'<p class="muted">Your sections will appear here as you type.</p>':'')
}
async function saveDraft(){
 const draft=draftValues()
 const {revision}=await api('resume/draft',{draft,revision:studio.revision})
 studio.revision=revision
 drawDraft(JSON.stringify(draft)!==JSON.stringify(draftValues()))
}
async function useDraft(action){
 const draft=draftValues()
 if(!$('#draftForm').reportValidity())return
 const blob=await api('resume/docx',draft,true)
 if(action==='downloadDraft'){
  const href=URL.createObjectURL(blob),link=document.createElement('a')
  link.href=href;link.download='Resume.docx';link.click()
  setTimeout(()=>URL.revokeObjectURL(href),3000)
  return
 }
 const form=new FormData()
 form.append('resume',blob,'Resume.docx')
 if(action==='reviewDraft'){
  await qualityReport(form)
  studioMode('check')
  $('#score').scrollIntoView({block:'start'})
  return
 }
 if(searching)throw Error('Wait for the current search to finish.')
 const info=await api('resume/preview',form)
 go('find')
 reviewKeywords(info,form)
}
window.addEventListener('beforeunload',event=>{
 if(!studio.dirty)return
 event.preventDefault()
 event.returnValue=true
})
