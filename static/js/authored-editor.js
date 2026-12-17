(function () {
  const root = document.querySelector("[data-authored-editor]");
  if (!root) return;

  const textarea = root.querySelector("textarea[data-markdown-source]");
  const preview = root.querySelector("[data-markdown-preview]");
  const status = root.querySelector("[data-save-status]");
  const autosaveUrl = root.dataset.autosaveUrl;
  const csrf = document.querySelector('input[name="csrfmiddlewaretoken"]')?.value;

  function renderPreview() {
    if (!window.marked || !preview || !textarea) return;
    preview.innerHTML = marked.parse(textarea.value, { gfm: true, breaks: false });
  }

  let timer = null;
  function setStatus(text) {
    if (status) status.textContent = text;
  }

  function autosave() {
    if (!autosaveUrl || !csrf) return;
    setStatus("Saving…");
    fetch(autosaveUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "save",
        "X-CSRFToken": csrf,
      },
      body: JSON.stringify({ body: textarea.value }),
    })
      .then((r) => r.json())
      .then((data) => {
        if (data.ok) setStatus("Saved");
        else setStatus("Save failed");
      })
      .catch(() => setStatus("Save failed"));
  }

  function scheduleSave() {
    setStatus("Unsaved changes");
    clearTimeout(timer);
    timer = setTimeout(autosave, 800);
  }

  textarea.addEventListener("input", () => {
    renderPreview();
    scheduleSave();
  });

  root.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "s") {
      event.preventDefault();
      clearTimeout(timer);
      autosave();
    }
  });

  renderPreview();
})();