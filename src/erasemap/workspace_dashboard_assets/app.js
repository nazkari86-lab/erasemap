'use strict';

const byId = (id) => document.getElementById(id);
const subjectInput = byId('subject-id');
const planInput = byId('plan-id');
const prepareButton = byId('prepare-button');
const executeButton = byId('execute-button');
const verifyButton = byId('verify-button');
const cancelButton = byId('cancel-button');
const actionError = byId('action-error');
const progress = byId('action-progress');
const rehearseButton = byId('rehearse-button');
const workspace = byId('workspace');
const restartButton = byId('restart-example');
const archivesButton = byId('check-archives');
const printButton = byId('print-report');
const task = byId('workflow-task');
const stores = [
  ['records', 'count-records', 'before-records'],
  ['projection', 'count-projection', 'before-projection'],
  ['managed_snapshot', 'count-managed-snapshot', 'before-snapshot'],
];
const steps = [
  byId('step-prepare'), byId('step-approval'), byId('step-verify'),
];
const controls = [...document.querySelectorAll('button, input')];
const storageKey = 'erasemap.workspace.dashboard.capability';
const optionsKey = 'erasemap.workspace.dashboard.options';
let demoMode = false;
let canRehearse = false;
let resettableExample = false;
let canCheckArchives = false;
const dateFormat = new Intl.DateTimeFormat('ru-RU', {
  day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  second: '2-digit',
});
const numberFormat = new Intl.NumberFormat('ru-RU');
const apiErrors = new Map([
  ['Use an opaque local subject reference of 1 to 128 characters.', 'Укажите внутренний ID пользователя длиной до 128 символов.'],
  ['No registered records were found for this subject.', 'Для этого пользователя нет зарегистрированных копий.'],
  ['The subject already has a deletion tombstone.', 'Для этого пользователя уже действует запрет восстановления.'],
  ['The erasure plan identifier is invalid.', 'ID плана должен содержать 32 шестнадцатеричных символа.'],
  ['Execute the selected plan before rehearsing recovery.', 'Сначала выполните удаление по выбранному плану.'],
  ['The selected plan is missing from the captured deletion journal.', 'Выбранный план отсутствует в журнале на момент проверки. Откройте план заново.'],
  ['The archive inventory could not be read.', 'Реестр недоступен или имеет неверный формат. Проверьте файл списка архивов.'],
  ['The erasure plan was not found.', 'План с таким ID отсутствует в этом рабочем пространстве.'],
  ['The approval digest does not match the erasure plan.', 'План изменился. Откройте его снова перед удалением.'],
  ['The erasure plan is outside its approval window. Prepare a new plan.', 'Срок действия плана истёк. Подготовьте новый план.'],
  ['The workspace data changed after preparation. Prepare a new plan.', 'Данные изменились после подготовки. Подготовьте новый план.'],
  ['The local workspace could not complete this operation.', 'Операция не выполнена. Проверьте, доступна ли база, и повторите.'],
]);
const proofVerdicts = new Map([
  ['COMPLETE_WITHIN_ENVELOPE', 'Удаление подтверждено для этой базы и её снимка.'],
  ['INCOMPLETE', 'Проверка выявила незавершённое удаление.'],
  ['UNVERIFIED', 'Проверка не смогла установить полноту удаления.'],
]);

let capability = startupCapability();
let inspection = null;
let currentPlan = null;
let proof = null;
let rehearsal = null;
let inventory = null;
let planInvalid = false;
let busy = false;
let expirationTimer;

function startupCapability() {
  const fragment = window.location.hash.slice(1);
  const furnished = fragment.startsWith('token=')
    ? new URLSearchParams(fragment).get('token')
    : fragment;
  if (fragment && fragment !== 'main') {
    history.replaceState(null, '', window.location.pathname + window.location.search);
  }
  if (furnished && /^[A-Za-z0-9_-]{43}$/.test(furnished)) {
    const params = new URLSearchParams(fragment);
    demoMode = params.get('demo') === '1';
    canRehearse = params.get('rehearse') === '1';
    resettableExample = params.get('example') === '1';
    canCheckArchives = params.get('inventory') === '1' || resettableExample;
    try {
      sessionStorage.setItem(storageKey, furnished);
      sessionStorage.setItem(optionsKey, JSON.stringify({ demoMode, canRehearse, resettableExample, canCheckArchives }));
    } catch {
      // The current page works with an in-memory capability when storage is disabled.
    }
    return furnished;
  }
  try {
    const options = JSON.parse(sessionStorage.getItem(optionsKey) ?? '{}');
    demoMode = options.demoMode === true;
    canRehearse = options.canRehearse === true;
    resettableExample = options.resettableExample === true;
    canCheckArchives = options.canCheckArchives === true || resettableExample;
    return sessionStorage.getItem(storageKey);
  } catch {
    return null;
  }
}

function announce(text) {
  byId('announcement').textContent = text;
}

function showError(message) {
  actionError.textContent = message;
  actionError.hidden = false;
}

function setTime(element, seconds) {
  const date = new Date(seconds * 1000);
  element.dateTime = date.toISOString();
  element.textContent = dateFormat.format(date);
}

class ResponseError extends Error {
  constructor(status, detail) {
    super(apiErrors.get(detail) ?? 'Операция не выполнена. Повторите попытку.');
    this.status = status;
    this.detail = detail;
  }
}

async function request(action, body) {
  let response;
  try {
    response = await fetch(`/api/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${capability}` },
      body: JSON.stringify(body),
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(['rehearse', 'check-archives'].includes(action) ? 60000 : 12000),
    });
  } catch {
    throw new Error('Не удалось связаться с EraSeMap. Проверьте, что программа запущена.');
  }
  if (response.status === 401 || response.status === 403) {
    capability = null;
    try {
      sessionStorage.removeItem(storageKey);
      sessionStorage.removeItem(optionsKey);
    } catch {
      // The in-memory capability is already cleared.
    }
    setControls();
    throw new Error('Откройте ссылку, которую EraSeMap показал при запуске.');
  }
  let result;
  try {
    result = await response.json();
  } catch {
    throw new Error('Не удалось прочитать ответ EraSeMap. Повторите попытку.');
  }
  if (!response.ok) throw new ResponseError(response.status, result.error);
  return result;
}

function setControls() {
  for (const control of controls) {
    control.setAttribute('aria-disabled', String(busy || !capability));
    if (control instanceof HTMLInputElement) control.readOnly = busy || !capability;
    if (control instanceof HTMLButtonElement) control.disabled = busy || !capability || control.hidden;
  }
  workspace.setAttribute('aria-busy', String(busy));
}

async function run(label, operation, focusAfter = null) {
  if (busy || !capability) return;
  busy = true;
  actionError.hidden = true;
  progress.textContent = label;
  progress.hidden = false;
  setControls();
  let succeeded = false;
  try {
    await operation();
    succeeded = true;
  } catch (error) {
    showError(error.message);
  } finally {
    busy = false;
    progress.hidden = true;
    setControls();
    render();
    if (succeeded && focusAfter) focusAfter.focus();
  }
}

function renderCoverage() {
  const observation = inspection ?? proof;
  const counts = observation?.counts ?? currentPlan?.counts;
  const source = byId('coverage-source');
  const replay = byId('recovery-state');
  source.textContent = observation?.subject_id ?? currentPlan?.subject_id ?? '';
  const executed = currentPlan?.state === 'executed';
  const before = proof?.before_counts ?? currentPlan?.erased_counts ??
    (executed ? currentPlan.counts : null);
  byId('coverage-heading').textContent = before ? 'До и после удаления' : 'Копии данных';
  byId('before-heading').hidden = !before;
  byId('counts-heading').textContent = executed ? 'Осталось' : 'Записи';
  for (const [store, afterId, beforeId] of stores) {
    const afterCell = byId(afterId);
    const beforeCell = byId(beforeId);
    afterCell.textContent = counts ? numberFormat.format(counts[store]) : '—';
    beforeCell.hidden = !before;
    beforeCell.textContent = before ? numberFormat.format(before[store]) : '';
    afterCell.toggleAttribute('data-cleared', Boolean(before && counts?.[store] === 0));
  }
  const tombstone = observation?.tombstone_present ?? currentPlan?.tombstone_present;
  replay.textContent = tombstone === undefined ? '—' : tombstone ? 'Да' : 'Нет';
  replay.dataset.tone = tombstone ? 'success' : 'neutral';
}

function workflowState() {
  if (!currentPlan) {
    if (inspection?.tombstone_present) {
      return {
        title: 'Возврат из снимка заблокирован',
        summary: 'Откройте выполненный план, чтобы проверить удаление.',
      };
    }
    if (inspection && Object.values(inspection.counts).some((count) => count > 0)) {
      return {
        title: 'Копии найдены',
        summary: `Пользователь: ${inspection.subject_id}`,
        action: prepareButton,
      };
    }
    return inspection ? {
      title: 'Зарегистрированных копий нет',
      summary: 'Проверьте ID и попробуйте ещё раз.',
    } : {
      title: '',
    };
  }
  if (currentPlan.state === 'executed') {
    const complete = proof?.verdict === 'COMPLETE_WITHIN_ENVELOPE';
    return {
      stage: 2,
      tone: complete ? 'success' : proof ? 'warning' : 'neutral',
      title: 'Записи удалены',
      summary: 'Проверьте, остались ли записи в базе или снимке.',
      action: verifyButton,
    };
  }
  if (currentPlan.tombstone_present) {
    return {
      stage: 1, tone: 'warning', title: 'Пользователь уже обработан по другому плану',
      summary: 'Откройте выполненный план по его ID, чтобы проверить результат.',
    };
  }
  if (currentPlan.expired || Date.now() >= currentPlan.expires_at * 1000 || planInvalid) {
    return {
      stage: 1,
      tone: 'warning',
      title: planInvalid ? 'Данные изменились после подготовки' : 'Срок действия плана истёк',
      summary: 'Подготовьте новый план.',
      action: prepareButton,
    };
  }
  return {
    stage: 1,
    tone: 'warning',
    title: 'Удалить записи пользователя?',
    summary: `Пользователь: ${currentPlan.subject_id}. После подтверждения отменить удаление нельзя.`,
    action: executeButton,
  };
}

function renderProof() {
  byId('proof').hidden = !proof;
  byId('demo-retained').hidden = !demoMode || proof?.subject_id !== 'demo-subject';
  if (!proof) return;
  const verdict = byId('proof-verdict-label');
  verdict.textContent = proofVerdicts.get(proof.verdict) ?? 'Получен результат проверки.';
  verdict.dataset.tone = proof.verdict === 'COMPLETE_WITHIN_ENVELOPE' ? 'success' : 'warning';
  byId('proof-plan-id').textContent = proof.plan_id;
  byId('proof-verdict').textContent = proof.verdict;
  setTime(byId('proof-verified-at'), proof.verified_at);
  byId('proof-replay-eligible').textContent = numberFormat.format(proof.replay_eligible);
  byId('proof-tombstone-matches').textContent = proof.tombstone_matches_plan ? 'Да' : 'Нет';
  byId('proof-digest').textContent = proof.proof_digest;
}

function overallConclusion() {
  const coverage = inventory
    ? `Успешно проверены ${numberFormat.format(inventory.verified_backups)} из ${numberFormat.format(inventory.registered_backups)} архивов реестра.`
    : !byId('archives-error').hidden
      ? 'Не удалось проверить реестр архивов.'
      : canCheckArchives
        ? 'Реестр архивов ещё не проверен.'
        : 'Реестр резервных копий к этой проверке не подключён.';
  if (!proof) {
    return ['neutral', 'Проверка удаления ещё не завершена.', coverage];
  }
  if (proof.verdict === 'INCOMPLETE' || rehearsal?.verdict === 'FAIL' || inventory?.verdict === 'FAIL') {
    return ['danger', 'Обнаружено расхождение.', coverage];
  }
  const planNotExercised = rehearsal?.selected_plan?.exercised === false ||
    inventory?.backups.some((entry) => entry.reason === 'selected_plan_not_exercised');
  const recovery = inventory?.verified_backups > 0
    ? 'Из успешно проверенных архивов удалённые записи не вернулись.'
    : rehearsal?.verdict === 'PASS'
      ? 'Из проверенной резервной копии удалённые записи не вернулись.'
      : planNotExercised
        ? 'В проверенной старой копии не оказалось записей выбранного пользователя для сравнения.'
        : 'Удаление подтверждено в базе и её рабочем снимке.';
  if (proof.verdict !== 'COMPLETE_WITHIN_ENVELOPE') {
    return ['warning', 'Недостаточно данных для подтверждения удаления.', coverage];
  }
  if (inventory?.verdict === 'PASS' && rehearsal?.verdict !== 'INCONCLUSIVE' &&
      byId('rehearsal-error').hidden) {
    return ['success', 'Удаление и восстановление из архивов реестра проверены.', coverage];
  }
  if (canCheckArchives || rehearsal?.verdict === 'INCONCLUSIVE' || !byId('rehearsal-error').hidden) {
    const status = canCheckArchives && inventory?.verdict !== 'PASS'
      ? 'Для всего реестра недостаточно данных.'
      : 'Недостаточно данных для подтверждения восстановления.';
    return ['warning', status, `${recovery} ${coverage}`];
  }
  const detail = canRehearse && !rehearsal
    ? 'Проверка восстановления из подключённой копии ещё не выполнена.'
    : coverage;
  return ['neutral', recovery, detail];
}

function renderConclusion() {
  const panel = byId('conclusion');
  panel.hidden = currentPlan?.state !== 'executed';
  byId('summary-actions').hidden = !proof;
  if (panel.hidden) return;
  const [tone, title, summary] = overallConclusion();
  panel.dataset.tone = tone;
  byId('conclusion-outcome').textContent = title;
  byId('conclusion-details').textContent = summary;
}

function render() {
  const focusedControl = document.activeElement;
  workspace.hidden = !inspection && !currentPlan;
  byId('scope').hidden = workspace.hidden;
  restartButton.hidden = !resettableExample || workspace.hidden;
  restartButton.disabled = restartButton.hidden || busy || !capability;
  const demoButton = byId('demo-target');
  demoButton.hidden = !demoMode || !restartButton.hidden;
  demoButton.disabled = demoButton.hidden || busy || !capability;
  workspace.toggleAttribute('data-result', currentPlan?.state === 'executed');
  renderCoverage();
  const view = workflowState();
  const stage = view.stage ?? 0;
  for (const [index, step] of steps.entries()) {
    if (index === stage) {
      step.setAttribute('aria-current', 'step');
      step.dataset.state = view.tone === 'warning' ? 'warning' : 'current';
    } else {
      step.removeAttribute('aria-current');
      step.dataset.state = index < stage ? 'done' : 'future';
    }
  }
  byId('plan-details').hidden = !currentPlan || Boolean(proof);
  byId('active-subject-id').textContent = currentPlan?.subject_id ?? '';
  byId('active-plan-id').textContent = currentPlan?.plan_id ?? '';
  task.dataset.tone = view.tone ?? 'neutral';
  byId('workflow-title').textContent = view.title;
  byId('workflow-summary').textContent = view.summary ?? '';
  byId('workflow-summary').hidden = !view.summary;
  task.hidden = Boolean(proof);
  const confirming = view.action === executeButton;
  byId('confirm-counts').hidden = !confirming;
  if (confirming) {
    for (const [store, id] of [
      ['records', 'confirm-records'], ['projection', 'confirm-projection'],
      ['managed_snapshot', 'confirm-snapshot'],
    ]) {
      byId(id).textContent = numberFormat.format(currentPlan.counts[store]);
    }
  }
  byId('deadline').hidden = !currentPlan || currentPlan.state === 'executed' ||
    currentPlan.expired || Date.now() >= currentPlan.expires_at * 1000;
  if (currentPlan) setTime(byId('expires-at'), currentPlan.expires_at);
  byId('workflow-actions').hidden = !view.action;
  for (const button of [prepareButton, executeButton, verifyButton]) {
    button.hidden = button !== view.action;
    button.disabled = button.hidden || busy || !capability;
  }
  cancelButton.hidden = view.action !== executeButton;
  cancelButton.disabled = cancelButton.hidden || busy || !capability;
  renderProof();
  renderRehearsal();
  renderInventory();
  renderConclusion();
  if (focusedControl?.closest('[hidden]')) (proof ? byId('proof') : task).focus();

  window.clearTimeout(expirationTimer);
  if (currentPlan && !currentPlan.expired && currentPlan.state !== 'executed') {
    const untilExpiration = currentPlan.expires_at * 1000 - Date.now();
    if (untilExpiration > 0) expirationTimer = window.setTimeout(render, untilExpiration);
  }
}

async function selectPlan(planId) {
  const plan = await request('status', { plan_id: planId });
  const observed = await request('inspect', { subject_id: plan.subject_id });
  const samePlan = currentPlan?.plan_id === plan.plan_id;
  if (!samePlan) {
    proof = null;
    clearRecovery();
    planInvalid = false;
    inspection = null;
  }
  currentPlan = plan;
  subjectInput.value = plan.subject_id;
  planInput.value = plan.plan_id;
  inspection = observed;
  if (proof && (
    inspection.tombstone_present !== proof.tombstone_present ||
    stores.some(([store]) => inspection.counts[store] !== proof.counts[store])
  )) {
    proof = null;
    clearRecovery();
  }
  announce(`Статус плана обновлён. ${workflowState().title}`);
}

function inputError(input, message) {
  input.setAttribute('aria-invalid', 'true');
  showError(message);
  input.focus();
}

for (const input of [subjectInput, planInput]) {
  input.addEventListener('input', () => {
    if (input.hasAttribute('aria-invalid')) actionError.hidden = true;
    input.removeAttribute('aria-invalid');
  });
}

byId('subject-form').addEventListener('submit', (event) => {
  event.preventDefault();
  if (busy || !capability) return;
  const subjectId = subjectInput.value.trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(subjectId)) {
    inputError(subjectInput, 'Укажите ID пользователя латиницей. Допустимы цифры, точки, подчёркивания, дефисы и двоеточия.');
    return;
  }
  inspectSubject(subjectId);
});

function inspectSubject(subjectId) {
  run('Ищем записи в трёх хранилищах…', async () => {
    inspection = await request('inspect', { subject_id: subjectId });
    proof = null;
    clearRecovery();
    currentPlan = null;
    planInvalid = false;
    subjectInput.value = subjectId;
    subjectInput.removeAttribute('aria-invalid');
    planInput.value = '';
    announce(`Поиск завершён. ${workflowState().title}`);
  }, task);
}
byId('demo-target').addEventListener('click', () => inspectSubject('demo-subject'));
byId('demo-retained').addEventListener('click', () => inspectSubject('demo-retained'));

byId('plan-form').addEventListener('submit', (event) => {
  event.preventDefault();
  if (busy || !capability) return;
  const planId = planInput.value.trim().toLowerCase();
  if (!/^[0-9a-f]{32}$/.test(planId)) {
    inputError(planInput, 'ID плана должен содержать 32 шестнадцатеричных символа.');
    return;
  }
  run('Открываем план…', () => selectPlan(planId), task);
});

prepareButton.addEventListener('click', () => {
  const subjectId = currentPlan?.subject_id ?? inspection?.subject_id;
  if (!subjectId) return;
  run('Готовим план удаления…', async () => {
    currentPlan = await request('prepare', { subject_id: subjectId });
    subjectInput.value = currentPlan.subject_id;
    planInput.value = currentPlan.plan_id;
    inspection = null;
    proof = null;
    clearRecovery();
    planInvalid = false;
    announce('План готов. Проверьте пользователя и подтвердите удаление.');
  }, task);
});

cancelButton.addEventListener('click', () => {
  if (busy || workflowState().action !== executeButton) return;
  inspection ??= currentPlan;
  currentPlan = null;
  planInput.value = '';
  planInvalid = false;
  announce('Удаление отменено.');
  render();
  prepareButton.focus();
});

executeButton.addEventListener('click', () => {
  if (workflowState().action !== executeButton) {
    render();
    return;
  }
  run('Выполняем удаление…', async () => {
    const planId = currentPlan.plan_id;
    try {
      currentPlan = await request('confirm-delete', {
        plan_id: planId,
        plan_digest: currentPlan.plan_digest,
      });
    } catch (error) {
      if ([
        'The workspace data changed after preparation. Prepare a new plan.',
        'The erasure plan is outside its approval window. Prepare a new plan.',
      ].includes(error.detail)) {
        planInvalid = true;
      }
      if (capability) {
        try {
          await selectPlan(planId);
        } catch {
          // Preserve the execution error even if a status probe fails.
        }
      }
      throw error;
    }
    inspection = currentPlan;
    proof = null;
    clearRecovery();
    await readProof();
    if (resettableExample && proof.verdict === 'COMPLETE_WITHIN_ENVELOPE') {
      progress.textContent = 'Проверяем восстановление из старой копии…';
      await readRehearsal();
    }
  }, byId('conclusion'));
});

async function readProof() {
  proof = await request('verify', { plan_id: currentPlan.plan_id });
  inspection = proof;
  announce(proofVerdicts.get(proof.verdict) ?? 'Получен результат проверки.');
}

function verifyPlan() {
  if (currentPlan?.state !== 'executed') return;
  run('Проверяем результат удаления…', async () => {
    proof = null;
    clearRecovery();
    await readProof();
    if (resettableExample && proof.verdict === 'COMPLETE_WITHIN_ENVELOPE') await readRehearsal();
  }, byId('conclusion'));
}
verifyButton.addEventListener('click', verifyPlan);
byId('recheck-button').addEventListener('click', verifyPlan);

function downloadJSON(filename, data) {
  const blob = new Blob([`${JSON.stringify(data, null, 2)}\n`], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

byId('download-proof-button').addEventListener('click', () => {
  if (!proof || busy || !capability) return;
  downloadJSON(`erasemap-proof-${proof.plan_id}.json`, proof);
});

byId('download-summary').addEventListener('click', () => {
  if (!proof || busy || !capability) return;
  const [tone, verdict, coverage] = overallConclusion();
  const errors = {};
  for (const [key, id] of [['rehearsal', 'rehearsal-error'], ['inventory', 'archives-error']]) {
    const element = byId(id);
    if (!element.hidden) errors[key] = element.textContent;
  }
  downloadJSON(`erasemap-report-${proof.plan_id}.json`, {
    schema: 'erasemap-dashboard-report-v1',
    exported_at: new Date().toISOString(),
    demo: resettableExample,
    conclusion: { tone, verdict, coverage },
    checks: { deletion: proof, rehearsal, inventory },
    errors,
  });
});

function renderRehearsal() {
  const section = byId('rehearsal');
  section.hidden = !canRehearse || currentPlan?.state !== 'executed';
  byId('rehearsal-result').hidden = !rehearsal;
  rehearseButton.hidden = Boolean(rehearsal);
  rehearseButton.disabled = rehearseButton.hidden || busy || !capability;
  byId('rehearsal-description').hidden = Boolean(rehearsal);
  if (section.hidden || !rehearsal) return;
  const verdict = byId('rehearsal-verdict');
  const labels = {
    PASS: 'Удалённые записи не вернулись с EraSeMap. Остальные записи совпали.',
    FAIL: 'При проверке обнаружено расхождение.',
    INCONCLUSIVE: rehearsal.selected_plan?.exercised === false
      ? 'В старом архиве нет записей выбранного пользователя для проверки восстановления.'
      : 'В этой копии не удалось подтвердить сравнение.',
  };
  verdict.textContent = labels[rehearsal.verdict] ?? 'Проверка не завершилась.';
  verdict.dataset.tone = rehearsal.verdict === 'PASS' ? 'success' : 'warning';
  const displayedStores = rehearsal.selected_plan?.stores ?? rehearsal.stores;
  const counts = displayedStores?.records;
  byId('rehearsal-summary').hidden = !counts || rehearsal.verdict !== 'PASS';
  byId('summary-scope').hidden = byId('rehearsal-summary').hidden;
  if (counts) {
    byId('summary-ordinary').textContent = `Вернулось: ${numberFormat.format(counts.unguarded_target_rows)}`;
    byId('summary-guarded').textContent = `Вернулось: ${numberFormat.format(counts.guarded_target_rows)}`;
    byId('summary-retained').textContent = `Совпало: ${numberFormat.format(counts.retained_exact)} из ${numberFormat.format(counts.retained_expected)}`;
  }
  const names = {
    records: 'Основная таблица',
    projection: 'Копия для чтения',
    managed_snapshot: 'Снимок',
  };
  const rows = Object.entries(displayedStores ?? {}).map(([store, values]) => {
    const tr = document.createElement('tr');
    const name = document.createElement('th');
    name.scope = 'row';
    name.textContent = names[store] ?? store;
    tr.append(name);
    for (const value of [values.unguarded_target_rows, values.guarded_target_rows,
      `${values.retained_exact} из ${values.retained_expected}`]) {
      const td = document.createElement('td');
      td.textContent = typeof value === 'number' ? numberFormat.format(value) : value;
      tr.append(td);
    }
    return tr;
  });
  byId('rehearsal-rows').replaceChildren(...rows);
}

function clearRecovery() {
  rehearsal = null;
  inventory = null;
  byId('archives-error').hidden = true;
  byId('rehearsal-error').hidden = true;
}

async function readRehearsal() {
  byId('rehearsal-error').hidden = true;
  try {
    rehearsal = await request('rehearse', { plan_id: currentPlan.plan_id });
  } catch (error) {
    rehearsal = null;
    byId('rehearsal-error').textContent = error.message;
    byId('rehearsal-error').hidden = false;
  }
}

rehearseButton.addEventListener('click', () => {
  if (!canRehearse || currentPlan?.state !== 'executed') return;
  run('Сравниваем восстановление…', readRehearsal, byId('rehearsal'));
});

restartButton.addEventListener('click', () => {
  if (!resettableExample) return;
  run('Создаём свежий пример…', async () => {
    inspection = await request('restart-example', { scenario: 'erasure' });
    currentPlan = null;
    proof = null;
    planInvalid = false;
    clearRecovery();
    byId('existing-plan').open = false;
    planInput.value = '';
    subjectInput.value = inspection.subject_id;
    announce('Пример начат заново.');
  }, task);
});

function renderInventory() {
  byId('archive-example').hidden = !canCheckArchives || currentPlan?.state !== 'executed';
  byId('archives-heading').textContent = resettableExample
    ? 'Если одного архива не хватает' : 'Реестр резервных копий';
  byId('archives-result').hidden = !inventory;
  if (!inventory) return;
  const verdict = byId('archives-verdict');
  const labels = {
    UNVERIFIED: 'Недостаточно данных. Проверены не все ожидаемые архивы.',
    FAIL: 'В одном или нескольких архивах обнаружено расхождение.',
    PASS: 'Все ожидаемые архивы проверены.',
  };
  verdict.textContent = labels[inventory.verdict];
  byId('archives-count').textContent = `Проверены: ${inventory.verified_backups} из ${inventory.registered_backups}`;
  verdict.dataset.tone = inventory.verdict === 'PASS' ? 'success' : 'warning';
  const archiveStates = {
    completed: 'проверен',
    unreadable: 'отсутствует или недоступен',
    digest_mismatch: 'контрольная сумма не совпала',
    mismatch: 'обнаружено расхождение',
    inconclusive: 'результат не установлен',
    selected_plan_not_exercised: 'в копии нет записей выбранного пользователя',
  };
  const rows = inventory.backups.map(({ id, reason }) => {
    const li = document.createElement('li');
    li.textContent = `${id} — ${archiveStates[reason] ?? 'не проверен'}`;
    return li;
  });
  byId('archive-list').replaceChildren(...rows);
}

archivesButton.addEventListener('click', () => {
  if (!canCheckArchives || currentPlan?.state !== 'executed') return;
  run('Проверяем ожидаемые архивы…', async () => {
    inventory = null;
    byId('archives-error').hidden = true;
    try {
      inventory = await request('check-archives', { plan_id: currentPlan.plan_id });
    } catch (error) {
      byId('archives-error').textContent = error.message;
      byId('archives-error').hidden = false;
    }
  }, byId('conclusion'));
});

function appendText(parent, tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  parent.append(element);
  return element;
}

function appendReportTable(parent, source) {
  const table = source.cloneNode(true);
  table.removeAttribute('id');
  for (const element of table.querySelectorAll('[id]')) element.removeAttribute('id');
  parent.append(table);
}

function renderReport() {
  const sheet = byId('report-page');
  sheet.replaceChildren();
  if (!proof || busy) return;
  appendText(sheet, 'h1', 'EraSeMap. Отчёт об удалении');
  const conclusion = byId('conclusion').cloneNode(true);
  conclusion.removeAttribute('aria-labelledby');
  conclusion.removeAttribute('tabindex');
  conclusion.querySelector('[role="status"]').removeAttribute('role');
  conclusion.querySelector('.report-actions').remove();
  for (const element of [conclusion, ...conclusion.querySelectorAll('[id]')]) element.removeAttribute('id');
  sheet.append(conclusion);
  if (resettableExample) appendText(sheet, 'p', 'Демонстрация на синтетических записях.');
  appendText(sheet, 'p', `Пользователь: ${proof.subject_id}. Проверено: ${dateFormat.format(new Date(proof.verified_at * 1000))}.`);
  appendText(sheet, 'p', byId('proof-verdict-label').textContent);
  const reference = appendText(sheet, 'p', 'ID плана ');
  appendText(reference, 'code', proof.plan_id);
  appendText(sheet, 'h2', 'Было и осталось');
  appendReportTable(sheet, document.querySelector('.coverage .ledger'));
  if (rehearsal) {
    appendText(sheet, 'h2', 'Восстановление из резервной копии');
    appendText(sheet, 'p', byId('rehearsal-verdict').textContent);
    appendReportTable(sheet, document.querySelector('.rehearsal__table'));
  }
  if (inventory) {
    appendText(sheet, 'h2', 'Полнота списка архивов');
    const list = appendText(sheet, 'ul', '');
    for (const row of byId('archive-list').children) appendText(list, 'li', row.textContent);
  }
  for (const id of ['rehearsal-error', 'archives-error']) {
    const error = byId(id);
    if (!error.hidden) appendText(sheet, 'p', error.textContent);
  }
  appendText(sheet, 'h2', 'Границы проверки');
  appendText(sheet, 'p', 'Отчёт относится к трём хранилищам и журналу этой базы. Проверка архивов охватывает только указанные копии. Исходные архивы остаются без изменений.');
}

window.addEventListener('beforeprint', renderReport);
printButton.addEventListener('click', () => {
  if (!proof || busy) return;
  renderReport();
  window.print();
});

if (!capability) showError('Откройте ссылку, которую EraSeMap показал при запуске.');
setControls();
render();
