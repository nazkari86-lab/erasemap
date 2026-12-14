'use strict';

(() => {
  const el = name => get('consensus-' + name);
  const form = el('form'), output = el('result');
  const names = {common:'Общая граница', bracket:'Только классы', old:'Готовые пары',
    union:'Из всех точек', raw:'Без подстройки', first:'Без отбора', fixed:'Заданный порядок',
    route:'Выбор по ответам', pooled:'Общий набор', routed:'Набор с выбором'};
  const keys = ['seed','user','first','second','steps','source','scope'];
  let last = null;
  function options(name, values, defaultValue) {
    el(name).replaceChildren(...values.map(v=>new Option(String(v),String(v),v===defaultValue,v===defaultValue)));
  }
  function setup() {
    const rounded = el('format').value==='grid';
    const seeds = rounded?[2309,2333,2347,2357]:[2203,2221,2237,2267];
    options('seed',seeds,seeds[0]);
    el('steps').options[1].disabled = !rounded;
    if (!rounded) el('steps').value = '2';
  }
  setup();
  options('user',[0,1,2,5,6,8,9,10],0);
  options('first',[1,2,3,4,5,6,7,8],1);
  options('second',[1,2,3,4,5,6,7,8],3);
  el('format').addEventListener('change',setup);
  function clear() {
    output.hidden = true;
    el('more').open = false;
    last = null;
  }
  for (const action of ['input','change','reset']) form.addEventListener(action,clear);
  form.addEventListener('reset',()=>{
    el('format').value = 'grid';
    setup();
  });

  function table(target, title, columns, rows) {
    const tab = document.createElement('table');
    tab.createCaption().textContent = title;
    function makeRow(body,values,head) {
      const tr = body.insertRow();
      values.forEach((v,j)=>{
        const cell = element(head || !j?'th':'td',String(v));
        if (head || !j) cell.scope = head?'col':'row';
        tr.append(cell);
      });
    }
    makeRow(tab.createTHead(),columns,true);
    const body = tab.createTBody();
    rows.forEach(row=>makeRow(body,row,false));
    target.replaceChildren(tab);
    return body;
  }

  function render(data) {
    const f = data.fields, a = data.arms[0];
    const unknown = a.status==='UNVERIFIED', hit = a.status==='INCONSISTENT';
    const n = a.observed.length;
    el('context').textContent = 'Участник № '+f.user+' · веса '+f.seed+' · порции '+f.first+' → '+f.second+
      (f.steps==='3'?' → 9':'')+' · '+(data.rounded?'4 знака':'без округления')+
      (f.change==='1'?' · изменён первый ответ':'');
    el('status').className = 'gap-arm '+a.status;
    el('title').textContent = unknown?'Недостаточно данных':hit?'Копия расходится со всеми вариантами':
      f.source==='stale'?'Проверка пропустила старую память':'Ответы согласуются с переобучением';
    el('reason').textContent = unknown?'В журнале могут быть другие законные шаги. Получите полный список и повторите проверку.':
      hit?'Даже если один ответ ошибочен, ни один из '+data.paths+' вариантов не объясняет ответы копии.':
      'Подходит вариантов — '+a.possible.length+' из '+data.paths+'. '+
      (f.source==='stale'?'В этом опыте мы знаем, что память Adam вернули. По этим ответам это установить нельзя.':'По ответам нельзя доказать, что все следы исчезли.');
    const rows = a.observed.map((v,i)=>{
      const choices = [...new Set(a.matrix.map(row=>row[i]))].sort();
      return [i+1,choices.join(' / '),v];
    });
    const body = table(el('table'),'Использовано ответов — '+n+' из 8',
      ['Запрос','Эталон','Копия'],rows);
    if (hit) for (const j of a.witness) body.rows[j].cells[2].className = 'mark';
    el('evidence').textContent = (hit?'Для вывода достаточно ответов № '+a.witness.map(j=>j+1).join(' и ')+'. ':'')+
      (a.pairs.length?'Копия не различила примеры в парах запросов '+a.pairs.map(([x,y])=>'№ '+(x+1)+'–'+(y+1)).join(', ')+'.':
      'Сравнение учитывает всю последовательность ответов.');
    table(el('arms'),'Все способы получают до восьми ответов',
      ['Способ','Число','Сбой','С 1 ошибкой'],
      data.arms.map(m=>[names[m.arm],m.observed.length,unknown?'—':m.witness?'Да':'Нет',unknown?'—':m.robust?'Да':'Нет']));
    output.hidden = false;
    output.focus();
  }
  form.addEventListener('submit',event=>{
    event.preventDefault();
    clear();
    run('Сравниваем ответы с допустимыми продолжениями…',async()=>{
      const args = Object.fromEntries(keys.map(k=>[k,el(k).value]));
      args.change = el('change').checked?'1':'0';
      const controls = [...form.querySelectorAll('select,input')];
      controls.forEach(q=>q.disabled=true);
      try {
        last = await request('consensus',args);
        render(last);
      } finally {
        controls.forEach(q=>q.disabled=false);
      }
    });
  });
  el('miss').addEventListener('click',()=>{
    el('format').value='grid';
    setup();
    const preset = {seed:2333,user:10,first:3,second:1,steps:2,source:'stale',scope:'complete'};
    for (const k of keys) el(k).value=String(preset[k]);
    el('change').checked=false;
    form.requestSubmit();
  });
  el('save').addEventListener('click',()=>{
    if (last && !output.hidden) downloadReport(last,'EraSeMap-hand.json');
  });
})();
