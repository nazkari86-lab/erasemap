'use strict';
const $ = x => document.querySelector(x), out=$('#out'), msg=$('#status');
const token = new URLSearchParams(location.hash.slice(1)).get('token');
const esc = x=> String(x??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let expiry, options, report, page='training', busy=false;
const btn=(act,title,cls='lite')=>'<button type="button" class="'+cls+'" data-act="'+act+'">'+esc(title)+'</button>';
const choice=(name,label,items)=>'<label>'+label+'<select name="'+name+'">'+items.map(([k,v])=>'<option value="'+esc(k)+'">'+esc(v)+'</option>').join('')+'</select></label>';
const input=(name,title,value='',kind='text')=>'<label>'+title+'<input type="'+kind+'" name="'+name+'" value="'+esc(value)+'" autocomplete="off"></label>';
const form=(act,body,title)=>'<form data-op="'+act+'" autocomplete="off">'+body+'<button>'+title+'</button></form>';
const group=(title,body)=>'<details><summary>'+title+'</summary>'+body+'</details>';
const table=(head,rows)=>'<div class="scroll" tabindex="0" role="region" aria-label="Таблица · '+esc(head[0])+'"><table><thead><tr>'+head.map(c=>'<th scope="col">'+esc(c)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(c=>'<td>'+esc(c)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
const heading=(ok,line)=>'<h2 class="'+(ok?'good':'bad')+'">'+esc(line)+'</h2>';
function clear(){
 $('#announcement').textContent='';report=null;out.hidden=true;out.replaceChildren();$('#export').hidden=true;msg.textContent='';
}
function wipe(){
 clear();$('#id').value='';if(options)sources(options);
}
function arm(){
 clearTimeout(expiry);
 expiry=setTimeout(async()=>{
 if(busy){arm();return}
 wipe();
 msg.textContent='Время сеанса истекло. Проверьте подключения.';
 try{options=await request('options');sources(options)}catch{}
 },900000);
}
async function request(path,data={},file,headers={}){
 if(path!=='options')arm();
 let res;
 try{res=await fetch('/api/'+path,{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':file?'application/octet-stream':'application/json',...headers},body:file||JSON.stringify(data)})}
 catch{throw Error('Панель не отвечает. Проверьте, запущена ли она, и повторите запрос.')}
 const d=await res.json();
 if(!res.ok)throw Error(d.error||'Запрос отклонён');
 return d;
}
function show(d,html){
 report=d;
 out.innerHTML=html+group('Подробный отчёт','<pre>'+esc(JSON.stringify(d,null,2))+'</pre>');
 out.hidden=$('#export').hidden=false;
 if(page==='live')out.scrollIntoView({block:'start'});
}
async function run(fn){
 if(busy)return;
 busy=true;msg.className='';msg.textContent='Идёт проверка…';
 const controls=[...document.querySelectorAll('button,input,select,textarea')];
 controls.forEach(x=>x.disabled=true);
 try{
  await fn();msg.textContent='';
  if(!out.hidden)$('#announcement').textContent=out.querySelector('h2')?.textContent||'Результат готов';
 }
 catch(e){clear();msg.className='bad';msg.textContent=e.message;msg.scrollIntoView({block:'nearest'})}
 finally{controls.forEach(x=>x.disabled=false);busy=false}
}
function training(d){
 const r=d.rows,c=d.comparisons,n=d.neural.results,s=n.stale,w=d.neural.work;
 const ok=d.verdict==='MATCH';
 const steps=[['До удаления',r.before],['Удалили',r.after],['Вернули копию',r.restored],['Удалили повторно',r.protected]];
 const models=[['Линейная модель',c.old.changed_labels,c.old.next_changed_labels,c.subtraction.changed_labels,c.subtraction.next_changed_labels],['Нейросеть',s.now,s.after,n.replay.now,n.replay.after]];
 const rows=models.map(([name,a,b,x,y])=>'<tr><th scope="row">'+name+'</th><td>'+a+' → '+b+'</td><td>'+x+' → '+y+'</td></tr>').join('');
 show(d,heading(ok,ok?'Архив вернул записи участника № '+d.deleted[0]:'Не удалось подтвердить результат')+
 '<p>Число записей этого участника в базе на каждом шаге</p>'+
 '<ol class="flow">'+steps.map(([label,x],i)=>'<li>'+label+'<b class="'+(i===0?'':x===0?'good':'bad')+'">'+x+'</b></li>').join('')+'</ol>'+
 '<p>'+(ok?'После повторного удаления в базе остались только измерения других участников. Их всего '+r.retained+'. Старая копия по-прежнему содержит удалённые записи.':'Проверьте числа на каждом шаге и подробный отчёт.')+'</p>'+
 '<h3>А если модель уже училась на этих данных?</h3>'+
 '<p>Для каждой модели мы обучили ещё одну, без этого участника. Это эталон. Считаем, в скольких из '+d.test_windows+' примеров ответы отличаются от эталона. Ноль означает совпадение ответов. Обе модели могут ошибаться одинаково.</p>'+
 '<table class="models'+(ok?' match':'')+'"><caption>Расхождения до и после дообучения</caption><thead><tr><th scope="col">Модель</th><th scope="col">Со старой памятью</th><th scope="col">После исправления</th></tr></thead><tbody>'+rows+'</tbody></table>'+
 (ok?'<p>После исправления у обеих моделей совпали и ответы, и внутреннее состояние с соответствующим эталоном.</p>':'')+
 group('Что хранится в памяти модели?', '<p>Для следующего шага обучения модель сохраняет промежуточные расчёты. Мы сравнили две копии с одинаковыми начальными ответами. Одной вернули старые расчёты, другую исправили. Затем обе получили '+d.update_rows+' новых измерений.</p><p>У линейной модели вычли вклад удалённых строк из накопленных сумм. Для нейросети повторили '+w.replay+' из '+w.full+' шагов обучения.</p>'));
}
function search(d){
 const rows=timeline=>timeline.flatMap(t=>t.tops.map((v,i)=>[t.at,d.contexts[i],v.join(' · '),v.filter(x=>!d.before[i].includes(x)).join(', ')||'—']));
 const head=['Заменено','Запрос','Пять рекомендаций','Лишний номер'];
 const changes=timeline=>timeline.flatMap(t=>t.tops.flatMap((v,i)=>v.filter(x=>!d.before[i].includes(x))));
 const extra=[...new Set(changes(d.ordinary))], failed=changes(d.planned).length>0;
 const together=d.joint.length>0;
 show(d,heading(!failed,failed?'Состав пятёрки изменился':'EraSeMap сохранил состав пятёрки')+
 '<p>После удаления сеанса № '+d.owner+' нужно обновить '+d.changed+' позиций. В опыте коды товаров распределены по 4 096 позициям каталога. Вектор — список чисел, по которому поиск оценивает сходство.</p>'+
 '<h3>Если обновлять по номерам</h3><p>'+(extra.length?'В пятёрку временно попадает номер '+extra.join(', № ')+'. До начала и после завершения обновления его в этой пятёрке нет.':'Состав не изменился.')+'</p>'+
 '<h3>Как помогает EraSeMap</h3><p>'+(together?'Два запроса требуют разного порядка. Позиции № '+d.joint[0].join(' и № ')+' нужно заменить одновременно. Такой план сработает, только если хранилище поддерживает совместную замену.':'Сначала обновляем позицию № 2375, затем № 446. Теперь № 2375 не вытесняет № 446 из пятёрки.')+'</p>'+
 '<p>Здесь проверяем только состав для заранее заданных запросов. Порядок внутри пятёрки может меняться.</p>'+
 group('Показать изменения по шагам','<p>Числа в пятёрке — номера позиций. Показаны начало, изменения и последний шаг.</p><h3>По номерам, группами по 32</h3>'+table(head,rows(d.ordinary))+'<h3>В порядке EraSeMap</h3>'+table(head,rows(d.planned)))+
 '<button type="button" class="lite" id="tryQuery">Проверить новый запрос</button>');
 $('#tryQuery').onclick=()=>{$('#probe').open=true;$('#probe button').focus();$('#probe').scrollIntoView({block:'center'})};
}
function sources(o){
 $('#lab').innerHTML=o.lab?'<h3>Проверка с Qdrant</h3><p>Участник № 1. Запуск создаёт временную базу и отдельный контейнер Docker. Ваши подключения не используются.</p>'+btn('connected','Запустить весь цикл'):'';

 let html='';
 const previews=o.stores.filter(s=>s.preview).map(s=>[s.name,s.label||s.name]);
 const stores=o.stores.map(s=>[s.name,s.label||s.name]),sql=o.stores.filter(s=>s.kind==='sqlite').map(s=>[s.name,s.label||s.name]);
 if(stores.length)html+='<h3>Таблицы и ключи</h3>'+btn('inspect','Проверить')+(o.delete?' '+btn('prepare','Подготовить удаление'):'')+(previews.length?form('preview',choice('store','Хранилище',previews),'Посмотреть строки'):'')+(sql.length?form('sqlite-copy',choice('store','Таблица SQLite',sql)+input('file','Старая база SQLite','','file'),'Сравнить с копией'):'');
 else html+='<p>Таблицы и ключи пока не подключены. При запуске укажите файл stores.json по инструкции docs/LIVE_STORAGE_RU.md. Qdrant и модель можно подключить ниже.</p>';
 const secret=(key,label)=>input(key,label,'','password');
 html+=group('Векторный индекс Qdrant','<p>Сравниваются точки выбранного ID. Для старой копии задайте вторую коллекцию или загрузите снимок в разделе восстановления.</p>'+
 form('audit-connect-qdrant',input('url','Адрес','http://127.0.0.1:6333')+secret('key','API-ключ')+input('collection','Рабочая коллекция')+input('restored','Коллекция копии, если есть')+input('field','Поле ID','subject_id')+choice('subject_type','Формат ID',[['keyword','Строка'],['integer','Целое']])+choice('vectors','Сравнить векторы',[['no','Нет'],['yes','Да']])+input('fields','Дополнительные поля через запятую'),'Применить настройки')+btn('audit-qdrant','Проверить индекс'));
 const rule=k=>choice(k+'_rule','Критерий',[['equals','Равно'],['contains','Содержит'],['at_least','Не меньше'],['at_most','Не больше']])+input(k+'_value','Ожидаемый ответ');
 html+=group('Своя модель','<p>Через API можно проверить, как модель отвечает на ваши примеры. Совпадение ответов не доказывает удаление влияния на обучение.</p>'+group('Какие ещё проверки возможны?',table(['Доступ','Что проверяем'],[['1 · Ответы','Только выбранные примеры'],['2 · Веса','Совпадение параметров'],['3 · Веса и память','Подписанные компоненты состояния'],['4 · История и эталон','Повторяем обучение без записи']])+'<p>Обычный API даёт уровень 1. Уровень 3 требует совместимой подписанной копии. Уровень 4 доступен в опыте с датчиками.</p>')+'<p>Укажите рабочий API и хотя бы один дополнительный адрес для копии или восстановления. Формат ответов приведён в инструкции.</p>'+
 form('audit-connect-model',['Рабочая модель','Копия','Восстановление'].map((t,i)=>input(['live','copy','restore'][i]+'_url',t+' · URL')+secret(['live','copy','restore'][i]+'_key','Ключ')).join(''),'Применить настройки')+
 '<h3>Проверочные вопросы</h3><p>Первый ответ ищет след данных, вторым проверяем, что модель работает.</p>'+
 form('audit-probes',choice('input_type','Вход',[['text','Текст'],['scalar','Число'],['numbers','Числа через запятую']])+input('target','Проверяемый вход')+rule('target')+input('control','Контрольный вход')+rule('control'),'Сохранить пару для ID')+
 group('Набор проверок',form('audit-probe-set',choice('input_type','Вход',[['text','Текст'],['scalar','Число'],['numbers','Числа через запятую']])+'<label>Список проверок JSON<textarea name="tests"></textarea></label>','Сохранить набор'))+btn('audit-model','Сравнить ответы'));
 const cp=input('checkpoint','ID старой версии'),snap=input('file','Файл снимка Qdrant','','file');
 html+=group('Восстановление старой версии','<p>Qdrant создаст отдельную коллекцию. Сервис модели должен поддерживать восстановление в отдельную копию. После операции проверьте и удалите временные копии по правилам своей системы.</p>'+
 form('audit-restore-qdrant',snap,'Восстановить индекс')+form('audit-restore-model',cp,'Восстановить модель')+form('audit-restore-both',snap+cp,'Восстановить оба источника')+
 group('Проверка подписи модели',form('audit-state',input('pin','Доверенный ключ')+'<label>Подписанные данные<textarea name="record"></textarea></label><label>Векторы по строкам, числа через запятую<textarea name="inputs"></textarea></label>','Сверить подпись')));
 $('#sources').innerHTML=html;
 reportForm(o);
}
function reportForm(o){
 const sql=o.stores.filter(s=>s.kind==='sqlite').map(s=>[s.name,s.label||s.name]);
 const attached=[...o.stores.map(s=>s.label||s.name),...(o.qdrant.length?['Qdrant']:[]),...(o.model?['API модели']:[])];
 $('#summary').innerHTML='<h2>3. Получите единый отчёт</h2><p>'+esc(attached.length?'Для проверки выбраны '+attached.join(', '):'Подключений пока нет.')+'</p>'+(attached.length?'<p>Повторно запросим рабочие данные и подключённые копии. Ответы модели и ID в общий JSON не попадут.</p>'+form('summary',sql.length?choice('store','Таблица для копии',sql)+input('file','Копия SQLite, если есть','','file'):'','Собрать отчёт'):'');
}
function limitation(reason){
 return ({working_changed:'Рабочая версия изменилась во время проверки.',working_unverified:'Проверьте подключение и версию рабочего источника.',copy_unverified:'Проверьте подключение к копии и её версию.',control_failed:'Контрольный пример не прошёл проверку.',same_model_version:'Обе модели сообщили одинаковую версию.',working_inventory_partial:'Список рабочих точек неполный.',copy_inventory_partial:'Список точек копии неполный.',content_fields_missing:'Для сравнения не хватает полей.'})[reason]||'';
}
function summary(d){
 const issues={LIVE_SIGNAL:'В рабочей версии есть совпадения',COPY_SIGNAL:'В копии есть новые совпадения',CHANGED:'Содержимое версий различается',INCOMPLETE:'Часть проверок не завершена',NO_SIGNAL_IN_SCOPE:'В проверенных источниках совпадений нет'};
 const word=x=>({true:'Да',false:'Нет',PRESENT:'Есть сигнал',NOT_DETECTED:'Нет сигнала',UNVERIFIED:'Нет данных'})[x]??x;
 const more=d.issues.slice(1).map(x=>'<p class="bad">'+esc(issues[x])+'</p>').join('');
 show(d,heading(!d.issues.length,issues[d.status])+more+
 d.observations.map(r=>'<section class="result"><h3>'+esc(r.kind==='model'?'Модель · ответы на примеры':r.name)+'</h3><dl>'+[['Сейчас',word(r.live)],['Копия',word(r.copy)],['Только в копии',word(r.returned)],...(r.changed!=null?[[r.kind==='model'?'Изменилось ответов':'Изменилось записей',r.changed]]:[]),['Сравнение',r.complete?'Готово':'Неполное']].map(pair=>'<div><dt>'+pair[0]+'</dt><dd>'+esc(pair[1])+'</dd></div>').join('')+'</dl>'+(r.reason?'<p>'+esc(limitation(r.reason))+'</p>':'')+'</section>').join('')+
 '<p>Проверки выполнялись по очереди. Прочерк означает, что данных для сравнения нет. Для API модели проверены только ответы на заданные примеры.</p><small>'+esc(new Date(d.finished_utc).toLocaleString('ru-RU'))+'</small>');
}
function connected(d){
 show(d,heading(true,'После повторного удаления записей участника № 1 в обоих хранилищах нет')+
 '<p>Датчики движения · Участник № 1. Сравнили все оставшиеся записи и векторы, включая данные других участников.</p>'+
 table(['Источник','До','Удалили','Вернули копию','Повторили удаление'],[['SQLite',...d.sqlite],['Qdrant',...d.qdrant]])+
 '<h3>Ошибки относительно обучения без участника</h3>'+
 table(['Линейная модель','Сразу','После дообучения'],[['Вернули старую память',d.stale.now,d.stale.next],['Вычли вклад',d.repaired.now,d.repaired.next]])+
 '<p>Сохранены все '+d.retained+' остальных измерения. Проверено '+d.test_size+' ответов. Временная папка и контейнер удалены.</p>');

}
function storage(d){
 const a=d.after||d;
 let s=heading(a.status==='ABSENT_IN_REGISTERED_STORES',a.status==='PRESENT'?'В хранилищах есть записи':a.unavailable_stores?'Часть источников недоступна':'В проверенных источниках записей нет')+
 '<p>ID '+esc(a.subject)+' · Проверено только текущее состояние подключённых таблиц и ключей.</p>'+
 table(['Хранилище','До','Сейчас','Удаление'],a.stores.map((v,i)=>[v.label,d.before?.stores[i].count,v.count??v.error,v.allow_delete?'Разрешено':'Только чтение']));
 if(d.changes?.some(c=>c.error))s+='<p class="bad">Часть действий не выполнена. Проверьте подробный отчёт.</p>';
 if(d.plan_digest&&!a.unavailable_stores&&a.stores.some(x=>x.allow_delete&&x.count)){
 for(const x of d.examples||[])s+='<h3>'+esc(x.name)+' · '+(x.truncated?'первые 50 строк':'поля для просмотра')+'</h3>'+table(x.columns,x.rows);
 s+='<h3>Подтверждение удаления</h3><p>Удалятся все найденные строки и ключи разрешённых источников, включая строки за пределами просмотра. Если состав или значения изменятся, потребуется новый план. Общего отката нет. Копии, модель и Qdrant останутся без изменений.</p>'+form('delete',input('confirmation','Повторите ID '+esc(d.subject)),'Удалить записи').replace('<button>','<button class="warn">');
 }
 show(d,s);
}
function comparison(d){
 const label=x=>({PRESENT:'Обнаружено',NOT_DETECTED:'Не обнаружено',UNVERIFIED:'Нет данных'})[x.status]||x.status;
 const changed=d.model_output_changes?.changed_count||0;
 const points=d.content_comparison;
 const bad=!!d.assessment?.reason||('live_stable' in d && d.live_stable!==true)||d.comparison_complete===false||d.comparison_issue||[d.live,d.restored].some(x=>x.status==='UNVERIFIED');
 return heading(!bad&&!changed&&!d.returned&&d.live.status==='NOT_DETECTED',d.kind==='model'?'Ответы модели на заданные примеры':'Точки Qdrant')+'<p>'+esc(d.subject)+' · '+(bad?'Сравнение ограничено. '+esc(limitation(d.assessment?.reason)||'Проверьте доступность источников.'):d.returned?'В копии найдено то, чего нет в рабочей версии.' :d.assessment?.status==='CONTENT_CHANGED'?'Изменилось содержимое точек.':'Сравнение завершено.')+'</p>'+
 (points?'<p>Сравнили общих точек — '+esc(points.checked_count)+'. Из них изменились — '+esc(points.changed_count)+'.</p>':'')+
 (changed?'<p>Изменилось ответов на целевые примеры — '+esc(changed)+'. Различие ответов само по себе не доказывает возврата данных.</p>':'')+
 table(['Версия','Результат',d.kind==='model'?'Версия модели':'Точек','Причина'],[d.live,d.restored].map((x,i)=>[i?'Копия':'Рабочая',label(x),x.count??x.version,x.reason]))+(d.kind==='model'&&d.live.probes?table(['Проверка','Рабочая модель','Копия'],d.live.probes.map((row,i)=>[row.name,row.prediction,d.restored.probes?.[i]?.prediction])):'')+(d.kind==='qdrant'?'<p>Точек только в копии — '+esc(d.returned_count)+'.</p>':'')+'<p>Проверены только указанные ID или ответы. Это не доказывает полного удаления.</p>';
}
async function action(k,data){
 if(k==='forget'){
 wipe();await request('forget');options=await request('options');sources(options);
 show({reset:true},'<h2>Сеанс очищен</h2><p>Адреса API, ключи и примеры сброшены. Таблицы из файла настроек остаются подключёнными.</p>');return;
 }
 if(k==='unseen'){
 const coords=data.vector.trim().split(/[,\s]+/);
 if(coords.length!==8||coords.some(x=>!/^[-+]?[0-9]{1,5}$/.test(x)||Math.abs(Number(x))>32767))throw Error('Введите восемь целых чисел от −32767 до 32767 через пробел.');
 clear();data.owner=$('#search select').value;
 const d=await request(k,data),n=d.stages.length;
 const metric=(name,value,total)=>'<div><dt>'+name+'</dt><dd>'+value+' <span>из '+total+'</span></dd></div>';
 const rows=d.stages.map(s=>[s.at,s.raw.join(' · '),s.served.join(' · '),s.pending?s.fetched.length+' из '+s.pending:'Все заменены']);
 show(d,heading(!d.errors,d.errors?'Есть расхождения':'Все пять позиций и их порядок совпали с итогом')+
 '<p>Сеанс '+d.owner+' · '+d.changes+' замен. Сравниваем первые пять позиций и их порядок с полностью обновлённым каталогом.</p>'+
 '<dl class="readStats">'+metric('Расхождений напрямую',d.raw_errors,n)+metric('Расхождений с EraSeMap',d.errors,n)+metric('Новых векторов прочитано',d.fetched,d.pending)+'</dl>'+
 '<p>Сначала считаем оценки всех '+d.catalog_size+' позиций в текущем каталоге. Новый вектор читаем только тогда, когда он ещё может повлиять на ответ.</p>'+
 '<div class="comparison">'+table(['Записано','Напрямую','Через EraSeMap','Чтений из оставшихся'],rows)+'</div>'+
 '<small>В последнем столбце показано, сколько новых векторов понадобилось на каждом шаге. Повторные чтения считаются отдельно. Время работы здесь не измеряется.</small>');
 const labels=[...out.querySelectorAll('.comparison th')];
 out.querySelectorAll('.comparison tbody tr').forEach((tr,i)=>{
 [...tr.cells].forEach((td,j)=>td.dataset.label=labels[j].textContent);
 if(d.stages[i].raw.join()!==d.target.join())tr.cells[1].classList.add('different')
 });
 return
 }
 if(k==='connected'){clear();connected(await request('connected'));return}
 const id=$('#id').value.trim(),file=data.file;
 if(!id&&!k.includes('connect-')&&k!=='audit-state')throw Error('Введите ID для проверки.');
 if(k==='summary'){
 clear();const rev=options.revision;
 const response=file?.size?await request('summary-copy',{},file,{'X-EraSeMap-Subject':id,'X-EraSeMap-Store':data.store,'X-EraSeMap-Revision':rev}):await request('summary',{subject:id,revision:rev});
 summary(response);return
 }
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
 let d;
 try{d=await request(k,data,file,file?headers:{})}
 catch(error){
  if(k.startsWith('audit-restore-')){
   try{options=await request('options');reportForm(options)}catch{}
  }
  throw error
 }
 if(k.startsWith('audit-restore-')||k.includes('connect-')||k.startsWith('audit-probe'))options=await request('options');
 if(k.includes('connect-')||k.startsWith('audit-probe')){
 reportForm(options);
 document.querySelectorAll('input[type=password]').forEach(x=>x.value='');
 show({id:id||undefined,configured:true},'<h2>Настройки сохранены</h2><p>Для проверки доступности запустите сравнение.</p>');
 }else if(d.stores||d.after)storage(d);
 else if(d.columns)show(d,'<h2>Строки для '+esc(id)+'</h2>'+table(d.columns,d.rows)+(d.truncated?'Первые 50 строк':''));
 else if(k==='sqlite-copy')show(d,heading(!d.returned_count,'Только в копии найдено записей — '+d.returned_count)+table(['ID','Рабочая база','Копия','В обеих'],[[id,d.working_count,d.copy_count,d.shared_count]])+'<p>Сравнение по первичным ключам. Рабочая база не менялась.</p>');
 else if(d.live)show(d,comparison(d));
 else if(d.reports)show(d,Object.values(d.reports).map(comparison).join('')+Object.values(d.errors).map(x=>'<p class="bad">'+esc(x)+'</p>').join(''));
 else show(d,heading(d.status==='MATCH',d.status==='MATCH'?'Подписанные компоненты совпали':'Состояния различаются')+'<p>Проверены подписи и отпечатки компонентов. История обучения не воспроизводилась.</p>');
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
 for(const s of document.querySelectorAll('main > section'))s.hidden=s.id!==page;
 for(const t of document.querySelectorAll('nav button'))t.setAttribute('aria-pressed',String(t===b));
 if(page!=='live'){ $('#probe').open=false;study() }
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
 sources(options);arm();
 });
 if(options)await study();
})();
