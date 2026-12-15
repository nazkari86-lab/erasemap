'use strict';

(() => {
  const el = name => get('basket-' + name);
  const set = (name, value) => { el(name).textContent = value; };
  const num = value => value.toLocaleString('ru');
  const percent = value => (value * 100).toLocaleString('ru', {maximumFractionDigits:1}) + ' %';
  const fields = ['source', 'owner', 'stride'].map(el);
  let report = null, catalog = null;

  function clear() {
    report = catalog = null;
    el('comparison').hidden = el('progress').hidden = true;
    el('result').hidden = true;
    el('status').hidden = true;
    el('details').open = el('evidence').open = false;
    el('error').value = 'stale';
  }
  function source() {
    const retail = el('source').value === 'retail';
    el('owner').max = retail ? '433' : '603';
    el('owner').value = retail ? '317' : '201';
    set('who', retail ? 'Покупатель' : 'Сеанс');
    set('range', 'Номер от 1 до ' + el('owner').max + '. ' +
      (retail ? 'В примере № 317 меняется выбор между товарами.' :
        'Номер относится к одному сеансу просмотра.'));
    clear();
  }
  function bar(label, value, total) {
    const row = document.createElement('div');
    const name = document.createElement('span');
    name.textContent = label;
    const meter = document.createElement('progress');
    meter.setAttribute('aria-label',label);
    meter.max = total;
    meter.value = value;
    const count = document.createElement('strong');
    count.textContent = num(value);
    row.append(name, meter, count);
    el('bars').append(row);
  }
  function windowText() {
    if (!report) return;
    const at = Number(el('window').value);
    const r = report.history[at];
    const text = 'События ' + (at * 32 + 1) + '–' + ((at + 1) * 32) +
      '. Исключено ' + r.delete + ', повторено ' + r.replay + ', пропущено ' + r.reuse + '.';
    set('slice',text);
    el('window').setAttribute('aria-valuetext', text);
    [...el('track').children].forEach((node,i) => node.classList.toggle('selected',i === at));
  }
  function controls() {
    if (!report) return;
    const r = report;
    const v = r[el('error').value];
    set('trace', (v.same_weights ? 'Веса совпадают' : 'Веса отличаются') +
      (v.same_state ? ', всё состояние совпало. ' : ', состояние обучения отличается. ') +
      'Сравниваем оценки для ' + num(r.test_size) + ' пар товаров с эталоном.');
    set('pre',num(v.before));
    set('post',num(v.after));
    set('switch',num(v.flips));
    set('conclusion', (v.flips ? 'Изменился выбор между товарами.' :
      v.after ? 'Оценки различаются, выбор остался прежним.' :
      'На этих парах различий не видно.') + ' ' +
      (v.same_next ? 'Всё состояние совпало через шаг.' :
      'Через шаг состояние отличается от эталона.'));
  }
  function render(r) {
    if (r.reference !== r.restored) throw new Error('Состояния не совпали.');
    report = r;
    set('verdict','После удаления модель совпала с эталоном');
    set('context',(r.source === 'retail' ? 'Покупатель' : 'Сеанс') + ' № ' + r.owner +
      '. Исключено событий — ' + num(r.removed) + ' из ' + num(r.events) +
      '. Веса и память совпали и после следующего шага.');
    el('bars').replaceChildren();
    bar('С нуля',r.scratch,r.scratch);
    bar('С места удаления',r.suffix,r.scratch);
    bar('По зависимостям',r.replay,r.scratch);
    const delta = r.suffix - r.replay;
    set('cost', (delta === 0 ? 'Оба повтора заняли одинаковое число шагов.' :
      'Разница с повтором от первого исключённого события — ' + num(Math.abs(delta)) +
      (delta>0?' шагов в пользу пересчёта по зависимостям.':' шагов в пользу обычного повтора.')) + ' Здесь считаем шаги обучения.');
    set('storage', 'Состояния строк занимают ' + num(r.payload) + ' байт без индекса и контрольных сумм. ' +
      (r.stride === 1 ? 'Оба повтора используют один архив.' :
      'Для повтора с первого удаления нужен полный архив на 921 600 байт. Здесь часть строк приходится вычислять заново.'));
    const columns = r.history.map(bin => {
      const col = document.createElement('div');
      const meter = document.createElement('progress');
      meter.max = 32;
      meter.value = bin.replay;
      col.append(meter);
      if (bin.delete) col.className='removed';
      return col;
    });
    el('track').replaceChildren(...columns);
    el('window').max = String(columns.length-1);
    el('window').value = String(r.history.findIndex(bin => bin.delete));
    set('counts','Каждая полоса охватывает 32 события. Высота показывает, сколько из них повторили. Метка сверху указывает на удаление. Связанных событий — ' +
      num(r.shared) + '. Для восстановления прочитано сохранённых строк — ' + num(r.reads) + '.');
    windowText();
    controls();
    set('quality','После обучения модель выбрала товар из истории в ' + percent(r.accuracy) +
      ' пар. До обучения — в ' + percent(r.initial) + '. Ничья даёт полбалла. Один товар в паре подобран для сравнения. Проверочный шаг повторяет разрешённое событие № ' + r.future + '.');
    set('digest',r.reference);
    set('next',r.after);
    el('result').hidden = false;
    el('status').hidden = true;
    el('result').focus({preventScroll:true});
    el('result').scrollIntoView({block:'start'});
  }
  function comparison(r) {
    if (!report || r.model !== report.restored || r.owner !== report.owner ||
        r.source !== report.source || r.clean_hash !== r.repaired_hash) {
      throw new Error('Не удалось подтвердить совпадение с моделью. Повторите проверку.');
    }
    catalog = r;
    const c = r.case;
    set('returned','После удаления в базе осталось 0 событий этой истории. ' +
        'В старой копии вернулось ' + r.returned + '. После повторного удаления осталось 0. ' +
        'В каталоге отличаются ' + r.changed + ' из ' + num(r.size) + ' векторов.');
    el('ranked').replaceChildren();
    for (const [label, ids] of [['После удаления',c.clean],['Старая копия',c.old],
                             ['Частичный возврат',c.mixed],['После исправления',r.repaired]]) {
      const row=document.createElement('div');
      const title=document.createElement('strong');
      title.textContent=label;
      row.append(title);
      for (const id of ids) {
        const span=document.createElement(id === c.target ? 'mark' : 'span');
        span.textContent=id;
        row.append(span);
      }
      el('ranked').append(row);
    }
    const count=r.cases.filter(v => v.extra).length;
    set('found',c.target === null ?
        'В 32 запросах не найдено новых позиций за пределами обеих пятёрок. Различия в векторах всё равно проверены.' :
        'При возврате ' + (c.stale.length === 1 ? 'вектора № ' : 'векторов № ') +
        c.stale.join(', ') + ' в пятёрку вошла позиция № ' + c.target +
        '. Её нет ни в одной полной версии. Такой эффект возможен в ' + count + ' из 32 запросов.');
    set('scope','Запрос № ' + c.context + '. Номера обозначают позиции каталога. ' +
        'Здесь расчёт точный, без обращения к Qdrant. После исправления совпали все векторы.');
    el('comparison').hidden=false;
    el('progress').hidden=true;
    el('comparison').focus({preventScroll:true});
    el('catalog').scrollIntoView({block:'start'});
  }
  async function recover() {
    if (!report) return;
    const base = report;
    el('comparison').hidden=true;
    el('progress').hidden=false;
    set('progress','Проверяем копию и 32 запроса…');
    try {
      const r = await request('basket-index',{source:base.source, owner:String(base.owner)});
      if (base===report) comparison(r);
    } catch(err) {
      if (base===report) set('progress',err.message);
    }
  }
  el('restore').addEventListener('click',() => run('Сверяем каталог…',recover));
  el('example').addEventListener('click',() => {
    el('source').value='click';
    source();
    el('owner').value='1';
    el('stride').value='1';
    el('form').requestSubmit();
  });
  el('save').addEventListener('click',() => {
    if (catalog) downloadReport(catalog,'EraSeMap-catalog-' + catalog.source + '-' + catalog.owner + '.json');
  });
  el('source').addEventListener('change',source);
  el('form').addEventListener('input',clear);
  el('reset').addEventListener('click',() => {el('form').reset(); source(); el('source').focus();});
  el('error').addEventListener('change',controls);
  el('window').addEventListener('input',windowText);
  el('json').addEventListener('click',() => {
    if (report) downloadReport(report,'EraSeMap-' + report.source + '-' + report.owner + '.json');
  });
  el('form').addEventListener('submit',e => {
    e.preventDefault();
    run('Проверяем модель рекомендаций…',async () => {
      clear();
      el('status').hidden=false;
      set('status','Проверяем веса и память Adam…');
      fields.forEach(f => {f.disabled = true;});
      try {
        render(await request('basket',{source:fields[0].value, owner:fields[1].value, stride:fields[2].value}));
        if (report.owner===1 && report.source==='click') await recover();
      } catch (err) {
        clear();
        el('status').hidden=false;
        set('status',err.message);
      } finally {
        fields.forEach(f => {f.disabled = false;});
      }
    });
  });
  source();
})();
