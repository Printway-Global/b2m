// Fake only the runner's readiness probes for signed-evidence tests.
const fetchNetwork = globalThis.fetch;
let probes = 0;
globalThis.fetch = (url, ...args) => {
  if (String(url) !== "http://127.0.0.1:49152/") return fetchNetwork(url, ...args);
  if (probes++ === 0) return Promise.reject(new Error("Fixture stack is not started"));
  return Promise.resolve(new Response("ok"));
};
