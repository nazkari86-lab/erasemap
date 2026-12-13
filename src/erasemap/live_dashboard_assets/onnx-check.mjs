// Pure comparison logic, also exercised by the Node regression checks.
export class InputError extends Error {}

function numeric(text) {
  const raw = text.trim().replace(',', '.');
  const value = Number(raw);
  if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(raw) || !Number.isFinite(value)) {
    throw new InputError('Проверьте числа. Отделяйте признаки пробелом, а примеры переносом строки.');
  }
  return value;
}

export function parseProbes(config) {
  const tests = [];
  for (const role of ['target', 'control']) {
    const {text, rule, value} = config[role];
    if (!text.trim() || !value.trim() || !['min', 'max'].includes(rule)) {
      throw new InputError('Укажите входы и пороги для проверяемых и контрольных примеров.');
    }
    const threshold = numeric(value);
    const lines = text.trim().split(/\r?\n/);
    if (tests.length + lines.length > 20) throw new InputError('Задайте до 20 примеров вместе с контролем.');
    for (const [i, line] of lines.entries()) {
      const input = line.trim().split(/\s+/).map(numeric);
      if (input.length > 4096 || (tests.length && input.length !== tests[0].input.length)) {
        throw new InputError('В каждой строке должно быть одинаковое число признаков, до 4 096.');
      }
      tests.push({role, index: i + 1, input, rule, threshold});
    }
  }
  return tests;
}

export function shapeFor(meta, width) {
  if (!meta?.isTensor || !['float32', 'float64'].includes(meta.type)) {
    throw new InputError('Нужен один числовой вход типа float32 или float64.');
  }
  const shape = meta.shape;
  if (shape.length === 0 && width === 1) return [];
  const dynamic = n => typeof n === 'string' || n === -1;
  if (shape.length === 1 && (dynamic(shape[0]) || shape[0] === width)) return [width];
  if (shape.length === 2 && (dynamic(shape[0]) || shape[0] === 1)
      && (dynamic(shape[1]) || shape[1] === width)) return [1, width];
  throw new InputError('Размер входа не подходит. Для одной строки модель ожидает форму [' +
    shape.join(', ') + ']. Введено признаков: ' + width + '.');
}

export function castInputs(tests, type) {
  const seen = new Set();
  return tests.map(test => {
    const values = type === 'float32' ? Float32Array.from(test.input) : Float64Array.from(test.input);
    if (!values.every(Number.isFinite)) throw new InputError('Значение вне диапазона входа модели.');
    const key = values.join(' ');
    if (seen.has(key)) throw new InputError('Примеры должны различаться, включая контроль. Проверьте повторяющиеся строки.');
    seen.add(key);
    return values;
  });
}

export function comparePredictions(tests, working, archive, repeated, repeatedArchive) {
  const batches = [working, archive, repeated, repeatedArchive];
  if (batches.some(batch => batch.length !== tests.length || !batch.every(Number.isFinite))) {
    throw new InputError('Модель не вернула конечное число на каждый пример.');
  }
  const rows = tests.map(({role, index, rule, threshold}, i) => {
    const match = x => rule === 'min' ? x >= threshold : x <= threshold;
    return {role, index, rule, threshold, working: working[i], archive: archive[i],
      workingMatch: match(working[i]), archiveMatch: match(archive[i])};
  });
  const targets = rows.filter(row => row.role === 'target');
  const controls = rows.filter(row => row.role === 'control');
  const stable = rows.every((row, i) => row.working === repeated[i] && row.archive === repeatedArchive[i]);
  const passed = controls.filter(row => row.workingMatch && row.archiveMatch).length;
  const onlyCopy = targets.filter(row => !row.workingMatch && row.archiveMatch).length;
  const issue = !stable ? 'unstable' : passed !== controls.length ? 'control_failed' : null;
  return {rows, stable, controlsPassed: passed, controlsTotal: controls.length,
    targets: targets.length, workingHits: targets.filter(row => row.workingMatch).length,
    archiveHits: targets.filter(row => row.archiveMatch).length,
    changed: targets.filter(row => row.working !== row.archive).length,
    archiveOnly: issue ? null : onlyCopy, issue,
    status: issue ? 'UNVERIFIED' : onlyCopy ? 'RETURN_DETECTED' : 'RETURN_NOT_DETECTED'};
}
