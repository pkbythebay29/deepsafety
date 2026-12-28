const { test } = require("node:test");
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");

test("remote mode binds credentials to the chosen API and renders data as text", async () => {
  const fields = new Map();
  global.document = {
    getElementById(id) {
      if (!fields.has(id)) fields.set(id, {
        value: id === "scenarioType" ? "leak" : "",
        addEventListener(type, cb) { this[type] = cb; },
      });
      return fields.get(id);
    },
  };
  global.window = {};
  global.L = {
    map: () => ({ setView: () => ({ on() {} }) }),
    control: { zoom: () => ({ addTo() {} }) },
    tileLayer: () => ({ addTo() {} }),
  };
  const requests = [];
  global.fetch = async (url, options) => {
    requests.push({url, options});
    const model = {
      id: "sample", name: "<b>text</b>", status: "implemented", summary: '"quoted"',
      references: [{ title: "title", url: "javascript:void(0)" }],
      constants: [], equations: ["<strong>text</strong>"],
    };
    return { ok: true, json: async () => url.endsWith("scenario-catalog")
      ? { leak: { models: [model] } } : model };
  };
  require("../docs/browser-api.js");
  require("../docs/app.js");
  const tick = () => new Promise(resolve => setImmediate(resolve));
  await tick();
  assert.equal(requests.length, 0);
  const base = fields.get("apiBaseUrl");
  const token = fields.get("apiToken");
  const apply = fields.get("saveApiBase");
  const secret = randomUUID();
  for (const invalid of ["http://remote.invalid", "https://user@site.invalid", "https://site.invalid?x=1"]) {
    base.value = invalid;
    base.input();
    token.value = secret;
    apply.click();
    assert.equal(requests.length, 0);
  }
  base.value = "https://example.invalid";
  base.input();
  assert.equal(token.value, "");
  token.value = secret;
  fields.get("modelId").value = "sample";
  apply.click();
  await tick();
  assert.equal(requests.length, 2);
  assert.equal(token.value, "");
  for (const {url, options} of requests) {
    assert.equal(new URL(url).origin, base.value);
    assert.equal(options.headers.Authorization, "Bearer " + secret);
    assert.equal(options.redirect, "error");
    assert.equal(options.credentials, "omit");
  }
  assert.match(fields.get("modelId").innerHTML, /&lt;b&gt;text/);
  const html = fields.get("modelDocs").innerHTML;
  assert.match(html, /&lt;strong&gt;/);
  assert.doesNotMatch(html, /javascript:|<b>text/);
  base.value = "https://another.invalid";
  base.input();
  apply.click();
  await tick();
  assert.equal(requests.length, 2);
});

test("local visualization and route creation enforce limits", async () => {
  const request = window.DeepSafetyBrowserApi.request;
  await assert.rejects(request("POST", "/visualization/solve", {
    layer_type: "time_evolution", inputs: { steps: 501, source: { latitude: 0, longitude: 0 } },
  }), /Invalid step count/);
  await assert.rejects(request("POST", "/gis/pipeline-routes", {
    points: [{latitude: 92, longitude: 0}, {latitude: 0, longitude: 0}],
  }), /Invalid coordinates/);
});
