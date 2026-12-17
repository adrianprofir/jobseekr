(function () {
  const root = document.querySelector("[data-authored-editor]");
  if (!root) return;

  const textarea = root.querySelector("textarea[data-markdown-source]");
  const nameInput = root.querySelector('input[name="name"]');
  const preview = root.querySelector("[data-markdown-preview]");
  const status = root.querySelector("[data-save-status]");
  const autosaveUrl = root.dataset.autosaveUrl;
  const csrf = document.querySelector('input[name="csrfmiddlewaretoken"]')?.value;
  let revision = root.dataset.revision || "";
  let saveChain = Promise.resolve();
  let editorDirty = false;

  function renderPreview() {
    if (!window.marked || !preview || !textarea) return;
    const raw = marked.parse(textarea.value, { gfm: true, breaks: false });
    if (window.DOMPurify) {
      preview.innerHTML = DOMPurify.sanitize(raw, {
        USE_PROFILES: { html: true },
        FORBID_TAGS: ["style"],
      });
    } else {
      preview.textContent = "Preview unavailable.";
    }
  }

  function setStatus(text) {
    if (status) status.textContent = text;
  }

  function autosave() {
    if (!autosaveUrl || !csrf || !editorDirty) return Promise.resolve();
    const payload = { body: String(textarea.value) };
    if (nameInput) payload.name = nameInput.value;
    if (revision) payload.revision = revision;
    setStatus("Saving…");
    const request = fetch(autosaveUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "save",
        "X-CSRFToken": csrf,
      },
      body: JSON.stringify(payload),
    })
      .then((r) => r.json())
      .then((data) => {
        if (data.ok) {
          if (data.revision) revision = data.revision;
          setStatus("Saved");
        } else if (data.error === "stale") {
          setStatus("Save conflict — reload the page");
        } else {
          setStatus("Save failed");
        }
        return data;
      })
      .catch(() => {
        setStatus("Save failed");
        return { ok: false };
      });
    saveChain = saveChain.then(() => request);
    return saveChain;
  }

  let timer = null;
  function scheduleSave() {
    setStatus("Unsaved changes");
    clearTimeout(timer);
    timer = setTimeout(() => autosave(), 800);
  }

  function flushSave() {
    clearTimeout(timer);
    return autosave();
  }

  textarea.addEventListener("input", () => {
    editorDirty = true;
    renderPreview();
    scheduleSave();
  });
  if (nameInput) {
    nameInput.addEventListener("input", () => {
      editorDirty = true;
      scheduleSave();
    });
  }

  root.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "s") {
      event.preventDefault();
      editorDirty = true;
      flushSave();
    }
  });

  root.closest("form")?.addEventListener("submit", (event) => {
    const form = event.target;
    if (form.dataset.saveFlushed === "1") {
      delete form.dataset.saveFlushed;
      return;
    }
    editorDirty = true;
    event.preventDefault();
    flushSave().then(() => {
      form.dataset.saveFlushed = "1";
      form.requestSubmit();
    });
  });

  document.querySelectorAll("[data-authored-await-save]").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      const href = link.getAttribute("href");
      editorDirty = true;
      flushSave().then(() => {
        window.location.href = href;
      });
    });
  });

  renderPreview();
})();