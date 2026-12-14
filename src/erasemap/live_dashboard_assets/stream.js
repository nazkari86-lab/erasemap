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


  for (const mode of ['single', 'stream']) {
    get(mode + '-mode').addEventListener('click', () => {
      for (const name of ['single', 'stream']) {
        get(name + '-mode').setAttribute('aria-pressed', String(mode === name));
        get(name + '-check').hidden = mode !== name;
      }
      get(mode === 'single' ? 'har-start' : 'stream-dataset').focus();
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
    report = null;
    plan.hidden = output.hidden = status.hidden = true;
  }
  form.addEventListener('change', clear);

  function bar(value, max, name) {
    const progress = document.createElement('progress');
    progress.max = Math.max(max, 1);
    progress.value = value;
    progress.setAttribute('aria-label', name + ' — ' + value);
    return progress;
  }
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
    const planning = event.submitter === get('plan-submit');
    run('Идёт проверка серии удалений…', async () => {
      clear();
      const fields = [data, order, seed];
      for (const field of fields) field.disabled = true;
      form.setAttribute('aria-busy', 'true');
      status.hidden = false;
      status.textContent = 'Пересчитываем модели и проверяем копии на пяти шагах…';
      try {
        const response = await request(planning ? 'resilience' : 'stream',
          {dataset: data.value, start: order.value, seed: seed.value});
        if (planning) renderPlan(response);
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
    if (document.body.classList.contains('stream-print')) document.body.classList.remove('har-print', 'stream-print');
  });
})();
