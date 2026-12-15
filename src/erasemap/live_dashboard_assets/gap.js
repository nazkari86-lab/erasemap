'use strict';

(() => {
  const el = name => get('gap-' + name);
  const form = el('form'), output = el('result'), live = el('live-form'), external = el('live-output');
  const keys = ['seed','speaker','first','second','source','scope','budget'];
  const arms = {passive:'Без нового шага', coast:'Нулевой градиент', ordinary:'Обычный шаг',joint:'До и после шага'};
  const title = {
    INCONSISTENT:'Расхождение', INCONCLUSIVE:'Есть объяснение', UNVERIFIED:'Недостаточно данных'
  };
  let last = null;
  function options(id, values, selected) {
    for (const value of values) el(id).add(new Option(String(value), String(value),
      value === selected, value === selected));
  }
  function setup() {
    const digits = el('data').value==='optdigits';
    el('seed').replaceChildren();
    el('speaker').replaceChildren();
    el('unit').textContent = digits?'Группа изображений':'Диктор';
    options('seed',digits?[2083,2099,2111,2129]:[1877,1949,2017,2081],digits?2083:1877);
    options('speaker',digits?[1,2,3,4,5,6,7,8]:[1,2,3,4,5,6],4);
  }
  setup();
  el('data').addEventListener('change',setup);
  form.addEventListener('reset',()=>queueMicrotask(setup));
  options('first',[1,2,3,4,5,6,7,8],6);
  options('second',[1,2,3,4,5,6,7,8],5);

  function describe(a) {
    if (a.status==='UNVERIFIED') return 'Уточните, все ли допустимые варианты вошли в список. Вывод отложен.';
    if (a.witness) return 'Чтобы исключить все варианты, достаточно ответов № ' +
      a.witness.map(j=>j+1).join(', ') + '. Это самый короткий набор в этой проверке.';
    return (a.paths?'Возможные порции — ':'Подходящие варианты — ') +
      a.possible.map(i=>a.paths?'№ '+a.paths[i]:i===0?'рабочая версия':'строка '+i).join(', ') + '.';
  }

  function details(a) {
    const box = document.createElement('details');
    box.append(element('summary','Посмотреть ответы и отличия'));
    const key = element('p','Слева направо идут ответы по порядку. Подчёркнутые классы отличаются от ответа копии.' +
      (a.witness?' Рамка отмечает минимальный набор.':''));
    key.className = 'field-help';
    box.append(key);
    if (a.arm==='joint') box.append(element('p','Порядок проверки — '+
      a.points.map(v=>v<a.before_width?'до':'после').join(', ')+'.'));
    function row(name, values, i) {
      const block = element('div','');
      block.className = 'gap-row';
      block.append(element('span',name));
      const seq = element('div','');
      seq.className = 'gap-seq';
      values.forEach((v,j)=>{
        const cell = element('span',String(v));
        const diff = v!==a.observed[j], chosen = a.witness && a.witness.includes(j);
        if (diff) cell.classList.add('diff');
        if (chosen) cell.classList.add('chosen');
        const hint = 'Ответ '+(j+1)+' · класс '+v+(diff?' · отличается':'')+(chosen?' · входит в набор':'');
        cell.title = hint;
        cell.setAttribute('role','img');
        cell.setAttribute('aria-label',hint);
        seq.append(cell);
      });
      block.append(seq);
      if (i>=0) {
        const note = element('small','Отличий — '+a.distances[i]+(a.possible.includes(i)?' · подходит':''));
        block.append(note);
      }
      box.append(block);
    }
    row('Ответы копии',a.observed,-1);
    a.matrix.forEach((r,i)=>row(a.paths ? 'Порция № '+a.paths[i] : i?'Строка '+i:'Рабочая версия',r,i));
    return box;
  }

  function clear() {
    last = null;
    output.hidden = true;
    el('arms').replaceChildren();
  }
  for (const action of ['input','change','reset']) form.addEventListener(action,clear);
  function render(result) {
    const f = result.fields;
    const hits = result.arms.filter(a=>a.status==='INCONSISTENT').length;
    const open = f.scope==='incomplete';
    el('context').textContent = el('unit').textContent+' № '+f.speaker+' · порции '+f.first+' → '+f.second+
      ' · веса '+f.seed+(f.change==='1'?' · изменён первый ответ':'');
    el('title').textContent = open ? title.UNVERIFIED : hits ?
      'Расхождение видно в '+hits+' из 4 проверок' :
      'Для каждого способа есть допустимое объяснение';
    el('reason').textContent = open ?
      'Список порций может быть неполным. Восстановите журнал или подтвердите все допустимые продолжения.' :
      f.source==='clean' ? 'Это контрольный пример после переобучения без выбранных данных. Допустимое объяснение сохраняется.' :
      'В опыте специально вернули старую память Adam. По одним ответам нельзя установить причину расхождения или доказать удаление.';
    for (const a of result.arms) {
      const block = element('section','');
      block.className = 'gap-arm ' + a.status;
      block.append(element('h4',arms[a.arm]), element('strong',title[a.status]),
        element('span','Получено ответов — '+a.observed.length+' из '+f.budget));
      if (a.arm==='joint') {
        const n=a.points.filter(v=>v<a.before_width).length;
        block.append(element('p','До обычного шага — '+n+', после — '+(a.points.length-n)+
          '. Для обеих копий должна подходить одна и та же порция.'));
      }
      if (!open) block.append(element('p',describe(a)));
      block.append(details(a));
      el('arms').append(block);
    }
    output.hidden = false;
    output.focus();
  }
  form.addEventListener('submit',event=>{
    event.preventDefault();
    clear();
    run('Сверяем три варианта продолжения обучения…', async ()=>{
      const args = Object.fromEntries(keys.map(k=>[k,el(k).value]));
      args.change = el('change').checked?'1':'0';
      const selects = [...form.querySelectorAll('select,input')];
      selects.forEach(q=>q.disabled=true);
      try {
        last = await request('gap',args);
        render(last);
      } finally {
        selects.forEach(q=>q.disabled=false);
      }
    });
  });
  el('save').addEventListener('click',()=>{
    if (last && !output.hidden) downloadReport(last,'EraSeMap-steps.json');
  });

  function hide() {
    external.hidden = true;
    external.replaceChildren();
  }
  const scope=el('live-scope'), confirm=el('confirm'), paths=el('paths'), other=el('other');
  const sample=()=>['sample','modes'].includes(scope.value);
  const lines=text=>text.split(/\r?\n/).filter(s=>s.trim());
  const classicPathHelp=el('path-help').textContent;
  function changeMode() {
    hide();
    confirm.checked=false;
    const two=scope.value==='modes';
    el('sample-box').hidden=!sample();
    el('second-rows').hidden=!two;
    el('trainer').hidden=!two;
    el('pin').value='';
    el('path-label').textContent=two?'Первый режим':sample()?'Контрольные запуски':'Другие допустимые ответы';
    el('path-help').textContent=sample()?
      'Введите по одному классу от 0 до 9 на каждый пример в том же порядке, через запятую. Одинаковые ответы разных запусков сохраняйте.':classicPathHelp;
  }
  function invalidate() {
    scope.value='open';
    changeMode();
  }
  scope.addEventListener('change',changeMode);
  live.addEventListener('input',ev=>{
    if (ev.target===el('inputs') || ev.target===paths || ev.target===other) {
      if (!sample()) invalidate();
      confirm.checked=false;
    }
    hide();
  });
  live.addEventListener('reset',()=>queueMicrotask(invalidate));
  for (const id of ['audit-subject','model-connect','audit-checkpoint']) get(id).addEventListener('input',invalidate);
  function reject(text) {
    hide();
    external.append(element('p',text));
    external.hidden=false;
    external.focus();
  }
  function ranksText(a) {
    return a.worst+' из '+a.total;
  }
  function evidence(groups, outcomes) {
    const text=outcomes.map(([label,trial])=>{
      const info=trial.ranks.map((r,i)=>{
        const changed=r.replacement?' При замене ответа № '+(r.replacement[0]+1)+' на '+r.replacement[1]+'.':'';
        return 'Группа '+(i+1)+' · исходно '+r.original+' из '+r.total+', с допуском '+ranksText(r)+'.'+changed;
      });
      return [label+' · '+trial.observed.join(' '),...info].join('\n');
    });
    groups.forEach((rows,i)=>text.push('Группа '+(i+1)+'\n'+rows.map(v=>v.join(' ')).join('\n')));
    const panel=element('pre',text.join('\n\n'));
    panel.className='rank-lines';
    panel.tabIndex=0;
    panel.setAttribute('aria-label','Классы проверяемой модели и контрольных запусков');
    return panel;
  }
  function showLive(r) {
    const hit=r.status==='UNUSUAL';
    external.append(element('h3',hit?'Ответы копии необычны':'Недостаточно оснований для тревоги'),
      element('p','Рабочая версия '+r.live+' · '+r.baseline.join(' ')),
      element('p','Восстановленная версия '+r.copy+' · '+r.observed.join(' ')));
    r.ranks.forEach((v,i)=>{
      const group=element('div','');
      group.className='gap-arm '+(v.status==='UNUSUAL'?'INCONSISTENT':'UNVERIFIED');
      group.append(element('h4','Режим '+(i+1)),element('strong',ranksText(v)),
        element('p','Столько версий отклоняются не меньше копии, включая её саму. Ближайший контроль отличается в '+v.minimum+' позициях.'));
      external.append(group);
    });
    external.append(element('p','Порог 5 % для одной заранее заданной проверки. Сигнал возникает только при доле до 5 % включительно в каждом режиме. Учтено возможных ошибок в ответах копии — '+r.tolerance+'.'),
      element('p',hit?'Проверьте историю обучения. Причиной могут быть и другие изменения.':'Совпадение с обычным поведением не подтверждает удаление.'));
    const details=element('details','');
    details.append(element('summary','Ответы контрольных запусков'),evidence(r.calibration,[['Копия',r]]));
    external.append(details);
  }

  const study=get('rank-form'), out=get('rank-output'), data=get('rank-dataset');
  const fields=['dataset','context','example'];
  const cases={hand:[[4,4],[4,7]],digits:[[5,18],[2,1]],speech:[[3,9],[1,14]]};
  let saved=null;
  function clearStudy() {
    saved=null;
    get('rank-log').setAttribute('aria-expanded','false');
    get('rank-reviewed').hidden=true;
    out.hidden=true;
    out.querySelector('details').open=false;
  }
  function preset(index) {
    clearStudy();
    const [context,example]=cases[data.value][index];
    const count=data.value==='speech'?36:48;
    for (const [name,n,v] of [['context',count,context],['example',20,example]]) {
      const box=get('rank-'+name);
      box.replaceChildren();
      for (let i=1;i<=n;i++) box.add(new Option('№ '+i,String(i),i===v,i===v));
    }
  }
  preset(0);
  study.addEventListener('change',clearStudy);
  data.addEventListener('change',()=>preset(0));
  for(const [button,i] of [['alert',0],['miss',1]]) get('rank-'+button).addEventListener('click',()=>{
    preset(i);study.requestSubmit();
  });
  function display(r) {
    const titles=['Обычное обучение · 2 шага','Обычное обучение · 3 шага','Старые данные Adam · 2 шага','Старые данные Adam · 3 шага'];
    const rowBox=get('rank-rows');
    rowBox.replaceChildren();
    const missed=r.trials.slice(2).filter(t=>t.status!=='UNUSUAL').length;
    const falseAlarms=r.trials.slice(0,2).filter(t=>t.status==='UNUSUAL').length;
    const savedAlert=r.trials[1].ranks[0].status==='UNUSUAL' && r.trials[1].status!=='UNUSUAL';
    get('rank-title').textContent=falseAlarms?'Есть ложная тревога':missed?
      'Проверка пропустила '+(missed===1?'один сбой':'оба сбоя'):savedAlert?
      'Третий шаг объяснил ложную тревогу':'Оба сбоя обнаружены';
    const desc={digits:'Группа цифр',hand:'Участник',speech:'Диктор'}[r.fields.dataset];
    get('rank-context-note').textContent=desc+' № '+r.owner+' · начальные веса '+r.seed+' · серия '+r.fields.context+' · проверка '+r.fields.example+
      '. В итоге учитываются оба разрешённых режима.';
    r.trials.forEach((t,i)=>{
      const row=element('div','');
      row.className='rank-grid';
      row.append(element('b',titles[i]));
      t.ranks.forEach((q,n)=>{
        const item=element('span','');
        item.append(element('small','Контроль · '+(n+2)+' шага'),element('strong',ranksText(q)));
        if(q.status==='UNUSUAL')item.className='rank-hit';
        row.append(item);
      });
      const hit=t.status==='UNUSUAL';
      const label=element('b',hit?(i<2?'Ложная тревога':'Сбой замечен'):(i<2?'Без тревоги':'Пропуск'));
      if((i<2)===hit)label.className='rank-hit';
      row.append(label);
      rowBox.append(row);
    });
    get('rank-data').replaceChildren(evidence(r.calibration,r.trials.map((t,i)=>[titles[i],t])));
    out.hidden=false;
    out.focus();
  }
  study.addEventListener('submit',ev=>{
    ev.preventDefault();
    clearStudy();
    run('Сравниваем режимы дообучения…',async()=>{
      const body=Object.fromEntries(fields.map(n=>[n,get('rank-'+n).value]));
      const boxes=[...study.querySelectorAll('select')];
      boxes.forEach(q=>q.disabled=true);
      try {
        saved=await request('rank',body);
        display(saved);
      } finally {boxes.forEach(q=>q.disabled=false);}
    });
  });
  get('rank-save').addEventListener('click',()=>{
    if(saved&&!out.hidden)downloadReport(saved,'EraSeMap-modes.json');
  });
  get('rank-log').addEventListener('click',()=>{
    if (!saved || out.hidden) return;
    const block=get('rank-reviewed');
    block.hidden=!block.hidden;
    get('rank-log').setAttribute('aria-expanded',String(!block.hidden));
    if(block.hidden) return;
    const changed=saved.trials.filter((t,i)=>t.ranks[i%2].status!==t.status);
    const total=saved.trials.filter(t=>t.ranks[0].status!==t.ranks[1].status).length;
    block.replaceChildren(element('h4','Нужно записей журнала — '+total+' из 4'),
      element('p','В этом опыте число шагов известно заранее. При одинаковых выводах запись можно не запрашивать.'));
    for (const t of changed) {
      const i=saved.trials.indexOf(t);
      const msg=i<2?'Возникла ложная тревога':'Обнаружен пропущенный сбой';
      block.append(element('p',msg+' · '+(i%2+2)+' шага · '+ranksText(t.ranks[i%2])+'.'));
    }
    if (!changed.length) block.append(element('p','Уточнение не изменило выводы.'));
    block.focus();
  });

  function recordForm(response) {
    const box=element('section','');
    box.className='step-note';
    box.tabIndex=-1;
    external.append(box);
    if (!response.challenge) {
      box.append(element('strong','Выводы совпали. Запись журнала не требуется.'));
      return;
    }
    external.prepend(box);
    external.querySelector('h3').textContent='Исходный вывод · сигнал не подтверждён';
    box.append(element('h4','Один режим даёт сигнал, другой нет'),
      element('p','Без записи остаётся исходный вывод. Уточните число шагов по подписанному файлу от сервиса обучения.'));
    const label=element('label','Запись этого запуска (.esm)');
    const file=element('input','');
    file.id='gap-file';
    file.type='file';
    file.accept='.esm';
    label.append(file);
    const apply=element('button','Сверить с журналом');
    apply.id='gap-apply';
    apply.type='button';
    apply.className='button button--primary';
    const error=element('p','');
    error.setAttribute('role','alert');
    box.append(label,apply,error);
    const revision=auditRevision;
    apply.addEventListener('click',()=>{
      const item=file.files[0];
      if(!item || !item.size || item.size>4096 || !/\.esm$/i.test(item.name)) {
        error.textContent='Выберите файл .esm размером до 4 КБ.';
        file.focus();
        return;
      }
      auditRun('Проверяем подпись журнала…',async()=>{
        try {
          const record=await item.text();
          const verified=await request('audit-review',{revision,record,challenge:response.challenge});
          const alert=verified.status==='UNUSUAL';
          const initial=external.querySelector('h3');
          initial.textContent='До проверки журнала · сигнал не подтверждён';
          external.prepend(box);
          box.replaceChildren(element('h3',alert?'С учётом журнала есть сигнал':'Журнал объясняет различие'),
            element('p','Запись подтверждает только число шагов. Веса и память не сверялись. Шагов — '+verified.record.steps+
              '. В этом режиме результат — '+ranksText(verified.selected)+'.'),
            element('p',alert?'Проверьте состояние оптимизатора и данные обучения. Причина сигнала пока неизвестна.':
              'По этим ответам отклонение не выявлено. Это не доказывает удаление данных.'));
          const save=element('button','Скачать результат с записью');
          save.className='button button--quiet';
          save.type='button';
          save.addEventListener('click',()=>downloadReport(verified,'EraSeMap-reviewed.json'));
          box.append(save);
        } catch (err) {
          box.replaceChildren(element('strong','Журнал не подтверждён'),element('p',err.message));
        } finally {
          auditProgress.hidden=true;
          box.focus();
        }
      });
    });
  }

  live.addEventListener('submit',event=>{
    event.preventDefault();
    const inputs = el('inputs').value.split(/\r?\n/).filter(s=>s.trim());
    const groups=scope.value==='modes'?[paths.value,other.value]:[paths.value];
    const options=groups.flatMap(lines);
    if (sample() && groups.some(g=>lines(g).length<19))
      return reject('Нужно не менее 19 отдельных контрольных запусков для каждого режима.');
    if (sample() && !confirm.checked)
      return reject('Проверьте условия для контрольных запусков перед сравнением.');
    if (options.length>255 || options.some(s=>s.split(',').length!==inputs.length ||
        s.split(',').some(v=>!/^\d$/.test(v.trim())))) {
      hide();
      external.append(element('p','Укажите по одной цифре на каждый пример через запятую. До 255 вариантов.'));
      external.hidden=false;
      external.focus();
      return;
    }
    auditRun('Сверяем копию с допустимыми вариантами…',async ()=>{
      hide();
      try {
        const pin=scope.value==='modes'?el('pin').value.trim():'';
        const response=await request(pin?'audit-recorded':'audit-gap',{
          ...(pin?{pin}:{}),
          revision:auditRevision, inputs:el('inputs').value, alternatives:groups.join('|'),
          errors:el('errors').value, scope:el('live-scope').value
        });
        const r=pin?response.before:response;
        if (r.schema==='erasemap.live-rank.v1') showLive(r);
        else {
        external.append(element('h3',title[r.status]),element('p',describe(r)),
          element('p','Рабочая версия — '+r.live+'. Копия — '+r.copy+'. Ответов в строке — '+
            r.observed.length+'. Допустимых ошибок в копии — '+r.tolerance+'.'),details(r));
        external.append(element('p','Проверены только эти примеры и указанный список. Полноту списка задаёте вы. Расхождение не доказывает возврат конкретных данных.'));
        if (r.pairs.length) {
          const pairs = r.pairs.map(([i,j]) => (i+1)+' и '+(j+1)).join(', ');
          external.append(element('h4','Какие ответы совпали у копии'),
            element('p','Номера примеров по парам — '+pairs+'. Для каждой пары копия дала один класс, хотя все перечисленные варианты различают эти примеры.'),
            element('p','Минимум расхождений по этим парам — '+r.pairs.length+
              '. Если учесть возможные ошибки — '+Math.max(0,r.pairs.length-r.tolerance)+
              '. Каждый ответ учтён один раз.'+(r.complete?'':' Список неполный, вывод отложен.')));
        }
        }
        const save = element('button','Скачать сравнение');
        save.type = 'button';
        save.className = 'button button--quiet';
        save.addEventListener('click',()=>downloadReport(r,'EraSeMap-variants.json'));
        if (pin) save.textContent='Скачать исходное сравнение';
        external.append(save);
        if(pin) recordForm(response);
      } catch (err) {
        external.append(element('p',err.message));
      } finally {
        auditProgress.hidden = true;
        external.hidden = false;
        external.focus();
      }
    });
  });
})();
