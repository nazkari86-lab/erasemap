'use strict';

(() => {
  const form = get('adam-form');
  const data = get('adam-data');
  const owner = get('adam-owner');
  const seed = get('adam-seed');
  const status = get('adam-status');
  const panel = get('adam-result');
  const details = get('adam-audit');
  const fields = [data, owner, seed];
  const names = {har:'UCI HAR', emg:'UCI EMG'};
  const fmt = x => x === 0 ? '0' : x.toExponential(2).replace('.', ',').replace('e-', ' × 10⁻' )
    .replace(/⁻(\d+)$/, (_, n) => '⁻' + Array.from(n, s => '⁰¹²³⁴⁵⁶⁷⁸⁹'[s]).join(''));
  const count = n => n.toLocaleString('ru-RU');
  const percent = (n, total) => (100*n/total).toFixed(1).replace('.', ',') + '%';
  let report = null;
  let wasOpen = false;
  function showRepair() {
    if(!report) return;
    const r=report.rollback;
    const item=r.cases.find(x=>x.kind===get('rollback-kind').value);
    const box=get('rollback-facts');
    const note=get('rollback-note');
    box.replaceChildren();
    const verdict=item.result==='INTACT'?'Не требуется':item.result==='DECLINED'?'Отказ':'Исправлено';
    for(const [label,text,bad] of [
      ['Веса сейчас',item.same_weights?'Совпали':'Различаются',!item.same_weights],
      ['Веса через шаг без ремонта',item.same_next?'Совпали':'Различаются',!item.same_next],
      ['Исправление',verdict,item.result==='DECLINED']
    ]) {
      const row=element('div','');
      row.append(element('span',label),element('strong',text));
      if(bad)row.dataset.changed='true';
      box.append(row);
    }
    note.textContent='Изменено значений — '+item.changed+' из '+r.words+'. '+(
      item.result==='DECLINED'?'Нужна достоверная копия или переобучение. Продолжать обучение с этой памятью нельзя.':
      (item.corrected?'Восстановлено — '+item.corrected+'. ':'')+
      'Всё состояние совпало с эталоном, в том числе после следующего шага.')+
      ' Размер состояния — '+count(r.size)+' байт, записи с подписью — '+r.proof+' байта.';
  }
  get('rollback-kind').addEventListener('change',showRepair);
  function reset() {
    report = null;
    panel.hidden = true;
    details.open = false;
    status.hidden = true;
  }
  function participants() {
    const ids = data.value === 'har' ? Array.from(get('har-start').options, o => o.value)
      : Array.from({length:24}, (_, i) => String(i+1));
    owner.replaceChildren(...ids.map(id => new Option('№ ' + id, id, id === '17', id === '17')));
  }
  participants();
  data.addEventListener('change', participants);
  form.addEventListener('change', reset);
  form.addEventListener('reset', () => {reset(); queueMicrotask(participants);});

  function row(title, now, later) {
    const tr = document.createElement('tr');
    const th = element('th', title);
    th.scope = 'row';
    tr.append(th);
    for (const [label, delta] of [['Веса сейчас', now], ['Через шаг', later]]) {
      const td = element('td', delta === 0 ? 'Совпали' : 'Разница ' + fmt(delta));
      td.dataset.label = label;
      td.classList.toggle('adam-gap', delta !== 0);
      tr.append(td);
    }
    return tr;
  }

  const levels = [0.00001,0.0001,0.001,0.01,0.1];
  const level = get('adam-level');
  function sensitivity() {
    if (!report) return;
    const s = report.sensitivity[Number(level.value)];
    const bars = get('adam-bars');
    bars.replaceChildren();
    for (const [name, key] of [['Одна величина для всех весов', 'scalar_upper'],
                              ['Своя величина для каждого веса', 'calibrated']]) {
      const line = document.createElement('div');
      const value = (key === 'scalar_upper' ? 'до ' : '') + s[key] + ' из ' + s.positive;
      const meter = document.createElement('meter');
      meter.max = s.positive;
      meter.value = s[key];
      meter.setAttribute('aria-label', name);
      meter.setAttribute('aria-valuetext', value);
      line.append(element('span', name), element('strong', value), meter);
      bars.append(line);
    }
    get('adam-scope').textContent = (s.calibrated === 0 && s.scalar_upper === 0 ?
      'Оба способа пропустили все изменения. ' : s.calibrated > s.scalar_upper ?
      'Подбор для каждого веса выявил больше изменений. ' :
      'На этом уровне преимущество не установлено. ') +
      'Показаны места, где видна искусственная ошибка при пороге 10⁻⁸. Для общей величины указана расчётная верхняя граница. Этот опыт не влияет на вывод об удалении.';
  }
  level.addEventListener('change', sensitivity);

  function render(r) {
    const {replay, both, cancel, counter, second} = r.cases;
    const state = ['weights', 'first', 'second', 'steps'];
    const valid = v => Number.isFinite(v) && v >= 0;
    const complete = r.schema === 'erasemap.adam.v1' && r.dataset === data.value &&
      r.owner === Number(owner.value) && r.seed === Number(seed.value) &&
      [r.full_steps,r.replay_steps,r.removed_rows,r.test_rows,r.before_changes,r.after_changes,r.correct,r.before_correct]
        .every(x => Number.isSafeInteger(x) && x >= 0) && r.test_rows > 0 && r.full_steps > 0 &&
      r.threshold === 1e-8 && r.gradient === 0.01 &&
      Array.isArray(r.sensitivity) && r.sensitivity.length === levels.length &&
      r.sensitivity.every((s,i) => s.rho === levels[i] && s.positive === 306 &&
        [s.calibrated,s.scalar_upper].every(x => Number.isInteger(x) && x >= 0 && x <= s.positive)) &&
      [both, cancel, second, replay, counter].every(c => c.probes.length === 3 &&
        c.probes.every(valid) && state.every(k => valid(c.state[k]))) &&
      state.every(k => valid(r.continued_gap[k]) && valid(r.stale_continued_gap[k]));
    if (!complete) throw new Error('Неполный результат. Повторите проверку.');
    const exact = r.passed === true && r.after_changes === 0 && replay.exact === true &&
      state.every(k => replay.state[k] === 0 && r.continued_gap[k] === 0) &&
      replay.probes.every(x => x === 0);
    get('adam-title').textContent = exact ? 'После удаления сеть совпала с переобученной'
      : 'Точное восстановление не подтверждено';
    get('adam-verdict').classList.toggle('adam-warn', !exact);
    get('adam-context').textContent = names[r.dataset] + ' · участник № ' + r.owner +
      ' · исключено строк — ' + count(r.removed_rows) + ' · начальные веса — ' + r.seed;
    get('adam-delta').textContent = 'Из ' + count(r.test_rows) + ' ответов сети до удаления с эталоном расходились ' +
      count(r.before_changes) + ', после — ' + count(r.after_changes) +
      '. Эталон обучен без этого участника.';
    get('adam-explain').textContent = 'В обеих копиях продолжили обучение на тех же разрешённых записях участника № ' +
      r.continued_owner + '. В таблице показана наибольшая разница весов с эталоном.';
    get('adam-rows').replaceChildren(
      row('Вернули старую память Adam', both.state.weights, r.stale_continued_gap.weights),
      row('Восстановили и веса, и память', replay.state.weights, r.continued_gap.weights));
    get('adam-work').textContent = 'Для части сети № ' + r.shard + ' повторено ' + r.replay_steps +
      ' из ' + r.full_steps + ' шагов обучения. ' +
      (r.replay_steps === 0 ? 'Хватило сохранённой копии.' :
        r.replay_steps === r.full_steps ? 'Участник шёл первым, поэтому пришлось повторить все шаги.' :
        'Первые ' + (r.full_steps-r.replay_steps) + ' шагов уже были в сохранённой копии.') +
      ' Проверка эталоном считается отдельно.';
    const signal = d => d > r.threshold ? 'выявила разницу' : 'пропустила разницу';
    get('adam-probe').textContent = 'В специальном примере мы подобрали память так, чтобы скрыть ошибку при нулевом градиенте. ' +
      'Нулевая проба ' + signal(cancel.probes[0]) + ' (' + fmt(cancel.probes[0]) + '). ' +
      'Пара проб с градиентами +0,01 и −0,01 ' + signal(Math.max(...cancel.probes.slice(1))) +
      ' (' + fmt(Math.max(...cancel.probes.slice(1))) + '). Порог — ' + fmt(r.threshold) + '.';
    get('adam-state').textContent = 'В обычном примере со старой памятью нулевая проба ' + signal(both.probes[0]) +
      '. Для итогового вывода EraSeMap напрямую сравнивает веса, обе величины, которые хранит Adam, счётчик шагов, ответы сети и следующий шаг.';
    get('adam-quality').textContent = 'Доля правильных ответов до удаления — ' + percent(r.before_correct,r.test_rows) +
      ', у эталона — ' + percent(r.correct,r.test_rows) + '. Совпадение с эталоном показывает точность восстановления, а не качество распознавания.';
    get('adam-path').textContent = 'Участники в сохранённой копии — ' + (r.prefix_owners.join(', ') || 'нет') +
      '. Повторно обработаны — ' + (r.replayed_owners.join(', ') || 'нет') + '.';
    report = r;
    get('rollback-kind').value='paired';
    showRepair();
    level.value = '1';
    sensitivity();
    panel.hidden = false;
    panel.focus({preventScroll:true});
    panel.scrollIntoView({block:'start'});
  }
  form.addEventListener('submit', event => {
    event.preventDefault();
    run('Проверяем восстановление сети…', async () => {
      reset();
      status.hidden = false;
      status.textContent = 'Обучаем эталон без участника и проверяем следующий шаг…';
      fields.forEach(f => {f.disabled = true;});
      try {
        const result = await request('adam', {dataset:data.value,seed:seed.value,owner:owner.value});
        render(result);
        status.hidden = true;
      } catch (e) {
        reset();
        status.hidden = false;
        status.textContent = 'Проверка не завершена. Проверьте данные и повторите попытку.';
        throw e;
      } finally {
        fields.forEach(f => {f.disabled = false;});
      }
    });
  });
  get('adam-json').addEventListener('click', () => {
    if (report) downloadReport(report, 'EraSeMap-Adam-' + report.dataset + '-' + report.owner + '-' + report.seed + '.json');
  });
  get('adam-print').addEventListener('click', () => {
    if (!report) return;
    wasOpen = details.open;
    details.open = true;
    document.body.classList.add('har-print', 'adam-print');
    window.print();
  });
  window.addEventListener('afterprint', () => {
    if (document.body.classList.contains('adam-print')) {
      details.open = wasOpen;
      document.body.classList.remove('har-print', 'adam-print');
    }
  });
})();
