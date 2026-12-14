'use strict';

(() => {
  const data = get('label-data'), seed = get('label-seed'), owner = get('label-owner');
  const form = get('label-form'), result = get('label-result'), status = get('label-status');
  const budget = get('label-budget'), criterion = get('label-criterion');
  const method = get('label-method'), arm = get('label-arm');
  const names = {
    random:'Случайная выборка', round_robin:'По очереди', reset:'Сброс памяти',
    shadow:'Три вида сбоев', shadow3:'Три сбоя с запасом'
  };
  let current = null;
  const amount = n => n.toLocaleString('ru-RU');
  function participants() {
    const ids = data.value === 'har' ? Array.from(get('har-start').options, o => o.value)
      : Array.from({length:24}, (_, i) => String(i+1));
    owner.replaceChildren(...ids.map(id => new Option('№ ' + id, id, id === '7', id === '7')));
  }
  function clear() {
    current = null;
    invalidateStep();
    get('step-panel').open = false;
    result.hidden = status.hidden = true;
    get('label-inspect').open = get('route-inspect').open = false;
  }
  participants();
  data.addEventListener('change', participants);
  form.addEventListener('change', clear);
  form.addEventListener('reset', () => { clear(); queueMicrotask(participants); });
  function line(parent, name, value, count) {
    const row = element('div', '');
    const meter = document.createElement('meter');
    meter.max = count;
    meter.value = value;
    meter.setAttribute('aria-label', name);
    meter.setAttribute('aria-valuetext', value + ' из ' + count);
    row.append(element('span',name),element('b',value + ' из ' + amount(count)),meter);
    parent.append(row);
  }
  const output = get('step-output'), selected = get('step-index');
  const stepMethod = get('step-method');
  const stepFields = [selected,stepMethod,get('step-source'),get('step-change'),get('step-service')];
  let receipt = null;
  function invalidateStep() {
    receipt = null;
    get('step-pin').value = '';
    output.hidden = true;
    get('step-counts').hidden = true;
    get('step-chart').replaceChildren();
    get('paired-comparison').hidden = true;
    get('paired-chart').replaceChildren();
    get('paired-steps').replaceChildren();
    get('paired-trace').open = false;
    get('step-method-help').textContent = {
      pairs:'Дадим модели два близких примера. Если классы разойдутся, проверим третий, пока есть запас запросов.',
      expanded:'Для каждого исходного примера добавим два близких. После первых двух ответов пересчитаем порядок.',
      original:'После двух ответов выберем следующие примеры из исходного списка.'
    }[stepMethod.value];
    const allow = criterion.value==='robust';
    get('step-change-row').hidden = !allow;
    if (!allow) get('step-change').checked = false;
    get('step-rule').textContent = 'По настройкам выше проверим до ' + budget.value +
      ' ответов. ' + (allow?'Допускаем одну ошибку.':'Считаем все ответы точными.');
  }
  for (const f of [...stepFields,criterion,budget]) f.addEventListener('change', invalidateStep);
  function stepResult(r) {
    const trusted = r.status!=='UNVERIFIED', conflict = r.status==='INCONSISTENT';
    receipt = trusted ? {request:r.request,public_key:r.public_key,signature:r.signature,
      response_bit:r.response_bit} : null;
    get('step-pin').value = trusted ? r.pin : '';
    get('step-title').textContent = !trusted ? 'Журнал не подтверждён' : conflict ?
      'Ответы расходятся с записанным шагом' : 'Записанный шаг подходит';
    const n = r.trace.length;
    get('step-text').textContent = !trusted ?
      (r.service==='missing' ? 'Ответ не получен. ' : 'Ответ изменён после подписания. ') +
        'Вывод по журналу сделать нельзя.' :
      'Проверено ответов — ' + n + '. До сверки оставалось вариантов — ' + r.remaining +
      '. ' + (conflict ? 'Фактического шага среди них нет. Причину расхождения ещё нужно установить.' :
        'Это совпадение не подтверждает полное удаление.');
    get('step-proof').textContent = trusted ? 'Подпись проверена. Запрос занял ' + r.request_bytes +
      ' байт, подпись — ' + r.signature_bytes + ' байта. Ответ журнала — «' + (r.response_bit?'да':'нет') + '».' :
      'Сравнение с другими способами скрыто до получения проверяемого ответа.';
    get('step-counts').hidden = !trusted;
    if (trusted) {
      const c = r.comparison;
      get('step-scope').textContent = 'Отдельный расчёт для всех ' + c.arms +
        ' вариантов со старой памятью при лимите ' + r.budget +
        (r.tolerance?' и любой одной ошибке.':' и точных ответах.');
      const graph = get('step-chart');
      line(graph,'Только классы',c.none,c.arms);
      line(graph,'Известно число шагов',c.length,c.arms);
      line(graph,'Сверка с журналом',c.journal,c.arms);
      if (r.strategies) {
        const m = r.strategies, plot=get('paired-chart');
        get('paired-comparison').hidden=false;
        for (const [id,label] of Object.entries({original:'Исходные точки',fixed:'Фиксированные тройки',
            expanded:'Все соседние точки',pairs:'Пары с дополнительной проверкой'})) {
          line(plot,label,m[id],c.arms);
          if (id===r.mode) plot.lastChild.className='chosen-strategy';
        }
        get('paired-help').textContent='Выбранный метод выделен. Троек с разными классами при старой памяти — '+m.drifting+
          ' из '+(m.groups*c.arms)+'. Каждый ответ сверяем отдельно.';
        for (const [i,z] of r.trace.entries()) {
          const group=r.mode==='original'?z.point:Math.floor(z.point/3);
          let point=r.mode==='original'?'исходная точка':['центр','соседняя точка','третья точка'][z.point%3];
          if (r.mode==='pairs' && z.point%3===2) point='ответы разошлись, добавлен третий пример';
          const suffix=i===0&&r.changed?' (изменён)':'';
          get('paired-steps').append(element('li','Группа '+(group+1)+' · '+point+
            '. Класс '+z.label+suffix+'. Осталось вариантов — '+z.left+'.'));
        }
      }
    }
    output.hidden = false;
    output.focus();
  }
  get('step-run').addEventListener('click',() => {
    if (!current) return;
    run('Проверяем запись о шаге…',async () => {
      invalidateStep();
      const trial = current;
      const args = { revision:trial.revision, source:get('step-source').value,
        index:selected.value, budget:budget.value, criterion:criterion.value,
        service:get('step-service').value, change:get('step-change').checked?'1':'0' };
      const frozen = [...stepFields,data,owner,seed,budget,criterion];
      for (const f of frozen) f.disabled = true;
      try {
        if (criterion.value==='robust') args.mode=stepMethod.value;
        const r = await request(args.mode?'step-policy':'step-check',args);
        if (trial===current) stepResult(r);
      } catch (err) {
        get('step-title').textContent = 'Сверка прервана';
        get('step-text').textContent = err.message;
        get('step-proof').textContent = '';
        output.hidden = false;
        output.focus();
      } finally {
        for (const f of frozen) f.disabled = false;
      }
    });
  });
  get('step-save').addEventListener('click',() => {
    if (receipt) downloadReport(receipt,'EraSeMap-step.json');
  });

  const source = get('route-case'), menu = get('route-menu'), change = get('route-change');
  function follow() {
    if (!current) return;
    const d = current.design, i = Number(arm.value), b = Number(budget.value);
    const wide = menu.value === 'two', control = source.value === 'two';
    const t = Number(criterion.value === 'robust');
    const rule = d.routes.modes[criterion.value], prefix = rule.prefix;
    const rows = wide ? d.clean.concat(d.routes.extra) : d.clean;
    const target = control ? d.routes.extra[i] : d.stale[i];
    const pair = prefix.map(j => target[j]);
    const real = pair[0];
    if (!t) change.checked = false;
    get('route-change-wrap').hidden = !t;
    if (change.checked) pair[0] = (real+1)%d.routes.classes;
    const ids = rule.plans[pair.join(',')].slice(0,b);
    let alive = rows.map(() => 0);
    const trail = get('route-trail');
    trail.replaceChildren();
    let left = rows.length;
    for (const [k,j] of ids.entries()) {
      const value = k ? target[j] : pair[0];
      alive = alive.map((v,h) => v + Number(rows[h][j] !== value));
      left = alive.filter(v => v<=t).length;
      const entry = element('li','');
      entry.append(element('span','№ ' + (j+1)),element('span','Класс ' + value),element('b',String(left)));
      if (!k && change.checked) entry.children[1].textContent = 'Класс ' + real + ' → ' + value;
      if (k===2) entry.className = 'route-branch';
      trail.append(entry);
      if (!left) break;
    }
    const message = left ? 'Подходящих вариантов осталось ' + left + '. Вывод открыт.' :
      'После ' + trail.children.length + ' из ' + ids.length + ' ответов исключены все варианты.';
    const note = control ? (wide ? 'В списке есть реальный второй шаг этой модели.' :
      'Старой памяти здесь нет. Второй шаг отсутствует в списке разрешённых.') :
      'В этом опыте мы заранее знаем, что восстановлена память Adam.';
    const k = rule.minimum[source.value][i];
    const certified = t && !wide ? (k && k<=b ?
        ' Расхождение сохранится при любой одной ошибке.' :
        ' Есть хотя бы один допустимый ход ответов, при котором проверка не заметит разницы.') : '';
    get('route-result').textContent = message + ' ' + note + certified;
    get('route-caption').textContent = 'В начале ' + rows.length + ' вариантов. ' +
      (trail.children.length>2 ? 'С третьего запроса порядок зависит от первых двух ответов.' :
        'Проверка завершилась ещё до выбора продолжения.');
  }
  for (const f of [source,menu,change]) f.addEventListener('change',follow);

  const routeArm = get('route-arm');
  routeArm.addEventListener('change',() => { arm.value = routeArm.value; explain(); });
  function explain() {
    if (!current) return;
    const d = current.design, b = Number(budget.value), i = Number(arm.value);
    routeArm.value = arm.value;
    follow();
    const ids = d.orders[method.value].slice(0,b);
    const actual = ids.map(j => d.stale[i][j]);
    const distances = d.clean.map(row => ids.filter(j => row[j] !== d.stale[i][j]).length);
    const min = Math.min(...distances), closest = distances.indexOf(min);
    const expected = ids.map(j => d.clean[closest][j]);
    const matches = distances.filter(v => v === min).length;
    const text = min === 0 ? 'Есть допустимое совпадение.' :
      min > 2 ? 'Даже одна ошибка в ответах не скроет расхождение.' :
      'Расхождение видно в точных ответах. Запаса на одну ошибку нет.';
    get('label-nearest').textContent = text + ' Ближайший вариант — ' +
      arm.options[closest].text + '. Различий — ' + min + ' из ' + ids.length +
      '. Вариантов на таком расстоянии — ' + matches + '.';
    const view = get('label-pattern');
    view.replaceChildren();
    for (const [title, labels] of [['Старая память',actual],['Ближайший вариант',expected]]) {
      const row = element('div','');
      row.append(element('span',title));
      for (let j=0; j<labels.length; j++) {
        const node = element('b',labels[j]);
        if (expected[j] !== actual[j]) node.className = 'label-diff';
        row.append(node);
      }
      view.append(row);
    }
  }
  function plot() {
    if (!current) return;
    const d = current.design, b = budget.value, robust = criterion.value === 'robust';
    const chart = get('label-chart');
    chart.replaceChildren();
    for (const [key,name] of Object.entries(names)) {
      line(chart,name,d.results[b][key][criterion.value],d.allowed);
    }
    line(chart,'По первым двум ответам',d.routes.modes[criterion.value].counts[b],d.allowed);
    get('label-summary').textContent = 'Сколько сбоев удалось отличить от допустимых шагов при бюджете ' +
      b + '. ' + (robust ? 'Проверяем, останется ли расхождение при любой одной ошибке, даже если она меняет порядок запросов.' :
        'Достаточно одного различия с каждым вариантом.');
    get('label-cost').textContent = 'Имитируем сброс памяти, повтор и пропуск обучения. В варианте с запасом ищем до трёх различий для каждой пары моделей. Примеров в наборе — ' + d.points +
      '. При проверке всех примеров видны ' + d.ceiling.outside + ' из ' + d.allowed +
      ' сбоев при точных ответах. Подготовка набора потребовала ' + amount(d.plan_inputs) +
      ' входов для допустимых моделей и ещё ' + amount(d.shadow_inputs) +
      ' для имитации сбоев, без учёта поиска исходных пар.';
    explain();
  }
  for (const f of [budget,criterion]) f.addEventListener('change',plot);
  for (const f of [method,arm]) f.addEventListener('change',explain);
  function render(report) {
    current = report;
    const {base:r,policy,design} = report;
    const y = r.labels['12'];
    const count = key => y[key].slice(0,16).filter((x,i) => x !== y.reference[i]).length;
    get('label-title').textContent = 'После шага со старой памятью различий — ' + count('stale') + ' из 16';
    get('label-context').textContent = 'UCI ' + r.dataset.toUpperCase() + ' · исключён участник № ' + r.owner +
      ' · начальные веса ' + r.seed + '. До шага ответы совпадали. После шага сравниваем с моделью, обученной без этого участника.';
    const signal = get('label-signal');
    signal.replaceChildren();
    line(signal,'Все исходные примеры',r.changes.stale.length,r.pool);
    line(signal,'У границы решения',count('stale'),16);
    get('label-control').textContent = 'Контроль без старой памяти. Если обучить модель на другой разрешённой порции данных, тоже меняются ответы — ' +
      count('other') + ' из 16. Поэтому одной разницы с эталоном недостаточно.';
    get('label-policy').textContent = 'Сравним всю последовательность ответов с каждым из ' +
      design.allowed + ' допустимых шагов. Для каждого шага отдельно проверим сбой со старой памятью. Сравним пять готовых списков и выбор следующих примеров по первым двум ответам.';
    arm.replaceChildren(...policy.arms.map((a,i) => new Option('№ ' + a.owner + ' · сеанс ' +
      a.session + ' · ' + ({first:'первые 32',last:'последние 32',short:'первые 30'}[a.position]), i)));
    method.replaceChildren(...Object.entries(names).map(([key,name]) => new Option(name,key)));
    routeArm.replaceChildren(...Array.from(arm.options, o => new Option(o.text,o.value)));
    selected.replaceChildren(...Array.from(arm.options, o => new Option(o.text,o.value)));
    get('step-source').value = 'old';
    get('step-service').value = 'ok';
    get('step-change').checked = false;
    source.value = 'stale';
    menu.value = 'one';
    change.checked = false;
    method.value = 'shadow';
    budget.value = '16';
    criterion.value = 'outside';
    invalidateStep();
    plot();
    status.hidden = true;
    result.hidden = false;
    result.focus({preventScroll:true});
    result.scrollIntoView({block:'start'});
  }
  form.addEventListener('submit',e => {
    e.preventDefault();
    run('Сравниваем ответы…',async () => {
      clear();
      status.hidden = false;
      status.textContent = 'Переобучаем сеть и подбираем примеры у границы решения…';
      for (const f of [data,owner,seed]) f.disabled = true;
      try {
        render(await request('labels',{dataset:data.value,seed:seed.value,owner:owner.value}));
      } catch (err) {
        status.textContent = err.message;
        throw err;
      } finally {
        for (const f of [data,owner,seed]) f.disabled = false;
      }
    });
  });
  get('label-json').addEventListener('click',() => {
    if (current) downloadReport(current,'EraSeMap-labels-' + current.base.dataset + '-' +
      current.base.owner + '-' + current.base.seed + '.json');
  });
  get('label-print').addEventListener('click',() => {
    if (!current) return;
    document.body.classList.add('har-print','label-print');
    window.print();
  });
  window.addEventListener('afterprint',() => {
    if (document.body.classList.contains('label-print')) document.body.classList.remove('har-print','label-print');
  });

  const external = get('label-live-form'), out = get('label-live-output');
  const neighbours=get('label-neighbours');
  function hide() {
    out.hidden = true;
    out.replaceChildren();
    get('neighbour-info').hidden=!neighbours.checked;
  }
  external.addEventListener('input',hide);
  get('audit-subject').addEventListener('input',hide);
  get('audit-checkpoint').addEventListener('input',hide);
  external.addEventListener('reset',()=>{hide();queueMicrotask(hide);});
  get('model-connect').addEventListener('input',hide);
  external.addEventListener('submit',e => {
    e.preventDefault();
    auditRun('Сравниваем версии модели…',async () => {
      out.hidden = false;
      out.replaceChildren(element('p','Ждём ответы обеих моделей…'));
      try {
        const r = await request(neighbours.checked?'audit-neighbours':'audit-labels',{pairs:get('label-pairs').value,depth:get('label-depth').value,
          revision:auditRevision});
        const n = 2*r.pairs;
        out.replaceChildren(element('h3',r.status==='DIFFERENT' ? 'Модели ответили по-разному' : 'Различий на этих примерах нет'),
          element('p','Рабочая версия — ' + r.live + '. Копия — ' + r.copy + '.'));
        line(out,'Различия на исходных примерах',r.raw,n);
        line(out,'Различия у границы решения',r.refined,n);
        if (r.stability) {
          const a=r.stability;
          out.append(element('h4','Насколько устойчивы различия'));
          line(out,'Разных ответов в тройках',a.mismatches,a.distinct);
          line(out,'Различия во всех трёх точках',a.all_three,n);
          out.append(element('p',a.lower?
            'Даже если каждая версия ошиблась один раз, остаётся различий не меньше '+a.lower+'.':
            'Если каждая версия могла ошибиться один раз, по этим тройкам нельзя подтвердить устойчивое различие.'));
          const details=document.createElement('details');
          details.append(element('summary','Ответы на соседних точках'));
          details.append(element('p','Сначала край отрезка, затем две точки ближе к середине. В каждой строке показаны рабочая версия и копия.'));
          for (const g of a.groups) {
            details.append(element('p','Пара '+g.pair+', '+(g.side?'правый':'левый')+
              ' край · '+g.live.join(' / ')+' → '+g.copy.join(' / ')+'. Различий — '+g.changed+' из 3.'));
          }
          out.append(details);
        }
        if (r.differences.length) {
          const details = document.createElement('details');
          details.append(element('summary','Где изменился класс'));
          for (const item of r.differences) {
            details.append(element('p','Пара ' + item.pair + ' · ' + (item.synthetic ?
              'у границы' : 'исходная точка') + ' · доля пути ' + item.numerator + '/' + (2**r.depth) +
              '. Рабочая модель — ' + item.live + '. Копия — ' + item.copy + '.'));
          }
          out.append(details);
        }
        out.append(element('p','С повтором в обратном порядке — ' + r.live_calls + ' запросов к рабочей модели и ' +
          r.copy_calls + ' к копии. Проверено с повторами '+r.live_inputs+' и '+r.copy_inputs+' примеров соответственно. По ответам нельзя установить причину различий или подтвердить удаление.'));
        const save = element('button','Скачать сравнение');
        save.type = 'button';
        save.className = 'button button--quiet';
        save.addEventListener('click',() => downloadReport(r,'EraSeMap-classes.json'));
        out.append(save);
        auditProgress.hidden = true;
      } catch (err) {
        out.replaceChildren(element('p',err.message));
        auditProgress.hidden = true;
      }
      out.focus();
    });
  });
})();
