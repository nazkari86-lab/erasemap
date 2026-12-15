'use strict';

(() => {
  const ids = [1, 3, 5, 6, 7, 8, 11, 14, 15, 16, 17, 19, 21, 22, 23, 25, 26, 27, 28, 29];
  const names = {
    subtraction: 'После удаления',
    old: 'Старая статистика',
    replay: 'После повтора удаления',
    one: 'Одна лишняя запись',
    balanced: 'Подмена части строк',
    labels: 'Подмена меток движений'
  };
  const button = get('go-continuation');
  const section = get('continuation');
  const form = get('continuation-form');
  const start = get('har-start');
  const length = get('har-length');
  const vector = get('har-vector');
  const budget = get('mlp-budget');
  const seed = get('mlp-seed');
  const damage = get('mlp-damage');
  const checks = get('mlp-checks');
  for (let n = 0; n <= 16; ++n) budget.add(new Option(String(n), String(n), n === 8, n === 8));
  get('har-vector-choice').hidden = !harVectorEnabled;
  const output = get('har-result');
  const info = get('har-busy');
  const details = get('har-details');
  let report = null;
  let expanded = null;
  for (const id of ids) start.add(new Option('№ ' + id, String(id)));
  for (let k = 1; k <= 5; ++k) length.add(new Option(String(k), String(k)));

  function toggle(open) {
    button.setAttribute('aria-expanded', String(open));
    section.hidden = !open;
    const first = !get('repair-check').hidden ? get(!get('reader-open').hidden?'reader-packet':!get('reader-create').hidden?'reader-source':'repair-source') :
      !get('consensus-check').hidden ? get('consensus-source') :
      !get('gap-check').hidden ? get('gap-source') :
      !get('label-check').hidden ? get('label-data') :
      !get('basket-check').hidden ? get('basket-source') :
      !get('adam-check').hidden ? get('adam-data') :
      !get('missing-check').hidden ? get('loss-data') :
      get('single-check').hidden ? get('stream-dataset') : start;
    (open ? first : button).focus({preventScroll: true});
    (open ? section : button).scrollIntoView({block: 'start'});
  }
  button.addEventListener('click', () => toggle(section.hidden));
  get('continuation-close').addEventListener('click', () => toggle(false));
  section.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !busy) toggle(false);
  });

  function clear() {
    report = null;
    output.hidden = info.hidden = true;
    details.open = checks.open = false;
    if (budget.value === '0') damage.checked = false;
    damage.disabled = budget.value === '0';
    const first = start.selectedIndex;
    const selected = ids.concat(ids).slice(first, first + Number(length.value));
    get('har-selection').textContent = 'Выбраны для удаления — № ' + selected.join(', ');
  }
  for (const [id, person, failure] of [['visible', 1, false], ['latent', 3, false], ['recovery', 22, true]]) {
    get('mlp-example-' + id).addEventListener('click', () => {
      start.value = String(person);
      length.value = '1';
      budget.value = '8';
      seed.value = '17';
      damage.checked = failure;
      get('mlp-options').open = failure;
      clear();
      form.querySelector('button[type="submit"]').focus();
    });
  }
  form.addEventListener('change', clear);
  form.addEventListener('reset', () => queueMicrotask(clear));
  clear();

  function appendRow(id, label, values) {
    const tr = document.createElement('tr');
    const header = element('th', label);
    header.scope = 'row';
    tr.append(header);
    const body = get(id);
    const headings = body.closest('table').tHead.rows[0].cells;
    values.forEach(([text, differs], i) => {
      const cell = element('td', String(text));
      cell.dataset.label = headings[i + 1].textContent;
      if (differs) cell.className = 'har-different';
      tr.append(cell);
    });
    body.append(tr);
  }
  function renderNetwork(n) {
    const {results, placement, work, test_rows: total} = n;
    const {stale, replay} = results;
    const {nominal, robust} = placement.policies;
    get('mlp-description').textContent =
      `Во всех трёх вариантах начальные веса одинаковы. Память оптимизатора хранит направление предыдущих шагов обучения. В таблице показано число ответов из ${total}, которые отличаются от обучения с нуля без удалённых записей.`;
    get('mlp-rows').replaceChildren();
    for (const [title, row] of [['Из старой копии', stale], ['Обнулена', results.reset], ['После повтора обучения', replay]]) {
      appendRow('mlp-rows', title, [[row.now, row.now > 0], [row.after, row.after > 0],
        [row.exact ? 'Совпало' : 'Отличается', !row.exact]]);
    }
    const changed = stale.all_probes.changed;
    const parts = changed.map(x => x + 1).join(', ');
    const finding = get('mlp-finding');
    finding.textContent = stale.after > 0
      ? `Если вернуть только правильные веса, старая память всё ещё влияет на результат. После повтора обучения расхождений с эталоном — ${replay.after}.`
      : stale.future_gap.weights > 1e-8
        ? 'Все ответы совпали, но после дообучения веса сети различаются. Проверьте накопленную память.'
        : `Ответы совпали, хотя в сети осталась старая память. Данные для дообучения получила только часть 1. Части со старой памятью — ${parts}.`;
    const accuracy = count => (100 * count / total).toLocaleString('ru-RU', {maximumFractionDigits: 1}) + '%';
    get('mlp-accuracy').textContent = `Верных ответов до удаления — ${accuracy(n.before_correct)}, у эталона после удаления — ${accuracy(n.clean_correct)}, после дообучения — ${accuracy(n.future_correct)}. Изменившийся ответ может быть верным.`;
    const bars = get('mlp-work');
    bars.replaceChildren();
    for (const [name, value] of [['С нуля', work.full], ['Затронутые части', work.affected],
      ['Обычный выбор копий', nominal.steps], ['С учётом потери копии', robust.steps],
      ['Все копии доступны', work.replay]]) {
      const row = document.createElement('div');
      const bar = document.createElement('progress');
      bar.setAttribute('aria-label', name);
      bar.max = work.full;
      bar.value = value;
      row.append(element('span', name), bar, element('strong', String(value)));
      bars.append(row);
    }
    const damaged = placement.damage
      ? 'У каждой стратегии отключена одна копия. ' : 'Все выбранные копии исправны. ';
    get('mlp-replay').textContent = `Промежуточных копий — ${placement.budget} из 16. ${damaged}Один шаг обрабатывает до 32 записей. Стоимость проверки и чтения копий здесь не учитывается.`;
    get('mlp-probes').textContent =
      `Начальные веса · ${n.seed}. После удаления в обучении осталось ${n.training_rows} записей. Ещё ${n.update_rows} примера поступили только в часть 1. Проверка одного обновления ${stale.single_probe.status === 'DIFFERENT' ? 'обнаружила различие' : 'не дала подтверждения'}.`;
    const shards = get('mlp-shards');
    shards.replaceChildren();
    for (const item of robust.trace) {
      const mismatch = changed.includes(item.shard);
      const block = document.createElement('div');
      block.className = mismatch ? 'mlp-flag' : '';
      block.append(element('strong', 'Часть ' + (item.shard + 1)),
        element('span', mismatch ? 'Память отличается' : 'Память совпала'),
        element('span', 'Шагов повтора · ' + item.steps));
      shards.append(block);
    }
    const loss = policy => policy.unavailable
      ? `часть ${policy.unavailable[0] + 1}, копия ${policy.unavailable[1]}` : 'нет';
    const disabled = placement.damage
      ? ` Отключённые копии для обычной и устойчивой стратегий — ${loss(nominal)} и ${loss(robust)}.`
      : '';
    get('mlp-layout').textContent =
      `Для 100 запросов суммарное число шагов при потере одной наиболее важной копии составит ${nominal.worst_total} при обычном выборе и ${robust.worst_total} при учёте сбоя. Шаги по частям показаны для устойчивого выбора.${disabled}`;
  }
  function render(data) {
    const {comparisons, rows, test_windows: n, clean, continued} = data;
    const {old, one, replay, subtraction} = comparisons;
    const network = data.neural;
    renderNetwork(network);
    const matches = network.passed && [replay, subtraction].every(x => x.status === 'MATCH_WITHIN_TEST');
    get('har-headline').textContent = matches
      ? 'После повтора удаления обе модели совпали с эталоном'
      : 'Совпадение с эталоном не подтверждено';
    get('har-summary').classList.toggle('har-warning', !matches);
    const affected = network.results.stale.after;
    get('har-message').textContent = `После дообучения со старой памятью у нейросети ${affected} расхождений из ${n}, у линейной модели — ${old.next_changed_labels}.`;
    get('ridge-title').textContent = 'Линейная модель Ridge · № ' + data.deleted.join(', ');
    const now = old.changed_labels ? `Вначале отличалось ответов — ${old.changed_labels} из ${n}.` : `Все ${n} ответов модели со старой статистикой совпадали с эталоном.`;
    get('ridge-note').textContent =
      `${now} После дообучения число расхождений выросло до ${old.next_changed_labels}. После очистки и такого же дообучения осталось ${replay.next_changed_labels}.`;
    get('har-people').textContent = 'Записи в SQLite · ' +
      (data.deleted.length === 1 ? 'участник № ' : 'участники № ') + data.deleted.join(', ');
    const box = get('har-vector-result');
    box.hidden = !data.vector_replay;
    if (data.vector_replay) {
      const {checked_points, observations: {live, restored, protected: fixed}} = data.vector_replay;
      box.textContent = `Qdrant · Проверено векторов — ${checked_points}. После удаления осталось ${live.target}, из снимка вернулось ${restored.target}, после повторного удаления осталось ${fixed.target}. При дообучении из снимка расхождений с эталоном — ${restored.different_answers}, после очистки — ${fixed.different_answers}.`;
    }
    const storage = get('har-storage');
    storage.replaceChildren();
    for (const [title, value] of [
      ['До удаления', rows.before], ['После удаления', rows.after],
      ['Из старой копии', rows.restored], ['Повторное удаление', rows.protected]
    ]) {
      const group = document.createElement('div');
      group.append(element('dt', title), element('dd', String(value)));
      storage.append(group);
    }
    get('har-reference').textContent =
      `Эталон на каждом шаге обучен с нуля без удалённых записей. Для дообучения взяли ещё ${data.update_rows} примера от нового участника. В опытах со сбоем мы сначала подставили правильные коэффициенты, но оставили неверные данные для дальнейшего обучения. На обоих шагах сверяем ${n} ответов по движениям 9 других людей.`;
    get('har-rows').replaceChildren();
    get('har-methods').replaceChildren();
    for (const [key, title] of Object.entries(names)) {
      const variant = comparisons[key];
      const {changed_labels: now, next_changed_labels: next, exact_state: same, pair, basis} = variant;
      appendRow('har-rows', title, [[now, now > 0], [next, next > 0],
        [same ? 'Совпала' : 'Отличается', !same]]);
      const probe = {NO_SIGNAL: 'Нет сигнала', EXCESS_SIGNAL: 'Есть сигнал', UNVERIFIED: 'Неясно'};
      appendRow('har-methods', title, [[variant.n, variant.n !== clean.n],
        [probe[pair.status], pair.status === 'EXCESS_SIGNAL'],
        [`${basis.failed.length} из ${data.forks}`, basis.failed.length > 0]]);
    }
    const percent = a => (100 * a / n).toLocaleString('ru-RU', {maximumFractionDigits: 1}) + '%';
    get('har-accuracy').textContent =
      `Верных ответов до удаления — ${percent(data.before.correct)}. У эталона после удаления — ${percent(clean.correct)}, после дообучения — ${percent(continued.correct)}. Различие с эталоном не всегда означает ошибку распознавания.`;
    get('har-insight').textContent =
      `При одной лишней записи число расхождений после дообучения — ${one.next_changed_labels} из ${n}. Максимальное изменение коэффициента — ${one.next_weight_gap.toPrecision(3)}. Даже при совпадении ответов статистика может различаться.`;
    report = data;
    output.hidden = false;
    output.focus({preventScroll: true});
    output.scrollIntoView({block: 'start'});
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    run('Проверяем восстановление и обучение…', async () => {
      clear();
      for (const field of [start, length, vector, seed, budget, damage]) field.disabled = true;
      info.textContent = vector.checked ?
        'Запускаем Qdrant в Docker, восстанавливаем снимок и пересчитываем модель…' : 'Восстанавливаем SQLite и сравниваем две модели с обучением с нуля…';
      info.hidden = false;
      try {
        const data = await request('training', {
          start: start.value, length: length.value, seed: seed.value, budget: budget.value,
          damage: damage.checked ? 'yes' : 'no', vector: vector.checked ? 'yes' : 'no'
        });
        info.hidden = true;
        render(data);
      } catch (error) {
        info.textContent = error.message;
      } finally {
        for (const field of [start, length, vector, seed, budget]) field.disabled = false;
        damage.disabled = budget.value === '0';
      }
    });
  });
  get('har-save').addEventListener('click', () => {
    if (report) downloadReport(report, 'EraSeMap-' + report.subject + '.json');
  });
  get('har-print').addEventListener('click', () => {
    if (!report) return;
    expanded = [details.open, checks.open];
    details.open = checks.open = true;
    document.body.classList.add('har-print');
    window.print();
  });
  window.addEventListener('afterprint', () => {
    if (expanded === null) return;
    [details.open, checks.open] = expanded;
    expanded = null;
    document.body.classList.remove('har-print');
  });
})();
