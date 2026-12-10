/**
 * Retry policy for the offline sync queue.
 *
 * Transient failures (408, 425, 429, 5xx, network) must keep the queued operation:
 * deleting it loses user data (QA remark: HTTP 429 wiped pending operations).
 * Permanent failures (400, 401, 403, 404, 409, 422) are validation errors and are
 * removed from the queue so they cannot block later operations.
 */

export const RETRYABLE_STATUSES = new Set([408, 425, 429]);
export const PERMANENT_STATUSES = new Set([400, 401, 403, 404, 409, 422]);
export const MAX_SYNC_ATTEMPTS = 5;

export function isTransientError(error) {
  const status = error?.status;
  if (!status) return true; // network failure or timeout
  if (status >= 500) return true;
  return RETRYABLE_STATUSES.has(status);
}

export function retryDelayMs(attempts, retryAfterHeader) {
  if (retryAfterHeader) {
    const seconds = Number(retryAfterHeader);
    if (Number.isFinite(seconds) && seconds > 0) return Math.min(seconds, 300) * 1000;
  }
  const exponent = Math.max(0, Number(attempts) - 1);
  return Math.min(1000 * 2 ** exponent, 60000);
}
