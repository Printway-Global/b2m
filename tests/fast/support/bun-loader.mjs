// Module-resolution hook: `bun:test` -> local shim.
export async function resolve(specifier, context, next) {
  if (specifier === "bun:test") return { url: new URL("./bun-test.mjs", import.meta.url).href, shortCircuit: true };
  return next(specifier, context);
}
