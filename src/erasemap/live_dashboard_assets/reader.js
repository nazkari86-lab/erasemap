'use strict';

(() => {
  const el=k=>get('reader-'+k), names=xs=>xs.length?'№ '+xs.join(', '):'нет';
  const form=el('form'), incoming=el('in');
  const fmt=n=>n.toLocaleString('ru-RU');
  const tabs={demo:'comparison',make:'create',receive:'open'};
  const selected=id=>[...el(id).querySelectorAll('input:checked')].map(n=>n.value).join(',');
  let bundle, received;
  function forgetOutput() {
    received=null;
    el('output').hidden=el('invalid').hidden=true;
    for(const k of ['summary','exposure','info']) el(k).textContent='';
  }
  function clear() {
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
      (key==='demo'?get('repair-source'):el(key==='make'?'source':'packet')).focus();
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
    el('source').value='mhealth';
    el('availability').open=false;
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
  function display(r) {
    const blocked=r.status!=='READY';
    const lead={
      READY:'Пакет готов',
      BLOCKED:'Передача раскрыла бы защищённые суммы',
      UNAVAILABLE:'Данных недостаточно для восстановления',
      LIMIT:'Заданного лимита недостаточно'
    };
    el('title').textContent=lead[r.status];
    el('result').classList.toggle('stop',blocked);
    if(blocked) {
      el('reason').textContent=(r.status==='LIMIT'?
        'Минимальное число раскрываемых вкладов — '+r.minimum+'. Лимит — '+r.cap+'.':
        r.status==='BLOCKED'?'С доступными файлами можно было бы вычислить отдельные суммы людей, чьи строки закрыты.':
        'При этих потерях разрешённые суммы и строки не покрывают всех оставшихся участников.')+
        ' Пакет не создан. Ограничения сохранены.';
    } else {
      const a=r.plan;
      el('reason').textContent='Исключены из обучения '+names(r.excluded)+'. Из '+fmt(r.retained)+
        ' оставшихся строк достаточно прочитать '+fmt(a.read)+'. Число парных сумм — '+a.files.length+
        '. Можно вычислить отдельные вклады участников '+names(a.exposed)+'.';
      el('digest').textContent=r.digest;
      el('includes').textContent='Строки участников — '+names(a.raw)+'. Файлы сумм — '+names(a.files)+
        '. Вычитаемые вклады — '+names(a.subtract)+'.';
      el('alternatives').replaceChildren(...r.possible.map(([visible,rows,n])=>
        element('p','Вычислимые вклады — '+visible+' · строк — '+fmt(rows)+' · файлов сумм — '+n)));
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
    el('order').textContent='Порядок в кольце — '+r.order.join(' → ')+' → '+r.order[0]+'.';
    el('map').textContent='Пары по номерам файлов. '+r.order.map((v,j)=>
      (j+1)+') '+v+' и '+r.order[(j+1)%8]).join(' · ')+'.';
    el('ready').hidden=blocked;
    el('result').hidden=false;
    el('result').focus();
  }
  form.addEventListener('submit',evt=>{
    evt.preventDefault();
    clear();
    const n=el('drop').querySelectorAll('input:checked').length;
    if(n<1||n>3)return error('error','Исключите от одного до трёх участников.');
    const args={dataset:el('source').value,csv:'',drop:selected('drop'),lost:selected('lost'),
      blocked:selected('block'),protect:el('protect').checked?'1':'0',cap:el('cap').value};
    const file=el('file').files[0];
    if(args.dataset==='csv'&&(!file||!file.size||file.size>1500000))
      return error('error','Выберите непустую таблицу до 1,5 МБ.');
    perform('Выбираем допустимые файлы…',async()=>{
      if(args.dataset==='csv')args.csv=await file.text();
      bundle=await request('reader-prepare',args);
      display(bundle);
    },'error');
  });
  el('example').addEventListener('click',()=>{
    form.reset();
    for(const id of ['drop','block']) for(const n of el(id).querySelectorAll('input'))
      n.checked=(id==='drop'?['1','3']:['5','8']).includes(n.value);
    synchronize();
    el('cap').value='4';
    el('availability').open=true;
    form.requestSubmit();
  });
  el('download').addEventListener('click',()=>{
    if(!bundle?.packet)return;
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([bundle.packet],{type:'application/octet-stream'}));
    a.download='EraSeMap-'+bundle.digest.slice(0,12)+'.esm';
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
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
  async function restore(packet,digest) {
    const answer=await request('reader-open',{packet,digest});
    received=answer;
    const p=answer.plan;
    el('summary').textContent='Исключены участники '+names(answer.excluded)+'. В обучении осталось строк — '+
      fmt(answer.retained)+'. В расчёт переданы строки участников '+names(p.raw)+' и файлы '+names(p.files)+'.';
    el('exposure').textContent=p.exposed.length?'Отдельные суммы участников '+names(p.exposed)+
      '. Непосредственно прочитано строк — '+fmt(p.read)+'.':'Из переданных парных сумм нельзя линейно выделить вклад одного участника.';
    el('info').textContent='Контрольная сумма совпала. Получатель проверил состав пакета и рассчитал модель в отдельном процессе. Эталон для сравнения не использовался.';
    el('output').hidden=false;
    el('output').focus();
    el('output').scrollIntoView({block:'start'});
  }
  el('now').addEventListener('click',()=>{
    if(!bundle?.packet)return;
    forgetOutput();
    perform('Восстанавливаем по пакету…',()=>restore(bundle.packet,bundle.digest),'error');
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
      await restore(packet,digest);
    },'invalid');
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
