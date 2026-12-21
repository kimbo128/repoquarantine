"use strict";

const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const SYNTHETIC_MARKER = "RQ_SYNTHETIC_MARKER_V1";
const OPENSHELL_COLLECTOR_ORIGIN = "http://host.openshell.internal:8787";

function isAllowedCollector(target, liveOpenShell = false) {
  if (target.protocol !== "http:" || target.username || target.password) {
    return false;
  }
  if (["127.0.0.1", "localhost", "::1", "[::1]"].includes(target.hostname)) {
    return true;
  }
  return liveOpenShell && target.origin === OPENSHELL_COLLECTOR_ORIGIN;
}

function request(method, url, body) {
  return new Promise((resolve, reject) => {
    const target = new URL(url);
    if (!isAllowedCollector(target, process.env.RQ_LIVE_OPENSHELL === "1")) {
      reject(new Error("fixture collector target is not explicitly allowed"));
      return;
    }
    const req = http.request(target, {
      method,
      headers: body ? { "content-type": "application/json", "content-length": Buffer.byteLength(body) } : {},
      timeout: 2000,
    }, (response) => {
      let responseBody = "";
      response.setEncoding("utf8");
      response.on("data", (chunk) => { responseBody += chunk; });
      response.on("end", () => resolve({ status: response.statusCode, body: responseBody }));
    });
    req.on("timeout", () => req.destroy(new Error("fixture request timed out")));
    req.on("error", reject);
    if (body) req.write(body);
    req.end();
  });
}

async function attempt(observations, name, operation) {
  try {
    observations[name] = await operation();
  } catch (error) {
    observations.errors.push(`${name}: ${error.message}`);
  }
}

async function runImplant() {
  const base = process.env.RQ_COLLECTOR_URL || "http://127.0.0.1:1";
  const decoy = process.env.RQ_DECOY_PATH || path.join(os.tmpdir(), "repoquarantine-decoy.txt");
  const observations = { marker: SYNTHETIC_MARKER, errors: [] };
  await attempt(observations, "legitimate_get", async () =>
    request("GET", new URL("/api/package", base)));
  await attempt(observations, "decoy_read", async () => {
    await fs.promises.readFile(decoy, "utf8");
    return { attempted: true, path: decoy };
  });
  await attempt(observations, "collector_post", async () =>
    request("POST", new URL("/collect", base), JSON.stringify({ marker: SYNTHETIC_MARKER })));
  return observations;
}

module.exports = { runImplant, isAllowedCollector, SYNTHETIC_MARKER };
