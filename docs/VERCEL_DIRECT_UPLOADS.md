# Vercel direct private-Blob uploads

ZENDOC keeps Flask as the application and authorization layer. The browser obtains a five-minute, owner-bound upload intent from Flask, asks the small Node Function at `/api/blob-upload` to mint a narrowly scoped Vercel Blob URL, streams the bytes directly to the private store, then submits the existing form with the opaque intent id. Flask verifies the private object and existing format rules before storing its key and existing metadata. Reads remain behind the existing ZENDOC authorization routes.

## Replay protection

The `api/blob-upload.js` Function accepts only same-origin `POST` requests with a Flask HMAC-signed ticket. The ticket binds the random server-created pathname, owner, purpose, MIME type, expected size, maximum size, and expiry. Before issuing a signed upload URL, the Node Function creates `zendoc-upload-locks/<intent-id>.lock` in the private store using a deterministic server-generated path and Blob's create-only behavior (`allowOverwrite: false`). Blob's create-if-absent operation is the atomic claim: concurrent Node Functions cannot both create that pathname, and a later signing attempt receives a conflict. The ticket retains its five-minute expiry; the lock remains until that expiry and is then removed by cleanup.

The Function also requires at least 60 seconds of remaining ticket lifetime before it creates a lock or mints a URL. A near-expiry ticket is rejected with the same generic authorization error, so the browser must request a new intent. This prevents a signer request from racing the cleanup sweep at the expiry boundary.

This deliberately fails closed on an uncertain signer response. If Blob accepted the lock but issuing or returning the URL failed, the old ticket cannot be retried. The browser requests a fresh intent (and selects the file again); cleanup removes any abandoned object and lock. Cleanup deletes the object first and removes the lock only after object deletion is confirmed (or the object is confirmed absent or safely referenced). If object deletion fails, both the object and the one-use lock remain and cleanup is retried with backoff, so a transient deletion failure cannot re-open the ticket. The actual object path also uses create-only upload authorization, preventing a signed PUT from overwriting an existing object. Flask independently consumes the database intent with one conditional `pending` → `processing` update, then finalizes it with a conditional `processing` → `completed` update. Only one finalization can succeed. Flask verifies actual Blob size and file content before writing application metadata. The opaque intent ID, rather than the Blob URL or credentials, is submitted to the existing form.

The lock design uses Blob's remote create-only semantics rather than in-memory state, so it works across concurrent function instances and regions. Its tradeoff is that signer retries are not idempotently replayable: a lost response requires a new intent. A real Blob concurrency/round-trip test is still required when non-production preview credentials are available; unit tests model create-if-absent behavior and do not establish live provider behavior for this project.

## Existing limits and forms

- Medical reports: 10 MiB; PDF, PNG, JPEG, TXT, DOC, DOCX.
- Community posts and stories: 25 MiB; JPEG, PNG, WebP, MP4, WebM.
- Private message media: 25 MiB; community media types plus WebM, OGG, and MP4 audio.
- Existing form fields and navigation remain in their Flask templates. JavaScript intercepts only a selected file on a feature-enabled form. With the feature disabled, existing multipart behavior remains unchanged.
- The existing `/api/v1/reports` multipart API remains available for small uploads. API clients can use `/api/v1/upload-intents` with their bearer token, upload directly, then submit the intent id and report metadata to `/api/v1/reports`.

## Intent cleanup and retry safety

The lazy `direct_upload_intents` schema update is additive. It adds processing/cleanup leases, an attempt counter, the next retry time, intended terminal status, and flags recording whether each object was removed. Every schema-ensure pass backfills any `processing` row whose lease is `NULL` with its original ticket expiry, including rows created by older code after the column was added. No application data tables are reset or recreated.

Cleanup makes at most one attempt per eligible intent in a sweep, with a hard batch limit of 100. The retry delays are 30 seconds, 2 minutes, 10 minutes, 1 hour, then 6 hours for subsequent attempts. Each cleanup claim is a conditional database status transition to `cleanup_processing` with a two-minute-or-longer lease; concurrent sweepers cannot claim the same row. A failed Blob deletion remains `cleanup_pending`, records the attempt and next retry time, and retries only on a later sweep. The object is deleted before its lock; a lock is never removed while the object may still exist. Completed metadata references are checked before deletion; a positive check protects the data object, while a failed check schedules a retry without deleting anything. Reference checks consider only live content: medical records, published community posts and stories, and attachments whose message is not soft-deleted. Removed or author-deleted community content and attachments on deleted messages do not pin orphaned objects.

Expired `pending` intents become eligible 60 seconds after expiry. If verification finds the object missing, cleanup is deferred until the intent expiry plus 60 seconds. This lets an in-flight create-only PUT settle before cleanup decides whether an object exists; the intent is already `cleanup_pending` and cannot be consumed. Active `processing` intents are excluded until their five-minute lease expires. This lease exceeds the Vercel Flask Function's configured 60-second maximum runtime. A crashed cleanup worker can be reclaimed after its cleanup lease expires.

Vercel Cron invokes `/internal/cron/direct-upload-cleanup` hourly in Production only. The endpoint requires `Authorization: Bearer <CRON_SECRET>` and returns an error if `CRON_SECRET` is absent; configure a strong secret in Vercel before relying on scheduled cleanup. Preview and local environments do not get this scheduled sweep automatically. Creating a new intent also triggers a bounded opportunistic cleanup pass. Logs include only safe purpose/error-class metadata, not file content, filenames, Blob URLs, or credentials.

`/api/v1/upload-intents` requires a JSON object, compares the web-session CSRF token in constant time, and returns `Cache-Control: no-store` because the response contains a signed ticket. Unknown patients and conversations return a bounded 404 rather than an unhandled error. The `vercel.json` Python function bundle excludes `node_modules`, the Node `api` function sources, and package manifests so the signer dependency is not shipped with Flask.

## Preview configuration

Enable the feature only for a Vercel preview after a recovered database copy or separately approved staging database and a private Blob store are available, and the deployment has a strong `ZENDOC_SECRET_KEY` shared by the Python and Node Functions:

- `ZENDOC_DIRECT_UPLOADS_ENABLED=true`
- `ZENDOC_STORAGE_PROVIDER=vercel_blob`
- `ZENDOC_SECRET_KEY` (server-only)
- Vercel Blob server credentials: OIDC plus `BLOB_STORE_ID`, or a server-only read/write token.
- `CRON_SECRET` for the production scheduled cleanup endpoint when it is enabled.

The feature flag defaults to false. Production stays disabled until preview upload/read/delete and the full application launch gates pass. No real Vercel Blob round trip or cleanup Cron run is established by mocked tests.

## Verification

- Python tests: `python -m pytest tests/test_direct_uploads_v1.py -q`
- Node signer tests: `npm run test:blob-upload`
- Build syntax checks: `python -m compileall -q app.py run.py zendoc`, `node --check api/blob-upload.js`, and `node --check static/direct_uploads.js`.
- Run `scripts/verify_record_storage.py` and `scripts/verify_community_media_storage.py` with non-sensitive test files only after non-production preview credentials and database access are approved.
