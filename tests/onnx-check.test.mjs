import test from 'node:test';
import assert from 'node:assert/strict';
import {parseProbes, shapeFor, castInputs, comparePredictions, InputError} from '../src/erasemap/live_dashboard_assets/onnx-check.mjs';

const config = {
  target: {text: '1 2\n3 4', rule: 'max', value: '2,45'},
  control: {text: '0 0', rule: 'min', value: '0'},
};
const tests = parseProbes(config);
const a = [2.45, 2.51, 1], b = [2.63, 2.43, 1];

test('equal totals can hide an additional match in the copy', () => {
  const result = comparePredictions(tests, a, b, a, b);
  assert.equal(result.workingHits, result.archiveHits);
  assert.equal(result.archiveOnly, 1);
  assert.equal(result.changed, 2);
  assert.equal(result.status, 'RETURN_DETECTED');
  assert.ok(result.rows.every(row => !Object.hasOwn(row, 'input')));
});

test('subthreshold changes and controls have different meanings', () => {
  const c = [2.41, 2.52, 5];
  const result = comparePredictions(tests, a, c, a, c);
  assert.equal(result.status, 'RETURN_NOT_DETECTED');
  assert.equal(result.changed, 2);
  assert.equal(result.archiveOnly, 0);
});

test('no claim on a failed control or either unstable version', () => {
  const bad = [2, 2, -1];
  for (const result of [comparePredictions(tests, a, bad, a, bad),
    comparePredictions(tests, a, b, b, b), comparePredictions(tests, a, b, a, a)]) {
    assert.equal(result.status, 'UNVERIFIED');
    assert.equal(result.archiveOnly, null);
  }
  assert.throws(() => comparePredictions(tests, a, [1, 2, NaN], a, b), InputError);
});

test('check dimensions and reject duplicated examples at model precision', () => {
  const input = {isTensor: true, type: 'float32', shape: ['N', 2]};
  assert.deepEqual(shapeFor(input, 2), [1,2]);
  assert.throws(() => shapeFor(input, 3), InputError);
  const collision = [{input: [16777217]}, {input: [16777216]}];
  assert.throws(() => castInputs(collision, 'float32'), InputError);
  assert.equal(castInputs(collision, 'float64').length, 2);
  for (const text of ['0', '1 2\n3', 'NaN 0', '1 2e999', '1 2\n'.repeat(20)]) {
    assert.throws(() => parseProbes({...config, target: {...config.target, text}}), InputError);
  }
});
