(() => {
  const input = document.querySelector("[data-posting-input]");
  if (!input) return;

  const preview = document.querySelector("[data-posting-preview]");
  const pasteField = document.querySelector("[data-posting-paste-html]");
  const panel = document.querySelector("[data-posting-panel]");

  const updatePreview = () => {
    if (!preview || !panel) return;
    const text = input.value.trim();
    panel.hidden = !text;
    if (!text) {
      preview.innerHTML = "";
      return;
    }
    preview.textContent = text;
  };

  input.addEventListener("input", updatePreview);
  input.addEventListener("paste", (event) => {
    const html = event.clipboardData?.getData("text/html") || "";
    const plain = event.clipboardData?.getData("text/plain") || "";
    if (html && pasteField) {
      pasteField.value = html;
    }
    if (!html && plain) {
      window.requestAnimationFrame(updatePreview);
    }
  });

  updatePreview();
})();