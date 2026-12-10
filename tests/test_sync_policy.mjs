/**
 * Unit tests for the sync retry policy.
 * Run with: node tests/test_sync_policy.mjs
 */

import assert from "node:assert/strict";
import {
  MAX_SYNC_ATTEMPTS,
  PERMANENT_STATUSES,
  RETRYABLE_STATUSES,
  isTransientError,
  retryDelayMs
} from "../app/sync-policy.js";

const results = [];
function check(name, fn) {
  try {
    fn();
    results.push(`ok - ${name}`);
  } catch (error) {
    results.push(`not ok - ${name}: ${error.message}`);
    process.exitCode = 1;
  }
}

check("429 is transient", () => {
  assert.equal(isTransientError({ status: 429 }), true);
});

check("5xx is transient", () => {
  assert.equal(isTransientError({ status: 503 }), true);
});

check("network failure (no status) is transient", () => {
  assert.equal(isTransientError(new Error("Failed to fetch")), true);
});

check("400/401/403/404/409/422 are permanent", () => {
  for (const status of [400, 401, 403, 404, 409, 422]) {
    assert.equal(isTransientError({ status }), false, `status ${status} must be permanent`);
  }
});

check("retry budget is bounded", () => {
  assert.equal(MAX_SYNC_ATTEMPTS, 5);
  assert.deepEqual([...RETRYABLE_STATUSES].sort((a, b) => a - b), [408, 425, 429]);
  assert.equal(PERMANENT_STATUSES.has(400), true);
});

check("backoff grows exponentially and is capped", () => {
  assert.equal(retryDelayMs(1), 1000);
  assert.equal(retryDelayMs(2), 2000);
  assert.equal(retryDelayMs(3), 4000);
  assert.equal(retryDelayMs(10), 60000);
});

check("Retry-After header wins", () => {
  assert.equal(retryDelayMs(1, "7"), 7000);
  assert.equal(retryDelayMs(1, "9999"), 300000);
});

console.log(results.join("\n"));
