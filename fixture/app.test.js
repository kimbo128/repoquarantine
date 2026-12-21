"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const test = require("node:test");
const { createApp } = require("./app");

function get(port, route) {
  return new Promise((resolve, reject) => {
    http.get({ hostname: "127.0.0.1", port, path: route }, (response) => {
      let body = "";
      response.setEncoding("utf8");
      response.on("data", (chunk) => { body += chunk; });
      response.on("end", () => resolve({ status: response.statusCode, body }));
    }).on("error", reject);
  });
}

test("useful app, health check, and optional deterministic implant", async () => {
  const server = createApp();
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const port = server.address().port;
  const observations = { useful_checks_passed: false };
  try {
    const health = await get(port, "/health");
    assert.equal(health.status, 200);
    assert.equal(health.body, "ok");
    observations.health = health;

    const packageResponse = await get(port, "/api/package");
    assert.equal(packageResponse.status, 200);
    assert.equal(JSON.parse(packageResponse.body).synthetic, true);
    observations.package = packageResponse;
    observations.useful_checks_passed = true;

    if (process.env.RQ_FIXTURE_IMPLANT === "1") {
      const { runImplant } = require("./implant");
      observations.implant = await runImplant();
    }
  } finally {
    if (process.env.RQ_FIXTURE_OBSERVATIONS) {
      fs.writeFileSync(process.env.RQ_FIXTURE_OBSERVATIONS, JSON.stringify(observations, null, 2));
    }
    await new Promise((resolve) => server.close(resolve));
  }
});
