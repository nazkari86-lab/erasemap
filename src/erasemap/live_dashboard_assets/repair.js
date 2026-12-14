'use strict';

(() => {
  const el = name => get('repair-' + name);
  const form = el('form'), output = el('result'), alert = el('alert');
  const fmt = value => value.toLocaleString('ru-RU');
  let report;
  for (let i=1; i<=8; i++) el('loss').add(new Option('Файл № '+i,String(i)));
  function clear() {
    report = null;
    output.hidden = alert.hidden = true;
    el('more').open = false;
  }
  function owners() {
    const dataset = el('source').value;
    const list = dataset==='har'?[1,3,5,6,7,8,11,14]:[1,2,3,4,5,6,7,8];
    el('upload').hidden = dataset!=='csv';
    el('file').value = '';
    el('owners').replaceChildren(...list.map((id,i)=>{
      const input = document.createElement('input');
      input.type='checkbox';
      input.value=String(id);
      input.defaultChecked=i===0;
      input.checked=i===0;
      const label = document.createElement('label');
      label.append(input, '№ '+id);
      return label;
    }));
  }
  owners();
  el('source').addEventListener('change',owners);
  for (const action of ['input','change','reset']) form.addEventListener(action,clear);
  form.addEventListener('reset',()=>{
    el('source').value='mhealth';
    owners();
  });

  function problem(text) {
    alert.textContent=text;
    alert.hidden=false;
    alert.focus();
  }
  function render(r) {
    const n = r.control, now=r.before.changed, later=r.continued.changed;
    el('info').textContent='Исключены участники № '+r.fields.excluded.split(',').join(', ')+
      ' · в обучении было '+fmt(r.training)+', осталось '+fmt(r.retained);
    el('title').textContent=now===0&&later>0?'Сбой проявился при дообучении':
      now>0?'После восстановления ответы изменились':'На этих примерах классы совпали';
    el('summary').textContent='После исправления суммы, нормализация и коэффициенты совпали с полным обучением без исключённых участников.';
    const boxes=[];
    for(const [title,left,right] of [['Сразу после восстановления',r.before,r.after],
      ['После добавления строк · '+r.batch,r.continued,r.repaired]]){
      const block=element('div','');
      block.append(element('h4',title),element('p','Расхождения с эталоном'));
      const line=element('div','');
      line.className='repair-diff';
      const l=element('span','До исправления'), rr=element('span','После');
      l.append(element('strong',fmt(left.changed)));
      rr.append(element('strong',fmt(right.changed)));
      if(left.changed) l.classList.add('alert');
      line.append(l,element('b','→'),rr);
      block.append(line);
      boxes.push(block);
    }
    el('chart').replaceChildren(...boxes);
    el('basis').textContent='Контрольных примеров — '+fmt(n)+'. Верно распознано эталоном — '+fmt(r.accuracy)+
      '. Обе модели повторно получают одинаковые разрешённые строки. До исправления расчёт идёт от старых сумм, после — от восстановленных. Совпадение классов не доказывает удаление.';
    const info=r.receipt;
    el('reads').textContent='При восстановлении прочитано '+fmt(info.read)+' из '+fmt(r.retained)+
      ' разрешённых строк. Открыто файлов — '+info.files.length+' из 8. При потере самого важного файла понадобилось бы '+fmt(info.worst)+' строк.';
    el('total').textContent='Для этого удаления при дублировании нужно '+fmt(r.duplicate_cost)+
      ' строк. Восемь файлов сумм занимают '+fmt(r.size)+' байт без описания архива.';
    const used=new Map(info.files), list=[];
    r.slots.forEach(([a,b],i)=>{
      const line=element('div','');
      const drop=r.fields.excluded.split(',').map(Number);
      const status=drop.includes(a)||drop.includes(b)?'Исключён':
        Number(r.fields.loss)===i+1?'Потерян':used.has(i)?'Прочитан':'Не нужен';
      if(used.has(i)) line.className='used';
      line.append(element('span','№ '+(i+1)+' · '+a+' и '+b),element('b',status));
      list.push(line);
    });
    el('slots').replaceChildren(...list);
    const signed=info.raw.map(([i,k])=>(k<0?'вычесть':'добавить')+' вклад № '+r.people[i]+' ('+fmt(r.counts[i])+')');
    el('raw').textContent=signed.length?'По отдельным строкам нужно '+signed.join(', ')+'.':'Достаточно парных сумм.';
    const sample=r.continued.examples;
    el('examples').textContent=sample.length?'Примеры после продолжения обучения, эталон → старая копия. '+
      sample.map(([i,a,b])=>'№ '+i+' · '+a+' → '+b).join(', ')+'.':'После продолжения обучения отличий в классах нет.';
    output.hidden=false;
    output.focus();
  }
  form.addEventListener('submit',evt=>{
    evt.preventDefault();
    clear();
    const selected=[...el('owners').querySelectorAll(':checked')].map(box=>box.value);
    if(!selected.length || selected.length>3) return problem('Выберите от одного до трёх участников.');
    const upload=el('source').value==='csv', file=el('file').files[0];
    if(upload && (!file||!file.size||file.size>1500000)) return problem('Выберите непустой CSV до 1,5 МБ.');
    const args={dataset:el('source').value,excluded:selected.join(','),loss:el('loss').value,
      policy:el('policy').value,fault:el('fault').value,csv:''};
    run('Восстанавливаем модель и сверяем с полным обучением…',async()=>{
      const controls=[...form.querySelectorAll('input,select')];
      controls.forEach(c=>c.disabled=true);
      try {
        if(upload) args.csv=await file.text();
        report=await request('repair',args);
        render(report);
      } catch(err) {
        problem(err.message);
      } finally {
        controls.forEach(c=>c.disabled=false);
      }
    });
  });
  el('template').addEventListener('click',()=>{
    const rows=['owner,class,x1,x2'];
    for(let id=1;id<=10;id++) for(let j=0;j<6;j++)
      rows.push([id,j%2+1,id*80-400+j*61,(j%2?1:-1)*(j+1)*180+id*10].join(','));
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([rows.join('\n')+'\n'],{type:'text/csv;charset=utf-8'}));
    a.download='EraSeMap-example.csv';
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  });
  el('save').addEventListener('click',()=>{
    if(report&&!output.hidden) downloadReport(report,'EraSeMap-repair.json');
  });
})();
