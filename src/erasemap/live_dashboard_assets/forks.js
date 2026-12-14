'use strict';

(() => {
  const el = k => get('fork-'+k), fmt = v => v.toLocaleString('ru-RU');
  const form = el('form'), result = el('result');
  const titles = {C:'По одному признаку', E:'Вместе · равный объём', D:'Все признаки вместе',
    C32:'По одному · 32 повтора', D32:'Вместе · 32 повтора'};
  const levels = ['full','10','8','6','4'];
  let report;
  function clear() {
    report = null;
    result.hidden = el('alert').hidden = true;
    el('more').open = el('control').open = false;
  }
  function owners(ids=[1]) {
    const all = el('source').value==='har' ? [1,3,5,6,7,8,11,14] : [1,2,3,4,5,6,7,8];
    el('upload').hidden = el('source').value!=='csv';
    el('file').value='';
    el('owners').replaceChildren(...all.map(id=>{
      const label=element('label',''), input=document.createElement('input');
      input.type='checkbox';
      input.value=String(id);
      input.defaultChecked=input.checked=ids.includes(id);
      label.append(input,'№ '+id);
      return label;
    }));
  }
  const selected = () => [...el('owners').querySelectorAll(':checked')].map(c=>Number(c.value));
  owners();
  el('source').addEventListener('change',()=>owners(selected()));
  el('case').addEventListener('change',()=>{
    el('attach').hidden=el('case').value!=='packet';
    el('pin').value=el('packet').value='';
  });
  form.addEventListener('reset',()=>{
    el('source').value='chest';
    el('attach').hidden=true;
    owners();
    clear();
  });
  for (const ev of ['input','change']) form.addEventListener(ev,clear);
  el('template').addEventListener('click',()=>get('repair-template').click());
  function warn(msg) {
    el('alert').hidden=false;
    el('alert').textContent=msg;
    el('alert').focus();
  }
  function draw(r) {
    const bad=r.exact==='DIFFERENT', visible=r.visible==='DIFFERENT', k=r.methods.D.copies;
    result.dataset.tone=bad?'warning':'good';
    el('title').textContent=bad?(r.after.changed && !r.before.changed ?
      'Расхождение проявилось при дообучении':'В копии другие суммы для обучения') :
      'Суммы совпали с полным пересчётом';
    el('summary').textContent=el('source').selectedOptions[0].textContent+' · исключены № '+
      r.fields.excluded.split(',').join(', ')+'. В эталоне '+fmt(r.retained)+
      ' строк, в копии '+fmt(r.loaded)+'. Сравнили ответы на '+fmt(r.test)+' примерах.';
    el('print-detail').textContent='Проверка · '+el('case').selectedOptions[0].textContent+
      '. Точность · '+el('places').selectedOptions[0].textContent.toLowerCase()+
      '. Суммы обучения '+(bad?'различаются.':'совпали с эталоном.');
    el('flow').replaceChildren(...[
      ['Сразу после удаления',r.before.changed],['После добавления '+r.batch+' строк',r.after.changed],
      ['После пересчёта без удалённых',r.repaired.changed]
    ].map(([label,n])=>{
      const item=element('div','');
      item.append(element('span',label),element('strong',fmt(n)),element('small','отличий от эталона'));
      if(n) item.classList.add('diff');
      return item;
    }));
    el('example').textContent='Для дообучения повторили первые '+r.batch+' оставшихся строк. '+
      'Для исправления заново вычли вклад исключённых из исходных сумм. Исправление выполнено в отдельной копии.';
    el('reason').textContent=visible?'После пробных обновлений параметры отличаются.':
      (bad?'По этим параметрам ошибку не видно. Точная сверка сумм её обнаружила.':
       'Различий в параметрах не видно. Здесь совпадение дополнительно подтверждено точной сверкой сумм.');
    el('grid').replaceChildren(...levels.map(key=>{
      const node=element('div',''), n=r.observed[key];
      node.append(element('span',key==='full'?'Без округления':key+' знаков'),
        element('b',fmt(n)+' из '+k));
      if(key===r.fields.places)node.classList.add('picked');
      return node;
    }));
    el('note').textContent='Показано, сколько пробных копий дали другие параметры при изменении всех признаков вместе. '+
      'Совпадения после округления недостаточно, чтобы подтвердить удаление.';
    el('methods').replaceChildren(...Object.entries(titles).map(([key,name])=>{
      const v=r.methods[key], box=element('div','');
      const score=v.error===null?'Нет решения':v.error.toExponential(2).replace('.',',');
      box.append(element('strong',name),element('span',fmt(v.added)+' строк на копию · объём изменений '+fmt(v.energy)),
        element('b',v.passed?'Порог пройден':'Порог не пройден'),
        element('span','Ошибка на строку · '+score+(v.exact_size?'':' · число строк не совпало')));
      return box;
    }));
    el('truth').textContent=(bad?'Точные целочисленные суммы различаются. ':'Точные целочисленные суммы совпадают. ')+
      'Верных ответов сразу после удаления у копии '+fmt(r.before.candidate_correct)+', у эталона '+fmt(r.before.correct)+
      '. После добавления строк у копии '+fmt(r.after.candidate_correct)+', у эталона '+fmt(r.after.correct)+
      ' из '+fmt(r.test)+'. Различие моделей не всегда означает ошибку классификации. Совпадение сумм не доказывает отсутствие исходных строк в других хранилищах.';
    result.hidden=false;
    result.focus();
    result.scrollIntoView({block:'start'});
  }
  form.addEventListener('submit',evt=>{
    evt.preventDefault();
    clear();
    const group=selected();
    if(group.length<1||group.length>3)return warn('Выберите от одного до трёх участников.');
    const args={dataset:el('source').value, excluded:group.join(','), places:el('places').value,
      fault:el('case').value,csv:'',packet:'',digest:''};
    const file=el('file').files[0], pack=el('packet').files[0];
    if(args.dataset==='csv'&&(!file||!file.size||file.size>1500000))
      return warn('Выберите непустой файл CSV до 1,5 МБ.');
    if(args.fault==='packet'){
      args.digest=el('pin').value.trim().toLowerCase();
      if(!pack||!pack.size||pack.size>40000||!/^[a-f0-9]{64}$/.test(args.digest))
        return warn('Выберите файл с общей суммой до 40 КБ и укажите 64 символа SHA-256.');
    }
    run('Сравниваем копии и переобучаем модель…',async()=>{
      const fields=[...form.querySelectorAll('input,select')];
      fields.forEach(x=>x.disabled=true);
      el('working').hidden=false;
      try {
        const read=async f=>new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await f.arrayBuffer());
        if(args.dataset==='csv')args.csv=await read(file);
        if(args.fault==='packet')args.packet=await read(pack);
        report=await request('forks',args);
        draw(report);
      } catch (err) {
        warn(err instanceof TypeError?'Не удалось прочитать данные или получить ответ панели.':err.message);
      } finally {
        el('working').hidden=true;
        fields.forEach(x=>x.disabled=false);
      }
    });
  });
  el('save').addEventListener('click',()=>{
    if(report&&!result.hidden)downloadReport(report,'EraSeMap-forks.json');
  });
  el('print').addEventListener('click',()=>{
    if(!report||result.hidden)return;
    document.body.classList.add('fork-print');
    window.print();
  });
  window.addEventListener('afterprint',()=>document.body.classList.remove('fork-print'));
})();
