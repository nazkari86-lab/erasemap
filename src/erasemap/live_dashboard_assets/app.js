'use strict';
const $ = x => document.querySelector(x), out=$('#out'), msg=$('#status');
const token = new URLSearchParams(location.hash.slice(1)).get('token');
const esc = x=> String(x??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let options, report, page='training', busy=false;
const btn=(act,title,cls='lite')=>'<button type="button" class="'+cls+'" data-act="'+act+'">'+esc(title)+'</button>';
const choice=(name,label,items)=>'<label>'+label+'<select name="'+name+'">'+items.map(([k,v])=>'<option value="'+esc(k)+'">'+esc(v)+'</option>').join('')+'</select></label>';
const input=(name,title,value='',kind='text')=>'<label>'+title+'<input type="'+kind+'" name="'+name+'" value="'+esc(value)+'" autocomplete="off"></label>';
const form=(act,body,title)=>'<form data-op="'+act+'" autocomplete="off">'+body+'<button>'+title+'</button></form>';
const group=(title,body)=>'<details><summary>'+title+'</summary>'+body+'</details>';
const table=(head,rows)=>'<div class="scroll"><table><thead><tr>'+head.map(c=>'<th scope="col">'+esc(c)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(c=>'<td>'+esc(c)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
const heading=(ok,line)=>'<h2 class="'+(ok?'good':'bad')+'">'+esc(line)+'</h2>';
function clear(){
 report=null;out.hidden=true;out.replaceChildren();$('#export').hidden=true;msg.textContent='';
}
async function request(path,data={},file,headers={}){
 const res=await fetch('/api/'+path,{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':file?'application/octet-stream':'application/json',...headers},body:file||JSON.stringify(data)});
 const d=await res.json();
 if(!res.ok)throw Error(d.error||'Запрос отклонён');
 return d;
}
function show(d,html){
 report=d;
 out.innerHTML=html+group('Подробный отчёт','<pre>'+esc(JSON.stringify(d,null,2))+'</pre>');
 out.hidden=$('#export').hidden=false;
 if(page==='live')out.scrollIntoView({block:'nearest'});
}
async function run(fn){
 if(busy)return;
 busy=true;msg.className='';msg.textContent='Идёт проверка…';
 const controls=[...document.querySelectorAll('button,input,select,textarea')];
 controls.forEach(x=>x.disabled=true);
 try{await fn();msg.textContent=''}
 catch(e){clear();msg.className='bad';msg.textContent=e.message;msg.scrollIntoView({block:'nearest'})}
 finally{controls.forEach(x=>x.disabled=false);busy=false}
}
function training(d){
 const r=d.rows,c=d.comparisons,n=d.neural.results,s=n.stale,w=d.neural.work;
 show(d,'<div class="row">'+heading(d.verdict==='MATCH',d.verdict==='MATCH'?'После повторного удаления осталось 0 записей':'Проверка не завершена')+'<b>'+esc(d.subject)+'</b></div>'+
 '<p>В старой копии есть данные участника. При восстановлении нужно повторить удаление. В базе сохранилось '+r.retained+' измерений других людей.</p>'+
 '<div class="flow">'+[['До удаления',r.before,''],['После удаления',r.after,'good'],['Из архива',r.restored,'bad'],['После повтора',r.protected,'good']].map(([l,x,k])=>'<div>'+l+'<b class="'+k+'">'+x+'</b></div>').join('')+'</div>'+
 '<h3>Сколько ответов отличаются от обучения без участника?</h3><p>Все модели получили одинаковые '+d.update_rows+' новых измерения. Сравнили ответы на '+d.test_windows+' контрольных примерах.</p>'+
 table(['Состояние модели','Сразу','После дообучения'],[['Линейная · старые суммы',c.old.changed_labels,c.old.next_changed_labels],['Линейная · вклад вычтен',c.subtraction.changed_labels,c.subtraction.next_changed_labels],['Нейросеть · старая память',s.now,s.after],['Нейросеть · обучение повторено',n.replay.now,n.replay.after]])+
 '<p>Повторили '+w.replay+' из '+w.full+' шагов обучения нейросети. '+(n.replay.exact?'Проверенное состояние совпало с эталоном.':'В состоянии есть расхождения.')+' Совпадение ответов само по себе этого не доказывает.</p>');
}
function search(d){
 const rows=timeline=>timeline.flatMap(t=>t.tops.map((v,i)=>[t.at,d.contexts[i],v.join(' · '),v.filter(x=>!d.before[i].includes(x)).join(', ')||'—']));
 const head=['Записано','Запрос','Первые пять позиций','Новый номер'];
 show(d,heading(!d.joint.length,d.joint.length?'Два вектора нужно переключить вместе':'При записи по ID временно появляется № 2375')+
 '<p>Сеанс '+d.owner+' исключён. Изменилось '+d.changed+' векторов. До и после замены состав первой пятёрки совпадает. Ниже показаны изменения выдачи и последняя проверка.</p>'+
 '<h3>Обычная запись по 32 вектора</h3>'+table(head,rows(d.ordinary))+
 '<h3>Порядок EraSeMap</h3><p>'+(d.joint.length?'Запросы требуют противоположного порядка для № 446 и № 3712. Расчёт предполагает, что обе замены станут видны одновременно.':'Сначала меняем № 2375, затем № 446. Проверяем состав пятёрки после каждого шага.')+'</p>'+table(head,rows(d.planned))+
 '<small>Проверка по фиксированным запросам в памяти. Порядок внутри пятёрки может меняться. Для новых запросов нужна отдельная проверка.</small>');
}
function sources(o){
 let html='';
 const stores=o.stores.map(s=>[s.name,s.label||s.name]),sql=o.stores.filter(s=>s.kind==='sqlite').map(s=>[s.name,s.label||s.name]);
 if(stores.length)html+='<h3>Таблицы и ключи</h3>'+btn('inspect','Проверить')+(o.delete?' '+btn('prepare','Подготовить удаление'):'')+form('preview',choice('store','Хранилище',stores),'Посмотреть строки')+(sql.length?form('sqlite-copy',choice('store','Таблица SQLite',sql)+input('file','Старая база SQLite','','file'),'Сравнить с копией'):'');
 else html+='<p>Для таблиц и ключей укажите файл stores.json при запуске. Пример есть в инструкции к проекту.</p>';
 const secret=(key,label)=>input(key,label,'','password');
 html+=group('Векторный индекс Qdrant','<p>Сравниваются точки выбранного ID. Для старой копии задайте вторую коллекцию или загрузите снимок в разделе восстановления.</p>'+
 form('audit-connect-qdrant',input('url','Адрес','http://127.0.0.1:6333')+secret('key','API-ключ')+input('collection','Рабочая коллекция')+input('restored','Коллекция копии, если есть')+input('field','Поле ID','subject_id')+choice('subject_type','Формат ID',[['keyword','Строка'],['integer','Целое']])+choice('vectors','Сравнить векторы',[['no','Нет'],['yes','Да']])+input('fields','Дополнительные поля через запятую'),'Применить настройки')+btn('audit-qdrant','Проверить индекс'));
 const rule=k=>choice(k+'_rule','Критерий',[['equals','Равно'],['contains','Содержит'],['at_least','Не меньше'],['at_most','Не больше']])+input(k+'_value','Ожидаемый ответ');
 html+=group('Своя модель','<p>Укажите рабочий API и хотя бы один дополнительный адрес для копии или восстановления. Формат ответов приведён в инструкции.</p>'+
 form('audit-connect-model',['Рабочая модель','Копия','Восстановление'].map((t,i)=>input(['live','copy','restore'][i]+'_url',t+' · URL')+secret(['live','copy','restore'][i]+'_key','Ключ')).join(''),'Применить настройки')+
 '<h3>Проверочные вопросы</h3><p>Первый ответ ищет след данных, вторым проверяем, что модель работает.</p>'+
 form('audit-probes',choice('input_type','Вход',[['text','Текст'],['scalar','Число'],['numbers','Числа через запятую']])+input('target','Проверяемый вход')+rule('target')+input('control','Контрольный вход')+rule('control'),'Сохранить пару для ID')+
 group('Набор проверок',form('audit-probe-set',choice('input_type','Вход',[['text','Текст'],['scalar','Число'],['numbers','Числа через запятую']])+'<label>Список проверок JSON<textarea name="tests"></textarea></label>','Сохранить набор'))+btn('audit-model','Сравнить ответы'));
 const cp=input('checkpoint','ID старой версии'),snap=input('file','Файл снимка Qdrant','','file');
 html+=group('Восстановление старой версии','<p>Qdrant создаст отдельную коллекцию. Сервис модели должен поддерживать восстановление в отдельную копию. После операции проверьте и удалите временные копии по правилам своей системы.</p>'+
 form('audit-restore-qdrant',snap,'Восстановить индекс')+form('audit-restore-model',cp,'Восстановить модель')+form('audit-restore-both',snap+cp,'Восстановить оба источника')+
 group('Проверка подписи модели',form('audit-state',input('pin','Доверенный ключ')+'<label>Подписанные данные<textarea name="record"></textarea></label><label>Векторы по строкам, числа через запятую<textarea name="inputs"></textarea></label>','Сверить подпись')));
 $('#sources').innerHTML=html;
}
function storage(d){
 const a=d.after||d;
 let s=heading(a.status==='ABSENT_IN_REGISTERED_STORES',a.status==='PRESENT'?'В хранилищах есть записи':a.unavailable_stores?'Часть источников недоступна':'В проверенных источниках записей нет')+
 '<p>ID '+esc(a.subject)+' · Проверено только текущее состояние подключённых таблиц и ключей.</p>'+
 table(['Хранилище','До','Сейчас','Удаление'],a.stores.map((v,i)=>[v.label,d.before?.stores[i].count,v.count??v.error,v.allow_delete?'Разрешено':'Только чтение']));
 if(d.changes?.some(c=>c.error))s+='<p class="bad">Часть действий не выполнена. Проверьте подробный отчёт.</p>';
 if(d.plan_digest&&!a.unavailable_stores&&a.stores.some(x=>x.allow_delete&&x.count)){
 s+='<h3>Подтверждение удаления</h3><p>Строки и ключи удалятся из всех разрешённых источников. Общего отката нет. Копии, модель и Qdrant останутся без изменений.</p>'+form('delete',input('confirmation','Повторите ID '+esc(d.subject)),'Удалить записи').replace('<button>','<button class="warn">');
 }
 show(d,s);
}
function comparison(d){
 const label=x=>({PRESENT:'Обнаружено',NOT_DETECTED:'Не обнаружено',UNVERIFIED:'Нет данных'})[x.status]||x.status;
 const bad=('live_stable' in d && d.live_stable!==true)||d.comparison_complete===false||d.comparison_issue||[d.live,d.restored].some(x=>x.status==='UNVERIFIED');
 return heading(!bad&&!d.returned&&d.live.status==='NOT_DETECTED',d.kind==='model'?'Ответы модели':'Точки Qdrant')+'<p>'+esc(d.subject)+' · '+(bad?'Сравнение ограничено. Проверьте доступность, версии и контрольные тесты.':d.returned?'В копии найдено то, чего нет в рабочей версии.':'Сравнение завершено.')+'</p>'+
 table(['Версия','Результат',d.kind==='model'?'Версия модели':'Точек','Причина'],[d.live,d.restored].map((x,i)=>[i?'Копия':'Рабочая',label(x),x.count??x.version,x.reason]))+(d.kind==='model'&&d.live.probes?table(['Проверка','Рабочая модель','Копия'],d.live.probes.map((row,i)=>[row.name,row.prediction,d.restored.probes?.[i]?.prediction])):'')+(d.kind==='qdrant'?'<p>Точек только в копии — '+esc(d.returned_count)+'.</p>':'')+'<p>Проверены только указанные ID или ответы. Это не доказывает полного удаления.</p>';
}
async function action(k,data){
 const id=$('#id').value.trim(),file=data.file;
 if(!id&&!k.includes('connect-')&&k!=='audit-state')throw Error('Введите ID для проверки.');
 if(k==='delete'){
 if(report?.subject!==id||!report.plan_digest||data.confirmation!==id)throw Error('ID не совпадает. Подготовьте план заново.');
 data.digest=report.plan_digest;
 }
 if(k==='audit-state')data.revision=options.revision;
 else if(!k.includes('connect-'))data.subject=id;
 if(file&&!file.size)throw Error('Выберите файл копии.');
 if(k.startsWith('audit-restore-')&&!confirm('Создать изолированную копию и проверить ID '+id+'?')){msg.textContent='';return}
 const headers={'X-EraSeMap-Subject':id};
 if(data.store)headers['X-EraSeMap-Store']=data.store;
 if(data.checkpoint){headers['X-EraSeMap-Checkpoint']=data.checkpoint;headers['X-EraSeMap-Revision']=options.revision}
 clear();
 const d=await request(k,data,file,file?headers:{});
 if(k.startsWith('audit-restore-')||k.includes('connect-')||k.startsWith('audit-probe'))options=await request('options');
 if(k.includes('connect-')||k.startsWith('audit-probe')){
 document.querySelectorAll('input[type=password]').forEach(x=>x.value='');
 show({id:id||undefined,configured:true},'<h2>Настройки сохранены</h2><p>Для проверки доступности запустите сравнение.</p>');
 }else if(d.stores||d.after)storage(d);
 else if(d.columns)show(d,'<h2>Строки для '+esc(id)+'</h2>'+table(d.columns,d.rows)+(d.truncated?'Первые 50 строк':''));
 else if(k==='sqlite-copy')show(d,heading(!d.returned_count,'Только в копии найдено записей — '+d.returned_count)+table(['ID','Рабочая база','Копия','В обеих'],[[id,d.working_count,d.copy_count,d.shared_count]])+'<p>Сравнение по первичным ключам. Рабочая база не менялась.</p>');
 else if(d.live)show(d,comparison(d));
 else if(d.reports)show(d,Object.values(d.reports).map(comparison).join('')+Object.values(d.errors).map(x=>'<p class="bad">'+esc(x)+'</p>').join(''));
 else show(d,'<h2>Проверка состояния</h2><p>'+esc(d.status)+'</p>');
}
async function study(){
 const a=page==='training';
 const data=Object.fromEntries(new FormData(a?$('#learn'):$('#search')));
 clear();await run(async()=>{const d=await request(page,data);if(a)training(d);else search(d)});
}
document.addEventListener('submit',e=>{
 e.preventDefault();const f=e.target;
 if(f.dataset.op){const data=Object.fromEntries(new FormData(f));run(()=>action(f.dataset.op,data))}
 else study()
});
document.addEventListener('input',e=>{if(!e.target.closest('#out'))clear()});
document.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.page){
 page=b.dataset.page;clear();
 for(const s of document.querySelectorAll('section'))s.hidden=s.id!==page;
 for(const t of document.querySelectorAll('nav button'))t.setAttribute('aria-pressed',String(t===b));
 if(page!=='live')study();
 }else if(b.dataset.act)run(()=>action(b.dataset.act,{}));
});
$('#print').onclick=()=>window.print();
$('#reset').onclick=clear;
$('#download').onclick=()=>{
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));
 a.download='EraSeMap-'+page+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
(async()=>{
 await run(async()=>{
 options=await request('options');
 for(const i of options.participants)$('#learn select').add(new Option('№ '+i,i));
 sources(options);
 });
 if(options)await study();
})();
