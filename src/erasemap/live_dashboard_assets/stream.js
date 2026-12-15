'use strict';

(() => {
  const form = get('stream-form');
  const data = get('stream-dataset');
  const order = get('stream-order');
  const seed = get('stream-seed');
  const status = get('stream-status');
  const output = get('stream-output');
  const timeline = get('stream-timeline');
  let report = null;
  const rescue = get('catch-output');
  const targetSelect = get('catch-target');
  const sourceSelect = get('catch-source');
  const plan = get('plan-output');
  const choices = get('plan-turns');
  const variants = [
    ['fixed', 'По фиксированным позициям'],
    ['nominal', 'С расчётом на обычный режим'],
    ['robust', 'С расчётом на потерю копии'],
    ['fixed_xor', 'Фиксированные и резерв'],
    ['planned_xor', 'По расчёту и с резервом']
  ];
  function resumed(r) {
    const m = r.methods.planned_xor_fault;
    return m.repaired && m.start[m.lost[0]] === m.lost[1];
  }
  function viewFault(r) {
    for (const button of choices.children) {
      button.setAttribute('aria-pressed', String(button.value === String(r.round)));
    }
    const m = r.methods.planned_xor_fault;
    const event = get('plan-event');
    const problem = r.mode === 'missing' ? 'пропал' : 'повреждён';
    const lead = 'Шаг ' + r.round + ' · участник № ' + r.deleted.at(-1);
    const loss = 'Файл ' + problem + ' в части ' + (m.lost[0] + 1) + ' после блока ' + m.lost[1] + '. ';
    const repair = m.repaired ? 'Копия восстановлена из остальных файлов (' + m.xor_reads + '). ' +
      (resumed(r) ? 'С неё продолжили обучение.' : 'Обучение продолжили с более поздней копии. На этом шаге восстановление не сэкономило вычислений.') :
      'Копия содержала данные удалённого участника. Её не восстанавливали.';
    event.replaceChildren(element('strong', lead), element('p', loss + repair),
      element('p', 'Шагов обучения с резервом — ' + m.steps +
        ', без сбоя при той же раскладке — ' + r.methods.planned_xor.steps +
        '. Лишних записей — ' + m.rows + '.'));
  }
  function renderPlan(result) {
    report = result;
    const rounds = result.rounds;
    const total = key => rounds.reduce((s, r) => s + r.methods[key].steps, 0);
    const repaired = rounds.filter(r => r.methods.planned_xor_fault.repaired);
    const used = rounds.filter(resumed);
    const compared = (x, y) => x === y ? 'без изменений (' + x + ')' :
      y + ' → ' + x + ' (' + (x < y ? '−' : '+') + Math.abs(x - y) + ')';
    get('plan-summary').classList.toggle('stream-warning', !result.passed);
    get('plan-title').textContent = result.passed ?
      'Модель совпала с эталоном во всех пяти вариантах хранения' :
      'Есть расхождения с полным обучением';
    get('plan-result').textContent = 'Восстановлено копий — ' + repaired.length +
      ' из 5. Обучение продолжилось с восстановленной копии на ' + used.length +
      ' из 5 шагов. ' + (result.passed ? 'Состав данных, веса, память и ответы проверены на каждом шаге.' :
        'Откройте отчёт и проверьте расхождения.');
    get('plan-context').textContent = (result.dataset === 'emg' ? 'Жесты рук · UCI EMG' : 'Движения · UCI HAR') +
      ' · начальные веса ' + result.seed + ' · порядок удаления ' + rounds.at(-1).deleted.join(' → ');
    const best = Math.min(...variants.map(([key]) => total(key + '_fault')));
    fillLedger('plan-rows', variants.map(([key, title]) => [title, total(key), total(key + '_fault')]));
    Array.from(get('plan-rows').rows).forEach((row, index) => {
      if (total(variants[index][0] + '_fault') === best) row.cells[2].classList.add('plan-best');
    });
    get('plan-finding').textContent =
      'Переход от фиксированных позиций к расчёту с резервом. Шагов при сбоях — ' +
      compared(total('planned_xor_fault'), total('fixed_fault')) +
      ', без сбоев — ' + compared(total('planned_xor'), total('fixed')) + '.';
    choices.replaceChildren(...rounds.map(r => {
      const button = element('button', '');
      button.type = 'button';
      button.value = String(r.round);
      button.append(element('strong', '№ ' + r.deleted.at(-1)),
        element('span', resumed(r) ? 'Применена' : r.methods.planned_xor_fault.repaired ? 'Проверена' : 'Исключена'));
      button.addEventListener('click', () => viewFault(r));
      return button;
    }));
    viewFault(used[0] || repaired[0] || rounds[0]);
    const max = Math.max(...rounds.map(r => r.methods.planned_xor_fault.payload_bytes));
    get('plan-integrity').textContent = 'Максимум на версию — ' + (max / 1024).toLocaleString('ru-RU') +
      ' КиБ для состояний и резерва. Подпись и описание файлов учитываются отдельно. Потеря и порча файла чередуются.';
    plan.hidden = false;
    plan.focus({preventScroll: true});
    plan.scrollIntoView({block: 'start'});
  }
  get('plan-save').addEventListener('click', () => {
    if (report && !plan.hidden) downloadReport(report, 'EraSeMap-' + report.dataset + '-resilience.json');
  });
  get('plan-print').addEventListener('click', () => {
    if (!report || plan.hidden) return;
    document.body.classList.add('har-print', 'stream-print');
    window.print();
  });


  for (const mode of ['single', 'stream', 'missing', 'basket', 'adam', 'label', 'gap', 'consensus', 'repair']) {
    get(mode + '-mode').addEventListener('click', () => {
      for (const name of ['single', 'stream', 'missing', 'basket', 'adam', 'label', 'gap', 'consensus', 'repair']) {
        get(name + '-mode').setAttribute('aria-pressed', String(mode === name));
        get(name + '-check').hidden = mode !== name;
      }
      get({single:'har-start', stream:'stream-dataset', missing:'loss-data', basket:'basket-source', adam:'adam-data', label:'label-data', gap:'gap-source', consensus:'consensus-source', repair:!get('reader-open').hidden?'reader-packet':!get('reader-create').hidden?'reader-source':'repair-source'}[mode]).focus();
    });
  }
  function orders() {
    const people = data.value === 'emg' ? Array.from({length: 24}, (_, i) => i + 1)
      : Array.from(get('har-start').options, option => Number(option.value));
    order.replaceChildren();
    for (let start = 0; start < 8; ++start) {
      const ids = Array.from({length: 5}, (_, i) => people[(start + 7 * i) % people.length]);
      order.add(new Option(ids.join(' → '), String(start)));
    }
  }
  orders();
  data.addEventListener('change', orders);
  function clear() {
    resetTiming();
    report = null;
    rescue.hidden = plan.hidden = output.hidden = status.hidden = true;
  }
  form.addEventListener('change', clear);

  let measured = null;
  const access = get('access-result');
  const message = get('access-status');
  function resetTiming() {
    measured = null;
    access.hidden = message.hidden = true;
  }
  function showTiming(result, settings) {
    const key = 'restricted';
    const methods = [
      [key, 'Только нужные файлы'], ['eager', 'Весь архив'],
      ['sequential', 'Версия за версией'], ['full', 'С нуля']
    ];
    const a = result.access;
    const rows = result.samples.flat();
    const row = m => result.warmup.find(x => x.method === m);
    if (!a || a.direct_forbidden !== 0 || !a.fingerprint || rows.length !== 16 ||
        !Object.keys(settings).every(k => String(result[k]) === settings[k]) ||
        result.samples.length !== 4 || result.warmup.length !== 4 ||
        !methods.every(([m]) => row(m) && result.samples.every(
          trial => trial.filter(x => x.method === m).length === 1)) ||
        ![...rows, ...result.warmup].every(x => x.fingerprint === a.fingerprint &&
          x.ns > 0 && x.forbidden_rows === (x.method === 'sequential' ? a.seq_forbidden : 0) &&
          x.files === (x.method === key ? a.eligible_used : x.method === 'full' ? 0 : a.payloads))) {
      throw new Error('Проверка неполная. Повторите измерение.');
    }
    const times = {};
    for (const [m] of methods) {
      const ns = rows.filter(x => x.method === m).map(x => x.ns).sort((x, y) => x - y);
      times[m] = (ns[1] + ns[2]) / 2e6;
    }
    const format = x => x.toLocaleString('ru-RU', {maximumFractionDigits: 2});
    get('access-context').textContent = get('catch-versions').textContent + ' · ' +
      get('catch-context').textContent;
    get('access-verdict').textContent = 'Модель совпала с эталоном. Строк удалённых участников прочитано — 0.';
    const ids = Array.from(new Set(a.forbidden_blocks.map(b => b[0])));
    get('access-impact').textContent = a.seq_forbidden ?
      'При повторе старых этапов в обучение снова попали бы строки участников № ' +
        ids.join(', № ') + '. С учётом повторов — ' + format(a.seq_forbidden) + '.' :
      'На этой паре версий пошаговое восстановление тоже обошлось без строк удалённых участников.';
    fillLedger('access-rows', methods.map(([m, label]) => [
      label, format(m === 'sequential' ? a.seq_rows : m === 'full' ? a.full_rows : a.direct_rows),
      format(row(m).forbidden_rows), row(m).files, format(times[m])
    ]));
    const labels = ['Все строки', 'Из них удалённых', 'Файлы модели', 'Время, мс'];
    for (const tr of get('access-rows').rows) {
      Array.from(tr.cells).slice(1).forEach((cell, index) => cell.dataset.label = labels[index]);
    }
    const diff = times.eager - times.restricted;
    get('access-cost').textContent = 'Из ' + a.payloads + ' файлов архива открыто ' +
      a.eligible_used + '. ' + (Math.abs(diff) < 0.01 ? 'Разница с чтением всего архива меньше 0,01 мс.' :
      'По сравнению с чтением всего архива выборочное чтение заняло на ' +
        format(Math.abs(diff)) + ' мс ' + (diff > 0 ? 'меньше.' : 'больше.'));
    get('access-files').textContent = 'Файлов со следами удалённых участников в старой копии — ' +
      a.revoked_files + '. При выборочном чтении все они пропущены. Сама копия осталась без изменений.';
    measured = result;
    message.hidden = true;
    access.hidden = false;
    access.focus({preventScroll:true});
    access.scrollIntoView({block:'start'});
  }
  get('access-run').addEventListener('click', () => {
    if (!report || rescue.hidden) return;
    run('Сравниваем четыре способа восстановления…', async () => {
      resetTiming();
      message.hidden = false;
      message.textContent = 'Выполняем прогрев и четыре замера для каждого способа…';
      const fields = [data, seed, order, targetSelect, sourceSelect];
      for (const field of fields) field.disabled = true;
      const settings = {dataset:data.value, seed:seed.value, start:order.value,
        target:targetSelect.value, source:sourceSelect.value};
      try {
        showTiming(await request('restricted', settings), settings);
      } catch (error) {
        message.textContent = error.message;
      } finally {
        for (const field of fields) field.disabled = false;
      }
    });
  });
  get('access-print').addEventListener('click', () => {
    if (!measured || rescue.hidden || access.hidden) return;
    document.body.classList.add('har-print', 'stream-print', 'access-print');
    window.print();
  });
  get('access-save').addEventListener('click', () => {
    if (measured && !rescue.hidden && !access.hidden) {
      downloadReport(measured, 'EraSeMap-' + measured.dataset + '-v' +
        measured.source + '-v' + measured.target + '-time.json');
    }
  });

  function bar(value, max, name) {
    const progress = document.createElement('progress');
    progress.max = Math.max(max, 1);
    progress.value = value;
    progress.setAttribute('aria-label', name + ' — ' + value);
    return progress;
  }
  function viewArchive() {
    resetTiming();
    if (!report || report.schema !== 'erasemap.catchup.v1') return;
    const step = report.rounds[Number(targetSelect.value) - 1];
    const row = step.sources[Number(sourceSelect.value)];
    const group = report.dataset === 'har' ? 'Движения · UCI HAR' : 'Жесты рук · UCI EMG';
    const n = step.round;
    const v = row.source;
    get('catch-context').textContent = group + ' · начальные веса ' + report.seed +
      ' · удалены участники ' + step.deleted.map(id => '№\u00a0' + id).join(', ');
    get('catch-versions').textContent = 'Из версии ' + v + ' в версию ' + n;
    fillLedger('catch-rows', [
      ['Строк удалённых участников в обучении', row.stale_rows, 0],
      ['Не хватает разрешённых строк', row.missing_rows, 0],
      ['Ответов, отличных от эталона', row.changes, row.remaining_changes],
      ['Выдача прогноза', 'Запрещена', 'Разрешена']
    ]);
    get('catch-definition').textContent = 'Эталон обучен заново на разрешённых строках. Проверено примеров — ' +
      report.test_rows + '. Ответы старой модели рассчитаны отдельно, для сравнения.';
    const methods = [
      ['С нуля', step.steps], ['Повторить все пропущенные версии', row.replay_steps],
      ['Сразу к нужной версии', row.steps]
    ];
    const limit = Math.max(...methods.map(item => item[1]));
    get('catch-bars').replaceChildren(...methods.map(([title, count]) => {
      const lane = document.createElement('div');
      lane.append(element('span', title), bar(count, limit, title), element('strong', String(count)));
      return lane;
    }));
    const saved = step.steps - row.steps;
    const text = saved ? 'Сэкономлено шагов по сравнению с обучением с нуля — ' +
      saved + ' (' + (100 * saved / step.steps).toLocaleString('ru-RU', {maximumFractionDigits: 1}) + ' %).' :
      'Подходящих состояний в этой копии нет. Потребовалось обучение с нуля.';
    get('catch-work').textContent = text + ' Использовано частей модели из копии — ' +
      row.prefixes.filter(x => x > 0).length + ' из 4.';
    const fastest = step.sources.findLast(s => s.steps === step.best_single);
    const single = 'Если доступны все архивы, лучшая отдельная копия — версия ' +
      fastest.source + ' (' + step.best_single + ' шагов).';
    get('catch-pool').textContent = n === 1 ? 'Доступна только исходная версия.' :
      single + (step.pooled < step.best_single ?
        ' Совместив версии ' + step.selected.join(' и ') + ', получили ' + step.pooled + ' шагов.' :
        ' Объединение копий не дало дополнительной экономии.');
    get('catch-verdict').textContent =
      'При подмене журнала его предыдущей версией EraSeMap заблокировал прогноз. Сохранённый отдельно хеш указал на откат.';
  }
  function sourceOptions() {
    if (!report || report.schema !== 'erasemap.catchup.v1') return;
    const step = report.rounds[Number(targetSelect.value) - 1];
    sourceSelect.replaceChildren(...step.sources.map(r => new Option(
      r.source ? 'Версия ' + r.source + ' · после № ' + step.deleted[r.source - 1] : 'Версия 0 · до удалений',
      String(r.source)
    )));
    viewArchive();
  }
  function renderCatchup(result) {
    if (result.schema !== 'erasemap.catchup.v1' || result.rounds.length !== 5 ||
      !result.rounds.every((r,i) => r.round === i + 1 && r.sources.length === i + 1 && r.pooled_exact &&
        r.journal_rollback_rejected && r.old_pin_admitted_old_state &&
        r.sources.every(s => s.exact && s.rejected && s.remaining_changes === 0))) {
      throw new Error('Результат восстановления неполный. Выдача прогноза не подтверждена.');
    }
    report = result;
    targetSelect.replaceChildren(...result.rounds.map(r => new Option(
      'Версия ' + r.round + ' · после № ' + r.deleted.at(-1), String(r.round)
    )));
    targetSelect.value = '5';
    get('catch-caption').textContent = 'Во всех 15 вариантах восстановления веса, память оптимизатора и ответы совпали с обучением с нуля.';
    sourceOptions();
    rescue.hidden = false;
    rescue.focus({preventScroll: true});
    rescue.scrollIntoView({block: 'start'});
  }
  targetSelect.addEventListener('change', sourceOptions);
  sourceSelect.addEventListener('change', viewArchive);
  get('catch-save').addEventListener('click', () => {
    if (report && !rescue.hidden) downloadReport(report, 'EraSeMap-' + report.dataset + '-catchup.json');
  });
  get('catch-print').addEventListener('click', () => {
    if (!report || rescue.hidden) return;
    document.body.classList.add('har-print', 'stream-print');
    window.print();
  });

  function choose(r) {
    for (const b of timeline.children) b.setAttribute('aria-pressed', String(b.value === String(r.round)));
    get('stream-step').textContent = 'Шаг ' + r.round + ' · удалён участник № ' + r.deleted.at(-1);
    get('stream-arrival').textContent = 'Убрано записей — ' + r.removed + '. Поступило ещё ' + r.incoming +
      ', из них принято ' + r.accepted + ', отклонено ' + r.blocked +
      (r.blocked ? ' (№ ' + r.blocked_owners.join(', ') + ')' : '') +
      '. Для обучения осталось ' + r.training_rows + '.';
    fillLedger('stream-rows', [
      ['Только последнее удаление', r.stale.rows, r.stale.changed],
      ['Без фильтра новых данных', r.delayed.rows, r.delayed.changed],
      ['EraSeMap · вся история', r.methods.bounded.rows, r.methods.bounded.changed],
      ['EraSeMap · сбой копии', r.methods.fault.rows, r.methods.fault.changed]
    ]);
    const people = branch => branch.owners.length ? '№ ' + branch.owners.join(', ') : 'никто';
    get('stream-owners').textContent = 'Кто снова попал в обучение при учёте только последнего удаления — ' +
      people(r.stale) + '. Без фильтра новых данных — ' + people(r.delayed) + '.';
    get('stream-accuracy').textContent = 'Эталон обучен заново без всех удалённых участников. Верных ответов — ' +
      r.correct + ' из ' + report.test_rows + ' (' + (100 * r.correct / report.test_rows).toFixed(1).replace('.', ',') + ' %).';
  }
  function render(result) {
    report = result;
    const rounds = result.rounds;
    const name = result.dataset === 'emg' ? 'Жесты рук · UCI EMG' : 'Движения · UCI HAR';
    const exact = rounds.filter(r => r.methods.bounded.exact && r.methods.fault.exact).length;
    get('stream-summary').classList.toggle('stream-warning', !result.passed);
    get('stream-heading').textContent = result.passed ? 'На всех пяти шагах модель совпала с эталоном' :
      'Проверка не пройдена. Совпадений с эталоном — ' + exact + ' из ' + rounds.length;
    get('stream-caption').textContent = name + ' · начальные веса ' + result.seed +
      '. Проверяем состав данных, веса, память оптимизатора и ответы, в том числе при потере или повреждении копии.';
    const max = Math.max(...rounds.flatMap(r => [r.stale.rows, r.delayed.rows]));
    timeline.replaceChildren(...rounds.map(r => {
      const b = document.createElement('button');
      b.type = 'button';
      b.value = r.round;
      b.setAttribute('aria-label', 'Шаг ' + r.round + ', участник ' + r.deleted.at(-1) +
        '. Только последнее удаление — ' + r.stale.rows + '. Без фильтра — ' + r.delayed.rows);
      b.append(element('strong', '№ ' + r.deleted.at(-1)));
      for (const [label, value] of [['Старая копия', r.stale.rows], ['Новые записи', r.delayed.rows]]) {
        const row = document.createElement('span');
        row.append(bar(value, max, label), element('b', value));
        b.append(row);
      }
      b.addEventListener('click', () => choose(r));
      return b;
    }));
    choose(rounds.at(-1));
    const full = rounds.reduce((n, r) => n + r.steps, 0);
    const lines = [['Обучение с нуля', full]];
    for (const [key, label] of [['shards', 'Только итоговые копии'], ['all', 'Все копии'],
      ['bounded', 'EraSeMap · до 12 копий'], ['fault', 'До 12 копий при сбое']]) {
      lines.push([label, rounds.reduce((n, r) => n + r.methods[key].steps, 0)]);
    }
    get('stream-work').replaceChildren(...lines.map(([name, count]) => {
      const row = document.createElement('div');
      row.append(element('span', name), bar(count, full, name), element('strong', count));
      return row;
    }));
    get('stream-integrity').textContent = 'Отклонено устаревших версий — ' +
      rounds.filter(r => r.rollback_rejected).length + ' из ' + rounds.length +
      '. График показывает число шагов обучения, без учёта времени на проверку копий.';
    get('stream-scope').textContent = 'Проверена одна серия на открытых данных. Совпадение с эталоном не доказывает полного удаления данных из сторонних систем.';
    output.hidden = false;
    output.focus({preventScroll: true});
    output.scrollIntoView({block: 'start'});
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    const catching = event.submitter === get('catch-submit');
    const planning = event.submitter === get('plan-submit');
    run('Идёт проверка серии удалений…', async () => {
      clear();
      const fields = [data, order, seed];
      for (const field of fields) field.disabled = true;
      form.setAttribute('aria-busy', 'true');
      status.hidden = false;
      status.textContent = 'Пересчитываем модели и проверяем копии на пяти шагах…';
      try {
        const response = await request(catching ? 'catchup' : planning ? 'resilience' : 'stream',
          {dataset: data.value, start: order.value, seed: seed.value});
        if (catching) renderCatchup(response);
        else if (planning) renderPlan(response);
        else render(response);
        status.hidden = true;
      } catch (error) {
        clear();
        status.hidden = false;
        status.textContent = error.message;
      } finally {
        form.removeAttribute('aria-busy');
        for (const field of fields) field.disabled = false;
      }
    });
  });
  get('stream-save').addEventListener('click', () => {
    if (report) downloadReport(report, 'EraSeMap-' + report.dataset + '-series.json');
  });
  get('stream-print').addEventListener('click', () => {
    if (!report) return;
    document.body.classList.add('har-print', 'stream-print');
    window.print();
  });
  window.addEventListener('afterprint', () => {
    if (document.body.classList.contains('stream-print')) document.body.classList.remove('har-print', 'stream-print', 'access-print');
  });
})();
