'use strict';

(() => {
  const panel = get('onnx-settings');
  const form = get('onnx-form');
  const output = get('onnx-result');
  const progress = get('onnx-progress');
  let currentRun = null;

  function clear() {
    if (currentRun) {
      clearTimeout(currentRun.timeout);
      currentRun.worker.terminate();
      currentRun = null;
    }
    onnxReport = null;
    progress.hidden = output.hidden = true;
    get('onnx-rows').replaceChildren();
    get('onnx-versions').open = false;
    output.querySelectorAll('p, strong, h3').forEach(node => node.textContent = '');
    output.removeAttribute('aria-busy');
    renderCase();
  }

  // A file chooser can emit change without input in some browsers.
  for (const id of ['onnx-live', 'onnx-copy']) get(id).addEventListener('change', clear);

  function openFiles() {
    panel.open = true;
    get('onnx-live').focus({preventScroll: true});
    panel.scrollIntoView({block: 'start'});
  }

  function showFailure(message) {
    clear();
    progress.hidden = false;
    progress.dataset.tone = 'danger';
    progress.textContent = message;
    progress.focus();
  }

  function condition(row) {
    return (row.rule === 'min' ? '≥ ' : '≤ ') + String(row.threshold).replace('.', ',');
  }

  function display(value) {
    const n = Math.abs(value);
    if (n && (n < 1e-6 || n >= 1e8)) return value.toExponential(6).replace('.', ',');
    return value.toLocaleString('ru-RU', {maximumSignificantDigits: 8});
  }

  function describe(data) {
    if (data.issue === 'control_failed') return 'Контроль не пройден. Вывод о возврате отложен.';
    if (data.issue === 'unstable') return 'При повторном запуске ответы изменились. Вывод о возврате отложен.';
    return 'Изменилось ответов: ' + data.changed + ' из ' + data.targets +
      '. Совпадений только в старой копии: ' + data.archiveOnly + '.';
  }

  function render(data, demo, subject) {
    const y2024 = data.rows[3];
    const conclusion = demo && !data.issue && y2024.archiveMatch && !y2024.workingMatch
      ? 'За 2024 год прогноз из копии оказался ниже порога. ' + describe(data)
      : describe(data);
    const conditions = 'Проверка ' + condition(data.rows[0]) + ', контроль ' +
      condition(data.rows.at(-1)) + '. Номер ответа — ' + data.column + '.';
    onnxReport = {...data, subject, kind: 'onnx', schema: 'erasemap.onnx.v1',
      demo, conclusion, conditions, observed_at: new Date().toISOString()};
    get('onnx-heading').textContent = demo ? 'Казахстан · восстановление прогноза' : 'Файлы ONNX · ' + subject;
    const sensitivity = get('onnx-sensitivity');
    sensitivity.hidden = !demo || Boolean(data.issue);
    if (!sensitivity.hidden) {
      onnxReport.thresholdChecks = [2.4, 2.45, 2.5].map(threshold => ({
        threshold, count: data.rows.filter(row => row.role === 'target' &&
          row.working > threshold && row.archive <= threshold).length,
      }));
      const counts = onnxReport.thresholdChecks.map(item =>
        item.threshold.toFixed(2).replace('.', ',') + '% — ' + item.count);
      sensitivity.textContent = 'Число лет, когда прогноз не выше порога только в копии. ' +
        counts.join(' · ') + '.';
    }
    const verdict = get('onnx-verdict');
    verdict.textContent = conclusion;
    verdict.dataset.tone = data.issue ? 'danger' : data.archiveOnly || data.workingHits ? 'warning' : 'success';
    get('onnx-context').textContent = demo
      ? 'Годовой прирост населения, %. Рабочая модель обучена без данных Казахстана (76 наблюдений), копия — с ними (95). Условие для 2021–2024 годов — прогноз не выше 2,45%. Для контроля за 2020 год — не ниже нуля.'
      : conditions + ' Признаков на входе — ' + data.features + '.';
    get('onnx-before').textContent = data.workingHits + ' из ' + data.targets;
    get('onnx-after').textContent = data.archiveHits + ' из ' + data.targets;
    get('onnx-passed').textContent = data.controlsPassed + ' из ' + data.controlsTotal;
    const labels = ['Проверка', 'Рабочая', 'Копия', 'Условие выполнено'];
    for (const row of data.rows) {
      const target = row.role === 'target';
      let label = (target ? 'Проверка ' : 'Контроль ') + row.index;
      if (demo) label = target ? String(2020 + row.index) : '2020 · контроль';
      const state = row.archiveMatch ? (row.workingMatch ? 'В обеих' : 'Только в копии') :
        row.workingMatch ? 'Только в рабочей' : 'Нигде';
      const tr = document.createElement('tr');
      if (!data.issue && target && !row.workingMatch && row.archiveMatch) tr.dataset.change = 'true';
      if (!target && (!row.workingMatch || !row.archiveMatch)) tr.dataset.failed = 'true';
      let numbers = [row.working, row.archive].map(value =>
        demo ? value.toFixed(4).replace('.', ',') : display(value));
      if (numbers[0] === numbers[1] && row.working !== row.archive) {
        numbers = [row.working, row.archive].map(value => String(value).replace('.', ','));
      }
      [label, ...numbers, state].forEach((value, i) => {
        const cell = element(i ? 'td' : 'th', value);
        if (i === 0) cell.scope = 'row';
        cell.dataset.label = labels[i];
        tr.append(cell);
      });
      get('onnx-rows').append(tr);
    }
    const repeated = data.stable ? 'Повторные ответы обеих версий совпали. ' : '';
    const context = demo ? 'Сверено с расчётом NumPy: ' + data.reference.checked +
      ' прогнозов. Расхождение не больше 0,000001 п. п. Пороги выбраны после изучения прогнозов. ' : '';
    get('onnx-scope').textContent = repeated + context +
      'Совпадение с условием само по себе не доказывает, что модель хранит запись.' +
      (demo ? '' : ' В отчёт попадут ID, прогнозы и условия. Входные строки и файлы исключены.');
    const detail = get('onnx-versions').querySelectorAll('p');
    detail[0].textContent = 'ONNX Runtime Web ' + data.runtime + ' · ' +
      new Date(onnxReport.observed_at).toLocaleString('ru-RU') + ' · ' + conditions;
    detail[1].textContent = 'Рабочая модель · ' + data.hashes[0];
    detail[2].textContent = 'Старая копия · ' + data.hashes[1];
    output.hidden = false;
    progress.hidden = true;
    output.removeAttribute('aria-busy');
    renderCase();
    output.focus();
  }

  function readProbe(role) {
    return {text: get('onnx-' + role).value, rule: get('onnx-' + role + '-rule').value,
      value: get('onnx-' + role + '-limit').value};
  }

  async function runModels(demo) {
    clear();
    const subject = demo ? 'KAZ' : get('onnx-id').value.trim();
    if (!subject) return showFailure('Введите ID для отчёта.');
    const config = demo ? {
      target: {text: '2021\n2022\n2023\n2024', rule: 'max', value: '2.45'},
      control: {text: '2020', rule: 'min', value: '0'}, column: 1,
    } : {
      target: readProbe('target'), control: readProbe('control'), column: get('onnx-column').value,
      files: [get('onnx-live').files[0], get('onnx-copy').files[0]],
    };
    progress.hidden = false;
    progress.dataset.tone = 'progress';
    progress.textContent = 'Загружаем две модели и повторяем проверку обеих версий…';
    output.setAttribute('aria-busy', 'true');
    let run;
    try {
      const worker = new Worker('/onnx-worker.js', {type: 'module'});
      run = {worker};
      currentRun = run;
      run.timeout = setTimeout(() => {
        if (currentRun === run) showFailure('Проверка заняла больше минуты. Попробуйте модель меньшего размера.');
      }, 60000);
      worker.onerror = () => {
        if (currentRun === run) showFailure('Движок ONNX не запустился. Проверьте поддержку WebAssembly в браузере.');
      };
      worker.onmessage = ({data}) => {
        if (currentRun !== run) return;
        clear();
        if (data.error) showFailure(data.error);
        else render(data.result, demo, subject);
      };
      if (demo) {
        const reference = await fetch('/onnx/reference.json');
        if (!reference.ok) throw new Error();
        config.reference = await reference.json();
        if (currentRun !== run) return;
        config.files = await Promise.all(['working', 'archive'].map(async name => {
          const response = await fetch('/onnx/' + name + '.onnx');
          if (!response.ok) throw new Error();
          return response.blob();
        }));
      }
      if (currentRun === run) worker.postMessage(config);
    } catch {
      if (run && currentRun !== run) return;
      showFailure('Не удалось запустить сравнение. Проверьте комплект и повторите попытку.');
    }
  }

  get('go-onnx').addEventListener('click', openFiles);
  get('onnx-edit').addEventListener('click', openFiles);
  form.addEventListener('input', clear);
  form.addEventListener('reset', clear);
  form.addEventListener('submit', event => {
    event.preventDefault();
    runModels(false);
  });
  get('onnx-demo').addEventListener('click', () => runModels(true));
  get('onnx-download').addEventListener('click', () => {
    if (onnxReport) downloadReport(onnxReport, 'erasemap-onnx.json');
  });
  let wasExpanded = false;
  get('onnx-print').addEventListener('click', () => {
    if (!onnxReport) return;
    wasExpanded = get('onnx-versions').open;
    get('onnx-versions').open = true;
    document.body.classList.add('onnx-print');
    window.print();
  });
  window.addEventListener('afterprint', () => {
    if (!document.body.classList.contains('onnx-print')) return;
    document.body.classList.remove('onnx-print');
    get('onnx-versions').open = wasExpanded;
  });
})();
