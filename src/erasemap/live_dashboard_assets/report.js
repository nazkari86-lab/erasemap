'use strict';

const LIVE_REPORT_SCHEMA = 'erasemap.live-report.v1';

function sqliteCopyConclusion(report) {
  return report.returned_count
    ? `Только в копии найдено строк: ${report.returned_count}. Они могут вернуться при восстановлении.`
    : `Строк только в копии нет. В рабочей таблице найдено: ${report.working_count}.`;
}

function sqliteFieldsConclusion(fields) {
  if (!fields) return 'Сравнены ключи. Поля для просмотра не настроены.';
  const message = fields.changed_count
    ? `При восстановлении могут измениться значения в строках: ${fields.changed_count}.`
    : 'В проверенных полях различий не найдено.';
  if (fields.status !== 'PARTIAL') return message;
  const missing = fields.missing_columns.length
    ? ` В одной из версий отсутствуют поля: ${fields.missing_columns.join(', ')}.` : '';
  return `${message} Строк с неполной сверкой полей: ${fields.unverified_count}.${missing}`;
}

function sqliteCopyState(report) {
  const fields = report.field_comparison;
  const finding = report.returned_count || report.working_count || fields?.changed_count;
  return fields?.status === 'PARTIAL'
    ? (finding ? 'partial_finding' : 'incomplete')
    : (finding ? 'finding' : 'checked');
}

function contentFacts(audit) {
  const selected = audit.content_requested;
  if (!selected) return [['Область проверки', 'Только ID точек']];
  const names = [...(selected.vectors ? ['векторы'] : []), ...selected.fields];
  const facts = [['Сверка по общим ID', names.join(', ')]];
  const info = audit.content_comparison;
  if (!info) return [...facts, ['Сравнение содержимого', 'Не завершено']];
  if (!info.checked_count) {
    facts.push(['Сравнение содержимого', info.complete ? 'Общих ID нет' : 'Общих ID в выборке нет']);
  } else {
    facts.push(['Точек с различиями из проверенных', `${info.changed_count} из ${info.checked_count}`]);
    if (info.changed_count) {
      facts.push(['Что означает различие', 'В копии другие значения. Для выяснения причины нужна история изменений.']);
    }
    if (selected.vectors) facts.push(['Различаются векторы', String(info.vector_changed_count)]);
    for (const [key, count] of Object.entries(info.fields)) {
      const value = info.unobserved_fields.includes(key) ? 'Поле не найдено' : String(count);
      facts.push(['Различия в поле «' + key + '»', value]);
    }
  }
  return facts;
}

function recoveryConclusion(audit) {
  const {kind, live, restored, assessment} = audit;
  const reasons = {
    content_fields_missing: 'Часть выбранных полей не найдена ни у одной общей точки.',
    control_failed: 'Один из контрольных тестов модели не пройден.',
    same_model_version: 'Оба адреса сообщают одну версию модели. Проверьте выбранную копию.',
    working_changed: 'Рабочая версия изменилась во время проверки.',
    working_unverified: live.reason ?? 'Рабочую версию не удалось проверить.',
    copy_unverified: restored.reason ?? 'Восстановленную версию не удалось проверить.',
    working_inventory_partial: 'Сверена только часть ID рабочей коллекции.',
    copy_inventory_partial: 'Сверена только часть ID восстановленной коллекции.',
  };
  const reason = reasons[assessment.reason];
  const hasResidue = live.status === 'PRESENT' || restored.status === 'PRESENT';
  if (assessment.status === 'UNVERIFIED') {
    return {state: 'incomplete', text: 'Возврат не установлен.', reason};
  }
  if (['CONTENT_CHANGED', 'PARTIAL_CONTENT_CHANGED'].includes(assessment.status)) {
    const partial = assessment.status === 'PARTIAL_CONTENT_CHANGED';
    const prefix = partial ? 'Сверка неполная.' : 'Новых ID в копии нет.';
    const changed = audit.content_comparison.changed_count;
    return {state: partial ? 'partial_finding' : 'finding',
      text: `${prefix} Точек с другим содержимым в копии: ${changed}.`, reason};
  }
  if (assessment.status === 'RETURN_NOT_DETECTED') {
    const text = kind === 'qdrant' ? 'Дополнительные точки в копии не обнаружены.' :
      'Тестов, сработавших только после восстановления, нет.';
    const remaining = kind === 'qdrant'
      ? ` В рабочей коллекции остались точки: ${live.count}.`
      : ` В рабочей версии совпали тесты: ${live.hits}.`;
    return {state: hasResidue ? 'finding' : 'checked', text: text + (hasResidue ? remaining : '')};
  }
  const partial = assessment.status === 'PARTIAL_RETURN_DETECTED';
  const text = kind === 'qdrant'
    ? `${partial ? 'Точек только среди проверенных ID копии' : 'Точек только в копии'}: ${audit.returned_count}.`
    : `Тестов, сработавших только после восстановления: ${audit.model_test_changes.restored_only.length}.`;
  const extra = audit.content_comparison?.changed_count;
  const details = extra ? ` С тем же ID, но другим содержимым: ${extra}.` : '';
  return {state: partial ? 'partial_finding' : 'finding', text: text + details, reason};
}

function liveReport(subject, results, configured, generatedAt) {
  const checks = [];
  function add(id, title, state, facts, observedAt) {
    checks.push({id, title, state, facts, observed_at: observedAt ?? null});
  }

  const stores = results.stores?.subject === subject ? results.stores : null;
  const deletion = results.deletion?.after.subject === subject ? results.deletion : null;
  if (stores) {
    add('stores', 'Рабочие хранилища', stores.status === 'PRESENT' ? 'finding' :
      stores.status === 'ABSENT_IN_REGISTERED_STORES' ? 'checked' : 'incomplete',
    stores.stores.map(store => {
      const initial = deletion?.before.stores.find(item => item.name === store.name)?.count;
      const value = store.count ?? 'недоступно';
      return [store.label, initial == null ? String(value) : `${initial} → ${value}`];
    }), stores.checked_at_utc);
  } else if (configured.stores) {
    add('stores', 'Рабочие хранилища', 'pending', []);
  }

  const sqliteCopy = results.sqlite_copy?.subject === subject ? results.sqlite_copy : null;
  if (sqliteCopy) {
    const fields = sqliteCopy.field_comparison;
    add('sqlite_copy', 'Копия подключённой SQLite', sqliteCopyState(sqliteCopy), [
      ['Таблица', sqliteCopy.table],
      ['Строк в рабочей и старой копии', `${sqliteCopy.working_count} → ${sqliteCopy.copy_count}`],
      ['Вывод о возврате', sqliteCopyConclusion(sqliteCopy)],
      ['Сравнение содержимого', sqliteFieldsConclusion(fields)],
      ...(fields?.columns.map(row => [
        row.column, `различаются ${row.changed_count} из ${row.compared_count} проверенных`,
      ]) ?? []),
    ], sqliteCopy.observed_at);
  }

  for (const id of ['archives', 'missing_archive']) {
    const copy = results[id]?.subject === subject ? results[id] : null;
    const title = id === 'archives' ? 'Восстановление SQLite' : 'Контроль с пропущенным архивом';
    if (copy) {
      const state = copy.status === 'PASS' ? 'checked' : copy.status === 'FAIL' ? 'finding' : 'incomplete';
      add(id, title, state, [
        ['Проверено архивов', `${copy.verified} из ${copy.registered}`],
        ...copy.stores.map(row => [
          row.label,
          row.protected === undefined ? 'проверка неполная' :
            `вернулось ${row.ordinary} → ${row.protected} с журналом, сохранилось ${row.retained} из ${row.expected}`,
        ]),
      ], copy.observed_at);
    } else if (configured.recovery && id === 'archives') {
      add(id, title, 'pending', []);
    }
  }

  const vector = results.vector?.subject === subject ? results.vector : null;
  if (vector) {
    add('vector', 'Демонстрация векторного индекса', 'demo', [
      ['Векторы выбранной страны', `${vector.before.target_points} → ${vector.after.target_points}`],
      ['Векторы остальных стран', String(vector.after.points)],
    ], vector.observed_at);
  }
  const learning = results.learning?.subject === subject ? results.learning : null;
  if (learning) {
    add('learning', 'Демонстрация переобучения', 'demo', [
      ['Изменение прогноза, п. п.', String(Number(learning.mean_absolute_delta.toFixed(4)))],
    ], learning.observed_at);
  }
  const checkpoint = results.checkpoint?.subject === subject ? results.checkpoint : null;
  if (checkpoint) {
    add('checkpoint', 'Демонстрация восстановления модели', 'demo', [
      ['Ответ на тест снова появился', checkpoint.returned ? 'да' : 'не подтверждено'],
      ['Рабочий прогноз сохранился', checkpoint.live_stable ? 'да' : 'не подтверждено'],
      ['Год прогноза', String(checkpoint.test_year)],
    ], checkpoint.restored.observed_at);
  }

  const fileModel = results.onnx;
  if (fileModel && fileModel.subject === subject) {
    const state = fileModel.issue ? 'incomplete' : fileModel.demo ? 'demo' :
      fileModel.archiveOnly || fileModel.workingHits ? 'finding' : 'checked';
    add('onnx', fileModel.demo ? 'Пример ONNX' : 'Модели ONNX из файлов', state, [
      ['Вывод', fileModel.conclusion],
      ['Условие проверки', fileModel.conditions],
      ['Совпадений в рабочей модели и копии', fileModel.workingHits + ' → ' + fileModel.archiveHits],
      ['Число проверяемых примеров', String(fileModel.targets)],
      ['Изменилось ответов', String(fileModel.changed)],
      ['Контроль в обеих версиях', fileModel.controlsPassed + ' из ' + fileModel.controlsTotal],
      ['Повторные ответы совпали', fileModel.stable ? 'Да' : 'Нет'],
      ['Область вывода', 'Проверены ответы на заданных входах. Хранение записи в модели не установлено.'],
    ], fileModel.observed_at);
  }

  for (const kind of ['qdrant', 'model']) {
    const title = kind === 'qdrant' ? 'Qdrant' : 'Подключённая модель';
    const audit = results[kind]?.subject === subject ? results[kind] : null;
    if (!audit) {
      if (configured[kind]) add(kind, title, 'pending', []);
      continue;
    }
    const {live, restored} = audit;
    const conclusion = recoveryConclusion(audit);
    const facts = kind === 'qdrant' ? [
      ['Точки после удаления и в копии', `${live.count ?? '—'} → ${restored.count ?? '—'}`],
      ['Сверено в рабочей коллекции', `${live.ids_checked ?? '—'} из ${live.count ?? '—'}`],
      ['Сверено в копии', `${restored.ids_checked ?? '—'} из ${restored.count ?? '—'}`],
      ['Точек в обеих коллекциях по проверенным ID', String(audit.shared_count ?? 'не установлено')],
      ['Точек только в копии по проверенным ID', String(audit.returned_count ?? 'не установлено')],
      ['Точек только в рабочей коллекции', String(audit.live_only_count ?? 'не установлено')],
      ...contentFacts(audit),
    ] : [
      ...(audit.model_output_changes ? [
        ['Изменилось ответов', audit.model_output_changes.changed_count + ' из ' + audit.model_output_changes.checked_count],
        ['Из них с прежним результатом теста', String(audit.model_output_changes.same_match_changed_value.length)],
      ] : []),
      ['Совпадений после удаления и в копии', `${live.hits ?? '—'} → ${restored.hits ?? '—'}`],
      ['Контрольные тесты, рабочая версия', `${live.controls_passed ?? '—'} из ${live.controls_total ?? '—'}`],
      ['Контрольные тесты, копия', `${restored.controls_passed ?? '—'} из ${restored.controls_total ?? '—'}`],
      ['Сработало только в рабочей версии', String(audit.model_test_changes?.live_only.length ?? 'не установлено')],
      ['Сработало только после восстановления', String(audit.model_test_changes?.restored_only.length ?? 'не установлено')],
    ];
    if (conclusion.reason) facts.unshift(['Ограничение проверки', conclusion.reason]);
    facts.unshift(['Вывод о возврате', conclusion.text]);
    const before = audit.live_before_restore;
    if (before) {
      const stable = audit.live_stable === true ? 'Совпало при повторной проверке' :
        audit.live_stable === false ? 'Совпадение не подтверждено' : 'Сверено частично';
      facts.push(['Рабочая версия до и после загрузки', stable]);
    }
    add(kind, title, conclusion.state, facts, restored.observed_at ?? live.observed_at);
  }

  return {schema: LIVE_REPORT_SCHEMA, subject, generated_at: generatedAt,
    scope: configured.recovery ? 'population_demo_and_selected_connections' : 'selected_connections',
    checks};
}
