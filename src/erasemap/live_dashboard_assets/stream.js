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
    output.hidden = status.hidden = true;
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
    run('Идёт проверка серии удалений…', async () => {
      clear();
      const fields = [data, order, seed];
      for (const field of fields) field.disabled = true;
      form.setAttribute('aria-busy', 'true');
      status.hidden = false;
      status.textContent = 'Пересчитываем модели и проверяем копии на пяти шагах…';
      try {
        render(await request('stream', {dataset: data.value, start: order.value, seed: seed.value}));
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
