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
  function invalidate() {
    hide();
    el('live-scope').value='open';
  }
  live.addEventListener('input',ev=>{
    if (ev.target===el('inputs') || ev.target===el('paths')) invalidate();
    else hide();
  });
  live.addEventListener('reset',hide);
  for (const id of ['audit-subject','model-connect','audit-checkpoint']) get(id).addEventListener('input',invalidate);
  live.addEventListener('submit',event=>{
    event.preventDefault();
    const inputs = el('inputs').value.split(/\r?\n/).filter(s=>s.trim());
    const options = el('paths').value.split(/\r?\n/).filter(s=>s.trim());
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
        const r = await request('audit-gap',{
          revision:auditRevision, inputs:el('inputs').value, alternatives:el('paths').value,
          errors:el('errors').value, scope:el('live-scope').value
        });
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
        const save = element('button','Скачать сравнение');
        save.type = 'button';
        save.className = 'button button--quiet';
        save.addEventListener('click',()=>downloadReport(r,'EraSeMap-variants.json'));
        external.append(save);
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
