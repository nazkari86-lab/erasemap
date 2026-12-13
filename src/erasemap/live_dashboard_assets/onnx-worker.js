import * as ort from './ort/ort.wasm.min.mjs';
import {parseProbes, castInputs, shapeFor, comparePredictions, InputError} from './onnx-check.mjs';

ort.env.wasm.numThreads = 1;
ort.env.wasm.proxy = false;
ort.env.wasm.wasmPaths = new URL('/ort/', self.location.href).href;
ort.env.logLevel = 'fatal';

async function fingerprint(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2, '0')).join('');
}

async function load(bytes, label) {
  let session;
  try {
    session = await ort.InferenceSession.create(bytes, {executionProviders: ['wasm']});
  } catch {
    throw new InputError('Не удалось открыть ' + label +
      '. Проверьте, что это самостоятельный файл ONNX с поддерживаемыми операциями.');
  }
  if (session.inputNames.length !== 1 || session.outputNames.length !== 1) {
    throw new InputError('Поддерживаются модели с одним входом и одним выходом.');
  }
  const output = session.outputMetadata[0];
  if (!output.isTensor || !['float32', 'float64', 'int32'].includes(output.type)) {
    throw new InputError('Для сравнения нужен числовой выход float32, float64 или int32.');
  }
  return session;
}

async function predict(session, inputs, column, signature) {
  const input = session.inputMetadata[0];
  const shape = shapeFor(input, inputs[0].length);
  const values = [];
  for (const row of inputs) {
    const tensor = new ort.Tensor(input.type, row, shape);
    const outputs = await session.run({[session.inputNames[0]]: tensor});
    const output = outputs[session.outputNames[0]];
    try {
      const {dims, data} = output;
      if (dims.length > 2 || (dims.length === 2 && dims[0] !== 1) || column > data.length) {
        throw new InputError('Проверьте номер ответа. Форма выхода модели — [' + dims.join(', ') + '].');
      }
      const layout = JSON.stringify([input.type, shape, output.type, dims]);
      signature.value ??= layout;
      if (layout !== signature.value) {
        throw new InputError('Типы или размеры входов и выходов моделей не совпадают.');
      }
      values.push(data[column - 1]);
    } finally {
      tensor.dispose();
      output.dispose();
    }
  }
  return values;
}

self.onmessage = async ({data}) => {
  try {
    const tests = parseProbes(data);
    const column = Number(data.column);
    if (!Number.isInteger(column) || column < 1 || column > 100000) {
      throw new InputError('Номер ответа должен быть целым числом от 1 до 100 000.');
    }
    const files = data.files;
    if (files.length !== 2 || files.some(file => !file.size || file.size > 64 * 1024 * 1024)) {
      throw new InputError('Нужны два непустых файла ONNX до 64 МиБ каждый.');
    }
    const [liveBytes, savedBytes] = await Promise.all(files.map(async f => new Uint8Array(await f.arrayBuffer())));
    const hashes = await Promise.all([fingerprint(liveBytes), fingerprint(savedBytes)]);
    if (hashes[0] === hashes[1]) throw new InputError('Файлы совпадают побайтно. Выберите другую версию модели.');
    const working = await load(liveBytes, 'рабочую модель');
    const inputs = castInputs(tests, working.inputMetadata[0].type);
    const signature = {};
    const first = await predict(working, inputs, column, signature);
    const archive = await load(savedBytes, 'модель из копии');
    if (archive.inputMetadata[0].type !== working.inputMetadata[0].type) {
      throw new InputError('Типы входов рабочей модели и копии различаются.');
    }
    const second = await predict(archive, inputs, column, signature);
    const repeat = await predict(working, inputs, column, signature);
    const repeatCopy = await predict(archive, inputs, column, signature);
    const result = comparePredictions(tests, first, second, repeat, repeatCopy);
    if (data.reference) {
      const reference = data.reference;
      const errors = [];
      const sample = reference.inputs.map(([year]) => {
        const index = tests.findIndex(test => test.input[0] === year);
        return result.rows[index];
      });
      if (sample.length !== result.rows.length || sample.some(row => !row)) {
        throw new InputError('Контрольные годы отличаются от примера.');
      }
      for (const [i, name] of ['working', 'archive'].entries()) {
        const expected = reference.models[name];
        if (hashes[i] !== expected.sha256 || expected.numpy_predictions.length !== sample.length) {
          throw new InputError('Файлы примера отличаются от контрольных. Проверьте комплект.');
        }
        sample.forEach((row, j) => errors.push(Math.abs(row[name] - expected.numpy_predictions[j])));
      }
      if (!errors.every(error => error <= 1e-6)) {
        throw new InputError('Прогнозы не совпали с расчётом NumPy. Проверьте комплект.');
      }
      result.reference = {checked: errors.length, maxError: Math.max(...errors),
        tolerance: 1e-6, populationSha256: reference.population_sha256};
    }
    await Promise.all([working.release(), archive.release()]);
    self.postMessage({result: {...result, hashes, column, features: inputs[0].length, runtime: ort.env.versions.web}});
  } catch (error) {
    self.postMessage({error: error instanceof InputError ? error.message :
      'Не удалось получить ответы. Проверьте формат моделей и размер входа.'});
  }
};
