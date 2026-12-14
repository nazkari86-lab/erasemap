'use strict';

(() => {
  const form = get('loss-form');
  const dataset = get('loss-data');
  const order = get('loss-order');
  const first = get('loss-first');
  const second = get('loss-second');
  const output = get('loss-result');
  const status = get('loss-status');
  const special = get('loss-isolate');
  let report = null;
  function roster() {
    return dataset.value === 'har' ? Array.from(get('har-start').options, x => Number(x.value))
      : Array.from({length:24}, (_,i) => i+1);
  }
  function reset() {
    report = null;
    output.hidden = status.hidden = true;
    const show = isolatedEnabled && dataset.value === 'har' && order.value === '1' &&
      first.value === 'example';
    special.hidden = get('loss-docker').hidden = !show;
  }
  function secondChoices() {
    get('loss-other').hidden = !first.value.includes('-');
    second.replaceChildren(new Option('Только один файл', ''));
    for (const item of Array.from(first.options).slice(2)) {
      if (item.value !== first.value) second.add(new Option(item.text, item.value));
    }
    reset();
  }
  function files() {
    first.options.length = 2;
    first.value = 'example';
    const ids = roster();
    const removed = Array.from({length:5}, (_,i) => ids[(Number(order.value)+7*i)%ids.length]);
    for (const id of ids.filter(x => !removed.includes(x))) {
      for (const part of [1,2]) {
        first.add(new Option('№ ' + id + ' · сеанс ' + part, id + '-' + part));
      }
    }
    secondChoices();
  }
  function update() {
    const ids = roster();
    order.replaceChildren();
    for (let i=0; i<8; ++i) {
      const removed = Array.from({length:5}, (_,k) => ids[(i+7*k)%ids.length]);
      order.add(new Option(removed.join(' → '), String(i)));
    }
    order.value = dataset.value === 'har' ? '1' : '0';
    files();
  }
  dataset.addEventListener('change', update);
  order.addEventListener('change', files);
  first.addEventListener('change', secondChoices);
  second.addEventListener('change', reset);
  update();

  const format = blocks => blocks.map(([id, n]) => '№ ' + id + ', сеанс ' + n).join(' и ');
  const labels = ['Любая одна копия', 'До двух копий', 'До пяти копий'];
  function display(result, isolated) {
    const data = isolated ? result.cases[0] : result;
    const trials = isolated ? [data.single, data.allowed] : data.trials;
    const missing = trials[0].missing;
    const exact = row => row.status === 'exact';
    const fired = trials.find(exact);
    const failure = 'Неполный результат. Повторите проверку.';
    if (data.dataset !== dataset.value || data.start !== Number(order.value) ||
        data.target !== 5 || data.seed !== 17 || !missing.length ||
        trials.length !== (isolated ? 2 : 3) || !trials.every((row,i) =>
          row.limit === [1,2,5][i] && JSON.stringify(row.missing) === JSON.stringify(missing) &&
          (exact(row) ? row.versions.length <= row.limit && row.steps >= 0 :
            row.status === 'refused' && row.steps === 0 && !row.blocks.length && !row.pieces.length)) ||
        (isolated && (result.schema !== 'erasemap.isolation.v1' || !exact(data.allowed) ||
          data.single.status !== 'refused' || data.denied.status !== 'refused' ||
          !['pin','block','signature','extra'].every(k => data.controls[k].status === 'rejected')))) {
      throw new Error(failure);
    }
    get('loss-context').textContent = (isolated ? 'Docker · Linux ' + result.arch + ' · ' : '') +
      dataset.selectedOptions[0].text + ' · версия 5 · удалены № ' + data.deleted.join(', ');
    get('loss-summary').classList.toggle('loss-block', !fired);
    get('loss-title').textContent = !fired ? 'Восстановление остановлено' :
      fired.limit === 1 ? 'Для точного восстановления хватило одной копии' :
      'Модель восстановлена из версий ' + fired.versions.join(' и ');
    get('loss-reason').textContent = 'Не хватает данных — ' + format(missing) + '. ' +
      (!fired ? 'Ни один допустимый набор копий не покрывает эту потерю. Модель не выдана.' :
      'Веса и память оптимизатора совпадают с обучением с нуля. Строк удалённых участников при восстановлении прочитано — 0.');
    const rows = trials.map((row,i) => [labels[i],
      exact(row) ? 'Точно · ' + (row.versions.length === 1 ? 'версия ' : 'версии ') +
        row.versions.join(' и ') : 'Отказ', String(row.steps)]);
    fillLedger('loss-rows', rows);
    for (const tr of get('loss-rows').rows) {
      tr.cells[1].dataset.label = 'Результат';
      tr.cells[2].dataset.label = 'Шаги обучения';
    }
    get('loss-detail').textContent = !fired ?
      'Проверка завершилась до открытия файлов обучения и весов. Проверьте доступность утерянных разрешённых сеансов.' :
      'Для первого успешного варианта передано блоков данных — ' + fired.blocks.length +
      ', файлов модели — ' + fired.pieces.length + '. Каждый блок содержит один сеанс участника.';
    get('loss-controls').textContent = isolated ?
      'При потере другого файла (' + format(data.denied.missing) +
      ') не помогли даже пять копий. Отдельно отклонены подмена блока, подписи, контрольного хеша и лишний файл.' :
      'Для этого порядка удаления проверены все варианты потери ' + (missing.length === 1 ?
      'одного файла' : 'двух файлов') + '. Одной копии достаточно в ' + data.group.single +
      ' из ' + data.group.cases + ' случаев. Двух — в ' + data.group.pair + '.';
    get('loss-note').textContent = (isolated ?
      'Проверка в отдельных процессах без сети. Исходные таблицы и полные копии недоступны процессу восстановления.' :
      'Таблица показывает реальные запуски на выбранных файлах. Остальные варианты проверены расчётом по описаниям копий.') +
      ' Результат относится к встроенной нейросети.';
    report = result;
    status.hidden = true;
    output.hidden = false;
    output.focus({preventScroll:true});
    output.scrollIntoView({block:'start'});
  }
  function launch(isolated) {
    if (isolated && special.hidden) return;
    run('Проверяем возможность восстановления…', async () => {
      reset();
      const inputs = [dataset, order, first, second];
      for (const input of inputs) input.disabled = true;
      status.hidden = false;
      status.textContent = isolated ? 'Запускаем изолированные процессы и проверяем четыре подмены…' :
        'Сравниваем копии и обучаем эталонную модель…';
      try {
        const settings = {dataset:dataset.value, start:order.value, first:first.value, second:second.value};
        display(await request(isolated ? 'isolated-replay' : 'missing', isolated ? {} : settings), isolated);
      } catch (e) {
        status.textContent = e.message;
      } finally {
        for (const input of inputs) input.disabled = false;
      }
    });
  }
  form.addEventListener('submit', event => { event.preventDefault(); launch(false); });
  special.addEventListener('click', () => launch(true));
  get('loss-save').addEventListener('click', () => {
    if (report) downloadReport(report, 'EraSeMap-' + dataset.value + '-recovery.json');
  });
  get('loss-print').addEventListener('click', () => {
    if (!report) return;
    document.body.classList.add('har-print', 'loss-print');
    window.print();
  });
  window.addEventListener('afterprint', () => {
    if (document.body.classList.contains('loss-print')) {
      document.body.classList.remove('har-print','loss-print');
    }
  });
})();
