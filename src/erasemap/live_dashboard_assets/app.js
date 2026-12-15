'use strict';

const get = (id) => document.getElementById(id);
const stored = 'erasemap.live.capability';
const fragment = new URLSearchParams(location.hash.slice(1));
const initial = location.hash.slice(1);
const dataset = fragment.get('dataset');
const value = fragment.get('token') ?? initial;
let token = /^[A-Za-z0-9_-]{43}$/.test(value) ? value : null;
let population = dataset === 'population';
let recoveryEnabled = fragment.get('recovery') === '1';
let auditEnabled = fragment.get('audit') === '1';
let storesEnabled = fragment.get('stores') !== '0';
let harVectorEnabled = fragment.get('har_vector') === '1';
let isolatedEnabled = fragment.get('isolated') === '1';
let fullComparisonEnabled = fragment.get('full_comparison') === '1';
let sqliteCopyEnabled = fragment.get('sqlite_copy') === '1';
try {
  if (token) {
    sessionStorage.setItem(stored, token);
    sessionStorage.setItem(stored + '.population', String(population));
    sessionStorage.setItem(stored + '.recovery', String(recoveryEnabled));
    sessionStorage.setItem(stored + '.audit', String(auditEnabled));
    sessionStorage.setItem(stored + '.stores', String(storesEnabled));
    sessionStorage.setItem(stored + '.isolated', String(isolatedEnabled));
    sessionStorage.setItem(stored + '.harVector', String(harVectorEnabled));
    sessionStorage.setItem(stored + '.fullComparison', String(fullComparisonEnabled));
    sessionStorage.setItem(stored + '.sqliteCopy', String(sqliteCopyEnabled));
  } else {
    token = sessionStorage.getItem(stored);
    population = sessionStorage.getItem(stored + '.population') === 'true';
    recoveryEnabled = sessionStorage.getItem(stored + '.recovery') === 'true';
    auditEnabled = sessionStorage.getItem(stored + '.audit') === 'true';
    storesEnabled = sessionStorage.getItem(stored + '.stores') !== 'false';
    isolatedEnabled = sessionStorage.getItem(stored + '.isolated') === 'true';
    harVectorEnabled = sessionStorage.getItem(stored + '.harVector') === 'true';
    fullComparisonEnabled = sessionStorage.getItem(stored + '.fullComparison') === 'true';
    sqliteCopyEnabled = sessionStorage.getItem(stored + '.sqliteCopy') === 'true';
  }
} catch {
  // The current tab can still use the capability received in its initial URL.
}
if (initial && initial !== 'main') history.replaceState(null, '', location.pathname);

let current = null;
let lastDeletion = null;
let recovery = null;
let archiveCheck = null;
let missingArchiveCheck = null;
let model = null;
let signed = null;
let checkpointDemo = null;
let onnxReport = null;
let recoveryComparison = null;
let fullComparisonFiles = null;
let sqliteCopy = null;
const derived = {vector: null, learning: null};
let plan = null;
let busy = false;
const form = get('lookup');
const input = get('subject');
const dialog = get('confirm');
const labels = {
  ABSENT_IN_REGISTERED_STORES: ['success', 'В подключённых хранилищах записи не найдены.'],
  UNVERIFIED: ['warning', 'Часть хранилищ недоступна. Проверка неполная.'],
  PRESENT: ['danger', 'В подключённых хранилищах остались записи.'],
};
const errors = {
  'Use a subject ID of 1 to 128 safe ASCII characters.': 'Проверьте ID. Допустимы латинские буквы, цифры и символы . _ : @ + -',
  'Plan changed. Inspect the current counts and prepare a new plan.': 'Данные изменились. Проверьте их и подготовьте новый план.',
  'Resolve unavailable stores before executing.': 'Сначала восстановите доступ к хранилищам.',
  'Delete this country in the current session before running recovery.': 'Сначала удалите записи выбранной страны в этой сессии.',
  'The working stores no longer have zero rows for this country.': 'Записи уже есть в рабочей базе. Повторите проверку.',
  'Could not reset from the verified archives.': 'Не удалось начать заново. Проверьте исходные архивы.',
  'Could not read the verified population archive.': 'Не удалось открыть проверенный архив населения.',
  'No population data for this country code.': 'Данных для этого кода страны нет. Выберите один из пяти кодов вверху.',
  'This SQLite build does not support R*Tree.': 'В установленной версии SQLite отсутствует поддержка R*Tree.',
  'Not enough retained data for the comparison.': 'Для сравнения недостаточно данных других стран.',
  'Not enough training or evaluation data for the comparison.': 'Для обучения или оценки модели недостаточно данных.',
  'Confirmation did not match.': 'Введённый код не совпал.',
};
const columns = { country_code: 'Код страны', country_name: 'Страна', year: 'Год', population: 'Население' };
const number = new Intl.NumberFormat('ru-RU');
const metric = new Intl.NumberFormat('ru-RU', {minimumFractionDigits: 3, maximumFractionDigits: 3});

if (!storesEnabled) {
  document.querySelector('h1').textContent = 'Проверка после удаления и восстановления';
  get('intro-text').textContent = 'Сравните рабочую систему с отдельно восстановленной копией.';
  form.hidden = true;
} else if (population) {
  get('intro-text').textContent = 'Открытые данные Всемирного банка о населении Центральной Азии.';
  get('subject-label').textContent = 'Код страны';
  get('subject-hint').hidden = false;
  input.setAttribute('aria-describedby', 'subject-hint');
  input.value = 'KAZ';
}

function showError(message) {
  get('error').textContent = message;
  get('error').hidden = false;
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

if (recoveryEnabled) {
  get('restart').hidden = false;
  get('research').hidden = false;
  get('derived').hidden = false;
  get('full-recovery-comparison').hidden = !fullComparisonEnabled;
}

async function request(action, body) {
  const response = await fetch(`/api/${action}`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(['stream', 'resilience', 'catchup', 'restricted', 'missing', 'labels', 'step-check', 'gap', 'basket', 'basket-index', 'adam', 'isolated-replay', 'training', 'continuation-vector', 'full-recovery-comparison', 'qdrant-rehearsal'].includes(action) ? 320000 : 180000),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(errors[data.error] ??
    ((action.startsWith('audit-') || action.startsWith('reader-') || ['rank', 'forks', 'repair', 'consensus', 'stream', 'resilience', 'catchup', 'restricted', 'missing', 'labels', 'step-check', 'gap', 'basket', 'basket-index', 'adam', 'isolated-replay', 'training', 'continuation', 'continuation-vector', 'discovery', 'full-recovery-comparison', 'qdrant-rehearsal'].includes(action)) &&
      response.status === 409 ? data.error : null) ??
    'Операция не завершилась. Повторите проверку.');
  return data;
}

async function run(message, operation) {
  if (busy || !token || get('audit-form').dataset.running === 'true') return;
  busy = true;
  for (const button of document.querySelectorAll('button')) button.disabled = true;
  get('error').hidden = true;
  get('progress').textContent = message;
  get('progress').hidden = false;
  try {
    await operation();
  } catch (error) {
    showError(error.message || 'EraSeMap не ответил.');
  } finally {
    busy = false;
    renderCase();
    get('progress').hidden = true;
    for (const button of document.querySelectorAll('button')) button.disabled = false;
    updateAuditTestCount();
  }
}

function render() {
  const [tone, verdict] = labels[current.status];
  get('summary').dataset.tone = tone;
  const affected = lastDeletion?.changes.reduce((sum, change) => sum + (change.deleted ?? 0), 0);
  const partial = lastDeletion?.changes.some(change => change.error);
  const outcome = lastDeletion ? `Удалено записей: ${affected}. ${verdict}` : verdict;
  get('outcome').textContent = outcome + (partial ? ' Часть операций завершилась ошибкой.' : '');
  get('before-label').hidden = !lastDeletion;
  get('count-label').textContent = lastDeletion ? 'Осталось' : 'Найдено';
  get('prepare').hidden = !current.delete_enabled || current.unavailable_stores > 0 ||
    !current.stores.some(store => store.allow_delete && store.count > 0);
  get('rows').replaceChildren(...current.stores.map(storage => {
    const row = document.createElement('tr');
    const name = element('th', storage.label);
    name.scope = 'row';
    if (!population) {
      const scope = element('small', `${storage.kind} · ${storage.scope}`);
      scope.className = 'store-scope';
      name.append(scope);
    }
    const failure = storage.error || lastDeletion?.changes.find(change => change.name === storage.name)?.error;
    if (failure) {
      const message = element('small', failure);
      message.className = 'store-scope';
      name.append(message);
    }
    if (storage.preview_enabled && storage.count !== null) {
      const button = element('button', 'Посмотреть записи');
      button.className = 'button button--text';
      button.setAttribute('aria-label', `Посмотреть записи: ${storage.label}`);
      button.addEventListener('click', () => viewDetails(storage));
      name.append(button);
    }
    row.append(name);
    if (lastDeletion) {
      row.append(element('td', String(lastDeletion.before.stores.find(s => s.name === storage.name).count)));
    }
    row.append(element('td', storage.count === null ? 'Недоступно' : String(storage.count)));
    return row;
  }));
  get('result').hidden = false;
  get('summary').hidden = false;
  get('details').hidden = true;
  get('recovery').hidden = !recoveryEnabled || !current.recovery_ready;
  get('recovery-result').hidden = !recovery;
  get('summary').focus();
}

function viewDetails(storage) {
  run('Загружаем записи…', async () => {
    const details = await request('preview', {subject: current.subject, store: storage.name});
    get('details-heading').textContent = `Записи ${current.subject} · ${storage.label}`;
    get('details-note').textContent = details.truncated ? 'Показаны первые 50 записей.' :
      details.rows.length ? `Показано записей: ${details.rows.length}.` : 'Строк для этого кода нет.';
    const header = document.createElement('tr');
    for (const column of details.columns) {
      const th = element('th', columns[column] ?? column);
      th.scope = 'col';
      header.append(th);
    }
    get('detail-columns').replaceChildren(header);
    get('detail-rows').replaceChildren(...details.rows.map(record => {
      const row = document.createElement('tr');
      record.forEach((v, i) => {
        row.append(element('td', details.columns[i] === 'population' ? number.format(v) : v ?? '—'));
      });
      return row;
    }));
    get('details').hidden = false;
    get('details').focus();
  });
}

form.addEventListener('submit', event => {
  event.preventDefault();
  run('Проверяем хранилища…', async () => {
    current = await request('inspect', {subject: selectedSubject()});
    lastDeletion = null;
    recovery = null;
    archiveCheck = missingArchiveCheck = null;
    render();
  });
});

get('prepare').addEventListener('click', () => {
  run('Готовим план…', async () => {
    plan = await request('prepare', {subject: current.subject});
    const targets = plan.stores.filter(store => store.allow_delete && store.count > 0);
    if (plan.unavailable_stores || !targets.length) {
      current = {...plan, delete_enabled: true};
      render();
      showError('План изменился. Проверьте текущее состояние.');
      return;
    }
    get('plan-message').textContent = population
      ? 'Удаление применяется к рабочим копиям, перечисленным ниже.'
      : 'Из перечисленных хранилищ будут удалены записи выбранного ID.';
    get('plan-rows').replaceChildren(...targets.map(
      item => element('li', `${item.label} · ${item.count}`)
    ));
    get('confirmation-label').textContent = `Для подтверждения введите ${plan.subject}`;
    get('confirmation').value = '';
    dialog.showModal();
    get('confirmation').focus();
  });
});
get('cancel').addEventListener('click', () => dialog.close());
get('confirm-form').addEventListener('submit', event => {
  event.preventDefault();
  const confirmation = get('confirmation').value.trim();
  if (confirmation !== plan.subject) {
    get('confirmation').setCustomValidity('Код должен совпадать с кодом в плане.');
    get('confirmation').reportValidity();
    return;
  }
  dialog.close();
  run('Удаляем записи и проверяем результат…', async () => {
    clearSqliteCopy();
    lastDeletion = await request('delete', {
      subject: plan.subject, digest: plan.plan_digest, confirmation,
    });
    recovery = null;
    archiveCheck = missingArchiveCheck = null;
    const changed = lastDeletion.changes.some(item => item.deleted > 0);
    current = {
      ...lastDeletion.after, delete_enabled: true,
      recovery_ready: changed && lastDeletion.after.status === 'ABSENT_IN_REGISTERED_STORES',
    };
    render();
  });
});
get('confirmation').addEventListener('input', event => event.target.setCustomValidity(''));
get('print').addEventListener('click', () => window.print());
function downloadReport(report, filename) {
  const link = document.createElement('a');
  link.download = filename;
  link.href = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], {type: 'application/json'}));
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
get('download').addEventListener('click', () => {
  if (!current) return;
  const report = {...(lastDeletion ?? current), recovery, model, signed};
  if (archiveCheck) report.archive_check = archiveCheck;
  if (missingArchiveCheck) report.missing_archive_check = missingArchiveCheck;
  if (sqliteCopy?.subject === current.subject) report.sqlite_copy = sqliteCopy;
  for (const [name, result] of Object.entries(derived)) {
    if (result?.subject === current.subject) report[name] = result;
  }
  downloadReport(report, 'erasemap-live-report.json');
});

function checkRecovery(scenario) {
  run('Пробуем восстановить архивы…', async () => {
    recovery = await request('recover', {subject: current.subject, scenario});
    const observation = {...recovery, observed_at: new Date().toISOString()};
    if (scenario === 'missing') missingArchiveCheck = observation;
    else archiveCheck = observation;
    get('recovery-result').hidden = false;
    const outcome = {
      PASS: 'Обычное восстановление вернуло записи. С журналом они не вернулись.',
      UNVERIFIED: 'Для всего реестра недостаточно данных.',
      FAIL: 'После восстановления обнаружено расхождение.',
    };
    get('recovery-outcome').textContent = outcome[recovery.status];
    get('recovery-outcome').dataset.tone = recovery.status === 'PASS' ? 'success' : 'warning';
    get('recovery-progress').textContent =
      `Проверено архивов: ${recovery.verified} из ${recovery.registered}. Удалений в журнале: ${recovery.journal_entries}.`;
    get('recovery-rows').replaceChildren(...recovery.stores.map(result => {
      const row = document.createElement('tr');
      const th = element('th', result.label);
      th.scope = 'row';
      if (result.reason) {
        const reason = element('small', result.reason);
        reason.className = 'store-scope';
        th.append(reason);
      }
      const saved = result.retained === undefined ? '—' : `${result.retained} из ${result.expected}`;
      row.append(th, element('td', result.ordinary ?? '—'), element('td', result.protected ?? '—'),
        element('td', saved));
      return row;
    }));
    get('recovery').focus();
  });
}
get('recover').addEventListener('click', () => checkRecovery('all'));
get('missing').addEventListener('click', () => checkRecovery('missing'));

get('restart').addEventListener('click', () => {
  if (!window.confirm('Начать заново? Рабочие копии вернутся к исходным данным, а журнал этой сессии очистится.')) return;
  run('Восстанавливаем исходное состояние…', async () => {
    await request('reset', {confirmation: 'reset'});
    current = await request('inspect', {subject: 'KAZ'});
    input.value = 'KAZ';
    lastDeletion = null;
    recovery = null;
    archiveCheck = missingArchiveCheck = null;
    model = null;
    signed = null;
    clearDerived();
    clearSqliteCopy();
    clearDiscovery();
    clearLab();
    get('onnx-form').reset();
    get('continuation-form').reset();
    get('adam-form').reset();
    get('consensus-form').reset();
    get('repair-form').reset();
    get('fork-form').reset();
    get('reader-form').reset();
    get('reader-in').reset();
    get('reader-demo').dispatchEvent(new Event('click'));
    get('label-form').reset();
    get('label-live-form').reset();
    get('discovery-form').reset();
    get('model-outcome').textContent = '';
    get('signed-outcome').textContent = '';
    render();
  });
});

function selectedSubject() {
  const subject = input.value.trim();
  return population ? subject.toUpperCase() : subject;
}

function clearDerived() {
  checkpointDemo = null;
  get('checkpoint-demo-outcome').textContent = '';
  get('checkpoint-demo-download').hidden = true;
  for (const name of Object.keys(derived)) {
    derived[name] = null;
    get(`${name}-result`).hidden = true;
  }
}

input.addEventListener('input', clearDerived);
function clearSqliteCopy() {
  sqliteCopy = null;
  get('sqlite-copy-result').hidden = true;
  renderCase();
}
input.addEventListener('input', clearSqliteCopy);
get('sqlite-copy-store').addEventListener('change', clearSqliteCopy);
get('sqlite-copy-file').addEventListener('change', clearSqliteCopy);

function fillLedger(id, rows) {
  get(id).replaceChildren(...rows.map(([label, ...values]) => {
    const row = document.createElement('tr');
    const heading = element('th', label);
    heading.scope = 'row';
    row.append(heading, ...values.map(value => element('td', value)));
    return row;
  }));
}

if (sqliteCopyEnabled && token) {
  request('sqlite-copy-options', {}).then(({stores}) => {
    get('sqlite-copy-store').replaceChildren(...stores.map(store => {
      const option = element('option', `${store.label} · ${store.table}`);
      option.value = store.name;
      return option;
    }));
    get('sqlite-copy').hidden = !stores.length;
  }).catch(error => showError(error.message));
}
get('sqlite-copy-form').addEventListener('submit', event => {
  event.preventDefault();
  if (!input.reportValidity()) return;
  const subject = selectedSubject();
  const file = get('sqlite-copy-file').files[0];
  const store = get('sqlite-copy-store').value;
  if (!file || !store) return;
  if (file.size > 256 * 1024 ** 2) {
    showError('Файл копии превышает 256 МиБ.');
    return;
  }
  run('Сравниваем строки SQLite…', async () => {
    clearSqliteCopy();
    const response = await fetch('/api/sqlite-copy', {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/octet-stream',
        'X-EraSeMap-Subject': subject,
        'X-EraSeMap-Store': store,
      },
      body: file,
    });
    const report = await response.json();
    if (!response.ok) throw new Error(report.error ?? 'Копию SQLite не удалось проверить.');
    if (subject !== selectedSubject() || store !== get('sqlite-copy-store').value ||
        file !== get('sqlite-copy-file').files[0]) return;
    sqliteCopy = report;
    const outcome = get('sqlite-copy-outcome');
    outcome.textContent = sqliteCopyConclusion(report);
    outcome.dataset.tone = sqliteCopyState(report) === 'checked' ? 'success' : 'warning';
    fillLedger('sqlite-copy-rows', [
      ['Рабочая таблица', report.working_count],
      ['Старая копия', report.copy_count],
      ['Есть в обеих', report.shared_count],
      ['Только в старой копии', report.returned_count],
      ['Только в рабочей таблице', report.working_only_count],
    ]);
    const ids = get('sqlite-copy-ids');
    ids.hidden = !report.returned_sample.length;
    ids.textContent = `Ключи только в копии, до 20: ${report.returned_sample.map(key => key.value).join(', ')}`;
    const fields = report.field_comparison;
    const fieldOutcome = get('sqlite-fields-outcome');
    fieldOutcome.textContent = sqliteFieldsConclusion(fields);
    fieldOutcome.dataset.tone = fields?.status === 'PARTIAL' || fields?.changed_count
      ? 'warning' : '';
    get('sqlite-fields-table').hidden = !fields;
    fillLedger('sqlite-fields-rows', (fields?.columns ?? []).map(row => [
      row.column, row.compared_count, row.changed_count,
    ]));
    const changedIds = get('sqlite-fields-ids');
    changedIds.hidden = !fields?.changed_sample.length;
    changedIds.textContent = fields?.changed_sample.length
      ? `Ключи строк с различиями, до 20: ${fields.changed_sample.map(key => key.value).join(', ')}` : '';
    get('sqlite-copy-result').hidden = false;
    get('sqlite-copy-result').focus();
  });
});
get('sqlite-copy-download').addEventListener('click', () => {
  if (sqliteCopy) downloadReport(sqliteCopy, 'erasemap-sqlite-copy.json');
});
function renderVector(result) {
  get('vector-outcome').textContent =
    `${result.subject}: после удаления из таблицы в индексе осталось ${result.stale.target_points} векторов. После очистки — ${result.after.target_points}.`;
  const labels = [
    ['Строки страны в таблице', stage => stage.source_rows],
    ['Векторы страны в индексе', stage => stage.target_points],
    ['Запросы с результатом по стране', stage => `${stage.queries_with_target_hits} из ${stage.queries}`],
    ['Всего векторов в индексе', stage => stage.points],
  ];
  const stages = [result.before, result.stale, result.after];
  fillLedger('vector-rows', labels.map(([label, cell]) => [label, ...stages.map(cell)]));
  const neighbors = stage => stage.latest_neighbors.map(hit => `${hit.country} ${hit.year}`).join(', ');
  get('vector-neighbors').textContent =
    `Запрос по ${result.subject} за ${result.latest_query_year} год. До очистки: ${neighbors(result.stale)}. После очистки: ${neighbors(result.after)}.`;
}

function renderLearning(result) {
  get('learning-outcome').textContent =
    `${result.subject}: старая модель сохранила прогнозы. После переобучения прогноз изменился в среднем на ${metric.format(result.mean_absolute_delta)} п. п.`;
  const lastYear = result.target_test.at(-1).year;
  const labels = [
    ['Примеров в обучении', stage => stage.training_rows],
    ['Примеров выбранной страны в обучении', stage => stage.target_training_rows],
    [`Прогноз прироста за ${lastYear} год, %`, stage => metric.format(stage.predictions.at(-1))],
    ['Средняя ошибка по другим странам, п. п.', stage => metric.format(stage.control_mae)],
  ];
  const stages = [result.before, result.stale, result.after];
  fillLedger('learning-rows', labels.map(([label, cell]) => [label, ...stages.map(cell)]));
  fillLedger('prediction-rows', result.target_test.map((sample, i) => [
    sample.year, ...[sample.actual, result.before.predictions[i], result.after.predictions[i]]
      .map(value => metric.format(value)),
  ]));
  get('learning-scope').textContent =
    `Модель оценивает годовой прирост населения по году. Обучение: ${result.training_years.join('–')}. Проверка ошибки: ${result.control_test_rows} более поздних значений по другим странам. Вывод относится к этой модели и этим данным.`;
}

function checkDerived(name, message, renderResult) {
  if (!input.reportValidity()) return;
  const subject = selectedSubject();
  run(message, async () => {
    const result = await request(name, {subject});
    if (selectedSubject() !== subject) return;
    result.observed_at = new Date().toISOString();
    derived[name] = result;
    renderResult(result);
    const panel = get(`${name}-result`);
    panel.hidden = false;
    panel.focus();
  });
}
get('vector').addEventListener('click', () =>
  checkDerived('vector', 'Проверяем векторный поиск…', renderVector));
get('learning').addEventListener('click', () =>
  checkDerived('learning', 'Обучаем и сравниваем модели…', renderLearning));
get('checkpoint-demo').addEventListener('click', () => {
  if (!input.reportValidity()) return;
  const subject = selectedSubject();
  run('Восстанавливаем модель из сохранённой копии…', async () => {
    const report = await request('model-checkpoint-demo', {subject});
    if (selectedSubject() !== subject) return;
    checkpointDemo = report;
    const outcome = get('checkpoint-demo-outcome');
    if (!report.live_stable || !report.returned) {
      outcome.textContent = 'Возврат прогноза по этому тесту не подтверждён.';
    } else {
      const working = metric.format(report.live.probes[0].prediction);
      const restored = metric.format(report.restored.probes[0].prediction);
      outcome.textContent = `${subject}, прогноз прироста за ${report.test_year} год: рабочая модель ${working} %, копия ${restored} %. Рабочий прогноз сохранился. Порог теста выбран между этими прогнозами.`;
    }
    get('checkpoint-demo-download').hidden = false;
  });
});
get('checkpoint-demo-download').addEventListener('click', () => {
  if (checkpointDemo) downloadReport(checkpointDemo, `erasemap-checkpoint-${checkpointDemo.subject}.json`);
});
for (const name of Object.keys(derived)) {
  get(`${name}-download`).addEventListener('click', () => {
    const result = derived[name];
    if (result) downloadReport(result, `erasemap-${name}-${result.subject}.json`);
  });
}

get('model').addEventListener('click', () => {
  run('Проверяем пути в модели…', async () => {
    model = await request('model', {scenario: 'registered'});
    const names = {'block-restore':'фильтровать восстановление', 'block-sync':'фильтровать синхронизацию',
      'block-import':'фильтровать импорт', 'block-both':'фильтровать импорт и синхронизацию'};
    const path = {'restore': 'архив → база', 'sync': 'база → кэш', 'import': 'выгрузка → кэш'};
    get('model-outcome').textContent =
      `В примере поиска одна проба различила два возможных пути. ` +
      `Пути в модели: архив → база → кэш и выгрузка → кэш. Найден возврат: ${model.witness.map(id => path[id]).join(', ')}. ` +
      `План: ${model.selected.map(id => names[id]).join(' и ')}. Минимальная цена: ${model.minimum_cost}. ` +
      `Для выбора плана выполнено ${model.checks} проверок. При лимите ${model.limited_checks} оптимальный план не подтверждён. ` +
      `Если свидетельства об импорте нет, вывод отложен.`;
  });
});
get('signed').addEventListener('click', () => {
  run('Восстанавливаем базу по подписанному журналу…', async () => {
    signed = await request('signed', {scenario: 'offline'});
    const removed = signed.removed.records;
    const retained = signed.retained.records;
    get('signed-outcome').textContent =
      `Архив проверен по подписи журнала и контрольной сумме. После восстановления удалённых записей: ${removed}. Сохранено остальных: ${retained}.`;
  });
});
function runRecoveryComparison(full) {
  const action = full ? 'full-recovery-comparison' : 'recovery-comparison';
  const message = full ? 'Проверяем SQLite, Redis и Qdrant…' : 'Сравниваем методы на временных копиях SQLite…';
  run(message, async () => {
    const result = get('comparison-result');
    result.hidden = true;
    recoveryComparison = null;
    fullComparisonFiles = null;
    const response = await request(action, {});
    if (full) {
      fullComparisonFiles = response;
      recoveryComparison = JSON.parse(response.report_json);
    } else {
      recoveryComparison = response;
    }
    const methods = ['current_state', 'inventory_aware', 'erasemap'];
    const labels = {
      clean_copy: 'Чистая копия',
      old_copy: 'Старая копия вернула запись',
      working_derivative: 'Запись осталась в рабочей базе',
      missing_copy: 'Копия недоступна',
    };
    const stores = {sqlite: 'SQLite', redis: 'Redis', qdrant: 'Qdrant'};
    const verdicts = {
      COMPLETE: 'Удалено',
      INCOMPLETE: 'Есть данные',
      UNVERIFIED: 'Не ясно',
    };
    const rows = recoveryComparison.trials;
    const totals = methods.map(method => rows.filter(row => row[method] === row.expected).length);
    get('comparison-title').textContent = full ? 'Результаты SQLite, Redis и Qdrant' : 'Результаты SQLite';
    get('comparison-outcome').textContent =
      `Верных решений из ${rows.length}: текущая база ${totals[0]}, реестр копий ${totals[1]}, EraSeMap ${totals[2]}.`;
    fillLedger('comparison-rows', rows.map(row => [
      full ? `${stores[row.family]} — ${labels[row.scenario]}` : labels[row.scenario],
      ...methods.map(method => verdicts[row[method]]),
    ]));
    const restored = rows.filter(row => row.scenario === 'old_copy' && row.observations.restored_present).length;
    const preserved = rows.filter(row => row.observations.control_preserved).length;
    const returned = full ? `Возврат из старой копии обнаружен в ${restored} хранилищах из 3.` :
      restored ? 'Старая копия вернула запись.' : 'Возврата из старой копии нет.';
    get('comparison-observation').textContent =
      `${returned} Контрольная запись сохранилась в ${preserved} из ${rows.length} сценариев.`;
    get('comparison-receipt').hidden = !full;
    result.hidden = false;
    result.focus();
  });
}

function downloadComparisonFile(content, name) {
  const link = document.createElement('a');
  const url = URL.createObjectURL(new Blob([content], {type: 'application/json'}));
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
get('recovery-comparison').addEventListener('click', () => runRecoveryComparison(false));
get('full-recovery-comparison').addEventListener('click', () => runRecoveryComparison(true));
get('comparison-download').addEventListener('click', () => {
  const name = 'erasemap-recovery-comparison.json';
  if (fullComparisonFiles) {
    downloadComparisonFile(fullComparisonFiles.report_json, name);
  } else if (recoveryComparison) {
    downloadReport(recoveryComparison, name);
  }
});
get('comparison-receipt').addEventListener('click', () => {
  if (fullComparisonFiles) {
    downloadComparisonFile(fullComparisonFiles.receipt_json, 'erasemap-recovery-comparison.receipt.json');
  }
});

if (!token) {
  form.querySelector('button').disabled = true;
  showError('Откройте полный адрес, который показал EraSeMap при запуске.');
}

const auditForm = get('audit-form');
const auditSubject = get('audit-subject');
const auditProgress = get('audit-progress');
const auditResults = {qdrant: null, model: null};
const bothSummary = get('audit-both-summary');
let savedTestsFor = null;
let auditRevision = '';
const configuredChecks = {stores: storesEnabled, recovery: recoveryEnabled, qdrant: false, model: false};
const auditStatus = {
  PRESENT: 'Обнаружено',
  NOT_DETECTED: 'Не обнаружено',
  UNVERIFIED: 'Проверка неполная',
};
const auditMetric = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 8});

function formatPrediction(value) {
  return typeof value === 'number' ? auditMetric.format(value) : value;
}

function clearAudit() {
  clearState();
  get('label-live-output').hidden = true;
  get('gap-live-output').hidden = true;
  bothSummary.hidden = true;
  for (const kind of Object.keys(auditResults)) {
    auditResults[kind] = null;
    get(`audit-results-${kind}`).hidden = true;
  }
  renderCase();
}

get('quick-checks').hidden = !auditEnabled;
get('go-discovery').hidden = !recoveryEnabled;
get('go-discovery').addEventListener('click', () => get('discovery').focus());
for (const kind of ['qdrant', 'model']) {
  get('go-' + kind).addEventListener('click', () => {
    const settings = get(kind + '-settings');
    settings.open = true;
    settings.querySelector('input').focus({preventScroll: true});
    settings.scrollIntoView({block: 'start'});
  });
}

function showChanges(report) {
  const {kind, live, restored, assessment, model_test_changes: changes} = report;
  const box = get('audit-change-' + kind);
  box.replaceChildren();
  box.hidden = !['RETURN_DETECTED', 'PARTIAL_RETURN_DETECTED'].includes(assessment.status);
  if (box.hidden) return;
  if (kind === 'qdrant') {
    const ids = report.reappeared_sample_ids;
    const scope = ids.length < report.returned_count ? 'Первые 20 ID только в копии' : 'ID только в копии';
    box.append(element('strong', scope), element('p', ids.join(', ')));
    return;
  }
  box.append(element('strong', 'Ответ рабочей модели → ответ из копии'));
  for (const name of changes.restored_only) {
    const before = live.probes.find(test => test.name === name);
    const after = restored.probes.find(test => test.name === name);
    const item = element('p', name);
    item.append(element('span', formatPrediction(before.prediction) + ' → ' + formatPrediction(after.prediction)));
    box.append(item);
  }
}

function renderContentComparison(report) {
  const info = report.content_comparison;
  const section = get('point-differences');
  section.hidden = !report.content_requested;
  if (section.hidden) return;
  const rows = get('point-details');
  rows.replaceChildren();
  get('point-samples').hidden = !info?.samples.length;
  const coverage = get('point-coverage');
  const scope = get('point-scope');
  if (!info) {
    coverage.textContent = 'Содержимое не удалось сопоставить.';
    scope.textContent = 'Проверьте доступность коллекций и полноту списка ID.';
    return;
  }
  if (!info.checked_count) {
    coverage.textContent = info.complete ? 'Общих ID нет.' : 'Среди проверенных точек общих ID нет.';
    scope.textContent = 'Сравнить содержимое можно только при совпадении ID.';
    return;
  }
  const counts = [];
  if (info.vector_changed_count !== null) counts.push('вектор — ' + info.vector_changed_count);
  for (const [name, value] of Object.entries(info.fields)) {
    counts.push(`«${name}» — ${info.unobserved_fields.includes(name) ? 'поле не найдено' : value}`);
  }
  coverage.textContent = `Проверено точек: ${info.checked_count}. Число отличий по каждому признаку: ${counts.join(', ')}.`;
  for (const item of info.samples) {
    const row = document.createElement('tr');
    const key = element('th', item.id);
    key.scope = 'row';
    const changed = [...(item.vector ? ['Вектор'] : []), ...item.fields.map(name => 'Поле «' + name + '»')];
    row.append(key, element('td', changed.join(', ')));
    rows.append(row);
  }
  const prefix = info.changed_count > info.samples.length ? 'Показаны первые 20 ID. ' : '';
  scope.textContent = prefix + (info.changed_count
    ? 'Копия содержит другие значения. Чтобы связать разницу с удалением, нужна история изменений.'
    : info.complete ? 'В выбранных данных различий нет.' : 'Сверка неполная.');
}

function renderAudit(report) {
  showChanges(report);
  const {kind, live, restored, subject} = report;
  const stages = [live, restored];
  const notice = get(`audit-note-${kind}`);
  const changes = report.model_test_changes;
  const conclusion = recoveryConclusion(report);
  notice.textContent = [`ID ${subject}.`, conclusion.text, conclusion.reason].filter(Boolean).join(' ');
  notice.dataset.tone = conclusion.state === 'checked' ? 'success' : 'warning';
  const base = [
    ['Результат', ...stages.map(stage => stage.reason ?? auditStatus[stage.status])],
    ['Проверено', ...stages.map(stage => new Date(stage.observed_at).toLocaleTimeString('ru-RU'))],
  ];
  if (report.live_before_restore) {
    const stable = report.live_stable === true ? 'Совпало' :
      report.live_stable === false ? 'Совпадение не подтверждено' : 'Сверено частично';
    base.push(['Рабочая версия до и после загрузки', stable, '—']);
  }
  if (kind === 'qdrant') {
    renderContentComparison(report);
    fillLedger('audit-rows-qdrant', [
      ...base,
      ['Коллекция', ...stages.map(stage => stage.collection ?? '—')],
      ['Найдено точек', ...stages.map(stage => stage.count ?? '—')],
      ['Сверено ID', ...stages.map(stage =>
        stage.ids_checked === undefined ? '—' : `${stage.ids_checked} из ${stage.count}`)],
      ['ID точек (до 20)', ...stages.map(stage => stage.ids?.join(', ') || '—')],
      ...(report.returned_count === undefined ? [] : [
        ['Совпало по ID в обеих коллекциях', report.shared_count, report.shared_count],
        ['Только в проверенных ID копии', '—', report.returned_count],
        ...(report.reappeared_sample_ids.length
          ? [['ID только в копии (до 20)', '—', report.reappeared_sample_ids.join(', ')]] : []),
        ...(report.live_only_count === undefined ? [] : [
          ['Только в рабочей коллекции', report.live_only_count, '—'],
          ...(report.live_only_sample_ids.length
            ? [['ID только в рабочей (до 20)', report.live_only_sample_ids.join(', '), '—']] : []),
        ]),
      ]),
    ]);
    return;
  }
  const values = report.model_output_changes;
  const detail = get('audit-output-model');
  detail.hidden = !values;
  detail.textContent = values
    ? 'Изменилось ответов: ' + values.changed_count + ' из ' + values.checked_count +
      '. Из них с прежним результатом теста: ' + values.same_match_changed_value.length + '.'
    : '';
  fillLedger('audit-rows-model', [
    ...base,
    ['Версия', ...stages.map(stage => stage.version ?? '—')],
    ['Совпадений по ID', ...stages.map(stage => stage.hits ?? '—')],
    ['Пройдено контрольных тестов', ...stages.map(stage =>
      stage.controls_total === undefined ? '—' : `${stage.controls_passed} из ${stage.controls_total}`)],
    ...(changes ? [
      ['Сработало только в одной версии', changes.live_only.length, changes.restored_only.length],
      ...(changes.live_only.length || changes.restored_only.length
        ? [['Какие тесты', changes.live_only.join(', ') || '—', changes.restored_only.join(', ') || '—']] : []),
    ] : []),
  ]);
  const sample = live.probes ?? restored.probes ?? [];
  get('audit-probes').hidden = !sample.length;
  fillLedger('audit-probe-rows', sample.map((probe, index) => [
    probe.role === 'control' ? `Контроль · ${probe.name}` : probe.name,
    ...stages.map(stage => {
      const test = stage.probes?.[index];
      return test ? `${formatPrediction(test.prediction)} · ${test.matched ? 'совпало' : 'без совпадения'}` : '—';
    }),
  ]));
}

async function auditRun(message, operation) {
  if (auditForm.dataset.running === 'true' || busy || !token) return;
  auditForm.dataset.running = 'true';
  get('external-audit').setAttribute('aria-busy', 'true');
  auditSubject.readOnly = true;
  const editable = get('external-audit').querySelectorAll(
    'input:not(#audit-subject):not(:disabled), select:not(:disabled), textarea:not(:disabled), button:not(:disabled)'
  );
  for (const field of editable) field.disabled = true;
  auditProgress.hidden = false;
  auditProgress.textContent = message;
  try {
    await operation();
  } catch (error) {
    auditProgress.textContent = error.message;
  } finally {
    delete auditForm.dataset.running;
    get('external-audit').removeAttribute('aria-busy');
    auditSubject.readOnly = false;
    for (const field of editable) field.disabled = false;
    updateAuditTestCount();
    updateGuide();
    renderCase();
  }
}

function showAuditResult(report) {
  auditResults[report.kind] = report;
  renderAudit(report);
  const panel = get(`audit-results-${report.kind}`);
  panel.hidden = false;
  panel.focus();
  auditProgress.hidden = true;
}

const guide = get('restore-steps');
function updateGuide() {
  if (guide.hidden) return;
  const id = auditSubject.value.trim();
  const steps = [
    ['Qdrant', !get('audit-restore-qdrant-box').hidden, 'Подключите рабочую коллекцию.', 'qdrant-settings'],
    ['Модель', !get('audit-restore-model-box').hidden, 'Укажите URL предсказаний и API восстановления.', 'model-settings'],
    ['ID и тесты', Boolean(id && savedTestsFor===id), 'Введите ID, добавьте пример и контроль.', 'audit-model-tests'],
    ['Копии', Boolean(get('audit-snapshot').files.length && get('audit-checkpoint').value.trim()),
      'Выберите .snapshot и укажите ID версии.', 'audit-snapshot']
  ];
  if(!steps[1][1]) steps[2][1]=false;
  if(!steps[0][1]||!steps[1][1]||!steps[2][1]) steps[3][1]=false;
  const first = steps.findIndex(item=>!item[1]);
  const note = get('guide-note');
  note.textContent = first===-1?'Всё заполнено. Проверьте ID и запустите восстановление ниже.':steps[first][2];
  const list = get('guide-list');
  if (!list.children.length) {
    steps.forEach(([title,,,target],i)=>{
      const li = element('li','');
      const button = element('button','');
      button.type='button';
      button.append(element('b',(i+1)+' · '+title),element('span',''));
      button.addEventListener('click',()=>{
        if(i<2) return get(i?'go-model':'go-qdrant').click();
        if(i===2) {
          if (!auditSubject.value.trim() || !validAuditSubject()) {
            get(target).open=true;
            return auditSubject.focus();
          }
          get(target).open=true;
          return get(target).querySelector('select').focus();
        }
        if (!get('audit-snapshot').files.length) return get(target).focus();
        if (!get('audit-checkpoint').value.trim()) return get('audit-checkpoint').focus();
        get('audit-restore-both').focus();
      });
      li.append(button);
      list.append(li);
    });
  }
  steps.forEach(([,done],i)=>{
    const btn=list.children[i].firstChild;
    btn.disabled=i===2?get('audit-model-tests').hidden:i===3?!steps[0][1]||!steps[1][1]||!steps[2][1]:false;
    btn.dataset.state=done?'done':first===i?'next':'pending';
    btn.lastChild.textContent=done?(i===1?'Сохранено':'Готово'):first===i?'Заполнить':'Далее';
  });
}
get('go-both').addEventListener('click',()=>{
  guide.hidden=false;
  updateGuide();
  guide.focus({preventScroll:true});
  guide.scrollIntoView({block:'start'});
});
get('guide-hide').addEventListener('click',()=>{
  guide.hidden=true;
  get('go-both').focus();
});
for (const event of ['input','change']) {
  get('external-audit').addEventListener(event,()=>queueMicrotask(updateGuide));
}

function updateBothActions() {
  const single = get('audit-restore-qdrant-box').hidden || get('audit-restore-model-box').hidden;
  get('audit-both-actions').hidden = single;
  for (const id of ['audit-restore-qdrant', 'audit-restore-model']) {
    get(id).classList.toggle('button--primary', single);
    get(id).classList.toggle('button--quiet', !single);
  }
}

function applyAuditOptions(options) {
  if (auditRevision !== options.revision) {
    get('gap-live-scope').value = 'open';
    get('gap-live-scope').dispatchEvent(new Event('change', {bubbles:true}));
  }
  auditRevision = options.revision;
  configuredChecks.qdrant = options.qdrant.length > 0;
  configuredChecks.model = options.model;
  const description = [];
  if (options.qdrant.length) description.push(`Qdrant: ${options.qdrant.join(' → ')} · поле ${options.payload_field}`);
  if (options.qdrant.length) {
    const scope = [...(options.vectors ? ['векторы'] : []), ...(options.fields || [])];
    description.push(scope.length ? 'Дополнительно сверяются ' + scope.join(', ') : 'Сверяются только ID');
  }
  if (options.model) description.push('Настройки модели сохранены');
  get('audit-config-note').textContent = description.length
    ? description.join('. ') + '.' : 'Подключите рабочую коллекцию или модель.';
  const qdrantEdited = get('qdrant-connect').dataset.edited === 'true';
  const modelEdited = get('model-connect').dataset.edited === 'true';
  get('audit-qdrant').hidden = qdrantEdited || !options.compare_qdrant;
  get('audit-model').hidden = modelEdited || !options.compare_model;
  get('audit-model-tests').hidden = modelEdited || !options.panel_probes;
  get('state-external').hidden = modelEdited || !options.compare_model;
  clearState(true);
  get('gap-external').hidden = modelEdited || !options.compare_model;
  get('label-external').hidden = modelEdited || !options.compare_model;
  get('label-live-output').hidden = true;
  get('gap-live-output').hidden = true;
  get('audit-restore-qdrant-box').hidden = qdrantEdited || !options.qdrant.length;
  get('audit-restore-model-box').hidden = modelEdited || !options.restore_model;
  updateBothActions();
  auditForm.hidden = !description.length;
  updateGuide();
  renderCase();
}

for (const kind of ['qdrant', 'model']) {
  const settingsForm = get(`${kind}-connect`);
  settingsForm.addEventListener('input', () => {
    clearAuditKind(kind);
    if (configuredChecks[kind]) {
      auditProgress.hidden = false;
      auditProgress.textContent = 'Форма изменена. Подключитесь заново, чтобы применить новые настройки.';
      get('audit-' + kind).hidden = true;
      get('audit-restore-' + kind + '-box').hidden = true;
      updateBothActions();
      if (kind === 'model') {
        get('audit-model-tests').hidden = true;
        get('label-external').hidden = true;
        get('gap-external').hidden = true;
        get('state-external').hidden = true;
        clearState(true);
      }
      settingsForm.dataset.edited = 'true';
    }
  });
  settingsForm.addEventListener('submit', event => {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(settingsForm));
    for (const [name, value] of Object.entries(fields)) fields[name] = value.trim();
    let route = `audit-connect-${kind}`;
    if (kind === 'qdrant') {
      if (fields.vectors || fields.fields) {
        fields.vectors ||= 'no';
        route += '-content';
      } else {
        delete fields.fields;
      }
    }
    auditRun('Подключаем…', async () => {
      const options = await request(route, fields);
      delete settingsForm.dataset.edited;
      if (kind === 'model') savedTestsFor = null;
      applyAuditOptions(options);
      for (const secret of settingsForm.querySelectorAll('input[type=password]')) secret.value = '';
      clearAuditKind(kind);
      get(kind === 'model' ? 'audit-checkpoint' : 'audit-snapshot').value = '';
      get(`${kind}-settings`).open = false;
      auditProgress.textContent = kind === 'qdrant' ? 'Рабочая коллекция подключена.' :
        'Настройки сохранены. Введите ID и сохраните тесты модели.';
      if (!guide.hidden && (!options.restore_model || !options.qdrant.length)) {
        guide.focus();
      } else {
        auditSubject.focus();
        auditSubject.select();
      }
    });
  });
}

auditSubject.addEventListener('input', () => {
  auditSubject.setCustomValidity('');
  auditProgress.hidden = true;
  clearAudit();
});
get('audit-probe-form').addEventListener('input', invalidateTests);
for (const [id, event, kind] of [['audit-snapshot', 'change', 'qdrant'], ['audit-checkpoint', 'input', 'model']]) {
  get(id).addEventListener(event, () => {
    auditProgress.hidden = true;
    clearAuditKind(kind);
  });
}
const auditTestList = get('audit-test-list');
const addTestButtons = {subject: get('audit-add-subject'), control: get('audit-add-control')};
let nextAuditTest = 3;

function updateAuditTestCount() {
  const count = auditTestList.children.length;
  get('audit-test-count').textContent = `${count} из 20 тестов`;
  for (const button of Object.values(addTestButtons)) button.disabled = count >= 20;
}

for (const [role, button] of Object.entries(addTestButtons)) {
  button.addEventListener('click', () => {
    if (auditTestList.children.length >= 20) return;
    const source = auditTestList.querySelector(`fieldset[data-role="${role}"]`);
    const fieldset = source.cloneNode(true);
    const title = `${source.dataset.name} ${nextAuditTest++}`;
    fieldset.dataset.name = title;
    fieldset.querySelector('legend').textContent = title;
    const name = document.createElement('input');
    name.name = 'test_name';
    name.required = true;
    name.maxLength = 80;
    name.value = title;
    const label = element('label', 'Название теста');
    label.append(name);
    fieldset.querySelector('legend').after(label);
    for (const field of fieldset.querySelectorAll('textarea, input:not([name="test_name"])')) {
      field.value = '';
    }
    const remove = element('button', 'Убрать этот тест');
    remove.type = 'button';
    remove.className = 'button button--text';
    remove.addEventListener('click', () => {
      invalidateTests();
      fieldset.remove();
      updateAuditTestCount();
      button.focus();
    });
    fieldset.append(remove);
    invalidateTests();
    auditTestList.append(fieldset);
    updateAuditTestCount();
    name.focus();
  });
}

get('audit-probe-form').addEventListener('submit', event => {
  event.preventDefault();
  if (!validAuditSubject()) return;
  const tests = Array.from(auditTestList.children, group => ({
    name: group.querySelector('[name="test_name"]')?.value ?? group.dataset.name,
    role: group.dataset.role,
    input: group.querySelector('textarea').value,
    rule: group.querySelector('select').value,
    value: group.querySelector('input:not([name="test_name"])').value,
  }));
  const input_type = event.currentTarget.elements.input_type.value;
  auditRun('Сохраняем тесты…', async () => {
    const subject = auditSubject.value.trim();
    const saved = await request('audit-probe-set', {input_type, tests: JSON.stringify(tests), subject});
    auditRevision = saved.revision;
    savedTestsFor = subject;
    clearAuditKind('model');
    auditProgress.textContent = 'Тесты модели сохранены для этого ID.';
    get('audit-model-tests').open = false;
    if (!guide.hidden) guide.focus();
  });
});

auditForm.addEventListener('submit', event => {
  event.preventDefault();
  const action = event.submitter;
  if (!action || action.hidden) return;
  const kind = action.id === 'audit-qdrant' ? 'qdrant' : 'model';
  if (!validAuditSubject() || (kind === 'model' && !readyForModel())) return;
  auditRun('Проверяем обе версии…', async () => {
    clearAuditKind(kind);
    showAuditResult(await request(`audit-${kind}`, {subject: auditSubject.value.trim()}));
  });
});

function clearAuditKind(kind) {
  clearState();
  if (kind === 'model') {
    get('gap-live-output').hidden = true;
    get('label-live-output').hidden = true;
  }
  bothSummary.hidden = true;
  auditResults[kind] = null;
  get(`audit-results-${kind}`).hidden = true;
  renderCase();
}

function validAuditSubject() {
  const value = auditSubject.value.trim();
  auditSubject.setCustomValidity(/^[A-Za-z0-9][A-Za-z0-9._:@+-]{0,127}$/.test(value) ? '' :
    'Начните с латинской буквы или цифры. Допустимы также . _ : @ + -');
  return auditSubject.reportValidity();
}

function readyForModel() {
  if (get('audit-model-tests').hidden || savedTestsFor === auditSubject.value.trim()) return true;
  const tests = get('audit-model-tests');
  tests.open = true;
  auditProgress.hidden = false;
  auditProgress.textContent = 'Сохраните тесты модели для этого ID перед запуском.';
  tests.querySelector('textarea').focus();
  return false;
}

function invalidateTests() {
  savedTestsFor = null;
  auditProgress.hidden = true;
  clearAuditKind('model');
}

function readSnapshot() {
  const file = get('audit-snapshot').files[0];
  if (file && file.size && file.size <= 2 * 1024**3) return file;
  auditProgress.hidden = false;
  auditProgress.textContent = 'Выберите непустой файл снимка размером до 2 ГиБ.';
  get('audit-snapshot').focus();
  return null;
}

function readCheckpoint() {
  const checkpoint = get('audit-checkpoint').value.trim();
  if (/^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$/.test(checkpoint)) return checkpoint;
  auditProgress.hidden = false;
  auditProgress.textContent = 'Укажите ID версии из латинских букв, цифр и знаков . _ : -';
  get('audit-checkpoint').focus();
  return null;
}

async function uploadSnapshot(file, checkpoint) {
  const headers = {
    Authorization: 'Bearer ' + token, 'Content-Type': 'application/octet-stream',
    'X-EraSeMap-Subject': auditSubject.value.trim(),
  };
  if (checkpoint) {
    headers['X-EraSeMap-Checkpoint'] = checkpoint;
    headers['X-EraSeMap-Revision'] = auditRevision;
  }
  const response = await fetch(checkpoint ? '/api/audit-restore-both' : '/api/audit-restore-qdrant',
    {method: 'POST', headers, body: file});
  const report = await response.json();
  if (!response.ok) throw new Error(response.status === 409 ? report.error :
    'Загрузка прервана. Проверьте состояние копий перед повтором.');
  return report;
}

function showBoth(result) {
  applyAuditOptions(result.options);
  const rows = get('audit-both-list');
  rows.replaceChildren();
  for (const [kind, title] of [['qdrant', 'Qdrant'], ['model', 'Модель']]) {
    const report = result.reports[kind];
    const row = document.createElement('div');
    row.append(element('h4', title));
    if (!report) {
      row.dataset.state = 'incomplete';
      row.append(element('strong', 'Проверка не завершена'), element('p', result.errors[kind]));
    } else {
      auditResults[kind] = report;
      renderAudit(report);
      const panel = get('audit-results-' + kind);
      panel.hidden = false;
      const conclusion = recoveryConclusion(report);
      row.dataset.state = conclusion.state;
      const left = kind === 'qdrant' ? report.live.count : report.live.hits;
      const right = kind === 'qdrant' ? report.restored.count : report.restored.hits;
      const unit = kind === 'qdrant' ? 'Точек' : 'Совпадений в тестах';
      const titleText = conclusion.state === 'incomplete' ? 'Проверка не завершена' :
        unit + '  ' + (left ?? '—') + ' → ' + (right ?? '—');
      row.append(element('strong', titleText),
        element('p', [conclusion.text, conclusion.reason].filter(Boolean).join(' ')));
      if (report.reappeared_sample_ids?.length) {
        row.append(element('p', 'ID только в копии (до 20) — ' + report.reappeared_sample_ids.join(', ')));
      }
      if (kind === 'model' && report.model_output_changes) {
        const {changed_count, checked_count} = report.model_output_changes;
        const names = report.model_output_changes.changed_tests;
        if (changed_count) {
          for (const name of names.slice(0, 3)) {
            const before = report.live.probes.find(item => item.name === name);
            const after = report.restored.probes.find(item => item.name === name);
            row.append(element('p', name + ' · ' + formatPrediction(before.prediction) + ' → ' + formatPrediction(after.prediction)));
          }
        }
        if (!changed_count || checked_count > 1) {
          row.append(element('p', 'Изменилось ответов — ' + changed_count + ' из ' + checked_count + '.'));
        }
      }
      const link = element('button', 'Подробнее о проверке ' + (kind === 'qdrant' ? 'Qdrant' : 'модели'));
      link.type = 'button';
      link.className = 'button button--text';
      link.addEventListener('click', () => panel.focus());
      row.append(link);
      if (kind==='model' && !get('gap-external').hidden) {
        const review = element('button', 'Проверить историю обучения');
        review.type='button';
        review.className='button button--text';
        review.addEventListener('click',()=>{
          const section=get('gap-external');
          section.open=true;
          section.querySelector('summary').focus({preventScroll:true});
          section.scrollIntoView({block:'start'});
        });
        row.append(review);
        const seal=element('button','Сверить веса и память');
        seal.type='button';
        seal.className='button button--text';
        seal.addEventListener('click',()=>{
          get('state-external').open=true;
          get('state-pin').focus();
        });
        row.append(seal);
      }
    }
    rows.append(row);
  }
  get('audit-both-title').textContent = 'Что вернулось из копий · ID ' + result.subject;
  auditProgress.hidden = true;
  bothSummary.hidden = false;
  bothSummary.focus({preventScroll: true});
  bothSummary.scrollIntoView({block: 'start'});
}

get('audit-restore-both').addEventListener('click', () => {
  if (!validAuditSubject() || !readyForModel()) return;
  const file = readSnapshot();
  if (!file) return;
  const checkpoint = readCheckpoint();
  if (!checkpoint) return;
  auditRun('Восстанавливаем снимок Qdrant и версию модели в отдельных копиях…', async () => {
    clearAudit();
    showBoth(await uploadSnapshot(file, checkpoint));
  });
});

get('audit-restore-qdrant').addEventListener('click', () => {
  if (!validAuditSubject()) return;
  const file = readSnapshot();
  if (!file) return;
  auditRun('Загружаем снимок и проверяем новую коллекцию…', async () => {
    clearAuditKind('qdrant');
    showAuditResult(await uploadSnapshot(file));
    applyAuditOptions(await request('audit-options', {}));
  });
});

get('audit-restore-model').addEventListener('click', () => {
  if (!validAuditSubject() || !readyForModel()) return;
  const checkpoint = readCheckpoint();
  if (!checkpoint) return;
  auditRun('Восстанавливаем модель и запускаем тесты…', async () => {
    clearAuditKind('model');
    const report = await request('audit-restore-model', {subject: auditSubject.value.trim(), checkpoint});
    showAuditResult(report);
    applyAuditOptions(await request('audit-options', {}));
  });
});

for (const kind of Object.keys(auditResults)) {
  get(`audit-download-${kind}`).addEventListener('click', () => {
    const report = auditResults[kind];
    if (report) downloadReport(report, `erasemap-${kind}-audit.json`);
  });
}

if (auditEnabled && token) {
  if (population) auditSubject.value = input.value;
  request('audit-options', {}).then(applyAuditOptions).catch(error => {
    get('audit-config-note').textContent = error.message;
  });
}

const reportStates = {
  checked: 'Проверено',
  finding: 'Найден остаток или расхождение',
  partial_finding: 'Найдены различия при неполной проверке',
  incomplete: 'Неполная проверка',
  pending: 'Не запускалось',
  demo: 'Демонстрация',
};

function renderCase() {
  const results = {
    stores: current, deletion: lastDeletion,
    sqlite_copy: sqliteCopy,
    archives: archiveCheck, missing_archive: missingArchiveCheck,
    ...derived, checkpoint: checkpointDemo, onnx: onnxReport, ...auditResults,
  };
  const subjects = [...new Set(Object.values(results).map(result => result?.subject).filter(Boolean))];
  const selector = get('case-id');
  const subject = subjects.includes(selector.value) ? selector.value : subjects[0] ?? '';
  selector.replaceChildren(...subjects.map(id => element('option', id)));
  selector.value = subject;
  selector.hidden = get('case-id-label').hidden = subjects.length < 2;
  const now = new Date().toISOString();
  const report = liveReport(subject, results, configuredChecks, now);
  const section = get('case-report');
  section.hidden = !subject || !report.checks.some(check => check.state !== 'pending');
  get('case-subject').textContent = `ID ${subject}`;
  get('case-checks').replaceChildren(...report.checks.map(check => {
    const item = document.createElement('div');
    item.className = 'case-check';
    const heading = element('h3', check.title);
    const state = element('p', reportStates[check.state]);
    state.className = 'case-state';
    state.dataset.state = check.state;
    item.append(heading, state);
    if (check.observed_at) {
      const time = element('p', new Date(check.observed_at).toLocaleString('ru-RU'));
      time.className = 'field-help';
      item.append(time);
    }
    if (check.facts.length) {
      const facts = document.createElement('dl');
      for (const [label, value] of check.facts) facts.append(element('dt', label), element('dd', value));
      item.append(facts);
    }
    return item;
  }));
  return report;
}

get('case-id').addEventListener('change', renderCase);
get('case-export').addEventListener('click', () => {
  const report = renderCase();
  downloadReport(report, 'erasemap-check-summary.json');
});
get('case-print').addEventListener('click', () => {
  renderCase();
  document.body.classList.add('case-print');
  window.print();
});
window.addEventListener('afterprint', () => document.body.classList.remove('case-print'));

const discoveryForm = get('discovery-form');
const discoveryNames = {
  optimal: 'Точный план EraSeMap', minimax: 'Минимакс',
  greedy: 'Жадный выбор', pairs_per_cost: 'Жадный выбор с учётом цены',
};
const discoveryNodes = {
  archive: 'архив', records: 'записи', sql: 'база SQL', export: 'выгрузка', source: 'источник',
  replica: 'реплика', mirror: 'зеркало', worker: 'обработчик', embedding: 'векторизация',
  vector: 'индекс', queue: 'очередь', retry: 'повтор',
};
const discoveryExamples = {
  present: 'Путь возврата есть', absent: 'Пути возврата нет',
  unique: 'Осталась одна схема', equivalent: 'Несколько схем дают одинаковые ответы',
  ambiguous: 'Одинаковые ответы, разный риск', unresolved: 'Бюджета не хватило',
};
let discoveryReport = null;
let discoveryRevision = 0;
function clearDiscovery() {
  discoveryRevision++;
  discoveryReport = null;
  get('discovery-result').hidden = true;
  get('discovery-progress').textContent = '';
}

function discoveryExample(category, item) {
  const section = document.createElement('details');
  const family = discoveryForm.elements.family.querySelector('[value="' + item.family + '"]').textContent;
  section.append(element('summary', discoveryExamples[category] + ' · ' + family));
  if (item.steps.length) {
    const list = document.createElement('ol');
    for (const step of item.steps) {
      const points = step.checkpoints.map((key, index) => {
        const seen = step.trace.findIndex((bit, i) => bit && i % step.checkpoints.length === index);
        const tick = Math.floor(seen / step.checkpoints.length) + 1;
        return discoveryNodes[key] + (seen < 0 ? ' — нет следа' : ' — шаг ' + tick);
      }).join(', ');
      list.append(element('li', `За ${step.cost} ед. проверили, где появился след. Наблюдения — ${points}. Схем осталось ${step.before} → ${step.after}.`));
    }
    section.append(list);
  } else {
    section.append(element('p', 'План остановился до первой проверки.'));
  }
  const routes = new Set();
  for (const paths of Object.values(item.paths)) {
    if (!paths.length) routes.add('Пути нет');
    for (const path of paths) routes.add(path.map(key => discoveryNodes[key]).join(' → '));
  }
  section.append(element('strong', 'Варианты среди оставшихся схем'));
  for (const route of routes) section.append(element('p', route));
  return section;
}

function renderDiscovery(report) {
  const {totals, budget, hypotheses: n, catalogues, objective} = report;
  const best = totals.optimal;
  const path = objective === 'return';
  const selected = field => discoveryForm.elements[field].selectedOptions[0].textContent;
  get('discovery-scope').textContent =
    `${selected('objective')} · ${selected('family')} · Каталогов ${catalogues} · Бюджет ${budget}`;
  get('discovery-outcome').textContent = path
    ? `EraSeMap определил, есть ли путь возврата, в ${n - best.unresolved} из ${n} случаев`
    : `EraSeMap определил группу неразличимых схем в ${n - best.unresolved} из ${n} случаев`;
  const parts = path ? [['Путь есть', best.present], ['Пути нет', best.absent]]
    : [['Одна схема', best.unique], ['Несколько схем', best.equivalent]];
  parts.push(['Нет вывода', best.unresolved]);
  get('discovery-counts').replaceChildren(...parts.map(([label, value]) => {
    const group = document.createElement('div');
    group.append(element('dt', label), element('dd', value));
    return group;
  }));
  const mixed = best.ambiguous_return;
  get('discovery-limit').textContent = path
    ? `В ${mixed} случаях даже все проверки вместе не различают схемы с путём возврата и без него. Ещё ${best.unresolved - mixed} остались без ответа при выбранном бюджете.`
    : `В ${mixed} случаях группа определена, но схемы в ней расходятся в том, возможен ли возврат. В режиме «Есть ли путь возврата» такие случаи остаются без вывода.`;
  const chart = get('discovery-chart');
  chart.replaceChildren();
  const scores = Object.keys(discoveryNames).map(key => [key, n - totals[key].unresolved]);
  scores.sort((a, b) => b[1] - a[1]);
  for (const [method, value] of scores) {
    const row = document.createElement('div');
    const bar = document.createElement('progress');
    bar.max = n;
    bar.value = value;
    bar.setAttribute('aria-label', discoveryNames[method]);
    bar.setAttribute('aria-valuetext', `${value} из ${n}`);
    row.append(element('span', discoveryNames[method]), bar, element('strong', value));
    chart.append(row);
  }
  const difference = scores[0][1] - scores[1][1];
  get('discovery-note').textContent =
    (difference ? `Разница с лучшим из остальных методов — ${difference}.` : 'Лучшие результаты совпали.') +
    ' Все методы учитывают остаток бюджета перед каждым шагом.' +
    (budget === 0 && path ? ' Если все схемы изначально согласны, ответ известен без проверок.' : '');
  get('discovery-examples').replaceChildren(...Object.entries(report.examples)
    .map(([category, item]) => discoveryExample(category, item)));
  const panel = get('discovery-result');
  panel.hidden = false;
  panel.focus();
}

discoveryForm.addEventListener('input', clearDiscovery);
discoveryForm.addEventListener('submit', event => {
  event.preventDefault();
  if (busy) return;
  clearDiscovery();
  const revision = discoveryRevision;
  const params = Object.fromEntries(new FormData(discoveryForm));
  params.budget = String(Number(params.budget));
  const progress = get('discovery-progress');
  progress.textContent = 'Строим планы и проверяем все ветви…';
  run(progress.textContent, async () => {
    try {
      const report = await request('discovery', params);
      if (revision !== discoveryRevision) return;
      progress.textContent = '';
      discoveryReport = report;
      renderDiscovery(report);
    } catch (error) {
      if (revision === discoveryRevision) progress.textContent = error.message;
    }
  });
});
get('discovery-download').addEventListener('click', () => {
  if (discoveryReport) downloadReport(discoveryReport, 'erasemap-discovery.json');
});
get('discovery-print').addEventListener('click', () => {
  if (!discoveryReport) return;
  document.body.classList.add('discovery-print');
  window.print();
});
window.addEventListener('afterprint', () => document.body.classList.remove('discovery-print'));

let labReport = null;
get('go-rehearsal').hidden = get('qdrant-lab').hidden = !fullComparisonEnabled;
get('go-rehearsal').addEventListener('click', () => get('qdrant-lab').focus());

function clearLab() {
  labReport = null;
  get('lab-progress').textContent = '';
  get('lab-result').hidden = true;
}

function renderLab(data) {
  const {cases, paginated, same_ids, joint} = data;
  get('lab-joint').hidden = !joint;
  if (joint) {
    const report = joint.reports.qdrant;
    get('lab-points').textContent = report.live.count + ' → ' + report.restored.count;
    get('lab-growth').textContent = joint.growth_percent.map(n => metric.format(n) + ' %').join(' → ');
    get('lab-meaning').textContent = 'В рабочей коллекции сохранились все ' + joint.control_points_retained +
      ' точек других стран. Старая модель обучалась с данными Казахстана. Порог 2,45 % выбран по известным прогнозам и служит для проверки восстановления.';
  }
  const comparison = same_ids.content_comparison;
  const ids = values => 'Только в копии — ID ' + values.join(', ');
  const labels = {partial_delete: 'Удалили часть точек', complete_delete: 'Удалили все точки пользователя'};
  const rows = cases.map(item => [
    labels[item.scenario], item.live_point_count, item.restored_point_count, ids(item.returned_ids),
  ]);
  rows.push(['Больше одной страницы', paginated.live_checked, paginated.restored_checked, ids(paginated.returned_ids)]);
  rows.push(['Изменили данные под прежними ID', same_ids.live_point_count, same_ids.restored_point_count,
    'Иные значения у ID ' + comparison.sample_ids.join(', ')]);
  fillLedger('lab-rows', rows);
  const headings = get('lab-rows').closest('table').querySelectorAll('thead th');
  for (const row of get('lab-rows').rows) {
    for (const cell of row.cells) cell.dataset.label = headings[cell.cellIndex].textContent;
  }
  get('lab-outcome').textContent =
    `При одинаковых ID содержимое различается у ${comparison.changed_count} из ${comparison.checked_count} точек`;
  const details = comparison.samples.map(item => {
    const fields = [...(item.vector ? ['вектор'] : []), ...item.fields.map(field => 'поле «' + field + '»')];
    return `ID ${item.id} — ${fields.join(', ')}`;
  });
  get('lab-same').textContent = `В последней строке при проверке только по номерам совпали все ${same_ids.id_only.shared_count} ID. При проверке содержимого нашлись различия. ${details.join('. ')}. Без изменений — ID ${same_ids.unchanged_ids.join(', ')}.`;
  get('lab-note').textContent =
    `EraSeMap ${data.erasemap_version} · Qdrant ${data.qdrant_version}. В таблице приведены отдельные опыты с тестовыми точками. Прямые запросы к Qdrant подтвердили результаты и сохранность рабочих данных.`;
  labReport = data;
  get('lab-result').hidden = false;
  get('lab-result').focus();
}

get('run-lab').addEventListener('click', () => {
  run('Проверяем снимки Qdrant…', async () => {
    clearLab();
    const message = get('lab-progress');
    message.textContent = 'Запускаем Qdrant, восстанавливаем снимки и сверяем точки…';
    try {
      const data = await request('qdrant-rehearsal', {});
      message.textContent = '';
      renderLab(data);
    } catch (error) {
      message.textContent = error.message;
    }
  });
});
get('lab-download').addEventListener('click', () => {
  if (labReport) downloadReport(labReport, 'erasemap-qdrant-snapshots.json');
});
get('lab-print').addEventListener('click', () => {
  if (!labReport) return;
  document.body.classList.add('lab-print');
  window.print();
});
window.addEventListener('afterprint', () => document.body.classList.remove('lab-print'));


function clearState(reset=false) {
  const box=get('state-result');
  box.hidden=true;
  box.replaceChildren();
  if(reset) get('state-form').reset();
}
get('state-form').addEventListener('input',()=>clearState());
get('state-form').addEventListener('change',()=>clearState());
get('state-form').addEventListener('submit',event=>{
  event.preventDefault();
  auditRun('Сверяем подписи и состояние копии…', async()=>{
    clearState();
    const box=get('state-result');
    try {
      const file=get('state-seal').files[0];
      if(!file || !file.size || file.size>4096 || !file.name.toLowerCase().endsWith('.esm'))
        throw new Error('Выберите файл состояния .esm размером до 4 КБ.');
      const record=await file.text();
      const r=await request('audit-state',{
        revision:auditRevision,pin:get('state-pin').value.trim(),inputs:get('state-xs').value,record
      });
      const match=r.status==='MATCH';
      box.append(element('h3',match?'Состояние совпадает с эталоном':'Версия та же, состояние отличается'),
        element('p','Копия '+r.record.copy+' · шагов обучения в журнале — '+r.record.steps+
          '. Обе подписи проверены. Ответы копии — '+r.observation.predictions.join(', ')+'.'));
      const facts=element('div','');
      facts.className='state-facts';
      for (const [part,title] of [['model','Веса и буферы'],['optimizer','Память оптимизатора'],['layout','Настройки и структура']]) {
        const row=element('div','');
        const diff=r.changed.includes(part);
        row.dataset.changed=String(diff);
        row.append(element('span',title),element('strong',diff?'Различие':'Совпадение'));
        facts.append(row);
      }
      box.append(facts,element('p',match?'Совпали проверенные части модели. Удаление данных требует отдельной проверки.':
        'Сначала проверьте источник копии. По расхождению нельзя установить, чьи данные использовались.'));
      const save=element('button','Скачать результат сверки');
      save.type='button';
      save.className='button button--quiet';
      save.addEventListener('click',()=>downloadReport(r,'EraSeMap-state.json'));
      box.append(save);
    } catch(error) {
      box.append(element('h3','Состояние не подтверждено'),element('p',error.message));
    } finally {
      auditProgress.hidden=true;
      box.hidden=false;
      box.focus();
    }
  });
});
