'use strict'

function resumeLabel(){
 const ready=Q.resume_only&&Q.resume_version&&Q.resume_version===S.resumeInfo?.version
 const button=$('#matchResume')
 button.classList.toggle('enabled',!!ready)
 button.querySelector('span').textContent=ready?'Resume match · '+S.resumeInfo.minimum+' of '+S.resumeInfo.keywords.length:
  Q.resume_only?'Review updated resume':'Match resume'
 $('#clearResume').hidden=!Q.resume_only
}
function clearResume(){
 if(searching)return
 Q.resume_only=false
 Q.resume_version=''
 labelQuery()
 $('#search').requestSubmit()
}
function matchResume(){
 if(searching)return toast('Wait for this search to finish.')
 const saved=S.profile.file
 modal('Match resume',
  '<p>Jobpilot reads your file on this computer. Review the suggested roles and keywords before searching.</p>'+
  (saved?'<div class="note resume-file">'+icon('file-text')+' '+esc(saved)+'</div>':'')+
  '<label class="field">'+(saved?'Choose a replacement or leave blank to use this file':'Choose your resume')+
  '<input name="resume" type="file" accept=".pdf,.docx" '+(saved?'':'required')+'></label>'+
  '<p class="muted">PDF or DOCX with selectable text, up to 10 MB. If you edited the original file, choose it again to read your changes.</p>'+
  '<div id="reading" role="status"></div>',
  'Review keywords',async values=>{
   const reading=$('#reading'),form=new FormData(),file=values.resume
   if(file?.size)form.append('resume',file)
   else if(file?.name)throw Error('That file is empty. Choose a readable resume.')
   reading.textContent='Reading resume locally…'
   try{
    const info=await api('resume/preview',form)
    if(!D.open||!reading.isConnected)return
    if(info.revision!==(S.profile.revision||''))throw Error('Your profile changed in another tab. Reload to use the latest file.')
    reviewKeywords(info,form)
   }finally{reading.textContent=''}
  })
}
function reviewKeywords(info,form){
 const previous=S.resumeInfo||{}
 const same=info.fingerprint===previous.fingerprint&&previous.version
 const detected=info.skills.length?info.skills:info.roles
 const keywords=same?previous.keywords:detected.slice(0,100)
 const role=same&&Q.resume_only?$('#role').value:info.roles.join(', ').slice(0,500)
 modal('Review resume matches',
  '<div class="note resume-file">'+icon('file-text')+' '+esc(info.file)+'</div>'+
  field('roles','Roles to search, separated by commas',role,'required maxlength="500" placeholder="Enter a job title, e.g. Data Engineer"')+
  '<p class="muted">Job boards may receive these roles and your location. Keep personal details out. Keyword filtering runs locally.</p>'+
  '<label class="field">Required keywords, separated by commas<textarea rows="3" required name="keywords" maxlength="8100" placeholder="SQL, Python, Snowflake">'+esc(keywords.join(', '))+'</textarea></label>'+
  '<div class="flex resume-count"><span id="keywordCount"></span><button class="subtle" type="button" id="restoreKeywords">Use detected terms</button></div>'+
  field('minimum','Minimum number of keywords per job',same?previous.minimum:1,'required type="number" min="1" step="1"')+
  '<p class="muted" id="criteriaHint"></p>'+
  '<p>Saving sets this file as your current application resume and updates resume-based alerts. Searching sends no applications.</p>',
  'Save &amp; search',async v=>{
   const selected=terms(),roles=v.roles.trim()
   if(!roles.split(/[,;|]/).some(s=>s.trim()))throw Error('Enter at least one role.')
   if(!selected.length||selected.length>100)throw Error('Choose 1 to 100 keywords.')
   const selection={keywords:selected,minimum:Number(v.minimum),revision:info.revision,fingerprint:info.fingerprint}
   form.set('selection',JSON.stringify(selection))
   const result=await api('resume',form)
   S.profile=result.profile
   S.resumeInfo=result.resumeInfo
   Q.resume_only=true
   Q.resume_version=S.resumeInfo.version
   $('#role').value=roles
   labelQuery();portalBar();D.close()
   $('#search').requestSubmit()
  })
 const input=$('[name=keywords]'),minimum=$('[name=minimum]')
 const terms=()=>[...new Map(input.value.split(/[,\n;]/).map(s=>s.trim().replace(/\s+/g,' ')).filter(Boolean).map(s=>[s.toLowerCase(),s])).values()]
 function explain(){
  const total=terms().length
  $('#keywordCount').textContent=total+' selected · '+info.skills.length+' skills detected'
  minimum.max=Math.max(1,total)
  $('#criteriaHint').textContent=total?'Only jobs mentioning at least '+(minimum.value||1)+' of '+total+
   ' keywords in the title or description will appear. Enter '+total+' to require all.':'Enter a skill or phrase from your resume.'
 }
 input.oninput=minimum.oninput=explain
 $('#restoreKeywords').disabled=!detected.length
 $('#restoreKeywords').onclick=()=>{input.value=detected.slice(0,100).join(', ');minimum.value=1;explain()}
 explain()
}

function resumeEvidence(job,detail=false){
 const hits=job.resume_hits
 if(!hits?.length)return ''
 const extra=!detail&&hits.length>4?' +'+(hits.length-4):''
 return '<div class="resume-hits">'+icon('circle-check')+'<span>Resume · '+esc((detail?hits:hits.slice(0,4)).join(', '))+extra+'</span></div>'
}

function searchEvidence(result){
 const summary=result.summary
 const timing=summary?.elapsed_ms==null?'':' · '+(summary.elapsed_ms/1000).toFixed(2)+' s'
 const stale=result.query.resume_only&&result.query.resume_version!==S.resumeInfo?.version
 const matched=result.query.resume_only?'Resume filter · '+(result.rejected?.resume||0)+' excluded for too few keywords':''
 return (stale?'<div class="note">These results used a previous resume. Review your current file and search again.</div>':'')+
  (result.query.cached_only?'<div class="note">Local results only. Some feeds may be missing or out of date. Choose Search jobs to check online.</div>':'')+
  (summary?'<div class="explain"><span>'+esc(matched||'Search completed')+timing+'</span></div>':'')
}
