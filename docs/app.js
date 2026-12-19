const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const count = n => Number(n || 0).toLocaleString('ru-RU');
const kinds = {detail:'Деталь',assembly:'Сборочная единица',complex:'Комплекс',kit:'Комплект'};
const docs = {drawing:['ЧД','Чертёж детали','pdf'],assembly:['СБ','Сборочный чертёж','pdf'],model:['Модель','3D-модель','stl'],spec:['СП','Спецификация','pdf'],schematic:['Э3','Электрическая схема','pdf'],other:['Документ','Другой документ','pdf']};
const modelFormats = new Set('obj fbx dae 3ds stp step igs iges x_t x_b sat sab jt f3d f3z sldprt sldasm ipt iam m3d a3d prt asm catpart catproduct ifc rvt stl 3mf amf gltf glb usdz wrl blend max c4d ma mb 3dm ply las laz xyz'.split(' '));
const extensionOf = name => (String(name||'').match(/\.([a-z0-9][a-z0-9_-]{0,15})$/i)?.[1]||'').toLowerCase();
const fileLabel = ext => ({stp:'STEP',igs:'IGES',x_t:'X_T',x_b:'X_B',wrl:'VRML',catpart:'CATPART',catproduct:'CATPRODUCT'}[ext]||ext.toUpperCase());
let state = {projects:[],project_groups:[],folders:[],items:[],attachments:[]};
let view = {type:'home'};
let formatFilter = '';
let browseQuery = '';
let searchTimer, searchSequence = 0, toastTimer;
const modal = $('#modal');

async function api(url, method='GET', data) {
  const options = {method};
  if (data instanceof FormData) options.body = data;
  else if (data !== undefined) { options.headers={'Content-Type':'application/json'}; options.body=JSON.stringify(data); }
  const response = await fetch(url,options);
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error || 'Ошибка запроса'),result);
  return result;
}
function notify(message) {
  const t = $('#toast'); t.textContent=message; t.classList.add('show'); clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>t.classList.remove('show'),3300);
}
function errorText(message) { const el=$('#form-error'); if(el){el.textContent=message;el.classList.toggle('show',Boolean(message));} }
const projectBy = id => state.projects.find(p=>p.id===Number(id));
const projectGroupBy = id => (state.project_groups||[]).find(p=>p.id===Number(id));
const folderBy = id => state.folders.find(f=>f.id===Number(id));
const itemBy = id => state.items.find(i=>i.id===Number(id));
const attachmentBy = id => (state.attachments||[]).find(a=>a.id===Number(id));
const folderIcon = '<span class="folder-icon" aria-hidden="true"></span>';
function badge(type) {
  if(type==='folder')return '<span class="file-badge folder">ПАПКА</span>';
  const ext=String(type||'file').toLowerCase(),label=fileLabel(ext);
  const colored=ext==='pdf'||ext==='stl';
  const shortLabel=!colored&&label.length>4?label.slice(0,2)+'…':label;
  return `<span class="format-icon ${colored?'format-'+ext:'format-generic'}" title="${esc('.'+ext)}" aria-label="${esc(label)}"><svg viewBox="0 0 42 48" aria-hidden="true"><path class="file-paper" d="M8 3h18l10 10v30a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z"/><path class="file-fold" d="M26 3v8a2 2 0 0 0 2 2h8"/>${colored?'<rect class="file-ribbon" x="2" y="22" width="38" height="16" rx="3"/>':'<g class="file-cube"><path d="M21 13 30 18 21 23 12 18Z M12 18v10l9 5 9-5V18 M21 23v10"/></g>'}</svg><span class="format-label">${esc(shortLabel)}</span></span>`;
}
function versionActions(version){const preview=['pdf','stl'].includes(version.extension)?`<button class="btn small preview-button" data-act="preview" data-id="${version.id}" data-extension="${esc(version.extension)}" data-filename="${esc(version.filename)}">Открыть</button>`:'';return `<div class="version-actions">${preview}<a class="btn small" href="/api/download/${version.id}" download>↓ Скачать</a>${objectActions('files',version.id)}</div>`;}
const objectKinds={folders:'папку',items:'изделие',files:'файл',projects:'проект',attachments:'файл','project-groups':'папку проектов'};
function objectActions(type,id,full=false){return `<button type="button" class="${full?'btn object-action-full':'icon-button object-action'}" data-act="object-menu" data-type="${type}" data-id="${id}" title="Действия: ${objectKinds[type]}" aria-label="Действия: ${objectKinds[type]}" aria-haspopup="menu" aria-expanded="false">${full?'Действия <span aria-hidden="true">▾</span>':'<span aria-hidden="true">⋯</span>'}</button>`;}
const selectedObjects=new Map();
const selectionKey=(type,id)=>`${type}:${id}`;
const selectionBar=document.createElement('div');selectionBar.className='selection-bar';selectionBar.hidden=true;selectionBar.setAttribute('role','region');selectionBar.setAttribute('aria-label','Действия с выделенными объектами');document.body.appendChild(selectionBar);
function bulkCheckbox(type,id,name,itemId=null){return `<label class="bulk-choice" title="Выделить ${esc(name)}"><input type="checkbox" data-select-type="${type}" data-select-id="${id}" ${itemId?`data-select-item="${itemId}"`:''} aria-label="Выделить ${esc(name)}" ${selectedObjects.has(selectionKey(type,id))?'checked':''}><span></span></label>`;}
function bulkAll(){return '<label class="bulk-choice bulk-all" title="Выделить все в списке"><input type="checkbox" data-select-all aria-label="Выделить все в списке"><span></span></label>';}
function setSelection(input,checked){const type=input.dataset.selectType,id=Number(input.dataset.selectId),key=selectionKey(type,id);if(checked)selectedObjects.set(key,{type,id,itemId:Number(input.dataset.selectItem)||null});else selectedObjects.delete(key);}
function syncSelection(){
  for(const input of $$('[data-select-type]', $('#main'))){input.checked=selectedObjects.has(selectionKey(input.dataset.selectType,Number(input.dataset.selectId)));input.closest('tr,article')?.classList.toggle('bulk-selected',input.checked);}
  for(const master of $$('[data-select-all]', $('#main'))){const scope=master.closest('[data-select-scope]'),inputs=scope?$$('[data-select-type]',scope):[];const count=inputs.filter(i=>i.checked).length;master.checked=inputs.length>0&&count===inputs.length;master.indeterminate=count>0&&count<inputs.length;master.disabled=!inputs.length;}
  selectionBar.hidden=selectedObjects.size===0;
  if(selectionBar.hidden)return;
  const counts={};for(const o of selectedObjects.values())counts[o.type]=(counts[o.type]||0)+1;
  const labels={'project-groups':'папок проектов',projects:'проектов',folders:'папок',items:'изделий',files:'версий КД',attachments:'доп. файлов'};
  selectionBar.innerHTML=`<div class="selection-summary"><b>Выбрано: ${count(selectedObjects.size)}</b><small>${Object.entries(counts).map(([k,n])=>`${count(n)} ${labels[k]}`).join(' · ')}</small></div><div class="selection-controls"><button type="button" class="btn small" data-act="bulk-page">Выделить всё здесь</button><button type="button" class="btn" data-act="bulk-move">↗ Переместить</button><button type="button" class="btn danger" data-act="bulk-delete">Удалить выбранное</button><button type="button" class="btn small ghost" data-act="bulk-clear">Снять выделение</button></div>`;
}
function pruneSelection(){const lists={'project-groups':state.project_groups,projects:state.projects,folders:state.folders,items:state.items,attachments:state.attachments};for(const [key,o] of selectedObjects){if(o.type==='files'){if(o.itemId&&!itemBy(o.itemId))selectedObjects.delete(key);}else if(!lists[o.type]?.some(r=>r.id===o.id))selectedObjects.delete(key);}}
function clearSelection(){selectedObjects.clear();syncSelection();}
new MutationObserver(syncSelection).observe($('#main'),{childList:true,subtree:true});
document.addEventListener('change',e=>{const box=e.target.closest('[data-select-type],[data-select-all]');if(!box)return;if(box.hasAttribute('data-select-all')){const scope=box.closest('[data-select-scope]');if(scope)for(const input of $$('[data-select-type]',scope))setSelection(input,box.checked);}else setSelection(box,box.checked);syncSelection();});
const button = (label, action, cls='btn', id='') => `<button class="${cls}" data-act="${action}" ${id!==''?`data-id="${esc(id)}"`:''}>${label}</button>`;
const plus = '<span class="plus">＋</span>';
function closeModal(){ if(modal.open) modal.close(); }
function refreshFieldStates() {
  const form=$('#dialog-form');if(!form)return;
  for(const field of $$('.field',form)){
    const picker=$('.category-picker',field);
    const control=picker?null:$('input:not([type=hidden]),select,textarea',field);
    const label=$('label',field);
    if(!control&&!picker)continue;
    const required=picker?picker.dataset.required==='true':control.required;
    const filled=picker?picker.dataset.selected==='true':control.type==='file'?Boolean(control.files?.length):Boolean(control.value.trim());
    const valid=picker?filled:filled&&control.validity.valid;
    const status=valid?'filled':required?'required':'optional';
    if(picker)picker.dataset.fieldStatus=status;else control.dataset.fieldStatus=status;
    if(label){let tag=$('.field-tag',label);if(!tag){tag=document.createElement('span');tag.className='field-tag';label.append(tag);}tag.textContent=required?'*':'Необязательно';tag.classList.toggle('required-tag',required);}
  }
  for(const select of $$('.category-fields select',form))select.dataset.fieldStatus=select.value?'filled':select.required?'required':'optional';
}
function openModal(title, subtitle, body, footer, onSubmit) {
  const legend=onSubmit&&body.includes('class="field')?'<div class="field-legend"><span><i class="legend-required"></i> Обязательное</span><span><i class="legend-filled"></i> Заполнено</span><span><i class="legend-optional"></i> Необязательное</span></div>':'';
  $('#modal-content').innerHTML=`<form id="dialog-form"><div class="modal-title"><div><h2>${esc(title)}</h2>${subtitle?`<p>${esc(subtitle)}</p>`:''}</div><button type="button" class="modal-close" aria-label="Закрыть">×</button></div><div class="modal-body">${legend}${body}<div class="error" id="form-error"></div></div><div class="modal-footer">${footer}</div></form>`;
  if(!modal.open)modal.showModal();
  $('.modal-close',modal).onclick=closeModal;
  const cancel=$('[data-close]',modal); if(cancel)cancel.onclick=closeModal;
  if(onSubmit){$('#dialog-form').addEventListener('input',refreshFieldStates);$('#dialog-form').addEventListener('change',refreshFieldStates);refreshFieldStates();}
  $('#dialog-form').onsubmit=async e=>{
    e.preventDefault(); if(!onSubmit) return;
    errorText(''); const submit=$('button[type="submit"]',modal); if(submit)submit.disabled=true;
    try { await onSubmit(e); } catch(err){errorText(err.message);} finally {if(submit && modal.open)submit.disabled=false;}
  };
}
const footer = text => `<button type="button" class="btn" data-close>Отмена</button><button type="submit" class="btn primary">${esc(text)}</button>`;
const input = (name,label,value='',placeholder='',opts='') => `<div class="field"><label for="f-${name}">${esc(label)}</label><input id="f-${name}" name="${name}" value="${esc(value)}" placeholder="${esc(placeholder)}" ${opts}></div>`;
const textarea = (name,label,value='',placeholder='') => `<div class="field full"><label for="f-${name}">${esc(label)}</label><textarea id="f-${name}" name="${name}" placeholder="${esc(placeholder)}">${esc(value)}</textarea></div>`;
function dataFrom(form){return Object.fromEntries(new FormData(form));}
function selectionPath(projectId, folderId) {
  const names=[]; let current=folderBy(folderId), visited=new Set();
  while(current && !visited.has(current.id)){visited.add(current.id);names.unshift(current);current=folderBy(current.parent_id);}
  return [projectBy(projectId),...names].filter(Boolean);
}
function projectGroupPath(groupId){const path=[];let g=projectGroupBy(groupId);const seen=new Set();while(g&&!seen.has(g.id)){seen.add(g.id);path.unshift(g);g=projectGroupBy(g.parent_id);}return path;}
function groupOptions(selected=null,excluded=new Set()){return `<option value="">Все проекты (корень)</option>${(state.project_groups||[]).filter(g=>!excluded.has(g.id)).map(g=>`<option value="${g.id}" ${g.id===Number(selected)?'selected':''}>${esc(projectGroupPath(g.id).map(x=>x.name).join(' / '))}</option>`).join('')}`;}
function groupDescendants(id){return new Set((state.project_groups||[]).filter(g=>projectGroupPath(g.id).some(p=>p.id===id)).map(g=>g.id));}
function crumbs(projectId,folderId,itemName='') {
  let html=`<div class="breadcrumb">${button('Все проекты','home','')}<span>›</span>`;
  for(const g of projectGroupPath(projectBy(projectId)?.group_id))html+=`${button(esc(g.name),'project-group','',g.id)}<span>›</span>`;
  const path=selectionPath(projectId,folderId);
  path.forEach((p,i)=>{const last=i===path.length-1&&!itemName;html+=last?`<span>${esc(p.name)}</span>`:`${button(esc(p.name),i===0?'project':'folder','',p.id)}<span>›</span>`;});
  if(itemName)html+=`<span>${esc(itemName)}</span>`;
  return html+'</div>';
}
function children(projectId,parentId) {return state.folders.filter(f=>f.project_id===projectId&&(f.parent_id||null)===(parentId||null));}
function renderTree() {
  const activeProject=view.projectId||itemBy(view.id)?.project_id;
  const activeFolder=view.folderId||itemBy(view.id)?.folder_id;
  const path=new Set(selectionPath(activeProject,activeFolder).map(p=>p.id));
  $('#all-projects').classList.toggle('active',view.type==='home');
  function branch(projectId,parentId,depth) {
    return children(projectId,parentId).map(f=>{
      const active=activeFolder===f.id; const isOpen=path.has(f.id);
      return `<button class="tree-row ${active?'active':''}" data-act="folder" data-id="${f.id}" style="padding-left:${10+depth*14}px"><span class="chevron">${isOpen?'▾':children(projectId,f.id).length?'›':''}</span>${folderIcon}<span>${esc(f.name)}</span></button>${isOpen?branch(projectId,f.id,depth+1):''}`;
    }).join('');
  }
  function groupTree(groupId,depth){const groups=(state.project_groups||[]).filter(g=>(g.parent_id||null)===(groupId||null));const projects=state.projects.filter(p=>(p.group_id||null)===(groupId||null));return groups.map(g=>`<button class="tree-row ${view.type==='group'&&view.groupId===g.id?'active':''}" data-act="project-group" data-id="${g.id}" style="padding-left:${10+depth*12}px"><span class="chevron">▾</span>${folderIcon}<span>${esc(g.name)}</span></button>${groupTree(g.id,depth+1)}`).join('')+projects.map(p=>`<button class="tree-row ${view.type==='browse'&&activeProject===p.id&&!view.folderId?'active':''}" data-act="project" data-id="${p.id}" style="padding-left:${10+depth*12}px"><span class="chevron">${activeProject===p.id?'▾':'›'}</span>${folderIcon}<span>${esc(p.name)}</span></button>${activeProject===p.id?branch(p.id,null,depth+1):''}`).join('');}
  $('#tree').innerHTML=groupTree(null,0)||'<p class="inline-help" style="padding:0 10px">Создайте первый проект.</p>';
  $('#count-categories').textContent=count(state.category_count);
}
function fileBadges(i){return i.formats?i.formats.split(',').sort().map(badge).join(''):'<span class="muted">—</span>';}
function empty(title,description,actions=''){return `<div class="empty"><div class="empty-symbol">▤</div><h3>${esc(title)}</h3><p>${esc(description)}</p>${actions}</div>`;}
function home(groupId=null) {
  const group=projectGroupBy(groupId),groups=(state.project_groups||[]).filter(g=>(g.parent_id||null)===(groupId||null)),projects=state.projects.filter(p=>(p.group_id||null)===(groupId||null));
  const totalVersions=state.items.reduce((n,i)=>n+i.version_count,0)+(state.attachments||[]).length;
  const path=projectGroupPath(groupId);const crumb=group?`<div class="breadcrumb">${button('Все проекты','home','')}<span>›</span>${path.map((g,i)=>i===path.length-1?`<span>${esc(g.name)}</span>`:`${button(esc(g.name),'project-group','',g.id)}<span>›</span>`).join('')}</div>`:'<div class="breadcrumb"><span>Рабочее пространство</span></div>';
  const cards=groups.map(g=>`<article class="project-card project-card-shell group-card"><div class="bulk-card-select">${bulkCheckbox('project-groups',g.id,g.name)}</div><button class="project-card-main" data-act="project-group" data-id="${g.id}"><span class="project-symbol">${folderIcon}</span><strong>${esc(g.name)}</strong><small>Папка проектов · Открыть ›</small></button>${objectActions('project-groups',g.id)}</article>`).join('')+projects.map(p=>`<article class="project-card project-card-shell"><div class="bulk-card-select">${bulkCheckbox('projects',p.id,p.name)}</div><button class="project-card-main" data-act="project" data-id="${p.id}"><span class="project-symbol">▦</span><strong>${esc(p.name)}</strong><p>${esc(p.description||'')}</p><small><span>${count(state.items.filter(i=>i.project_id===p.id).length)} изд.</span><span>Открыть ›</span></small></button>${objectActions('projects',p.id)}</article>`).join('');
  $('#main').innerHTML=`${crumb}<div class="page-head"><div><div class="eyebrow">${group?'Папка проектов':'Архив КД'}</div><h1>${esc(group?.name||'Проекты')}</h1><p>${group?'Проекты и вложенные папки.':'Общий каталог изделий, чертежей и 3D-моделей.'}</p></div><div class="actions">${group?button('Переименовать','edit-project-group','btn',group.id)+objectActions('project-groups',group.id,true):''}${button(plus+' Папка проектов','new-project-group')}${button(plus+' Создать проект','new-project','btn primary')}</div></div>${!group?`<div class="stats"><div class="stat"><small>Проекты</small><b>${count(state.projects.length)}</b></div><div class="stat"><small>Изделия</small><b>${count(state.items.length)}</b></div><div class="stat"><small>Файлы и версии</small><b>${count(totalVersions)}</b></div></div>`:''}<h2 class="section-title">${group?'Содержимое':'Все проекты'}</h2>${cards?`<div data-select-scope><div class="bulk-master">${bulkAll()} Выделить всё</div><div class="card-grid">${cards}</div></div>`:`<div class="panel">${empty('Здесь пока пусто','Добавьте проект или папку проектов.',button(plus+' Создать проект','new-project','btn primary'))}</div>`}`;
}
function attachmentActions(a){const preview=['pdf','stl'].includes(a.extension)?`<button class="btn small preview-button" data-act="preview-attachment" data-id="${a.id}">Открыть</button>`:'';return `<div class="version-actions">${preview}<a class="btn small" href="/api/attachment-download/${a.id}" download>↓ Скачать</a>${objectActions('attachments',a.id)}</div>`;}
function attachmentsPanel(items,allowUpload=true){return `<div class="panel attachments-panel"><div class="panel-heading"><b>Дополнительные файлы · ${items.length}</b>${allowUpload?button(plus+' Загрузить файл','new-attachment','btn small'):''}</div>${items.length?`<div class="tablewrap"><table data-select-scope><thead><tr><th class="select-cell">${bulkAll()}</th><th>Файл</th><th>Автор</th><th>Описание</th>${!allowUpload?'<th>Расположение</th>':''}<th>Действия</th></tr></thead><tbody>${items.map(a=>`<tr><td class="select-cell">${bulkCheckbox('attachments',a.id,a.filename)}</td><td class="name-cell"><span class="row-name">${badge(a.extension)}<span>${esc(a.filename)}</span></span><span class="subtle-label">${sizeText(a.size)} · ${dateText(a.uploaded_at)}</span></td><td>${esc(a.author||'—')}</td><td style="white-space:normal;min-width:120px">${esc(a.description||'—')}</td>${!allowUpload?`<td>${esc(pathName(a.project_id,a.folder_id))}</td>`:''}<td>${attachmentActions(a)}</td></tr>`).join('')}</tbody></table></div>`:empty('Дополнительных файлов нет','Загрузите файл, который не относится к конструкторской документации.')}</div>`;}
function itemTable(items,folders=[],includeProject=false){
  const filtered=items.filter(i=>!formatFilter||(i.formats||'').split(',').includes(formatFilter));
  const folderRows=formatFilter?'':folders.map(f=>`<tr class="click-row" data-act="folder" data-id="${f.id}"><td class="select-cell">${bulkCheckbox('folders',f.id,f.name)}</td><td class="name-cell"><span class="row-name">${folderIcon}<button class="row-link">${esc(f.name)}</button></span><span class="row-sub">Папка</span></td><td>—</td><td>${badge('folder')}</td><td>—</td>${includeProject?'<td>—</td>':''}<td class="muted">${children(f.project_id,f.id).length} папок</td><td>${objectActions('folders',f.id)}</td></tr>`).join('');
  const itemRows=filtered.map(i=>`<tr class="click-row" data-act="item" data-id="${i.id}"><td class="select-cell">${bulkCheckbox('items',i.id,i.name)}</td><td class="name-cell"><span class="row-name">${folderIcon}<button class="row-link">${esc(i.name)}</button></span><span class="row-sub">${esc(kinds[i.kind])}</span></td><td class="code">${esc(i.designation)}</td><td>${fileBadges(i)}</td><td>${esc(i.material||'—')}</td>${includeProject?`<td>${esc(i.project_name)}</td>`:''}<td>${count(i.version_count)}</td><td>${objectActions('items',i.id)}</td></tr>`).join('');
  if(!folderRows&&!itemRows)return empty('Папка пуста','Добавьте папку или зарегистрируйте изделие.');
  return `<div class="tablewrap"><table data-select-scope><thead><tr><th class="select-cell">${bulkAll()}</th><th>Название</th><th>Децимальный номер</th><th>Форматы</th><th>Материал</th>${includeProject?'<th>Проект</th>':''}<th>Файлы</th><th>Действия</th></tr></thead><tbody>${folderRows}${itemRows}</tbody></table></div>`;
}
function filterBox(){const formats=[...new Set(['pdf','stl',...state.items.flatMap(i=>String(i.formats||'').split(',').filter(Boolean)),...(state.attachments||[]).map(a=>a.extension)])];return `<div class="filters"><label for="format-filter" class="muted" style="font-size:12px">Формат</label><select id="format-filter"><option value="" ${!formatFilter?'selected':''}>Все</option>${formats.map(ext=>`<option value="${esc(ext)}" ${formatFilter===ext?'selected':''}>${esc(fileLabel(ext))}${fileLabel(ext)!==ext.toUpperCase()?` (.${esc(ext)})`:''}</option>`).join('')}</select></div>`;}
function browse(projectId,folderId){
  const p=projectBy(projectId), f=folderBy(folderId);
  if(!p){navigate({type:'home'});return;}
  const items=state.items.filter(i=>i.project_id===p.id&&(i.folder_id||null)===(folderId||null));
  let dirs=children(p.id,folderId);
  const query=browseQuery.trim().toLocaleLowerCase('ru');
  const inside = f => !folderId || f===folderId || selectionPath(p.id,f).some(x=>x===folderBy(folderId));
  let shownItems=items;
  let attachments=(state.attachments||[]).filter(a=>a.project_id===p.id&&(a.folder_id||null)===(folderId||null));
  if(query)attachments=(state.attachments||[]).filter(a=>a.project_id===p.id&&inside(a.folder_id)&&[a.filename,a.author,a.description].some(v=>String(v||'').toLocaleLowerCase('ru').includes(query)));
  if(formatFilter)attachments=attachments.filter(a=>a.extension===formatFilter);
  if(query){dirs=state.folders.filter(f=>f.project_id===p.id&&inside(f.parent_id)&&f.name.toLocaleLowerCase('ru').includes(query));shownItems=state.items.filter(i=>i.project_id===p.id&&inside(i.folder_id)&&[i.name,i.designation,i.material,i.mark,i.description].some(v=>String(v||'').toLocaleLowerCase('ru').includes(query)));}
  $('#main').innerHTML=`${crumbs(p.id,folderId)}<div class="page-head"><div><div class="eyebrow">${f?'Папка':'Проект'}</div><h1>${esc(f?.name||p.name)}</h1>${!f&&p.description?`<p>${esc(p.description)}</p>`:''}</div><div class="actions">${button('Изменить',f?'edit-folder':'edit-project','btn',f?.id||p.id)}${objectActions(f?'folders':'projects',f?.id||p.id,true)}${button(plus+' Папка','new-folder')}${button(plus+' Изделие','new-item','btn primary')}${button(plus+' Файл','new-attachment')}</div></div><div class="panel"><div class="panel-heading"><b>Содержимое · ${dirs.length+shownItems.length}</b><div class="filters"><input id="browse-search" type="search" placeholder="Поиск в проекте или папке" value="${esc(browseQuery)}">${filterBox()}</div></div><div id="browse-results">${itemTable(shownItems,dirs)}</div></div>${attachmentsPanel(attachments)}`;
  $('#format-filter').onchange=e=>{formatFilter=e.target.value;browse(projectId,folderId);};
  $('#browse-search').oninput=e=>{const cursor=e.target.selectionStart;browseQuery=e.target.value;browse(projectId,folderId);const field=$('#browse-search');field.focus();try{field.setSelectionRange(cursor,cursor);}catch{}};
}
function sizeText(n){return n<1024?`${n} Б`:n<1024*1024?`${(n/1024).toFixed(1)} КБ`:`${(n/1024/1024).toFixed(1)} МБ`;}
function dateText(s){return s&&/^\d{4}-\d{2}-\d{2}/.test(s)?s.slice(0,10).split('-').reverse().join('.'):s||'—';}
async function detail(id){
  const data=await api('/api/items/'+id); if(view.type!=='item'||view.id!==id)return;
  const {item:i,versions}=data;
  const grouping={}; for(const v of versions)(grouping[v.doc_kind+'_'+v.extension]??=[]).push(v);
  const groups=Object.values(grouping).map(entries=>{const first=entries[0];return `<section class="file-group"><div class="file-group-head"><b>${badge(first.extension)} ${esc(docs[first.doc_kind]?.[1]||first.doc_kind)} <span class="muted">· ${entries.length} верс.</span></b><div class="document-actions">${button('Переименовать','rename-document','btn small',first.id)}${button('Авто','current-auto','btn small',first.id)}${button(plus+' Новая версия','upload-kind','btn small',first.doc_kind+':'+first.extension)}</div></div><div class="tablewrap"><table class="file-list" data-select-scope><thead><tr><th class="select-cell">${bulkAll()}</th><th>Текущая</th><th>Версия</th><th>Имя файла</th><th>Дата КД</th><th>Описание изменений</th><th>Автор</th><th>Действия</th></tr></thead><tbody>${entries.map(v=>`<tr><td class="select-cell">${bulkCheckbox('files',v.id,v.filename,i.id)}</td><td class="current-cell"><label class="version-current"><input type="checkbox" data-current-file="${v.id}" ${v.current?'checked':''} aria-label="Текущая версия ${v.version}"><span></span></label></td><td><span class="version-num">v${String(v.version).padStart(2,'0')}</span><div class="subtle-label"><span class="${v.current?'status-latest':'status-old'}">${v.current?'Текущая':v.latest?'Последняя':'Архив'}</span></div></td><td><span class="code">${esc(v.filename)}</span><div class="subtle-label" title="${esc(v.original_name)}">${esc(v.original_name)} · ${sizeText(v.size)}</div></td><td>${dateText(v.document_date)}</td><td>${esc(v.changes||'Первичная загрузка')}</td><td>${esc(v.author||'—')}<div class="subtle-label">${dateText(v.uploaded_at)}</div></td><td>${versionActions(v)}</td></tr>`).join('')}</tbody></table></div></section>`;}).join('');
  $('#main').innerHTML=`${crumbs(i.project_id,i.folder_id,i.name)}<div class="page-head"><div><div class="eyebrow">${esc(kinds[i.kind])}</div><h1>${esc(i.name)}</h1><p class="code" style="font-size:15px;color:#2456b8">${esc(i.designation)}</p></div><div class="actions">${button('Копировать код','copy-code')}${button('Изменить','edit-item')}${objectActions('items',i.id,true)}${button(plus+' Добавить файл','upload','btn primary')}</div></div><div class="panel detail-card"><div><small>Код ЕСКД</small><b>${esc(i.category)}</b><p>${esc(i.category_name||'')}</p></div><div><small>Материал</small><b>${esc(i.material||'Не указан')}</b></div><div><small>Исполнение</small><b>${esc(i.execution||'Без исполнения')}</b></div>${i.mark?`<div><small>Тип изделия</small><b>${esc(i.mark)}</b></div>`:''}${i.description?`<div class="wide"><small>Описание</small><p>${esc(i.description)}</p></div>`:''}</div><div class="panel"><div class="panel-heading"><b>Документация и версии</b><span class="muted" style="font-size:12px">${versions.length} файлов</span></div>${groups||empty('Файлов ещё нет','Загрузите PDF-чертёж или STL-модель. Имя будет сформировано по обозначению изделия.',button(plus+' Добавить файл','upload','btn primary'))}</div>`;
}
async function renderSearch(text,sequence){
  try{const items=await api('/api/search?q='+encodeURIComponent(text));if(sequence!==searchSequence||view.type!=='search')return;const query=text.toLocaleLowerCase('ru');const attachments=(state.attachments||[]).filter(a=>(!formatFilter||a.extension===formatFilter)&&[a.filename,a.author,a.description,a.original_name].some(v=>String(v||'').toLocaleLowerCase('ru').includes(query)));$('#main').innerHTML=`<div class="breadcrumb">${button('Все проекты','home','')}<span>›</span><span>Поиск</span></div><div class="page-head"><div><div class="eyebrow">Результаты поиска</div><h1>«${esc(text)}»</h1><p>Изделий: ${count(items.length)} · Дополнительных файлов: ${count(attachments.length)}</p></div></div><div class="panel"><div class="panel-heading"><b>По всему каталогу</b>${filterBox()}</div>${items.length?itemTable(items,[],true):empty('Изделия не найдены','Попробуйте другой код или наименование.')}</div>${attachments.length?attachmentsPanel(attachments,false):''}`;$('#format-filter').onchange=e=>{formatFilter=e.target.value;renderSearch(text,sequence);};}catch(e){notify(e.message);}
}
function render(){renderTree();if(view.type==='home'||view.type==='group')home(view.groupId||null);else if(view.type==='browse')browse(view.projectId,view.folderId);else if(view.type==='item')detail(view.id).catch(e=>{notify(e.message);navigate({type:'home'});});else if(view.type==='search')renderSearch(view.text,searchSequence);}
function navigate(next){view=next;formatFilter='';browseQuery='';if(next.type!=='search'){searchSequence++;$('#global-search').value='';}render();}
async function refresh(){state=await api('/api/state');pruneSelection();render();syncSelection();}
async function complete(message,destination){closeModal();if(destination){view=destination;formatFilter='';browseQuery='';searchSequence++;$('#global-search').value='';}await refresh();notify(message);}

const actionMenu=document.createElement('div');actionMenu.className='object-menu';actionMenu.setAttribute('role','menu');actionMenu.hidden=true;document.body.appendChild(actionMenu);
let menuAnchor=null;
function closeActionMenu(){actionMenu.hidden=true;if(menuAnchor)menuAnchor.setAttribute('aria-expanded','false');menuAnchor=null;}
function openActionMenu(anchor){
  if(menuAnchor===anchor&&!actionMenu.hidden){closeActionMenu();return;}
  closeActionMenu();menuAnchor=anchor;anchor.setAttribute('aria-expanded','true');
  const {type,id}=anchor.dataset;
  actionMenu.innerHTML=`${type==='attachments'?`<button type="button" role="menuitem" data-act="rename-attachment" data-id="${esc(id)}"><span aria-hidden="true">✎</span> Переименовать</button>`:''}<button type="button" role="menuitem" data-act="move-object" data-type="${esc(type)}" data-id="${esc(id)}"><span aria-hidden="true">↗</span> Переместить</button><button type="button" role="menuitem" class="menu-danger" data-act="delete-object" data-type="${esc(type)}" data-id="${esc(id)}"><span aria-hidden="true">×</span> Удалить</button>`;
  actionMenu.hidden=false;const rect=anchor.getBoundingClientRect();const width=actionMenu.offsetWidth,height=actionMenu.offsetHeight;
  actionMenu.style.left=`${Math.max(8,Math.min(innerWidth-width-8,rect.right-width))}px`;
  actionMenu.style.top=`${rect.bottom+height+6<innerHeight?rect.bottom+5:Math.max(8,rect.top-height-5)}px`;
}
document.addEventListener('pointerdown',e=>{if(!actionMenu.hidden&&!actionMenu.contains(e.target)&&!menuAnchor?.contains(e.target))closeActionMenu();});
window.addEventListener('resize',closeActionMenu);
document.addEventListener('scroll',closeActionMenu,true);
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeActionMenu();});

function folderDescendants(id){const result=new Set([id]);let changed=true;while(changed){changed=false;for(const f of state.folders)if(result.has(f.parent_id)&&!result.has(f.id)){result.add(f.id);changed=true;}}return result;}
function pathName(projectId,folderId){return selectionPath(projectId,folderId).map(p=>p.name).join(' / ');}
function targetFolderOptions(projectId,excluded){const folders=state.folders.filter(f=>f.project_id===Number(projectId)&&!excluded.has(f.id));return `<option value="">Корень проекта</option>${folders.map(f=>`<option value="${f.id}">${esc(selectionPath(projectId,f.id).slice(1).map(x=>x.name).join(' / '))}</option>`).join('')}`;}
async function moveDialog(type,id){
  if(type==='project-groups'){const group=projectGroupBy(id);if(!group)throw new Error('Папка проектов не найдена.');openModal('Переместить папку проектов',group.name,`<div class="move-origin"><small>ТЕКУЩЕЕ РАСПОЛОЖЕНИЕ</small><b>${esc(projectGroupPath(group.parent_id).map(g=>g.name).join(' / ')||'Все проекты (корень)')}</b></div><div class="field full"><label for="move-group">Папка проектов назначения</label><select id="move-group" name="parent_id">${groupOptions(group.parent_id,groupDescendants(id))}</select><small>Вложенные папки, проекты и вся документация будут перемещены вместе с папкой.</small></div>`,footer('Переместить'),async e=>{const r=await api('/api/project-groups/'+id+'/move','POST',dataFrom(e.target));await complete('Папка проектов перемещена',{type:'group',groupId:r.id});});return;}
  if(type==='projects'){const p=projectBy(id);if(!p)throw new Error('Проект не найден.');openModal('Переместить проект',p.name,`<div class="field full"><label for="move-group">Папка проектов назначения</label><select id="move-group" name="group_id">${groupOptions(p.group_id)}</select><small>Проект со всем содержимым будет перемещён в выбранную папку проектов.</small></div>`,footer('Переместить'),async e=>{const r=await api('/api/projects/'+id+'/move','POST',dataFrom(e.target));await complete('Проект перемещён',r.group_id?{type:'group',groupId:r.group_id}:{type:'home'});});return;}
  let object,sourceItem;
  if(type==='files'){
    const data=await api('/api/items/'+view.id);sourceItem=data.item;object=data.versions.find(v=>v.id===id);
  }else if(type==='items')object=itemBy(id);else if(type==='attachments')object=attachmentBy(id);else object=folderBy(id);
  if(!object)throw new Error('Объект не найден. Обновите список.');
  const sourceProject=sourceItem?.project_id||object.project_id;
  const sourceFolder=type==='folders'?object.parent_id:sourceItem?.folder_id??object.folder_id;
  const excluded=type==='folders'?folderDescendants(id):new Set();
  const heading=type==='files'||type==='attachments'?object.filename:object.name;
  const targetControl=type==='files'?'<div class="field full"><label for="move-item">Изделие назначения</label><select id="move-item" name="item_id" required></select><small>Файл получит имя и следующий номер версии выбранного изделия. Содержимое и сведения о файле сохранятся.</small></div>':'<div class="field full"><label for="move-folder">Папка назначения</label><select id="move-folder" name="folder_id"></select><small>Выберите корень проекта или вложенную папку.</small></div>';
  openModal('Переместить '+objectKinds[type],heading,`<div class="move-origin"><small>ТЕКУЩЕЕ РАСПОЛОЖЕНИЕ</small><b>${esc(pathName(sourceProject,sourceFolder))}${sourceItem?' / '+esc(sourceItem.name):''}</b></div><div class="form-grid"><div class="field full"><label for="move-project">Проект назначения</label><select id="move-project" name="project_id" required>${state.projects.map(p=>`<option value="${p.id}" ${p.id===sourceProject?'selected':''}>${esc(p.name)}</option>`).join('')}</select></div>${targetControl}</div>${type==='folders'?'<p class="inline-help">Будут перемещены все вложенные папки, изделия, файлы и версии.</p>':type==='items'?'<p class="inline-help">Обозначение изделия, файлы и история версий сохранятся.</p>':''}<div class="move-destination" id="move-preview"></div>`,footer('Переместить'),async e=>{
    const data=dataFrom(e.target);const r=await api(`/api/${type}/${id}/move`,'POST',data);
    const destination=type==='folders'?{type:'browse',projectId:r.project_id,folderId:r.id}:type==='attachments'?{type:'browse',projectId:r.project_id,folderId:r.folder_id}:type==='items'?{type:'item',id:r.id,projectId:r.project_id,folderId:r.folder_id}:{type:'item',id:r.item_id,projectId:r.project_id,folderId:r.folder_id};
    await complete(type==='files'||type==='attachments'?'Файл перемещён: '+r.filename:type==='items'?'Изделие перемещено':'Папка перемещена',destination);
  });
  const projectControl=$('#move-project'),target=$('#move-item')||$('#move-folder'),preview=$('#move-preview');
  function showDestination(){
    if(type==='files'){
      const item=itemBy(target.value);preview.textContent=item?'Назначение: '+item.designation+' · '+item.name:'Выберите изделие назначения.';
    }else preview.textContent='Назначение: '+pathName(Number(projectControl.value),Number(target.value)||null);
    refreshFieldStates();
  }
  function loadTargets(initial=false){
    const projectId=Number(projectControl.value);
    if(type==='files'){
      const items=state.items.filter(i=>i.project_id===projectId&&i.id!==sourceItem.id);
      target.innerHTML=`<option value="">${items.length?'Выберите изделие':'В проекте нет других изделий'}</option>${items.map(i=>`<option value="${i.id}">${esc((i.folder_id?pathName(projectId,i.folder_id).split(' / ').slice(1).join(' / ')+' / ':'')+i.name+' · '+i.designation)}</option>`).join('')}`;
    }else{
      target.innerHTML=targetFolderOptions(projectId,excluded);
      if(initial&&projectId===sourceProject&&!excluded.has(sourceFolder))target.value=sourceFolder||'';
    }
    showDestination();
  }
  projectControl.onchange=()=>loadTargets();target.onchange=showDestination;loadTargets(true);
}

async function batchImpact(){
  const selection=[...selectedObjects.values()].map(({type,id})=>({type,id}));
  return {selection,summary:await api('/api/batch/impact','POST',{selection})};
}
function batchOverlap(summary){
  return summary.selected>summary.root_count?'<p class="inline-help">Выбранные вложенные объекты будут обработаны вместе с родительскими папками или изделиями.</p>':'';
}
async function batchDeleteDialog(){
  const {selection,summary}=await batchImpact();
  const grid=[['Проекты',summary.projects],['Папки',summary.folders],['Изделия',summary.items],['Файлы и версии',summary.files]].map(([label,n])=>`<div><b>${count(n)}</b><span>${label}</span></div>`).join('');
  openModal('Удалить выбранное?', '',`<div class="delete-warning"><div class="delete-symbol">!</div><div><h3>Выбрано объектов: ${count(summary.selected)}</h3><p>Всего будет удалено: <b>${count(summary.total)}</b> с учётом вложенного содержимого.</p><div class="delete-impact-grid">${grid}</div><p class="delete-quantities">Папок проектов: ${count(summary.project_groups)} · Папок внутри проектов: ${count(summary.project_folders)}</p>${batchOverlap(summary)}<p><strong>Это действие нельзя отменить.</strong></p></div></div>`,`<button type="button" class="btn" data-close autofocus>Отмена</button><button type="submit" class="btn danger">Удалить ${count(summary.total)} объектов</button>`,async()=>{
    await api('/api/batch/delete','POST',{selection,token:summary.token,confirm:true});
    const b=summary.blocked;
    const destination=b['project-groups'].includes(view.groupId)||b.projects.includes(view.projectId)||b.folders.includes(view.folderId)||b.items.includes(view.id)?{type:'home'}:null;
    clearSelection();await complete('Удалено объектов: '+count(summary.total),destination);
  });
}
async function batchMoveDialog(){
  const {selection,summary}=await batchImpact();
  const has=t=>summary.destinations.includes(t);
  const projects=state.projects.filter(p=>!summary.blocked.projects.includes(p.id));
  const options=projects.map(p=>`<option value="${p.id}" ${p.id===view.projectId?'selected':''}>${esc([...projectGroupPath(p.group_id).map(g=>g.name),p.name].join(' / '))}</option>`).join('');
  const projectControl=id=>`<div class="field full"><label for="${id}">Проект назначения</label><select required id="${id}"><option value="">Выберите проект</option>${options}</select></div>`;
  const group=has('group')?`<section class="bulk-target"><h3>Проекты и папки проектов</h3><div class="field full"><label for="batch-group">Папка проектов назначения</label><select id="batch-group">${groupOptions(null,new Set(summary.blocked['project-groups']))}</select></div></section>`:'';
  const folder=has('folder')?`<section class="bulk-target"><h3>Папки, изделия и дополнительные файлы</h3>${projectControl('batch-project')}<div class="field full"><label for="batch-folder">Папка назначения</label><select id="batch-folder"></select></div></section>`:'';
  const item=has('item')?`<section class="bulk-target"><h3>Файлы конструкторской документации</h3>${projectControl('batch-file-project')}<div class="field full"><label for="batch-item">Изделие назначения</label><select required id="batch-item"></select><small>Файлы получат имя и следующие номера версий изделия назначения.</small></div></section>`:'';
  openModal('Переместить выбранное',`Выбрано объектов: ${count(summary.selected)}`,`${batchOverlap(summary)}${group}${folder}${item}`,footer('Переместить'),async()=>{
    const targets={};
    if(has('group'))targets.group={group_id:$('#batch-group').value};
    if(has('folder'))targets.folder={project_id:$('#batch-project').value,folder_id:$('#batch-folder').value};
    if(has('item'))targets.item={item_id:$('#batch-item').value};
    const r=await api('/api/batch/move','POST',{selection,token:summary.token,targets});
    clearSelection();await complete(`Перемещено: ${r.moved}${r.skipped?' · Уже в месте назначения: '+r.skipped:''}`,{type:'home'});
  });
  if(has('folder')){
    const project=$('#batch-project'),target=$('#batch-folder');
    const load=()=>{target.innerHTML=targetFolderOptions(project.value,new Set(summary.blocked.folders));refreshFieldStates();};
    project.onchange=load;load();
  }
  if(has('item')){
    const project=$('#batch-file-project'),target=$('#batch-item');
    const load=()=>{
      const items=state.items.filter(i=>i.project_id===Number(project.value)&&!summary.blocked.items.includes(i.id));
      target.innerHTML='<option value="">Выберите изделие</option>'+items.map(i=>`<option value="${i.id}">${esc(pathName(i.project_id,i.folder_id)+' / '+i.name+' · '+i.designation)}</option>`).join('');
      refreshFieldStates();
    };
    project.onchange=load;load();
  }
}
async function deleteDialog(type,id){
  const impact=await api(`/api/delete-impact/${type}/${id}`);
  const group=type==='project-groups'?projectGroupBy(id):null;
  const folder=type==='folders'?folderBy(id):null,item=type==='items'?itemBy(id):null,project=type==='projects'?projectBy(id):null;
  const quantities=[impact.folders?`Папок: ${impact.folders}`:'',impact.items?`Изделий: ${impact.items}`:'',impact.files?`Файлов и версий: ${impact.files}`:''].filter(Boolean).join(' · ');
  const groupQuantities=group?`<div class="delete-impact-grid"><div><b>${count(impact.projects)}</b><span>Проекты</span></div><div><b>${count(impact.folders)}</b><span>Папки всего</span></div><div><b>${count(impact.items)}</b><span>Изделия</span></div><div><b>${count(impact.files)}</b><span>Файлы и версии</span></div></div><p class="delete-quantities">Папок проектов: ${count(impact.project_groups)} · Папок внутри проектов: ${count(impact.project_folders)}</p>`:'';
  openModal('Удалить '+objectKinds[type]+'?', '',`<div class="delete-warning"><div class="delete-symbol" aria-hidden="true">!</div><div><h3>${esc(impact.name)}</h3><p>${group?'Будет удалена папка проектов вместе со всеми вложенными папками и проектами.':type==='projects'?'Будет удалён проект со всеми папками, изделиями и файлами.':type==='folders'?'Будет удалена папка вместе со всем содержимым.':type==='items'?'Будет удалена карточка изделия и вся её документация.':type==='attachments'?'Будет удалён дополнительный файл.':'Будет удалён выбранный файл из истории версий.'}</p>${group?groupQuantities:`<p class="delete-quantities">${esc(type==='projects'?`Папок: ${impact.folders} · Изделий: ${impact.items} · Файлов и версий: ${impact.files}`:quantities)}</p>`}<p><strong>Это действие нельзя отменить.</strong></p></div></div>`,`<button type="button" class="btn" data-close autofocus>Отмена</button><button type="submit" class="btn danger">Удалить</button>`,async()=>{
    const expected={folders:impact.folders,items:impact.items,files:impact.files};if(group)Object.assign(expected,{projects:impact.projects,project_groups:impact.project_groups,project_folders:impact.project_folders});
    await api(`/api/${type}/${id}`,'DELETE',{confirm:true,expected});selectedObjects.delete(selectionKey(type,id));
    let destination=null;
    if(group)destination=group.parent_id?{type:'group',groupId:group.parent_id}:{type:'home'};
    if(type==='projects')destination=project?.group_id?{type:'group',groupId:project.group_id}:{type:'home'};
    if(type==='items'&&view.type==='item'&&view.id===id)destination={type:'browse',projectId:item.project_id,folderId:item.folder_id};
    if(type==='folders'&&view.type==='browse'&&folderDescendants(id).has(view.folderId))destination={type:'browse',projectId:folder.project_id,folderId:folder.parent_id};
    await complete(group?'Папка проектов удалена':type==='projects'?'Проект удалён':type==='files'||type==='attachments'?'Файл удалён':type==='items'?'Изделие удалено':'Папка удалена',destination);
  });
}

function projectDialog(project){const groupId=view.groupId||null;openModal(project?'Изменить проект':'Новый проект','Название и описание будут видны в архиве.',`<div class="form-grid">${input('name','Название проекта',project?.name||'','Например, СПиН-26-К','required maxlength="140" style="width:100%"')}${textarea('description','Описание',project?.description||'','Краткое описание проекта')}</div>`,footer(project?'Сохранить':'Создать проект'),async e=>{const data=dataFrom(e.target);if(!project)data.group_id=groupId;const r=await api('/api/projects'+(project?'/'+project.id:''),project?'PATCH':'POST',data);await complete(project?'Проект изменён':'Проект создан',{type:'browse',projectId:r.id,folderId:null});});}
function projectGroupDialog(group){const parent=view.type==='group'?view.groupId:null;openModal(group?'Переименовать папку проектов':'Новая папка проектов','Папки проектов помогают объединять проекты в общие разделы.',`<div class="form-grid">${input('name','Название папки',group?.name||'','Например, Гидроакустика','required maxlength="140"')}</div>`,footer(group?'Сохранить':'Создать'),async e=>{const data=dataFrom(e.target);data.parent_id=parent;const r=await api('/api/project-groups'+(group?'/'+group.id:''),group?'PATCH':'POST',data);await complete('Папка проектов сохранена',{type:'group',groupId:r.id});});}
function attachmentDialog(item=null){const projectId=item?.project_id||view.projectId,folderId=item?.folder_id??view.folderId??null;openModal(item?'Переименовать файл':'Загрузить дополнительный файл','Обычный файл в папке проекта',`<div class="form-grid">${!item?'<div class="field full"><label for="f-extra-file">Файл</label><input id="f-extra-file" type="file" name="file" required></div>':''}${input('name','Имя файла',item?.filename||'','Например, фото испытания','required maxlength="200"')}${input('author','Автор / чей файл',item?.author||'','Фамилия и инициалы','maxlength="100"')}${textarea('description','Описание',item?.description||'','Комментарий к файлу')}</div>`,footer(item?'Сохранить':'Загрузить'),async e=>{let r;if(item)r=await api('/api/attachments/'+item.id+'/rename','POST',dataFrom(e.target));else{const data=new FormData(e.target);data.set('project_id',projectId);data.set('folder_id',folderId||'');r=await api('/api/attachments','POST',data);}await complete(item?'Файл переименован':'Файл загружен: '+r.filename,{type:'browse',projectId,folderId});});if(!item)$('#f-extra-file').onchange=()=>{const f=$('#f-extra-file').files[0];if(f&&!$('#f-name').value.trim())$('#f-name').value=f.name;refreshFieldStates();};}
function nameWarning(onContinue){openModal('Изменение имени файла','',`<div class="delete-warning"><div class="delete-symbol">!</div><div><h3>Вы собираетесь изменить имя вопреки правилам каталога.</h3><p>Новое имя будет применено ко всем версиям этого документа. Номер версии и расширение добавляются автоматически.</p></div></div>`,`<button type="button" class="btn primary" data-close autofocus>Отмена</button><button type="submit" class="btn">Продолжить</button>`,async()=>onContinue());}
async function renameFileDialog(id){const {versions}=await api('/api/items/'+view.id),v=versions.find(x=>x.id===id);if(!v)throw new Error('Файл не найден.');nameWarning(()=>{const base=v.custom_base||v.filename.replace(/_v\d+\.[^.]+$/i,'');openModal('Переименовать файл',v.filename,`<div class="form-grid">${input('custom_base','Новое имя (без расширения и версии)',base,'Имя файла','required maxlength="200"')}<div class="field full"><small>Все версии получат это имя с собственным номером и расширением .${esc(v.extension)}.</small></div></div><button type="button" class="btn small" id="restore-name">Вернуть имя по каталогу</button>`,footer('Сохранить'),async e=>{await api('/api/files/'+id+'/rename','POST',{custom_base:dataFrom(e.target).custom_base,confirm:true});await complete('Все версии переименованы');});$('#restore-name').onclick=async()=>{try{await api('/api/files/'+id+'/rename','POST',{custom_base:'',confirm:true});await complete('Имя по каталогу восстановлено');}catch(e){errorText(e.message);}};});}
function folderDialog(folder){const projectId=folder?.project_id||view.projectId;const parent=folder?.parent_id||view.folderId||null;openModal(folder?'Переименовать папку':'Новая папка',`Проект: ${projectBy(projectId)?.name||''}`,`<div class="form-grid">${input('name','Название папки',folder?.name||'','Например, Корпусные детали','required maxlength="140"')}</div>`,footer(folder?'Сохранить':'Создать папку'),async e=>{const d=dataFrom(e.target);d.project_id=projectId;d.folder_id=parent;const r=await api('/api/folders'+(folder?'/'+folder.id:''),folder?'PATCH':'POST',d);await complete(folder?'Папка изменена':'Папка создана',{type:'browse',projectId,folderId:r.id});});}

function pickerHTML(required=false){return `<div class="category-picker" data-required="${required}" data-selected="false"><div class="category-search"><input id="cat-search" type="search" placeholder="Поиск по коду или описанию"><button type="button" id="cat-find" class="btn small">Найти</button></div><div id="cat-results" hidden class="category-results"></div><div id="cat-selects" class="category-fields"></div><div id="cat-desc" class="inline-help" style="margin-top:8px"></div></div>`;}
function setupPicker(onSelected,starting='') {
  const levels=['Класс','Подкласс','Группа','Подгруппа','Вид'];
  let sequence=0, selected='';
  const selects=$('#cat-selects'),results=$('#cat-results'),description=$('#cat-desc'),container=selects.closest('.category-picker');
  const selectCode=(code,row)=>{container.dataset.selected=String(Boolean(code));onSelected(code,row);refreshFieldStates();};
  async function loadLevel(parent,level,chosen='',token=sequence){
    if(level>4)return;
    const data=await api('/api/categories?parent='+encodeURIComponent(parent));
    if(token!==sequence||!selects.isConnected)return;
    while(selects.children.length>level)selects.lastElementChild.remove();
    const select=document.createElement('select');select.setAttribute('aria-label',levels[level]);select.required=container.dataset.required==='true';
    select.innerHTML=`<option value="">${levels[level]} — выберите</option>${data.map(c=>`<option value="${esc(c.code)}">${esc(c.code)} — ${esc(c.name||'Без описания')}</option>`).join('')}`;
    selects.append(select); if(chosen)select.value=chosen;refreshFieldStates();
    select.onchange=async()=>{const token=++sequence;while(selects.children.length>level+1)selects.lastElementChild.remove();selected='';selectCode('');description.textContent='';if(!select.value)return;const row=data.find(c=>c.code===select.value);if(level===4){selected=row.code;description.textContent=row.status?`${row.name||''} · ${row.status}`:row.name;selectCode(row.code,row);}else await loadLevel(select.value,level+1,'',token);};
  }
  async function setCode(code){
    const token=++sequence;selected='';selectCode('');selects.innerHTML='';description.textContent='';
    const path=code?await api('/api/category-path?code='+encodeURIComponent(code)):[];
    if(token!==sequence||!selects.isConnected)return;
    for(let i=0;i<5;i++){if(token!==sequence)return;await loadLevel(i?path[i-1]?.code||'':'',i,path[i]?.code||'',token);if(!path[i])break;}
    if(token!==sequence)return;
    if(path.length===5&&path[4]){selected=path[4].code;const row=path[4];description.textContent=row.status?`${row.name||''} · ${row.status}`:row.name;selectCode(selected,row);}
  }
  async function find(){const term=$('#cat-search').value.trim();results.hidden=!term;if(!term)return;const searchValue=term;const found=await api('/api/categories?q='+encodeURIComponent(term));if(!results.isConnected||$('#cat-search').value.trim()!==searchValue)return;results.innerHTML=found.length?found.map(c=>`<button type="button" class="category-result" data-cat="${esc(c.code)}"><b>${esc(c.code)}</b><span>${esc(c.name||'Без описания')}</span></button>`).join(''):'<p class="inline-help" style="padding:8px">Ничего не найдено</p>';$$('[data-cat]',results).forEach(b=>b.onclick=()=>{results.hidden=true;setCode(b.dataset.cat).catch(e=>errorText(e.message));});}
  $('#cat-find').onclick=()=>find().catch(e=>errorText(e.message));$('#cat-search').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();find().catch(err=>errorText(err.message));}};
  setCode(starting).catch(e=>errorText(e.message));
  return {setCode,get code(){return selected;},find};
}

function itemDialog(item=null){
  const projectId=item?.project_id||view.projectId, folderId=item?.folder_id||view.folderId||null;
  if(!projectId){notify('Сначала откройте проект.');return;}
  const materialList='<datalist id="materials"><option value="Алюминий"><option value="Сталь"><option value="Нержавеющая сталь"><option value="Полиацеталь"><option value="Титан"><option value="Пластик"></datalist>';
  openModal(item?'Изменить изделие':'Новое изделие','Регистрация в проекте '+(projectBy(projectId)?.name||''),`<div class="form-grid">${!item?`<div class="field full import-box"><label>Уже есть обозначение в имени файла?</label><div class="import-input"><input id="existing-name" placeholder="МКИА.468179.003-001.pdf"><button type="button" class="btn small" id="parse-name">Распознать</button></div><div id="import-result" class="inline-help"></div></div>`:''}${input('name','Наименование изделия',item?.name||'','Например, корпус модема','required maxlength="180"')}<div class="field"><label for="f-kind">Вид изделия</label><select id="f-kind" name="kind" required>${Object.entries(kinds).map(([v,n])=>`<option value="${v}" ${v===(item?.kind||'detail')?'selected':''}>${n}</option>`).join('')}</select></div><div class="field full"><label>Классификация ЕСКД</label>${pickerHTML(true)}</div>${input('serial','Регистрационный номер',item?String(item.serial).padStart(3,'0'):'','Автоматически','inputmode="numeric" pattern="[0-9]+" maxlength="9" required')}${input('execution','Исполнение (по справочнику МКИА)',item?.execution||'','Например, 001','maxlength="20"')}${input('mark','Тип изделия (префикс файла)',item?.mark||'','Например, СПиН-26-К','maxlength="100"')}${input('material','Материал',item?.material||'','Выберите или введите','list="materials" maxlength="100"')}${materialList}<div class="field full code-preview"><small>ПРЕДЛАГАЕМОЕ ОБОЗНАЧЕНИЕ</small><strong id="designation-preview">МКИА.———.———</strong><div id="number-check" class="check">Выберите код ЕСКД.</div><button type="button" id="use-next" class="btn small" hidden style="margin-top:8px">Использовать следующий номер</button></div>${textarea('description','Описание изделия',item?.description||'','Назначение или дополнительные сведения')}</div>`,`<div class="footer-code" id="footer-code"></div>${footer(item?'Сохранить':'Зарегистрировать изделие')}`,async e=>{
    const d=dataFrom(e.target);d.project_id=projectId;d.folder_id=folderId;d.category=picker.code;
    if(!d.category)throw new Error('Выберите шестизначный код ЕСКД.');
    const created=await api('/api/items'+(item?'/'+item.id:''),item?'PATCH':'POST',d);await complete(item?'Карточка сохранена':'Изделие зарегистрировано',{type:'item',id:created.id,projectId:created.project_id,folderId:created.folder_id});
  });
  let chosenCode='', checkSeq=0, checkTimer, next='';
  function updatePreview(){const serial=$('#f-serial').value;const exec=$('#f-execution').value.trim();const proposed=`МКИА.${chosenCode||'———'}.${serial?serial.padStart(3,'0'):'———'}${exec?'-'+exec:''}`;$('#designation-preview').textContent=proposed;$('#footer-code').textContent=chosenCode?proposed:'';refreshFieldStates();}
  async function check(autofill=false){const token=++checkSeq;const box=$('#number-check');if(!box)return;updatePreview();$('#use-next').hidden=true;if(!chosenCode){$('#f-serial').setCustomValidity('');box.textContent='Выберите код ЕСКД.';box.className='check';return;}const val=$('#f-serial').value; if(val && !/^\d+$/.test(val)){box.className='check bad';box.textContent='Введите целый положительный номер.';return;}try{const r=await api('/api/suggest?category='+chosenCode+(val&&!autofill?'&serial='+encodeURIComponent(val):'')+(item?'&exclude='+item.id:''));if(token!==checkSeq||!box.isConnected)return;next=r.next;if(autofill||!val){$('#f-serial').value=r.next;updatePreview();}if(r.available){$('#f-serial').setCustomValidity('');box.className='check good';box.textContent='✓ Номер свободен';}else{$('#f-serial').setCustomValidity('Этот номер уже занят.');box.className='check bad';box.innerHTML=(r.existing.retired?'Номер зарезервирован: ':'Номер занят: ')+esc(r.existing.name)+' ('+esc(r.existing.designation)+'). Следующий номер '+esc(r.next)+'.';$('#use-next').hidden=false;}refreshFieldStates();}catch(e){if(token===checkSeq){box.className='check bad';box.textContent=e.message;}}}
  let initial=true;
  const picker=setupPicker((code)=>{const previous=chosenCode;chosenCode=code;updatePreview();if(code){const preserve=(initial&&item&&code===item.category)||($('#import-result')?.dataset.pending===code);initial=false;if($('#import-result'))delete $('#import-result').dataset.pending;check(!preserve&&previous!==code);}else{checkSeq++;$('#number-check').textContent='Выберите код ЕСКД.';$('#number-check').className='check';}},item?.category||'');
  $('#f-serial').oninput=()=>{$('#f-serial').setCustomValidity('');updatePreview();clearTimeout(checkTimer);checkTimer=setTimeout(()=>check(),220);};$('#f-execution').oninput=updatePreview;$('#use-next').onclick=()=>{$('#f-serial').value=next;check();};
  if($('#parse-name'))$('#parse-name').onclick=async()=>{try{const r=await api('/api/find-number?name='+encodeURIComponent($('#existing-name').value));const msg=$('#import-result');if(!r.recognized){msg.textContent='Обозначение МКИА не распознано.';return;}if(r.existing){if(r.existing.retired){msg.textContent='Номер ранее зарегистрирован и зарезервирован после удаления или изменения изделия.';}else msg.innerHTML=`Номер уже зарегистрирован. ${button('Открыть изделие','open-existing','btn small',r.existing.id)}`;return;}msg.textContent='Обозначение распознано. Проверьте номер и исполнение.';msg.dataset.pending=r.category;$('#f-serial').value=r.serial;$('#f-execution').value=r.execution;await picker.setCode(r.category);}catch(e){errorText(e.message);}};
}

async function uploadDialog(group){
  const {item:i,versions,sequences,groups}=await api('/api/items/'+view.id);
  const [kind,expectedExtension]=(group||'').split(':');
  const defaultKind=kind||(i.kind==='detail'?'drawing':'assembly');
  let manualKind=Boolean(kind),customEnabled=false,proposedBase='';
  openModal('Добавить файл',i.designation+' · '+i.name,`<div class="form-grid"><div class="field full"><label for="f-file">Файл</label><input id="f-file" type="file" name="file" required><small>PDF, STL, CAD, 3D-модели и другие файлы с расширением · до 200 МБ.</small><div id="selected-format" class="selected-format">${badge(expectedExtension||'file')} <span>Выберите файл для определения формата</span></div></div><div class="field full"><label for="f-doc-kind">Вид документа</label><select id="f-doc-kind" name="doc_kind" required>${Object.keys(docs).map(k=>`<option value="${k}" ${k===defaultKind?'selected':''}>${esc(docs[k][1])}</option>`).join('')}</select><small>Можно изменить вид документа. Формат определяется по расширению файла.</small></div>${input('document_date','Дата создания документа',new Date().toISOString().slice(0,10),'','type="date" required')}${input('author','Автор / ответственный','','Фамилия и инициалы','maxlength="100"')}${textarea('changes','Описание изменений','','Что изменилось в этой версии?')}<div class="field full code-preview"><small>ИМЯ ФАЙЛА В КАТАЛОГЕ</small><strong id="filename-preview" style="font-size:17px"></strong><div id="version-check" class="check"></div><button type="button" class="btn small" id="change-proposed" style="margin-top:8px">Изменить предложенное имя</button><div id="custom-warning" class="custom-warning" hidden><b>Вы собираетесь изменить имя вопреки правилам каталога.</b><p>Все версии этого документа получат новое имя.</p><div class="actions"><button type="button" class="btn primary small" id="custom-cancel">Отмена</button><button type="button" class="btn small" id="custom-continue">Продолжить</button></div></div><div id="custom-input-wrap" hidden><div class="field"><label for="custom-base">Новое имя (без расширения и версии)</label><input id="custom-base" maxlength="200"></div><button type="button" class="btn small" id="custom-revert">Отменить изменение имени</button></div></div></div>`,footer('Загрузить файл'),async e=>{const form=new FormData(e.target);if(customEnabled){form.set('custom_base',$('#custom-base').value);form.set('custom_confirm','yes');}const r=await api('/api/items/'+i.id+'/versions','POST',form);await complete('Файл сохранён: '+r.filename,{type:'item',id:i.id,projectId:i.project_id,folderId:i.folder_id});});
  function preview(){
    const k=$('#f-doc-kind').value,file=$('#f-file').files[0],ext=file?extensionOf(file.name):expectedExtension||docs[k][2];
    $('#f-file').setCustomValidity(file&&!ext?'Имя файла должно содержать расширение.':'');
    $('#selected-format').innerHTML=`${badge(ext||'file')} <span>${esc(file?file.name:ext?`Ожидаемый формат: ${fileLabel(ext)}`:'Выберите файл')}</span>`;
    const matching=versions.filter(v=>v.doc_kind===k&&v.extension===ext);
    const n=Math.max(0,...matching.map(v=>v.version),...(sequences||[]).filter(v=>v.doc_kind===k&&v.extension===ext).map(v=>v.last_version))+1;
    const group=(groups||[]).find(g=>g.doc_kind===k&&g.extension===ext);proposedBase=group?.custom_base||`${i.mark?i.mark+' ':''}${i.designation}_${docs[k][0]}`;let name=customEnabled?$('#custom-base').value.trim():proposedBase;if(ext&&name.toLowerCase().endsWith('.'+ext))name=name.slice(0,-ext.length-1);name=name.replace(/_v\d+$/i,'');$('#filename-preview').textContent=`${name||'…'}_v${String(n).padStart(2,'0')}.${ext||'…'}`;
    $('#version-check').textContent=n>1?'Новая версия. Предыдущий файл сохранится в истории.':'Первая версия документа этого формата.';
    $('#f-changes').required=n>1;refreshFieldStates();
  }
  $('#change-proposed').onclick=()=>{$('#custom-warning').hidden=false;$('#custom-cancel').focus();};$('#custom-cancel').onclick=()=>{$('#custom-warning').hidden=true;};$('#custom-continue').onclick=()=>{customEnabled=true;$('#custom-warning').hidden=true;$('#custom-input-wrap').hidden=false;$('#custom-base').required=true;$('#custom-base').value=proposedBase;$('#custom-base').focus();preview();};$('#custom-revert').onclick=()=>{customEnabled=false;$('#custom-base').required=false;$('#custom-input-wrap').hidden=true;preview();};$('#custom-base').oninput=preview;$('#f-doc-kind').onchange=()=>{manualKind=true;preview();};
  $('#f-file').onchange=()=>{const f=$('#f-file').files[0];if(f&&!manualKind){const ext=extensionOf(f.name);if(ext==='pdf'||ext==='dwg'||ext==='dxf')$('#f-doc-kind').value=i.kind==='detail'?'drawing':'assembly';else $('#f-doc-kind').value=modelFormats.has(ext)?'model':'other';}preview();};
  preview();
}
function referenceDialog(){openModal('Справочник ЕСКД','44 класса · выбор по пяти уровням или поиск по коду',`<div class="field full">${pickerHTML()}</div><div id="reference-path" class="reference-path">Выберите код для просмотра полной иерархии.</div>`,`<button type="button" class="btn primary" data-close>Закрыть</button>`,null);setupPicker(async code=>{if(!code)return;const path=await api('/api/category-path?code='+code);const target=$('#reference-path');if(target)target.innerHTML=path.filter(Boolean).map(c=>`<div><b>${esc(c.code)}</b> — ${esc(c.name||'Без описания')}${c.alternatives?` <span class="muted">(${esc(c.alternatives)})</span>`:''}</div>`).join('');});}

document.addEventListener('click',async e=>{if(e.target.closest('.bulk-choice'))return;const el=e.target.closest('[data-act]');if(!el)return;e.preventDefault();const act=el.dataset.act,id=Number(el.dataset.id);if(act!=='object-menu')closeActionMenu();try{
  if(act==='bulk-clear')clearSelection();else if(act==='bulk-page'){for(const input of $$('[data-select-type]', $('#main')))setSelection(input,true);syncSelection();}else if(act==='bulk-delete')await batchDeleteDialog();else if(act==='bulk-move')await batchMoveDialog();else if(act==='object-menu')openActionMenu(el);else if(act==='move-object')await moveDialog(el.dataset.type,id);else if(act==='delete-object')await deleteDialog(el.dataset.type,id);else if(act==='home')navigate({type:'home'});else if(act==='project-group')navigate({type:'group',groupId:id});else if(act==='new-project-group')projectGroupDialog();else if(act==='edit-project-group')projectGroupDialog(projectGroupBy(id));else if(act==='new-attachment')attachmentDialog();else if(act==='rename-attachment')attachmentDialog(attachmentBy(id));else if(act==='rename-document')await renameFileDialog(id);else if(act==='current-auto'){await api('/api/files/'+id+'/current','POST',{mode:'auto'});await refresh();notify('Автоматический выбор последней версии');}else if(act==='preview-attachment'){const f=attachmentBy(id);const viewer=await import('./viewer.js');await viewer.openViewer({id,ext:f.extension,name:f.filename,icon:badge(f.extension),url:'/api/attachment-preview/'+id,downloadUrl:'/api/attachment-download/'+id});}else if(act==='project')navigate({type:'browse',projectId:id,folderId:null});else if(act==='folder'){const f=folderBy(id);if(f)navigate({type:'browse',projectId:f.project_id,folderId:id});}else if(act==='item'||act==='open-existing'){closeModal();const i=itemBy(id);navigate({type:'item',id,projectId:i?.project_id,folderId:i?.folder_id});}
  else if(act==='new-project')projectDialog();else if(act==='edit-project')projectDialog(projectBy(id));else if(act==='new-folder')folderDialog();else if(act==='edit-folder')folderDialog(folderBy(id));else if(act==='new-item')itemDialog();else if(act==='edit-item')itemDialog((await api('/api/items/'+view.id)).item);else if(act==='upload')await uploadDialog();else if(act==='upload-kind')await uploadDialog(el.dataset.id);else if(act==='preview'){const viewer=await import('./viewer.js');await viewer.openViewer({id,ext:el.dataset.extension,name:el.dataset.filename,icon:badge(el.dataset.extension)});}else if(act==='copy-code'){const i=itemBy(view.id);await navigator.clipboard.writeText(i.designation);notify('Обозначение скопировано');}
}catch(err){notify(err.message);}});
document.addEventListener('change',async e=>{const box=e.target.closest('[data-current-file]');if(!box)return;const selected=box.checked;if(selected)for(const other of $$('[data-current-file]',box.closest('.file-group')))if(other!==box)other.checked=false;box.disabled=true;try{await api('/api/files/'+box.dataset.currentFile+'/current','POST',{mode:selected?'manual':'none'});await refresh();notify(selected?'Текущая версия назначена':'Текущая версия снята');}catch(err){notify(err.message);await refresh();}});
$('#home').onclick=()=>navigate({type:'home'});$('#all-projects').onclick=()=>navigate({type:'home'});$('#side-new').onclick=()=>projectDialog();$('#reference').onclick=referenceDialog;
$('#global-search').oninput=e=>{clearTimeout(searchTimer);const term=e.target.value.trim();if(!term){navigate({type:'home'});return;}view={type:'search',text:term};formatFilter='';const seq=++searchSequence;searchTimer=setTimeout(()=>{renderTree();renderSearch(term,seq);},260);};
document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();$('#global-search').focus();}});
modal.addEventListener('click',e=>{if(e.target===modal)closeModal();});
$('#main').innerHTML='<div class="loading">Загрузка каталога…</div>';
refresh().catch(e=>{$('#main').innerHTML=empty('Не удалось подключиться',e.message);});
