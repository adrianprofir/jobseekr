/* The Files section of an application: drop or choose files, say what they are, upload
   them with progress, and attach or remove documents, all without leaving the page. */
(() => {
  const root = document.querySelector("[data-files]");
  if (!root) return;

  const find = (name) => root.querySelector(`[data-files-${name}]`);
  const list = find("list");
  const picker = find("picker");
  const count = find("count");
  const status = find("status");
  const history = document.querySelector("[data-history]");
  const csrf = root.querySelector('input[name="csrfmiddlewaretoken"]')?.value;

  const UNREACHABLE = "Could not reach the server. Check your connection and try again.";
  const UNEXPECTED = "Something went wrong. Reload the page, log in if asked, and try again.";

  /* Feedback ------------------------------------------------------------- */

  function say(message, { error = false, undo = null } = {}) {
    status.replaceChildren();
    status.classList.toggle("is-error", error);
    if (!message) return;
    status.append(Object.assign(document.createElement("span"), { textContent: message }));
    if (undo) {
      const button = Object.assign(document.createElement("button"), {
        type: "button",
        className: "link-button",
        textContent: "Undo",
      });
      button.addEventListener("click", () => {
        button.disabled = true;
        undo();
      });
      status.append(" ", button);
    }
  }

  /* The control that was used is gone by now, so carry keyboard focus to the outcome. */
  function goToStatus() {
    status.focus({ preventScroll: true });
    status.scrollIntoView({ block: "nearest" });
  }

  function show(data) {
    const pickerOpen = picker.querySelector("details")?.open;
    list.innerHTML = data.html.list;
    picker.innerHTML = data.html.picker;
    if (history) history.innerHTML = data.html.history;
    count.textContent = data.count;
    const details = picker.querySelector("details");
    if (details && pickerOpen) details.open = true;
  }

  /* Resolves to the server's answer. `retry` marks a failure that is not about the file.
     XMLHttpRequest, because fetch cannot report upload progress. */
  function post(url, body, { onProgress, onStart } = {}) {
    return new Promise((resolve) => {
      const request = new XMLHttpRequest();
      request.open("POST", url);
      request.setRequestHeader("X-Requested-With", "fetch");
      request.setRequestHeader("X-CSRFToken", csrf);
      if (onProgress) {
        request.upload.addEventListener("progress", (event) => {
          if (event.lengthComputable) onProgress(event.loaded / event.total);
        });
      }
      request.addEventListener("load", () => {
        try {
          const data = JSON.parse(request.responseText);
          resolve(data);
        } catch {
          // Not our JSON: a login page, a server error, or a proxy's own size limit.
          if (request.status === 413) resolve({ ok: false, error: "The server refused the file: too large." });
          else resolve({ ok: false, error: UNEXPECTED, retry: true });
        }
      });
      request.addEventListener("error", () => resolve({ ok: false, error: UNREACHABLE, retry: true }));
      request.addEventListener("abort", () => resolve({ ok: false, error: "", retry: true, cancelled: true }));
      onStart?.(request);
      request.send(body);
    });
  }

  /* Attach, remove, use as sent ------------------------------------------ */

  async function act(url, body) {
    say("");
    const data = await post(url, body);
    if (!data.ok) {
      say(data.error, { error: true });
      return false;
    }
    show(data);
    const undo = data.removed && (() => {
      const again = new FormData();
      again.append("document", data.removed);
      return act(root.dataset.attachUrl, again);
    });
    say(data.message, { undo });
    goToStatus();
    return true;
  }

  root.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!form.matches("[data-files-action]")) return;
    event.preventDefault();
    const button = form.querySelector("button");
    if (button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("aria-busy", "true");
    if (!(await act(form.action, new FormData(form)))) button.removeAttribute("aria-busy");
  });

  /* Choosing and uploading new files ------------------------------------- */

  const upload = find("upload");
  if (!upload) return;

  const input = upload.querySelector('input[type="file"]');
  const kinds = upload.querySelector('select[name="kind"]');
  const drop = find("drop");
  const queueList = find("queue");
  const queueActions = find("queue-actions");
  const send = find("send");
  const clear = find("clear");
  const maxMb = Number(root.dataset.maxMb);
  const extensions = input.accept.split(",");
  let queue = [];
  let sending = false;
  let current = null;

  // What file names usually say, in English and Danish. Only a first guess: the kind is
  // shown next to each file before it is uploaded. The first match wins.
  const KIND_HINTS = [
    ["transcript", /transcript|grades|karakter/],
    ["reference", /reference|recommendation|anbefaling|udtalelse/],
    ["diploma", /diploma|certificat|certifikat|degree|bachelor|master|bevis/],
    ["portfolio", /portfolio|portef/],
    ["cover_letter", /letter|ansøgning|ansoegning|motivation/],
    ["cv", /(^| )(cv|resume|résumé|curriculum)( |$)/],
  ];

  function guessKind(name) {
    const words = name.normalize("NFC").toLowerCase().replace(/[^\p{L}]+/gu, " ");
    return KIND_HINTS.find(([, pattern]) => pattern.test(words))?.[0] ?? "other";
  }

  function readableSize(bytes) {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  }

  function problemWith(file) {
    const extension = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    if (!extensions.includes(extension)) return "Upload a PDF, DOCX, JPG or PNG file.";
    if (file.size > maxMb * 1024 * 1024) return `The file is larger than ${maxMb} MB.`;
    if (!file.size) return "The file is empty.";
    return "";
  }

  function element(tag, properties = {}, children = []) {
    const node = Object.assign(document.createElement(tag), properties);
    node.append(...children);
    return node;
  }

  function queueItem(file) {
    const problem = problemWith(file);
    const item = { file, sendable: !problem };
    const dismiss = element("button", { type: "button", className: "link-button", textContent: "Skip" });
    dismiss.setAttribute("aria-label", `Skip ${file.name}`);
    dismiss.addEventListener("click", () => {
      queue = queue.filter((other) => other !== item);
      item.row.remove();
      refreshQueue();
      input.focus();
    });
    item.dismiss = dismiss;
    item.note = element("small", { className: "error", textContent: problem });
    item.progress = element("progress", { max: 1, value: 0, hidden: true });
    item.progress.setAttribute("aria-label", `Uploading ${file.name}`);
    const head = element("div", { className: "file-queue-head" }, [
      element("span", {}, [file.name, " ", element("small", { className: "muted", textContent: readableSize(file.size) })]),
      dismiss,
    ]);
    item.row = element("li", {}, [head]);
    if (item.sendable) {
      item.fields = element("div", { className: "file-queue-fields" });
      item.kind = kinds.cloneNode(true);
      item.kind.removeAttribute("id");
      item.kind.value = guessKind(file.name);
      item.name = element("input", {
        type: "text",
        maxLength: 200,
        value: file.name.slice(0, file.name.lastIndexOf(".")).slice(0, 200),
      });
      item.fields.append(
        element("label", {}, ["Kind", item.kind]),
        element("label", {}, ["Name", item.name]),
      );
      item.row.append(item.fields);
    }
    item.row.append(item.progress, item.note);
    return item;
  }

  function refreshQueue() {
    const ready = queue.filter((item) => item.sendable).length;
    queueList.hidden = !queue.length;
    queueActions.hidden = !queue.length;
    send.hidden = !ready;
    send.textContent = ready === 1 ? "Upload file" : `Upload ${ready} files`;
    clear.textContent = ready ? "Cancel" : "Dismiss";
  }

  function add(files) {
    if (sending || !files.length) return;
    say("");
    const items = [...files].map(queueItem);
    queue.push(...items);
    queueList.append(...items.map((item) => item.row));
    refreshQueue();
  }

  function setSending(on) {
    sending = on;
    send.setAttribute("aria-busy", String(on));
    send.disabled = on;
    if (on) {
      send.textContent = "Uploading";
      clear.textContent = "Cancel";
    }
    input.disabled = on;
    drop.classList.toggle("is-busy", on);
    queue.forEach((item) => {
      item.dismiss.hidden = on;
      if (item.sendable) item.kind.disabled = item.name.disabled = on;
    });
  }

  async function sendQueue() {
    if (sending) return;
    const items = queue.filter((item) => item.sendable);
    if (!items.length) return;
    setSending(true);
    say("");
    const attached = [];
    const notes = [];
    let cancelled = false;
    for (const item of items) {
      item.note.textContent = "";
      item.progress.value = 0;
      item.progress.hidden = false;
      item.row.scrollIntoView({ block: "nearest" });
      const body = new FormData();
      body.append("files", item.file);
      body.append("kind", item.kind.value);
      body.append("label", item.name.value);
      const data = await post(upload.action, body, {
        onStart: (request) => (current = request),
        onProgress: (done) => {
          // Once everything is sent the server is still checking the file.
          if (done < 1) item.progress.value = done;
          else item.progress.removeAttribute("value");
        },
      });
      current = null;
      item.progress.hidden = true;
      if (data.ok) {
        show(data);
        // A file that was in the library already gets its own sentence.
        (data.reused ? notes : attached).push(data.message);
        queue = queue.filter((other) => other !== item);
        item.row.remove();
      } else {
        item.note.textContent = data.error;
        if (!data.retry) {
          // The file itself is the problem, so sending it again would not help.
          item.sendable = false;
          item.fields.remove();
        }
        if (data.cancelled) {
          cancelled = true;
          break;
        }
      }
    }
    setSending(false);
    refreshQueue();
    const failed = items.length - attached.length - notes.length;
    if (attached.length > 1) attached.splice(0, attached.length, `Attached ${attached.length} files.`);
    const done = [...attached, ...notes].join(" ");
    if (cancelled) say(done ? `${done} The rest was cancelled.` : "Upload cancelled.");
    else if (!failed) say(done);
    else if (!done) say(failed === 1 ? "The file was not uploaded." : `${failed} files were not uploaded.`, { error: true });
    else say(`${done} ${failed} not uploaded, see below.`, { error: true });
    goToStatus();
  }

  // A file that is gone or unreadable when chosen again would otherwise not fire "change".
  input.addEventListener("change", () => {
    add(input.files);
    input.value = "";
  });
  send.addEventListener("click", sendQueue);
  clear.addEventListener("click", () => {
    if (sending) {
      current?.abort();
      return;
    }
    queue = [];
    queueList.replaceChildren();
    refreshQueue();
    input.focus();
  });
  upload.addEventListener("submit", (event) => {
    event.preventDefault();
    sendQueue();
  });

  // The whole section takes a drop, and a near miss never makes the browser open the file.
  const hasFiles = (event) => event.dataTransfer?.types.includes("Files");
  window.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    const over = root.contains(event.target) && !sending;
    event.dataTransfer.dropEffect = over ? "copy" : "none";
    root.classList.toggle("is-dragging", over);
  });
  window.addEventListener("dragleave", (event) => {
    if (!event.relatedTarget) root.classList.remove("is-dragging");
  });
  window.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    root.classList.remove("is-dragging");
    if (root.contains(event.target)) add(event.dataTransfer.files);
  });

  window.addEventListener("beforeunload", (event) => {
    if (queue.some((item) => item.sendable)) event.preventDefault();
  });

  find("plain").hidden = true;
  if (!window.matchMedia("(pointer: coarse)").matches) {
    find("hint").hidden = false;
    find("choose").textContent = "choose files";
  }
  upload.classList.add("is-enhanced");
})();
