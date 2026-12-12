(() => {
  const sizeLabels = {
    medical_record: '10 MiB',
    community_post: '25 MiB',
    community_story: '25 MiB',
    message_media: '25 MiB',
  };

  function statusNode(form) {
    let node = form.querySelector('[data-direct-upload-status]');
    if (!node) {
      node = document.createElement('p');
      node.className = 'form-note';
      node.setAttribute('role', 'status');
      node.setAttribute('aria-live', 'polite');
      node.dataset.directUploadStatus = '';
      form.append(node);
    }
    return node;
  }

  async function jsonRequest(url, payload) {
    const response = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error?.message || data.error || 'Upload could not be authorized.');
    return data;
  }

  function validateFile(file, purpose, maximum) {
    if (!file || file.size < 1) throw new Error('Choose a non-empty file.');
    if (file.size > maximum) throw new Error(`This file exceeds the ${sizeLabels[purpose] || 'allowed'} limit.`);
    const name = file.name.toLowerCase();
    if (purpose === 'medical_record') {
      const allowed = ['.pdf', '.png', '.jpg', '.jpeg', '.txt', '.doc', '.docx'];
      if (!allowed.some((extension) => name.endsWith(extension))) throw new Error('Choose a PDF, image, text, DOC, or DOCX report.');
      return;
    }
    const types = purpose === 'message_media'
      ? ['image/jpeg', 'image/png', 'image/webp', 'video/mp4', 'video/webm', 'audio/webm', 'audio/ogg', 'audio/mp4']
      : ['image/jpeg', 'image/png', 'image/webp', 'video/mp4', 'video/webm'];
    if (!types.includes(file.type)) throw new Error('Choose a supported image, video, or message audio file.');
  }

  document.querySelectorAll('form[data-zendoc-direct-upload]').forEach((form) => {
    form.addEventListener('submit', async (event) => {
      if (form.dataset.directUploadBusy === 'true') {
        event.preventDefault();
        return;
      }
      const input = form.querySelector('input[type="file"]');
      const file = input?.files?.[0];
      if (!file) return;
      event.preventDefault();
      if (!form.reportValidity()) return;

      const purpose = form.dataset.uploadPurpose;
      const maximum = Number(form.dataset.uploadMaxBytes || 0);
      const status = statusNode(form);
      const button = form.querySelector('button[type="submit"]');
      const csrf = form.querySelector('input[name="csrf_token"]')?.value || '';
      const extra = {};
      if (purpose === 'message_media') extra.conversation_id = form.querySelector('input[name="conversation_id"]')?.value;

      try {
        validateFile(file, purpose, maximum);
        form.dataset.directUploadBusy = 'true';
        if (button) button.disabled = true;
        status.textContent = 'Authorizing a private upload…';
        const intent = await jsonRequest('/api/v1/upload-intents', {
          csrf_token: csrf,
          purpose,
          filename: file.name,
          mime_type: file.type || 'application/octet-stream',
          size_bytes: file.size,
          ...extra,
        });
        const intentInput = form.querySelector('input[name="upload_intent_id"]');
        if (!intentInput) throw new Error('This form is missing its upload confirmation field.');
        intentInput.value = intent.intent_id;
        const signed = await jsonRequest('/api/blob-upload', {
          upload_ticket: intent.upload_ticket,
          pathname: intent.pathname,
        });
        status.textContent = 'Uploading directly to private storage…';
        let uploaded;
        try {
          uploaded = await fetch(signed.presigned_url, {
            method: 'PUT',
            mode: 'cors',
            credentials: 'omit',
            headers: { 'Content-Type': intent.mime_type },
            body: file,
          });
        } catch {
          // A dropped response cannot tell the browser whether Blob accepted
          // the PUT. Let Flask check the exact path, size and content before
          // recording metadata; a missing/partial object fails closed there.
          status.textContent = 'Upload response was interrupted. Checking private storage…';
        }
        if (uploaded && !uploaded.ok) {
          status.textContent = 'Checking whether private storage received the file…';
        }
        input.disabled = true;
        status.textContent = 'Submitting upload for server verification…';
        HTMLFormElement.prototype.submit.call(form);
      } catch (error) {
        status.textContent = error instanceof Error ? error.message : 'Upload failed. Select the file and try again.';
        form.dataset.directUploadBusy = 'false';
        if (button) button.disabled = false;
      }
    });
  });
})();
