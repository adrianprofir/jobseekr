(function () {
  const root = document.querySelector("[data-authored-diff]");
  if (!root || !window.Diff) return;

  const leftCol = root.querySelector("[data-diff-left]");
  const rightCol = root.querySelector("[data-diff-right]");
  const leftText = JSON.parse(document.getElementById("diff-left-text").textContent);
  const rightText = JSON.parse(document.getElementById("diff-right-text").textContent);
  if (!leftCol || !rightCol) return;

  function escapeHtml(s) {
    return s
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function renderCell(text, wordParts) {
    const row = document.createElement("div");
    row.className = "diff-line";
    if (!text && !wordParts) return row;
    if (wordParts) {
      wordParts.forEach((part) => {
        const span = document.createElement("span");
        if (part.added) span.className = "diff-word-added";
        if (part.removed) span.className = "diff-word-removed";
        span.textContent = part.value;
        row.appendChild(span);
      });
      return row;
    }
    row.textContent = text;
    return row;
  }

  const parts = Diff.diffLines(leftText, rightText);
  const rows = [];
  let pending = [];

  function flushPending(addedLines) {
    const removed = pending;
    pending = [];
    const n = Math.max(removed.length, addedLines.length);
    for (let i = 0; i < n; i++) {
      const l = removed[i];
      const r = addedLines[i];
      if (l !== undefined && r !== undefined) {
        rows.push({ type: "pair", left: l, right: r });
      } else if (l !== undefined) {
        rows.push({ type: "left", left: l });
      } else if (r !== undefined) {
        rows.push({ type: "right", right: r });
      }
    }
  }

  parts.forEach((part) => {
    const lines = part.value.replace(/\n$/, "").split("\n");
    if (part.removed) {
      pending.push(...lines);
    } else if (part.added) {
      flushPending(lines);
    } else {
      flushPending([]);
      lines.forEach((line) => rows.push({ type: "same", left: line, right: line }));
    }
  });
  flushPending([]);

  rows.forEach((row) => {
    if (row.type === "pair") {
      const words = Diff.diffWords(row.left, row.right);
      const leftParts = words.filter((w) => !w.added);
      const rightParts = words.filter((w) => !w.removed);
      const lEl = renderCell(null, leftParts);
      lEl.classList.add("diff-removed");
      const rEl = renderCell(null, rightParts);
      rEl.classList.add("diff-added");
      leftCol.appendChild(lEl);
      rightCol.appendChild(rEl);
      return;
    }
    if (row.type === "left") {
      const lEl = renderCell(row.left);
      lEl.classList.add("diff-removed");
      leftCol.appendChild(lEl);
      rightCol.appendChild(renderCell(""));
      return;
    }
    if (row.type === "right") {
      leftCol.appendChild(renderCell(""));
      const rEl = renderCell(row.right);
      rEl.classList.add("diff-added");
      rightCol.appendChild(rEl);
      return;
    }
    leftCol.appendChild(renderCell(row.left));
    rightCol.appendChild(renderCell(row.right));
  });
})();