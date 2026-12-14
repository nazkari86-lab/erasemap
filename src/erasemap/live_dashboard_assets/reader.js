'use strict';

(() => {
  const el=k=>get('reader-'+k), names=xs=>xs.length?'№ '+xs.join(', '):'нет';
  const form=el('form'), incoming=el('in');
  const fmt=n=>n.toLocaleString('ru-RU');
  const tabs={demo:'comparison',fork:'fork-panel',make:'create',receive:'open'};
  const selected=id=>[...el(id).querySelectorAll('input:checked')].map(n=>n.value).join(',');
  let bundle, received, prepared;
  function forgetOutput() {
    received=null;
    el('output').hidden=el('invalid').hidden=true;
    for(const k of ['summary','exposure','info']) el(k).textContent='';
  }
  function clear() {
    prepared=null;
    el('added').hidden=el('saved').hidden=el('copy').hidden=true;
    el('added').textContent='';
    el('download').textContent='Скачать пакет';
    bundle=null;
    el('digest').textContent=el('copied').textContent='';
    el('result').hidden=el('error').hidden=el('ready').hidden=true;
    el('details').open=false;
    el('map').textContent='';
    forgetOutput();
  }
  function error(id,text) {
    el(id).textContent=text;
    el(id).hidden=false;
    el(id).focus();
  }
  for(const [key,panel] of Object.entries(tabs)) {
    el(key).addEventListener('click',()=>{
      forgetOutput();
      for(const [tab,div] of Object.entries(tabs)) {
        el(tab).setAttribute('aria-pressed',String(key===tab));
        el(div).hidden=panel!==div;
      }
      (key==='demo'?get('repair-source'):key==='fork'?get('fork-source'):el(key==='make'?'source':'packet')).focus();
    });
  }
  function blocks(id,values,active=[]) {
    el(id).replaceChildren(...values.map(v=>{
      const box=document.createElement('input');
      box.type='checkbox';
      box.value=String(v);
      box.defaultChecked=box.checked=active.includes(v);
      const label=document.createElement('label');
      label.append(box,'№ '+v);
      return label;
    }));
  }
  function synchronize() {
    const owners=new Set(selected('drop').split(','));
    for(const n of el('block').querySelectorAll('input')) {
      n.disabled=owners.has(n.value);
      if(n.disabled)n.checked=false;
    }
  }
  function init() {
    const dataset=el('source').value;
    const ids=dataset==='har'?[1,3,5,6,7,8,11,14]:[1,2,3,4,5,6,7,8];
    blocks('drop',ids,[5]);
    blocks('block',ids);
    blocks('lost',[1,2,3,4,5,6,7,8]);
    el('upload').hidden=dataset!=='csv';
    el('file').value='';
    synchronize();
  }
  for(let i=0;i<=8;i++)el('cap').add(new Option(
    i===0?'Ни одного участника':i===8?'Без ограничения':'Не больше '+i,String(i),i===1,i===1));
  init();
  el('template').addEventListener('click',()=>get('repair-template').click());
  el('source').addEventListener('change',init);
  el('drop').addEventListener('change',synchronize);
  form.addEventListener('reset',()=>{
    const who=el('recipient').value;
    el('recipient').defaultValue=who;
    el('source').value='mhealth';
    el('availability').open=el('prior').open=false;
    el('lesson').hidden=true;
    el('walk').open=false;
    init();
    clear();
  });
  for(const event of ['input','change'])form.addEventListener(event,clear);
  for(const event of ['input','change','reset'])incoming.addEventListener(event,forgetOutput);
  function perform(message,handler,onError) {
    run(message,async()=>{
      const fields=[...document.querySelectorAll('#reader-create input,#reader-create select,#reader-open input')];
      fields.forEach(n=>n.disabled=true);
      try { await handler(); }
      catch(err) { error(onError,err.message); }
      finally { fields.forEach(n=>n.disabled=false); synchronize(); }
    });
  }
  function compareFormats(r) {
    const rows=[];
    for(const [mode,title] of [['total','Только общая сумма'],['parts','Строки и пары']]){
      const spec=r.comparison[mode], item=element('div','');
      const chosen=mode===r.mode;
      item.classList.toggle('selected',chosen);
      item.append(element('span',title+(chosen?' · выбрано':'')));
      if(spec.status==='READY'){
        item.append(element('strong','Исходных строк — '+fmt(spec.read)),
          element('small','Вычислимые вклады с учётом истории — '+names(spec.exposed)));
      } else {
        item.append(element('strong','Нет выдачи'));
        item.classList.add('denied');
      }
      rows.push(item);
    }
    el('compare').replaceChildren(...rows);
    el('instead').hidden=r.mode!=='parts'||r.comparison.total.status!=='READY';
  }
  el('instead').addEventListener('click',()=>{
    el('total').checked=true;
    clear();
    form.requestSubmit();
  });
  function display(r) {
    const aggregate=r.mode==='total';
    compareFormats(r);
    el('caution').textContent=aggregate?
      'Файл не зашифрован. В нём есть общие суммы, номера участников и условия выдачи. Получатель доверяет вашему выбору строк. Сверьте SHA-256 отдельно.':
      'Файл может содержать открытые исходные строки. Передавайте его только тем, кому разрешён доступ. Сверьте SHA-256 отдельно.';
    const blocked=r.status!=='READY';
    renderHistory(r.history);
    el('impact').hidden=aggregate||!r.history.count;
    if(!aggregate&&r.history.count)metrics(el('impact'),r.history.exposed,r.standalone?r.naive:null,blocked?null:r.pooled);
    el('past').open=false;
    const lead={
      READY:aggregate?'Модель можно пересчитать без передачи строк':r.adjusted?'Подобран другой состав пакета':'Пакет можно передать',
      REINSTATE:'Нельзя вернуть исключённого участника',
      ALREADY:'Прежние выдачи уже нарушают новое условие',
      DIFFERENCE:'Разность двух сумм раскроет вклад участника',
      PROTECTED:'Вместе пакеты раскроют защищённые данные',
      BLOCKED:'Передача раскрыла бы защищённые суммы',
      UNAVAILABLE:'Недостаточно доступных данных для расчёта',
      LIMIT:'Заданного лимита недостаточно'
    };
    el('title').textContent=lead[r.status];
    el('result').classList.toggle('stop',blocked);
    if(blocked) {
      const why={
        LIMIT:'Для этого варианта нужно раскрыть минимум '+r.minimum+' личных вкладов. Действующий лимит — '+r.limit+'.',
        REINSTATE:'Сохраните исключения предыдущих выдач — '+names(r.history.excluded)+'.',
        DIFFERENCE:'Сравнение прежних данных с новой общей суммой выдаст вклад исключённого человека. Даже передача одной суммы не поможет.',
        ALREADY:'По предыдущим пакетам можно вычислить вклады участников '+names(r.history.exposed)+'. Эти файлы нельзя отозвать через панель.',
        PROTECTED:'Нет варианта, который сохранит все ограничения прежних передач и новые запреты.',
        BLOCKED:'Можно было бы вычислить суммы тех, чьи строки закрыты.',
        UNAVAILABLE:'При этих потерях разрешённые суммы и строки не покрывают всех оставшихся участников.'
      };
      el('reason').textContent=why[r.status]+' Выдача остановлена.';
    } else {
      const a=r.plan;
      el('reason').textContent='Исключены из обучения '+names(r.excluded)+'. Из '+fmt(r.retained)+
        ' оставшихся строк достаточно прочитать '+fmt(a.read)+'. Число парных сумм — '+a.files.length+
        '. Можно вычислить отдельные вклады участников '+names(a.exposed)+'.';
      if(r.history.count)el('reason').textContent='В новом пакете '+fmt(a.read)+' строк. Лимит — '+r.limit+'. Ниже показано, для скольких людей можно вычислить личный вклад.';
      el('includes').textContent='Строки участников — '+names(a.raw)+'. Файлы сумм — '+names(a.files)+
        '. Вычитаемые вклады — '+names(a.subtract)+'.';
      el('alternatives').replaceChildren(...r.possible.map(([visible,rows,n])=>
        element('p','Вычислимые вклады — '+visible+' · строк — '+fmt(rows)+' · файлов сумм — '+n)));
    }
    if(aggregate&&!blocked){
      const plan=r.plan;
      el('reason').textContent='В обучении останется строк — '+fmt(r.retained)+'. Исключены '+names(r.excluded)+
        '. На другом компьютере можно пересчитать модель по одной таблице сумм.';
      el('includes').textContent='Расчёт у отправителя по плану требует '+fmt(plan.local_rows)+
        ' отдельных строк и файлов пар — '+plan.local_pairs+
        '. Панель создаёт эти файлы из загруженной таблицы. Получателю передаётся только общий итог.';
    }
    const group=[];
    if(r.fast && r.least && r.fast.read!==r.least.read) {
      for(const [label,a] of [['Меньше раскрытия',r.least],['Меньше строк',r.fast]]) {
        const block=element('div','');
        block.append(element('h4',label),element('strong',fmt(a.read)+' строк'),
          element('p','Вычислимые вклады — '+names(a.exposed)));
        if(a.exposed.length>r.cap) {
          block.append(element('b','Выше лимита'));
          block.className='over';
        } else if(r.plan && a.read===r.plan.read) {
          block.append(element('b','Выбрано'));
          block.className='chosen';
        }
        group.push(block);
      }
    }
    el('options').replaceChildren(...group);
    el('order').hidden=aggregate;
    el('order').textContent='Порядок в кольце — '+r.order.join(' → ')+' → '+r.order[0]+'.';
    el('map').textContent='Пары по номерам файлов. '+r.order.map((v,j)=>
      (j+1)+') '+v+' и '+r.order[(j+1)%8]).join(' · ')+'.';
    el('now').textContent=aggregate?'Сверить с переобучением':'Восстановить здесь';
    el('ready').hidden=blocked;
    el('result').hidden=false;
    el('result').focus();
  }
  form.addEventListener('submit',evt=>{
    evt.preventDefault();
    clear();
    const n=el('drop').querySelectorAll('input:checked').length;
    if(n<1||n>3)return error('error','Исключите от одного до трёх участников.');
    if(!validRecipient())return;
    const args={recipient:el('recipient').value.trim(),dataset:el('source').value,csv:'',drop:selected('drop'),lost:selected('lost'),
      blocked:selected('block'),protect:el('protect').checked?'1':'0',cap:el('cap').value};
    const file=el('file').files[0];
    if(args.dataset==='csv'&&(!file||!file.size||file.size>1500000))
      return error('error','Выберите непустую таблицу до 1,5 МБ.');
    perform('Выбираем допустимые файлы…',async()=>{
      if(args.dataset==='csv')args.csv=await file.text();
      bundle=await request(el('total').checked?'reader-total-prepare':'reader-prepare',args);
      prepared={...args,revision:bundle.revision};
      display(bundle);
    },'error');
  });
  el('example').addEventListener('click',()=>{
    const who=el('recipient').value;
    form.reset();
    el('recipient').value=who;
    el('parts').checked=true;
    for(const id of ['drop','block']) for(const n of el(id).querySelectorAll('input'))
      n.checked=(id==='drop'?['1','3']:['5','8']).includes(n.value);
    synchronize();
    el('cap').value='4';
    el('availability').open=true;
    form.requestSubmit();
  });
  function validRecipient(){
    if(/^[a-zа-яё0-9][a-zа-яё0-9_-]{0,39}$/iu.test(el('recipient').value.trim()))return true;
    error('error','Введите код получателя из букв русского или латинского алфавита и цифр, без пробелов. Допустимы дефис и подчёркивание внутри кода.');
    return false;
  }
  function renderHistory(h){
    el('hist').textContent=h.count?'Учтено пакетов — '+h.count+'. Лимит раскрытия — '+h.limit+
      '. Из обучения исключены '+names(h.excluded)+'. Вычислимы вклады — '+names(h.exposed)+
      '. Открыты строки — '+names(h.raw)+'. Файлы пар — '+names(h.files)+'. Разных общих сумм — '+h.total_groups+'.':
      'В журнале пока нет выдач для этого получателя и таблицы. Если вы уже передавали данные, сначала добавьте старые пакеты.';
  }
  function metrics(target,before,naive,after){
    target.replaceChildren();
    for(const [heading,owners] of [['До выдачи',before],['Без учёта истории',naive],['С учётом истории',after]]){
      const box=element('div','');
      box.append(element('span',heading),element('strong',owners?String(owners.length):'Отказ'),
        element('small',owners?names(owners):'Нет выдачи'));
      target.append(box);
    }
  }
  for(const [id,key] of [['loss','lost'],['delete','delete'],['stop','stopped']]){
    el(id).addEventListener('click',()=>perform('Проверяем вторую передачу…',async()=>{
      const d=await request('reader-example',{case:key}),target=el('lesson');
      const title={lost:'Три дополнительные строки сохраняют лимит',delete:'Разность выдаёт вклад № 2',stopped:'Нельзя удержать лимит в один вклад'};
      const note={lost:'Вместо 343 строк участника № 1 программа берёт 346 строк участника № 4 и другие пары. В обоих случаях получается одна и та же модель. Получатель по-прежнему видит только вклад № 4.',
        delete:'Из предыдущей общей суммы можно вычесть новую и получить вклад № 2. Выдача остановлена.',
        stopped:'Теперь недоступна нужная пара. Все допустимые варианты открыли бы больше одного вклада. Второй пакет не выдаётся.'};
      const table=element('div','');
      table.className='pool-metrics';
      metrics(table,d.before,d.naive,d.status==='READY'?d.after:null);
      target.replaceChildren(element('h4',title[key]),element('p','Число вычислимых личных вкладов'),table,element('p',note[key]));
      target.hidden=false;
      target.focus();
    },'error'));
  }
  el('register').addEventListener('click',()=>{
    clear();
    if(!validRecipient())return;
    const file=el('old').files[0], digest=el('hash').value.trim().toLowerCase();
    if(!file||!file.size||file.size>800000||!/^[a-f0-9]{64}$/.test(digest))
      return error('error','Укажите пакет .esm до 800 КБ и все 64 символа SHA-256.');
    perform('Сверяем старую выдачу…',async()=>{
      const dataset=el('source').value;
      const csvFile=el('file').files[0];
      if(dataset==='csv'&&(!csvFile||!csvFile.size||csvFile.size>1500000))
        throw new Error('Сначала выберите исходную таблицу до 1,5 МБ.');
      const csv=dataset==='csv'?await csvFile.text():'';
      const packet=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());
      const obj=await request('reader-import',{dataset,csv,recipient:el('recipient').value.trim(),packet,digest});
      const msg=el('added');
      msg.textContent=(obj.duplicate?'Файл уже был учтён. ':'Выдача добавлена. ')+
        'Всего пакетов — '+obj.history.count+'. Можно вычислить вклады — '+names(obj.history.exposed)+'. '+
        (obj.violation?'История нарушает ограничения. Новая выдача остановлена.':'Пересчитайте план.');
      msg.classList.toggle('reader-warn',obj.violation);
      el('old').value=el('hash').value='';
      msg.hidden=false;
      msg.focus();
    },'error');
  });
  el('download').addEventListener('click',()=>{
    if(!prepared||!bundle?.plan)return;
    perform('Проверяем историю и записываем выдачу…',async()=>{
      let result;
      try { result=await request(bundle.mode==='total'?'reader-total-issue':'reader-issue',prepared); }
      catch(err){clear();throw err;}
      prepared.revision=result.revision;
      bundle.digest=result.digest;
      renderHistory(result.history);
      el('count').textContent=(result.duplicate?'Этот пакет уже учтён. ':'Выдача учтена. ')+'Отдельно передайте SHA-256';
      el('digest').textContent=result.digest;
      el('download').textContent='Скачать ещё раз';
      el('saved').hidden=el('copy').hidden=false;
      const a=document.createElement('a');
      a.href=URL.createObjectURL(new Blob([result.packet],{type:'application/octet-stream'}));
      a.download='EraSeMap-'+result.digest.slice(0,12)+'.esm';
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    },'error');
  });
  el('copy').addEventListener('click',async()=>{
    if(!bundle?.digest)return;
    try {
      await navigator.clipboard.writeText(bundle.digest);
      el('copied').textContent='Сумма скопирована.';
    } catch {
      el('copied').textContent='Выделите и скопируйте SHA-256 над кнопками.';
    }
  });
  function restore(answer) {
    received=answer;
    el('audit').hidden=answer.mode!=='total'||Boolean(answer.refit);
    const p=answer.plan;
    el('summary').textContent='Исключены участники '+names(answer.excluded)+'. В обучении осталось строк — '+
      fmt(answer.retained)+'. В расчёт переданы строки участников '+names(p.raw)+' и файлы '+names(p.files)+'.';
    el('exposure').textContent=p.exposed.length?'Отдельные суммы участников '+names(p.exposed)+
      '. Непосредственно прочитано строк — '+fmt(p.read)+'.':'Из переданных парных сумм нельзя линейно выделить вклад одного участника.';
    el('info').textContent='Получатель сверил SHA-256, проверил состав пакета и рассчитал модель в отдельном процессе. Эталон для сравнения не использовался.';
    if(answer.mode==='total'){
      el('summary').textContent='Модель восстановлена по общей сумме. Исключены '+names(answer.excluded)+
        '. В обучении осталось строк — '+fmt(answer.retained)+'.';
      el('exposure').textContent='В файле нет исходных строк и парных сумм. По одному такому итогу нельзя линейно выделить вклад участника. Ранее полученные данные могут изменить вывод.';
      el('info').textContent='SHA-256 совпала. Получатель проверил формат и пересчитал модель. Проверить по одному итогу, какие строки отправитель использовал для расчёта, нельзя.';
    }
    el('checked').hidden=!answer.refit;
    if(answer.refit){
      const v=answer.refit;
      el('check-rows').textContent=fmt(v.retained)+' строк';
      el('check-extra').textContent='Ещё '+fmt(v.extra);
      el('info').textContent='Таблица сумм и параметры совпали с полным пересчётом у отправителя. Для повторной проверки добавлены первые контрольные строки. Исходная модель не менялась. Файл занимает '+fmt(v.bytes)+' байт.';
    }
    el('output').hidden=false;
    el('output').focus();
    el('output').scrollIntoView({block:'start'});
  }
  el('now').addEventListener('click',()=>{
    if(!prepared||!bundle?.plan)return;
    forgetOutput();
    perform('Восстанавливаем по пакету…',async()=>{
      try { restore(await request(bundle.mode==='total'?'reader-total-local':'reader-local',prepared)); }
      catch(err){ clear();throw err; }
    },'error');
  });
  incoming.addEventListener('submit',evt=>{
    evt.preventDefault();
    forgetOutput();
    const file=el('packet').files[0],digest=el('pin').value.trim().toLowerCase();
    if(!file||!file.size||file.size>800000)return error('invalid','Выберите непустой пакет .esm до 800 КБ.');
    if(!/^[a-f0-9]{64}$/.test(digest))return error('invalid','Введите 64 символа SHA-256.');
    perform('Сверяем пакет и восстанавливаем…',async()=>{
      const packet=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());
      const actual=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(packet))),
        x=>x.toString(16).padStart(2,'0')).join('');
      if(actual!==digest)throw new Error('SHA-256 не совпала. Восстановление остановлено.');
      restore(await request('reader-open',{packet,digest}));
    },'invalid');
  });
  el('audit').addEventListener('click',()=>{
    if(received?.mode!=='total'||received.refit)return;
    const ownerIDs=received.excluded, sha=received.pin, files=el('packet').files;
    el('fork').click();
    get('fork-form').reset();
    get('fork-case').value='packet';
    get('fork-case').dispatchEvent(new Event('change',{bubbles:true}));
    get('fork-packet').files=files;
    get('fork-pin').value=sha;
    for (const c of get('fork-owners').querySelectorAll('input')) c.checked=ownerIDs.includes(Number(c.value));
    get('fork-source').focus();
  });
  el('report').addEventListener('click',()=>{
    if(!received)return;
    const {model,...report}=received;
    downloadReport(report,'EraSeMap-reader.json');
  });
  el('model').addEventListener('click',()=>{
    if(received)downloadReport(received,'EraSeMap-model.json');
  });
})();
