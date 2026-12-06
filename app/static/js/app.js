(() => {
  "use strict";

  const STORAGE_KEY = "documentAgent.sessionId";
  const STEPS = [
    ["understand", "Understand"], ["plan", "Plan"], ["execute", "Execute"],
    ["review", "Review"], ["route", "Route"], ["finalize", "Finalize"],
  ];
  const STATUS_LABELS = {
    idle: "Idle", working: "Working", draft_ready: "Draft ready", completed: "Document ready",
    error: "Error", rejected: "Not processed", understanding: "Understanding", planning: "Planning",
    executing: "Drafting", reviewing: "Reviewing", revising: "Revising",
  };
  const TASK_LABELS = { pending: "waiting", in_progress: "in progress", completed: "done", failed: "failed" };

  const $ = (id) => document.getElementById(id);
  const els = {
    messages: $("messages"), form: $("composer"), input: $("input"), send: $("send-btn"),
    finalize: $("finalize-btn"), newChat: $("new-chat"), banner: $("banner"),
    session: $("session-label"), badge: $("status-badge"), trace: $("trace"), revision: $("revision-note"),
    todos: $("todo-list"), sections: $("section-list"), reviewBox: $("review-box"),
    reviewList: $("review-list"), docCard: $("doc-card"),
  };

  let sessionId = null;
  let busy = false;
  let canFinalize = false;
  let bannerTimer = null;

  // ---- helpers ---------------------------------------------------------
  function make(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function showBanner(kind, text) {
    clearTimeout(bannerTimer);
    els.banner.className = "banner " + kind;
    els.banner.textContent = text;
    els.banner.hidden = false;
    if (kind === "success") bannerTimer = setTimeout(() => { els.banner.hidden = true; }, 6000);
  }
  function hideBanner() { els.banner.hidden = true; }

  function addMessage(role, text, extraClass) {
    const wrap = make("div", "msg " + role + (extraClass ? " " + extraClass : ""));
    wrap.appendChild(make("p", "", text));
    els.messages.appendChild(wrap);
    els.messages.scrollTop = els.messages.scrollHeight;
    return wrap;
  }

  // Before the first message the page shows only the welcome card + composer.
  // Once a conversation starts the welcome card is removed and the sidebar appears.
  function setStarted(value) {
    document.body.classList.toggle("started", !!value);
  }

  function dismissIntro() {
    const intro = els.messages.querySelector(".intro");
    if (intro) intro.remove();
  }

  function autosize() {
    els.input.style.height = "auto";
    els.input.style.height = Math.min(els.input.scrollHeight + 2, 200) + "px";
  }

  function setSession(id) {
    sessionId = id;
    els.session.textContent = id ? id.slice(0, 8) : "not started";
    try { id ? localStorage.setItem(STORAGE_KEY, id) : localStorage.removeItem(STORAGE_KEY); } catch (_) { /* storage unavailable */ }
  }

  function setBusy(value) {
    busy = value;
    els.input.disabled = value;
    els.send.disabled = value;
    els.newChat.disabled = value;
    els.finalize.disabled = value || !canFinalize;
    if (value) {
      els.badge.className = "badge working";
      els.badge.textContent = "Working";
    }
  }

  // ---- rendering ---------------------------------------------------------
  function renderStatus(status) {
    els.badge.className = "badge " + status;
    els.badge.textContent = STATUS_LABELS[status] || status;
  }

  function renderTrace(trace, status, revisions) {
    els.trace.replaceChildren();
    const visited = new Set(trace || []);
    STEPS.forEach(([key, label]) => {
      const li = make("li", "", label);
      if (visited.has(key)) li.className = "done";
      els.trace.appendChild(li);
    });
    if (status === "error" && trace && trace.length) {
      const last = els.trace.children[STEPS.findIndex(([k]) => k === trace[trace.length - 1])];
      if (last) last.className = "failed";
    }
    els.revision.hidden = !revisions;
    els.revision.textContent = revisions ? "Self-review triggered " + revisions + " revision pass" + (revisions > 1 ? "es." : ".") : "";
  }

  function renderTodos(todos) {
    els.todos.replaceChildren();
    if (!todos || !todos.length) {
      els.todos.appendChild(make("li", "muted empty", "Tasks appear here once the agent has planned your document."));
      return;
    }
    todos.forEach((t) => {
      const li = make("li", t.status);
      const head = make("div");
      head.appendChild(make("span", "todo-title", t.title));
      head.appendChild(make("span", "todo-status", TASK_LABELS[t.status] || t.status));
      li.appendChild(head);
      const note = t.status === "failed" ? t.error : t.result;
      if (note) li.appendChild(make("div", "todo-note", note));
      els.todos.appendChild(li);
    });
  }

  function renderSections(sections, issues) {
    els.sections.replaceChildren();
    if (!sections || !sections.length) {
      els.sections.appendChild(make("li", "muted empty", "No sections yet."));
    } else {
      sections.forEach((s) => els.sections.appendChild(make("li", "", s)));
    }
    els.reviewList.replaceChildren();
    const open = issues || [];
    open.forEach((i) => els.reviewList.appendChild(make("li", "", i)));
    els.reviewBox.hidden = open.length === 0;
  }

  function renderDocument(doc) {
    els.docCard.replaceChildren();
    if (!doc) {
      els.docCard.appendChild(make("p", "muted", "Finalize the draft to create a downloadable .docx."));
      return;
    }
    els.docCard.appendChild(make("div", "doc-name", doc.filename));
    els.docCard.appendChild(make("div", "muted", Math.max(1, Math.round(doc.size_bytes / 1024)) + " KB"));
    const link = make("a", "download", "Download Word document");
    link.href = doc.download_url;
    link.addEventListener("click", async (event) => {
      event.preventDefault();
      try {
        const res = await fetch(doc.download_url, { headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res));
        const url = URL.createObjectURL(await res.blob());
        const download = document.createElement("a");
        download.href = url;
        download.download = doc.filename;
        download.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (err) {
        showBanner("error", err.message || "Could not download the document.");
      }
    });
    els.docCard.appendChild(link);
  }

  function renderState(data) {
    setSession(data.session_id);
    canFinalize = !!data.can_finalize;
    renderStatus(data.status);
    renderTrace(data.trace, data.status, data.revision_count);
    renderTodos(data.todos);
    renderSections(data.sections, data.review_issues);
    renderDocument(data.document);
  }

  function resetUi() {
    els.messages.replaceChildren();
    els.messages.appendChild(introNode.cloneNode(true));
    canFinalize = false;
    setStarted(false);
    renderStatus("idle");
    renderTrace([], "idle", 0);
    renderTodos([]);
    renderSections([], []);
    renderDocument(null);
    hideBanner();
    els.finalize.disabled = true;
    els.input.value = "";
    autosize();
  }

  // ---- API -------------------------------------------------------------
  function authHeaders() {
    const token = $("api-token").value.trim();
    if (!token) throw new Error("Enter your API access token.");
    return { Authorization: "Bearer " + token };
  }

  async function apiError(res) {
    const data = await res.json().catch(() => null);
    if (Array.isArray(data?.detail)) return "The request was not valid. Check your message and try again.";
    return data?.detail || "The server returned an error (" + res.status + ").";
  }

  async function callAgent(request, action) {
    const res = await fetch("/agent", {
      method: "POST",
      headers: { ...authHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({ request, session_id: sessionId, action }),
    });
    if (!res.ok) throw new Error(await apiError(res));
    return res.json();
  }

  async function run(request, action) {
    if (busy) return;
    hideBanner();
    setBusy(true);
    if (action === "chat") {
      dismissIntro();
      setStarted(true);
      addMessage("user", request);
    }
    const pending = addMessage("assistant", action === "finalize"
      ? "Building your Word document..."
      : "Planning, drafting and reviewing. This can take up to a minute.", "pending");
    pending.firstChild.prepend(make("span", "spinner"));
    try {
      const data = await callAgent(request, action);
      pending.remove();
      if (data.response) addMessage("assistant", data.response);
      renderState(data);
      if (data.status === "error") showBanner("error", "The agent hit a problem. Your draft was kept - you can retry.");
      else if (data.status === "rejected") showBanner("error", "That message was not processed.");
      else if (data.status === "completed" && data.document) showBanner("success", "Word document ready to download.");
    } catch (err) {
      pending.remove();
      showBanner("error", err.message || "Network error. Is the server running?");
      renderStatus("error");
      if (action === "chat") { els.input.value = request; autosize(); }
    } finally {
      setBusy(false);
      if (!els.input.disabled) els.input.focus();
    }
  }

  async function restoreSession() {
    let saved = null;
    try { saved = localStorage.getItem(STORAGE_KEY); } catch (_) { /* ignore */ }
    if (!saved) return;
    try {
      const res = await fetch("/agent/session/" + encodeURIComponent(saved));
      if (!res.ok) { setSession(null); return; }
      const data = await res.json();
      els.messages.replaceChildren();
      if (data.messages.length) {
        setStarted(true);
        data.messages.forEach((m) => addMessage(m.role, m.content));
      } else {
        els.messages.appendChild(introNode.cloneNode(true));
      }
      renderState(data);
      els.finalize.disabled = !canFinalize;
    } catch (_) { /* leave the fresh UI in place */ }
  }

  // ---- events ----------------------------------------------------------
  const introNode = els.messages.firstElementChild.cloneNode(true);

  els.form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = els.input.value.trim();
    if (!text) return;
    els.input.value = "";
    autosize();
    run(text, "chat");
  });

  els.input.addEventListener("input", autosize);

  els.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      els.form.requestSubmit();
    }
  });

  els.finalize.addEventListener("click", () => run("", "finalize"));

  els.newChat.addEventListener("click", () => {
    setSession(null);
    resetUi();
    els.input.focus();
  });

  els.messages.addEventListener("click", (event) => {
    const starter = event.target.closest(".starter");
    if (starter) {
      els.input.value = starter.dataset.prompt || "";
      autosize();
      els.input.focus();
    }
  });

  // ---- init ------------------------------------------------------------
  renderTrace([], "idle", 0);
  renderStatus("idle");
  restoreSession();
})();