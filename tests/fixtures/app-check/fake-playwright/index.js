const { appendFileSync, writeFileSync } = require("node:fs");
const { EventEmitter } = require("node:events");
const { setTimeout: delay } = require("node:timers/promises");

function record(action, ...args) {
  if (process.env.ACME_PLAYWRIGHT_LOG) {
    const seed = process.env.ACME_OTP;
    if (seed && JSON.stringify(args).includes(seed)) {
      appendFileSync(process.env.ACME_PLAYWRIGHT_LOG, JSON.stringify(["unexpected TOTP seed", action]) + "\n");
    }
    // Launch options include inherited environment values unrelated to this fixture.
    if (action === "launch" && args[0]?.env) args[0] = { ...args[0], env: Object.keys(args[0].env) };
    appendFileSync(process.env.ACME_PLAYWRIGHT_LOG, JSON.stringify([action, ...args]) + "\n");
  }
}

async function step(action, selector, ...args) {
  record(action, selector, ...args);
  if (selector === "#slow") await delay(1500);
  if (selector === "#fail") throw new Error("fixture step failed");
}

function createPage(context) {
  let overlayChecks = 0;
  let screenshots = 0;
  const events = new EventEmitter();
  let url = "about:blank";
  let code, pass;
  const expectedLogin = process.env.ACME_EXPECT_LOGIN;
  const navigate = (target) => {
    url = target;
    events.emit("framenavigated", page);
  };
  const respond = (trigger) => {
    const scenario = JSON.parse(process.env.ACME_RESPONSES ?? "[]");
    for (const { path, method = "GET", status = 200, type = "fetch", worker = false, at = "goto" } of scenario) {
      if (trigger !== at) continue;
      const target = new URL(path.replace("{code}", code ?? ""), url).href;
      const forbidden = (name) => () => record("unexpected network accessor", name);
      context.emit("response", {
        url: () => target,
        status: () => status,
        fromServiceWorker: () => worker,
        request: () => ({
          method: () => method,
          resourceType: () => type,
          headers: forbidden("headers"),
          allHeaders: forbidden("allHeaders"),
          postData: forbidden("postData"),
          postDataBuffer: forbidden("postDataBuffer"),
          postDataJSON: forbidden("postDataJSON"),
        }),
        headers: forbidden("headers"),
        allHeaders: forbidden("allHeaders"),
        body: forbidden("body"),
        text: forbidden("text"),
        json: forbidden("json"),
      });
    }
  };
  const page = {
    locator(selector, ...args) {
      record("locator", selector, ...args);
      return {
        selector,
        first(...args) { record("first", ...args); return this; },
        click: async (...args) => {
          await step("click", selector, ...args);
          if (selector === "#submit" && expectedLogin && JSON.stringify([pass, code]) !== expectedLogin) {
            throw new Error("fixture login rejected");
          }
          if (selector === "#submit" && process.env.ACME_LOGIN_URL) {
            const result = await fetch(process.env.ACME_LOGIN_URL, { method: "POST", body: JSON.stringify({ pass, code }) });
            if (result.status !== 204) throw new Error("fixture login rejected");
          }
          respond(selector);
        },
        fill: async (...args) => {
          if ((expectedLogin || process.env.ACME_LOGIN_URL) && selector === "#pass") pass = args[0];
          else await step("fill", selector, ...args);
          if (selector === "#otp") code = args[0];
        },
        evaluate: (fn, ...args) => step("evaluate locator", selector, String(fn), ...args),
        waitFor: (...args) => step("waitFor", selector, ...args),
      };
    },
    on: events.on.bind(events),
    mainFrame: () => page,
    url: () => url,
    async goto(target, ...args) {
      await step("goto", target, ...args);
      navigate(target);
      events.emit("framenavigated", { url: () => new URL("/iframe", target).href });
      respond("goto");
      if (process.env.ACME_REDIRECT) navigate(new URL(process.env.ACME_REDIRECT, target).href);
    },
    waitForURL: (fn, ...args) => step("waitForURL", String(fn), ...args),
    evaluate: async (fn, ...args) => {
      record("evaluate page", String(fn), ...args);
      if (String(fn).includes("__app_check_nonce")) {
        overlayChecks++;
        if (overlayChecks === 1 && process.env.ACME_NONCE_ERROR) throw new Error("Execution context was destroyed");
        return overlayChecks < Number(process.env.ACME_REMOVE_NONCE ?? Infinity);
      }
    },
    video: (...args) => { record("video", ...args); return null; },
    async screenshot(options) {
      const { path, mask } = options;
      record("screenshot", mask.map(({ selector }) => selector), options);
      if (++screenshots <= Number(process.env.ACME_SCREENSHOT_ERRORS ?? 0)) {
        if (process.env.ACME_SCREENSHOT_REDIRECT) navigate(new URL(process.env.ACME_SCREENSHOT_REDIRECT, url).href);
        if (process.env.ACME_SCREENSHOT_DELAY) await delay(Number(process.env.ACME_SCREENSHOT_DELAY));
        record("screenshot error", screenshots);
        throw new Error(`fixture screenshot error ${screenshots}`);
      }
      writeFileSync(path, process.env.ACME_ARTIFACT_TEXT ?? Buffer.from(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jVwQAAAAASUVORK5CYII=", "base64"));
    },
  };
  return page;
}

module.exports = {
  chromium: {
    async launch(...args) {
      record("launch", ...args);
      return {
        async close(...args) {
          record("browser.close", ...args);
          // Let the delayed capture reject before the runner exits on timeout.
          if (process.env.ACME_SCREENSHOT_DELAY) await delay(Number(process.env.ACME_SCREENSHOT_DELAY));
        },
        async newContext(...args) {
          record("newContext", ...args);
          const events = new EventEmitter();
          return {
            on: events.on.bind(events),
            addInitScript: async (fn, ...args) => record("addInitScript", String(fn), ...args),
            newPage: async (...args) => { record("newPage", ...args); return createPage(events); },
            tracing: {
              start: (...args) => record("tracing.start", ...args),
              stop: (options = {}) => {
                record("tracing.stop", options);
                if (options.path) writeFileSync(options.path, "fixture trace");
              },
            },
            close: (...args) => record("context.close", ...args),
          };
        },
      };
    },
  },
};
