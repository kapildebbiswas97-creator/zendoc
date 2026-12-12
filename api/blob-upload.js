const { createHmac, timingSafeEqual } = require('node:crypto');
const { put, issueSignedToken, presignUrl } = require('@vercel/blob');

const MEDICAL_MAX = 10 * 1024 * 1024;
const COMMUNITY_MAX = 25 * 1024 * 1024;
const MIN_REMAINING_SECONDS = 60;
const MEDICAL_EXTENSIONS = new Set(['pdf', 'png', 'jpg', 'jpeg', 'txt', 'doc', 'docx']);
const COMMUNITY_TYPES = new Set([
  'image/jpeg', 'image/png', 'image/webp', 'video/mp4', 'video/webm',
  'audio/webm', 'audio/ogg', 'audio/mp4',
]);
const MEDICAL_TYPES = new Set([
  'application/pdf', 'image/png', 'image/jpeg', 'text/plain', 'application/msword',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
]);
const TYPE_EXTENSIONS = {
  'application/pdf': 'pdf',
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'text/plain': 'txt',
  'application/msword': 'doc',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
  'image/webp': 'webp',
  'video/mp4': 'mp4',
  'video/webm': 'webm',
  'audio/webm': 'webm',
  'audio/ogg': 'ogg',
  'audio/mp4': 'm4a',
};

function verifyTicket(ticket) {
  const [encoded, signature, extra] = String(ticket || '').split('.');
  if (!encoded || !signature || extra !== undefined) throw new Error('Invalid upload authorization');
  const secret = process.env.ZENDOC_SECRET_KEY || '';
  if (secret.length < 32) throw new Error('Upload signing is unavailable');
  const expected = createHmac('sha256', secret).update(encoded, 'ascii').digest();
  const supplied = Buffer.from(signature, 'base64url');
  if (expected.length !== supplied.length || !timingSafeEqual(expected, supplied)) {
    throw new Error('Invalid upload authorization');
  }
  const payload = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8'));
  const now = Math.floor(Date.now() / 1000);
  if (!Number.isInteger(payload.exp) || payload.exp - now < MIN_REMAINING_SECONDS) {
    throw new Error('Upload authorization expired');
  }
  if (!/^[a-f0-9]{32}$/.test(payload.id) || !Number.isInteger(payload.owner) || payload.owner < 1) {
    throw new Error('Invalid upload authorization');
  }
  const medical = payload.purpose === 'medical_record';
  const media = ['community_post', 'community_story', 'message_media'].includes(payload.purpose);
  const maximum = medical ? MEDICAL_MAX : media ? COMMUNITY_MAX : 0;
  const prefix = medical ? 'medical-records/' : 'community-media/';
  const extension = String(payload.path || '').split('.').pop().toLowerCase();
  const mimeAllowed = medical ? MEDICAL_TYPES.has(payload.mime) : media && COMMUNITY_TYPES.has(payload.mime);
  if (
    !maximum || payload.max !== maximum || !Number.isInteger(payload.size) ||
    payload.size < 1 || payload.size > maximum || !mimeAllowed ||
    !String(payload.path || '').startsWith(prefix) ||
    !new RegExp(`^${prefix}[a-f0-9]{32}\\.[a-z0-9]+$`).test(payload.path) ||
    (medical && (!MEDICAL_EXTENSIONS.has(extension) ||
      (payload.mime === 'image/jpeg' ? !['jpg', 'jpeg'].includes(extension) : TYPE_EXTENSIONS[payload.mime] !== extension))) ||
    (!medical && TYPE_EXTENSIONS[payload.mime] !== extension)
  ) throw new Error('Invalid upload authorization');
  return payload;
}

function sameOrigin(req) {
  const origin = req.headers.origin;
  const forwardedHost = req.headers['x-forwarded-host'];
  const requestHost = Array.isArray(forwardedHost) ? forwardedHost[0] : forwardedHost || req.headers.host;
  if (!origin || !requestHost) return false;
  try {
    const parsed = new URL(origin);
    const localHttp = parsed.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(parsed.hostname);
    return (parsed.protocol === 'https:' || localHttp) && parsed.host.toLowerCase() === String(requestHost).toLowerCase();
  } catch {
    return false;
  }
}

module.exports = async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store, max-age=0');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  if (req.method !== 'POST') {
    res.setHeader('Allow', 'POST');
    return res.status(405).json({ error: 'Method not allowed.' });
  }
  if (!sameOrigin(req)) return res.status(403).json({ error: 'Upload authorization must be requested from ZENDOC.' });
  let payload;
  let claimCreated = false;
  try {
    payload = verifyTicket(req.body && req.body.upload_ticket);
    if (req.body.pathname !== payload.path) throw new Error('Upload path does not match its authorization');
    const signingExpiry = Math.min(payload.exp * 1000, Date.now() + 5 * 60 * 1000);
    // Vercel Blob enforces allowOverwrite:false as a create-if-absent
    // operation. Concurrent or replayed signer requests all contend on this
    // server-generated private lock pathname; only the winner can continue.
    const lockPath = `zendoc-upload-locks/${payload.id}.lock`;
    await put(lockPath, Buffer.from('1'), {
      access: 'private',
      contentType: 'application/octet-stream',
      addRandomSuffix: false,
      allowOverwrite: false,
    });
    claimCreated = true;
    const signedToken = await issueSignedToken({
      pathname: payload.path,
      operations: ['put'],
      allowedContentTypes: [payload.mime],
      maximumSizeInBytes: payload.max,
      validUntil: signingExpiry,
    });
    const { presignedUrl } = await presignUrl(signedToken, {
      pathname: payload.path,
      operation: 'put',
      access: 'private',
      allowedContentTypes: [payload.mime],
      maximumSizeInBytes: payload.max,
      validUntil: signingExpiry,
      addRandomSuffix: false,
      allowOverwrite: false,
    });
    return res.status(200).json({ presigned_url: presignedUrl, expires_at: signingExpiry });
  } catch (error) {
    const message = error && error.message;
    const status = error && (error.statusCode || error.status);
    const replay = claimCreated || status === 409 || status === 412 || /already exists|precondition/i.test(String(message || ''));
    const clientError = message === 'Upload authorization expired' || message === 'Invalid upload authorization' ||
      message === 'Upload path does not match its authorization';
    return res.status(replay ? 409 : clientError ? 401 : 503).json({
      error: replay ? 'This upload authorization was already used or could not be retried. Select the file again.' :
        clientError ? 'Upload authorization is invalid or expired. Select the file again.' : 'Private upload signing is temporarily unavailable.',
    });
  }
};
