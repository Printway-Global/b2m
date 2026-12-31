// Minimal `bun:test` stand-in on top of node:test: describe, test, expect with the matchers the fast tests use.
import { describe, test } from "node:test";
import assert from "node:assert/strict";
import { isDeepStrictEqual, inspect } from "node:util";

class ObjectContaining {
  constructor(sample) { this.sample = sample; }
}
class ArrayContaining {
  constructor(sample) { this.sample = sample; }
}
const eq = (actual, expected) => {
  if (expected instanceof ArrayContaining) return Array.isArray(actual) && expected.sample.every((e) => actual.some((a) => eq(a, e)));
  if (expected instanceof ObjectContaining)
    return actual !== null && typeof actual === "object" && Object.keys(expected.sample).every((k) => eq(actual[k], expected.sample[k]));
  if (Array.isArray(expected)) return Array.isArray(actual) && actual.length === expected.length && expected.every((e, i) => eq(actual[i], e));
  if (expected !== null && typeof expected === "object") {
    if (actual === null || typeof actual !== "object") return false;
    const ka = Object.keys(actual), ke = Object.keys(expected);
    return ka.length === ke.length && ke.every((k) => eq(actual[k], expected[k]));
  }
  return isDeepStrictEqual(actual, expected);
};
const fmt = (v) => inspect(v, { depth: 6 });

function matchers(actual, negate) {
  const check = (ok, msg) => assert.ok(negate ? !ok : ok, (negate ? "NOT " : "") + msg);
  return {
    toBe: (e) => check(Object.is(actual, e), `expected ${fmt(actual)} to be ${fmt(e)}`),
    toEqual: (e) => check(eq(actual, e), `expected ${fmt(actual)} to equal ${fmt(e)}`),
    toContain: (e) => check(typeof actual === "string" ? actual.includes(e) : Array.isArray(actual) && actual.some((x) => Object.is(x, e)),
      `expected ${fmt(actual)} to contain ${fmt(e)}`),
    toContainEqual: (e) => check(Array.isArray(actual) && actual.some((x) => eq(x, e)), `expected ${fmt(actual)} to contain equal ${fmt(e)}`),
    toBeGreaterThan: (e) => check(actual > e, `expected ${fmt(actual)} > ${fmt(e)}`),
  };
}
export function expect(actual) {
  return Object.assign(matchers(actual, false), { not: matchers(actual, true) });
}
expect.objectContaining = (sample) => new ObjectContaining(sample);
expect.arrayContaining = (sample) => new ArrayContaining(sample);
const t = (name, fn) => test(name, fn);
t.skipIf = (cond) => (name, fn) => test(name, { skip: !!cond }, fn);
t.skip = (name, fn) => test(name, { skip: true }, fn);
export { describe, t as test };
