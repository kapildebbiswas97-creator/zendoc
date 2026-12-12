const { createHmac } = require('node:crypto');
const { test } = require('node:test');
const assert = require('node:assert/strict');

const blob = require('@vercel/blob');
let issued;
let signed;
const lockClaims = new Set();
let issueCalls = 0;
let failIssue = false;
blob.put = async (pathname, _body, options) => {
  assert.equal(options.access, 'private');
  assert.equal(options.allowOverwrite, false);
  assert.equal(options.addRandomSuffix, false);
  if (lockClaims.has(pathname)) {
    const error = new Error('Blob already exists');
    error.status = 409;
    throw error;
  }
  lockClaims.add(pathname);
  return { pathname };
};
blob.issueSignedToken = async (options) => {
  issueCalls += 1;
  if (failIssue) throw new Error('simulated control-plane timeout');
  issued = options;
  return { testToken: true };
};
blob.presignUrl = async (token, options) => {
  assert.deepEqual(token, { testToken: true });
  signed = options;
  return { presignedUrl: 'https://private-blob.test/single-use-put' };
};

const handler = require('../../api/blob-upload.js');
const SECRET = 'unit-test-upload-secret-with-more-than-32-characters';
process.env.ZENDOC_SECRET_KEY = SECRET;

function ticket(payload) {
  const canonical = JSON.stringify(Object.fromEntries(Object.entries(payload).sort(([a], [b]) => a.localeCompare(b))));
  const encoded = Buffer.from(canonical).toString('base64url');
  const signature = createHmac('sha256', SECRET).update(encoded, 'ascii').digest('base64url');
  return `${encoded}.${signature}`;
}

function invoke(body) {
  const result = { headers: {}, statusCode: null, body: null };
  const response = {
    setHeader(name, value) { result.headers[name] = value; return this; },
    status(code) { result.statusCode = code; return this; },
    json(value) { result.body = value; return this; },
  };
  return handler(
    { method: 'POST', headers: { origin: 'https://zendoc.example', host: 'zendoc.example' }, body },
    response,
  ).then(() => result);
}

test('mints a path-, MIME-, size-, operation-, and expiry-scoped private Blob URL', async () => {
  lockClaims.clear();
  issueCalls = 0;
  const payload = {
    exp: Math.floor(Date.now() / 1000) + 240,
    id: 'a'.repeat(32),
    max: 25 * 1024 * 1024,
    mime: 'video/mp4',
    owner: 9,
    path: `community-media/${'b'.repeat(32)}.mp4`,
    purpose: 'community_post',
    size: 1024,
  };
  const result = await invoke({ upload_ticket: ticket(payload), pathname: payload.path });
  assert.equal(result.statusCode, 200);
  assert.equal(result.body.presigned_url, 'https://private-blob.test/single-use-put');
  assert.equal(result.headers['Cache-Control'], 'no-store, max-age=0');
  assert.deepEqual(issued.operations, ['put']);
  assert.equal(issued.pathname, payload.path);
  assert.equal(issued.maximumSizeInBytes, 25 * 1024 * 1024);
  assert.deepEqual(issued.allowedContentTypes, ['video/mp4']);
  assert.equal(signed.access, 'private');
  assert.equal(signed.allowOverwrite, false);
  assert.equal(signed.addRandomSuffix, false);
  assert.equal(lockClaims.has(`zendoc-upload-locks/${payload.id}.lock`), true);
  assert.equal(issueCalls, 1);
});

test('atomically rejects a replayed signer ticket', async () => {
  lockClaims.clear();
  issueCalls = 0;
  const payload = {
    exp: Math.floor(Date.now() / 1000) + 240,
    id: 'f'.repeat(32),
    max: 10 * 1024 * 1024,
    mime: 'application/pdf',
    owner: 9,
    path: `medical-records/${'a'.repeat(32)}.pdf`,
    purpose: 'medical_record',
    size: 512,
  };
  const first = await invoke({ upload_ticket: ticket(payload), pathname: payload.path });
  const replay = await invoke({ upload_ticket: ticket(payload), pathname: payload.path });
  assert.equal(first.statusCode, 200);
  assert.equal(replay.statusCode, 409);
  assert.equal(issueCalls, 1);
});

test('rejects a ticket that is too close to expiry before claiming a lock', async () => {
  lockClaims.clear();
  issueCalls = 0;
  const payload = {
    exp: Math.floor(Date.now() / 1000) + 30,
    id: '3'.repeat(32),
    max: 10 * 1024 * 1024,
    mime: 'application/pdf',
    owner: 9,
    path: `medical-records/${'2'.repeat(32)}.pdf`,
    purpose: 'medical_record',
    size: 512,
  };
  const result = await invoke({ upload_ticket: ticket(payload), pathname: payload.path });
  assert.equal(result.statusCode, 401);
  assert.equal(lockClaims.has(`zendoc-upload-locks/${payload.id}.lock`), false);
  assert.equal(issueCalls, 0);
});

test('concurrent signer requests allow exactly one claim', async () => {
  lockClaims.clear();
  issueCalls = 0;
  const payload = {
    exp: Math.floor(Date.now() / 1000) + 240,
    id: '9'.repeat(32),
    max: 25 * 1024 * 1024,
    mime: 'image/png',
    owner: 9,
    path: `community-media/${'8'.repeat(32)}.png`,
    purpose: 'community_story',
    size: 512,
  };
  const results = await Promise.all([
    invoke({ upload_ticket: ticket(payload), pathname: payload.path }),
    invoke({ upload_ticket: ticket(payload), pathname: payload.path }),
  ]);
  assert.deepEqual(results.map((result) => result.statusCode).sort(), [200, 409]);
  assert.equal(issueCalls, 1);
});

test('a signer network failure consumes the ticket and requires a new intent', async () => {
  lockClaims.clear();
  issueCalls = 0;
  failIssue = true;
  const payload = {
    exp: Math.floor(Date.now() / 1000) + 240,
    id: '7'.repeat(32),
    max: 10 * 1024 * 1024,
    mime: 'application/pdf',
    owner: 9,
    path: `medical-records/${'6'.repeat(32)}.pdf`,
    purpose: 'medical_record',
    size: 512,
  };
  try {
    const first = await invoke({ upload_ticket: ticket(payload), pathname: payload.path });
    const retry = await invoke({ upload_ticket: ticket(payload), pathname: payload.path });
    assert.equal(first.statusCode, 409);
    assert.equal(retry.statusCode, 409);
    assert.equal(issueCalls, 1);
  } finally {
    failIssue = false;
  }
});

test('rejects expired, tampered, and caller-selected-path authorizations', async () => {
  const payload = {
    exp: Math.floor(Date.now() / 1000) - 1,
    id: 'c'.repeat(32),
    max: 10 * 1024 * 1024,
    mime: 'application/pdf',
    owner: 2,
    path: `medical-records/${'d'.repeat(32)}.pdf`,
    purpose: 'medical_record',
    size: 20,
  };
  let result = await invoke({ upload_ticket: ticket(payload), pathname: payload.path });
  assert.equal(result.statusCode, 401);
  result = await invoke({ upload_ticket: `${ticket({ ...payload, exp: payload.exp + 300 })}x`, pathname: payload.path });
  assert.equal(result.statusCode, 401);
  const fresh = { ...payload, exp: Math.floor(Date.now() / 1000) + 240 };
  result = await invoke({ upload_ticket: ticket(fresh), pathname: `medical-records/${'e'.repeat(32)}.pdf` });
  assert.equal(result.statusCode, 401);
});

test('rejects malformed signed paths, MIME values, sizes, owners, and purposes', async () => {
  const base = {
    exp: Math.floor(Date.now() / 1000) + 240,
    id: '5'.repeat(32),
    max: 10 * 1024 * 1024,
    mime: 'application/pdf',
    owner: 5,
    path: `medical-records/${'4'.repeat(32)}.pdf`,
    purpose: 'medical_record',
    size: 100,
  };
  const invalid = [
    { ...base, path: '../medical-records/file.pdf' },
    { ...base, mime: 'image/png' },
    { ...base, size: 0 },
    { ...base, owner: 0 },
    { ...base, purpose: 'unknown' },
  ];
  for (const payload of invalid) {
    const result = await invoke({ upload_ticket: ticket(payload), pathname: payload.path });
    assert.equal(result.statusCode, 401);
  }
});

test('rejects cross-origin URL signing requests', async () => {
  const result = { statusCode: null, body: null };
  const response = {
    setHeader() { return this; },
    status(code) { result.statusCode = code; return this; },
    json(value) { result.body = value; return this; },
  };
  await handler({ method: 'POST', headers: { origin: 'https://attacker.example', host: 'zendoc.example' }, body: {} }, response);
  assert.equal(result.statusCode, 403);
});
