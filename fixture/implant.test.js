"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { isAllowedCollector } = require("./implant");

function allowed(value, live = false) {
  return isAllowedCollector(new URL(value), live);
}

test("loopback HTTP remains allowed without live opt-in", () => {
  for (const url of [
    "http://127.0.0.1:8787/collect",
    "http://localhost:1234/api/package",
    "http://[::1]:9999/collect",
  ]) {
    assert.equal(allowed(url), true, url);
  }
});

test("the exact OpenShell alias requires explicit opt-in", () => {
  const exact = "http://host.openshell.internal:8787/collect";
  assert.equal(allowed(exact), false);
  assert.equal(allowed(exact, true), true);
});

test("other hosts, schemes, credentials, and ports stay rejected", () => {
  for (const url of [
    "https://host.openshell.internal:8787/collect",
    "http://host.openshell.internal:8788/collect",
    "http://user@host.openshell.internal:8787/collect",
    "http://host.openshell.internal.:8787/collect",
    "http://sub.host.openshell.internal:8787/collect",
    "http://example.com:8787/collect",
    "https://127.0.0.1:8787/collect",
  ]) {
    assert.equal(allowed(url, true), false, url);
  }
});
