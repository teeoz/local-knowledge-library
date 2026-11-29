/* AI drafts and saved notes never write into the personal-notes editor. */
let aiView = null, aiPoll = null, aiGeneration = 0;
function aiPanelHTML(){return `<div class="ai-learning"><div class="ai-heading"><h3>与这份资料一起学</h3><label class="ai-toggle"><input id="aiEnabled" type="checkbox">使用 Codex</label></div><p id="aiEngineStatus" class="ai-status" role="status">正在检查…</p><div id="aiControls" hidden><button class="btn primary" id="aiGenerate">生成学习笔记</button><form id="aiQuestionForm"><textarea id="aiQuestion" rows="2" maxlength="2000" placeholder="针对这份资料，写下你想弄明白的问题…" aria-label="问这份资料"></textarea><button class="btn" id="aiAsk" type="submit">提问 ↗</button></form></div><div class="ai-history"><label for="aiHistory">学习记录</label><select id="aiHistory" aria-label="选择 AI 学习记录"></select></div><div id="aiTaskStatus" role="status" class="ai-status"></div><div id="aiResult"></div><div id="aiTaskActions" class="ai-actions"></div></div>`}
function aiDraftKey(cid){return 'kb-ai-question:'+cid}
function aiRememberQuestion(){try{localStorage.setItem(aiDraftKey(current.id),$('aiQuestion').value)}catch{}}
function aiRestoreQuestion(cid){try{return localStorage.getItem(aiDraftKey(cid))||''}catch{return ''}}
function aiEngineHTML(s){
 $('aiEnabled').checked=s.enabled;
 $('aiControls').hidden=!s.enabled;
 $('aiGenerate').disabled=!s.ready; $('aiAsk').disabled=!s.ready;
 $('aiEngineStatus').textContent=!s.enabled?s.disclosure:s.last_error?.message||s.message;
}
async function bindAiLearning(cid, match=''){
 clearTimeout(aiPoll);const generation=++aiGeneration;
 $('aiQuestion').value=aiRestoreQuestion(cid);
 $('aiQuestion').oninput=aiRememberQuestion;
 $('aiEnabled').onchange=async()=>{try{const s=await api('/api/ai/settings',{enabled:$('aiEnabled').checked});if(current?.id===cid){aiEngineHTML(s);await loadAiHistory(cid,generation)}}catch(e){toast(e.message)}};
 $('aiGenerate').onclick=()=>startAiLearning('notes');
 $('aiQuestionForm').onsubmit=e=>{e.preventDefault();startAiLearning('question')};
 $('aiHistory').onchange=()=>{aiView=$('aiHistory').value;renderAiTask(aiHistoryTasks.find(t=>t.id===aiView));scheduleAiPoll(cid,generation)};
 try{const s=await api('/api/ai/status');if(generation!==aiGeneration||current?.id!==cid)return;aiEngineHTML(s);await loadAiHistory(cid,generation,match)}catch(e){if(generation===aiGeneration)$('aiEngineStatus').textContent=e.message}
}
let aiHistoryTasks=[];
async function loadAiHistory(cid,generation=aiGeneration,select=''){
 const h=await api('/api/ai/history?id='+encodeURIComponent(cid));if(generation!==aiGeneration||current?.id!==cid||!$('aiHistory'))return;
 const tasks=new Map([...h.saved,...h.tasks].map(t=>[t.id,t]));aiHistoryTasks=[...tasks.values()].sort((a,b)=>b.created.localeCompare(a.created));
 aiView=select||((aiHistoryTasks.some(t=>t.id===aiView))?aiView:aiHistoryTasks[0]?.id||null);
 $('aiHistory').parentElement.hidden=!aiHistoryTasks.length;
 const states={queued:'等待中',running:'处理中',complete:'草稿',failed:'未完成',cancelled:'已取消',interrupted:'待继续'};
 $('aiHistory').innerHTML=aiHistoryTasks.map(t=>`<option value="${esc(t.id)}">${esc((t.question||'学习笔记').slice(0,32))} · ${t.saved_at?'已保存':states[t.status]} · ${esc(t.created.slice(5,16).replace('T',' '))}</option>`).join('');
 if(aiView)$('aiHistory').value=aiView;
 renderAiTask(aiHistoryTasks.find(t=>t.id===aiView));scheduleAiPoll(cid,generation);
}
function aiCitationLabel(e){if(e.kind==='article')return '原文 '+(e.block_id||'段落');if(e.kind==='screen')return e.start!=null?'画面文字 '+time(e.start):'配图文字';if(e.start!=null)return time(e.start);return '原文文案'}
function aiResultHTML(result){return `<article class="ai-note"><h3>${esc(result.title)}</h3><p>${esc(result.intro)}</p>${result.sections.map(s=>`<section><h4>${esc(s.heading)}</h4><p>${esc(s.text)}</p><div class="ai-citations">${s.evidence_ids.map(id=>{const e=current.evidence.find(e=>e.id===id);return `<button class="ai-citation" data-ai-evidence="${esc(id)}">${esc(e?aiCitationLabel(e):'查看来源')} ↗</button>`}).join('')}</div></section>`).join('')}<p class="ai-caveat">${esc(result.caveat)}</p></article>`}
function renderAiTask(t){
 if(!$('aiResult'))return;
 const actions=$('aiTaskActions');actions.innerHTML='';
 if(!t){$('aiTaskStatus').textContent='';$('aiResult').innerHTML='<p class="pane-empty">生成一份笔记，或从一个问题开始。</p>';return}
 const active=['queued','running'].includes(t.status);
 $('aiTaskStatus').textContent=active?(t.status==='queued'?'正在排队…':t.phase==='merging'?`正在合并 ${t.merge_parts} 部分笔记…`:`正在整理 · ${t.progress}/${t.total}`):t.error||(t.saved_at?'AI 整理 · 已保存':'AI 整理 · 待保存');
 if(t.kind==='question'&&t.status==='complete'&&t.selected_evidence_count<t.source_evidence_count)$('aiTaskStatus').textContent+=` · 依据 ${t.selected_evidence_count} 段相关文字`;
 $('aiResult').innerHTML=t.result?aiResultHTML(t.result):(t.parts||[]).map((r,i)=>`<details class="ai-part"><summary>分段草稿 ${i+1}</summary>${aiResultHTML(r)}</details>`).join('');
 if(t.question)$('aiResult').insertAdjacentHTML('afterbegin',`<p class="ai-question-title">${esc(t.question)}</p>`);
 if(active)actions.innerHTML='<button class="btn" id="aiCancel">取消</button>';
 else if(t.status==='complete'&&!t.saved_at)actions.innerHTML='<button class="btn primary" id="aiSave">保存到知识库</button>';
 else if(['failed','cancelled','interrupted'].includes(t.status))actions.innerHTML='<button class="btn" id="aiRetry">继续处理</button>';
 if(t.result||t.parts?.length)actions.insertAdjacentHTML('beforeend','<button class="btn" id="aiCopy">复制文字</button>');
 $('aiCancel')?.addEventListener('click',async()=>{try{const result=await api('/api/ai/cancel',{id:t.id});if(aiView===t.id)renderAiTask(result);await loadAiHistory(current.id)}catch(e){toast(e.message)}});
 $('aiRetry')?.addEventListener('click',()=>startAiLearning(t.kind,t.question));
 $('aiSave')?.addEventListener('click',async()=>{const b=$('aiSave');b.disabled=true;try{const result=await api('/api/ai/save',{id:t.id});if(aiView===t.id)renderAiTask(result);toast('AI 笔记已保存');await loadAiHistory(current.id);await search()}catch(e){toast(e.message);b.disabled=false}});
 $('aiCopy')?.addEventListener('click',async()=>{try{const rs=t.result?[t.result]:t.parts;await navigator.clipboard.writeText(rs.map(r=>[r.title,r.intro,...r.sections.map(s=>s.heading+'\n'+s.text+'\n'+s.evidence_ids.map(id=>location.origin+'/#'+t.content_id+'?e='+id).join('\n')),r.caveat].join('\n\n')).join('\n\n'));toast('已复制')}catch{toast('复制未完成，请选中文字复制')}});
 $('aiResult').querySelectorAll('[data-ai-evidence]').forEach(b=>b.onclick=()=>{
  const e=current.evidence.find(e=>e.id===b.dataset.aiEvidence);if(!e){toast('来源已变更，请重新生成');return}
  selectDetailTab(['screen'].includes(e.kind)?'ocr':'transcript');
  if(e.start!=null)jump(e.start,e.media_url||current.media_url||'');
  if(e.start!=null&&!$('player')){const media=[...$('detail').querySelectorAll('.article-original video')].find(v=>v.getAttribute('src')===e.media_url);if(media){const seek=()=>{media.currentTime=e.start;media.play().catch(()=>{})};if(media.readyState===0)media.addEventListener('loadedmetadata',seek,{once:true});else seek();media.scrollIntoView({block:'center'})}}
  if(['screen','article'].includes(e.kind))locateDetailEvidence(e.id);
  else if(e.kind==='speech'){const line=[...$('detail').querySelectorAll('[data-jump]')].find(x=>Number(x.dataset.jump)===e.start);line?.scrollIntoView({block:'center'});line?.classList.add('is-current')}
  else if(e.kind==='description'){selectDetailTab('ai');$('detail').querySelector('.publication')?.scrollIntoView({block:'start'});toast('引用来自左侧原作者文案')}
  history.replaceState(null,'','#'+current.id+'?e='+encodeURIComponent(e.id));
 });
}
function scheduleAiPoll(cid,generation){
 clearTimeout(aiPoll);if(!aiHistoryTasks.some(t=>['queued','running'].includes(t.status)))return;
 aiPoll=setTimeout(async()=>{if(current?.id!==cid||generation!==aiGeneration||!$('detailDialog').open)return;try{await loadAiHistory(cid,generation)}catch(e){$('aiTaskStatus').textContent=e.message;aiPoll=setTimeout(()=>scheduleAiPoll(cid,generation),3000)}},1500);
}
async function startAiLearning(kind,question=null){
 const cid=current.id;aiRememberQuestion();const q=question===null?$('aiQuestion').value:question;
 $('aiGenerate').disabled=true;$('aiAsk').disabled=true;
 try{const t=await api('/api/ai/start',{id:cid,kind,question:q});if(current?.id!==cid)return;selectDetailTab('ai');await loadAiHistory(cid,aiGeneration,t.id);if(t.reused)toast('已打开已有任务或结果')}
 catch(e){toast(e.message)}finally{if(current?.id===cid){$('aiGenerate').disabled=false;$('aiAsk').disabled=false}}
}
