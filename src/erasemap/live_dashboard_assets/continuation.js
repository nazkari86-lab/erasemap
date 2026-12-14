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
    (open ? start : button).focus({preventScroll: true});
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
    details.open = false;
    const first = start.selectedIndex;
    const selected = ids.concat(ids).slice(first, first + Number(length.value));
    get('har-selection').textContent = 'Выбраны для удаления — № ' + selected.join(', ');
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
  function render(data) {
    const {comparisons, rows, test_windows: n, clean, continued} = data;
    const {old, one, replay, subtraction} = comparisons;
    const matches = [replay, subtraction].every(x => x.status === 'MATCH_WITHIN_TEST');
    get('har-headline').textContent = matches
      ? 'После повтора удаления модель совпала с эталоном'
      : 'Совпадение с эталоном не подтверждено';
    get('har-summary').classList.toggle('har-warning', !matches);
    const now = old.changed_labels ? `Вначале отличалось ответов — ${old.changed_labels} из ${n}.` : `Все ${n} ответов модели со старой статистикой совпадали с эталоном.`;
    get('har-message').textContent =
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
      start.disabled = length.disabled = vector.disabled = true;
      info.textContent = vector.checked ?
        'Запускаем Qdrant в Docker, восстанавливаем снимок и пересчитываем модель…' : 'Готовим эталон и сравниваем шесть вариантов модели…';
      info.hidden = false;
      try {
        const data = await request(vector.checked ? 'continuation-vector' : 'continuation', {start: start.value, length: length.value});
        info.hidden = true;
        render(data);
      } catch (error) {
        info.textContent = error.message;
      } finally {
        start.disabled = length.disabled = vector.disabled = false;
      }
    });
  });
  get('har-save').addEventListener('click', () => {
    if (report) downloadReport(report, 'EraSeMap-' + report.subject + '.json');
  });
  get('har-print').addEventListener('click', () => {
    if (!report) return;
    expanded = details.open;
    details.open = true;
    document.body.classList.add('har-print');
    window.print();
  });
  window.addEventListener('afterprint', () => {
    if (expanded === null) return;
    details.open = expanded;
    expanded = null;
    document.body.classList.remove('har-print');
  });
})();
