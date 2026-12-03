const state = {
  subjects: [],
  activeSubject: null,
  bundles: [],
  activeBundle: null,
  activeSetIdx: 0,
  genView: "paper",
  genMode: "SEE",
  genSets: 1,
  vaultFilter: "all",
  builderSlots: [],
  builderCatFilter: "all",
  builderModFilter: "all",
  evalMode: "descriptive",
  capturedBookletPages: [],
  cameraStream: null,
  autoFlipTimer: null,
  prevFrameData: null,
  motionSeen: false,
  stillTicks: 0,
  evaluatingBusy: false,
  padContext: null,
  // Sidebar pad state
  sidebarPadTool: "pen",
  sidebarPadUndoStack: [],
  sidebarPadDrawing: false,
  sidebarPadLastX: 0,
  sidebarPadLastY: 0,
  // Selected question for sidebar pad attachment
  selectedQuestion: null,  // { q: QuestionItem, source: "vault"|"builder"|"bundle", slotObj }
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function toast(msg) {
  const box = $("#toast-box");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

function escapeHtml(str = "") {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function api(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `HTTP ${res.status}`);
  }
  return res.json();
}

// ---------------- Navigation & Modals ----------------
$$(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$(".nav-item").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const target = btn.dataset.tab;
    $$(".tab-panel").forEach((p) => p.classList.remove("active"));
    $(`#tab-${target}`).classList.add("active");
  });
});

function openModal(id) {
  $(`#${id}`).classList.add("open");
}
function closeModal(id) {
  $(`#${id}`).classList.remove("open");
}
$$("[data-close]").forEach((btn) => {
  btn.addEventListener("click", () => closeModal(btn.dataset.close));
});

// ---------------- Initialization & Context Selectors ----------------
async function init() {
  try {
    const health = await api("/api/health");
    $("#engine-status-text").textContent = health.engine_label;
  } catch {
    $("#engine-status-text").textContent = "Offline";
  }
  await loadSubjects();
  setupGeneratorControls();
  setupBuilderControls();
  setupEvaluatorControls();
  setupDiagramPad();
  setupVaultUpload();
}

function setupVaultUpload() {
  const inp = document.getElementById("vault-notes-upload-input");
  if (!inp) return;
  inp.addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    if (!state.activeSubject) { toast("Select a subject first.", "warn"); return; }
    const modNo = document.getElementById("vault-notes-upload-mod").value;
    const fd = new FormData();
    fd.append("module_no", modNo);
    fd.append("file", file);
    toast(`Indexing Module ${modNo} notes — please wait…`);
    try {
      await api(`/api/subjects/${state.activeSubject.id}/upload-module`, { method: "POST", body: fd });
      toast(`✅ Module ${modNo} notes indexed!`, "success");
      await selectActiveSubject(state.activeSubject.id);
    } catch (err) {
      toast(`Upload failed: ${err.message}`, "error");
    }
    inp.value = "";
  });
}

async function loadSubjects(preferId = null) {
  const year = $("#select-year").value;
  const sem = $("#select-sem").value;
  const data = await api(`/api/subjects?year=${year}&semester=${sem}`);
  state.subjects = data.subjects;

  const sel = $("#select-subject");
  sel.innerHTML = "";
  if (!state.subjects.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "No subjects in this sem — Click + Add Subject";
    sel.appendChild(opt);
    state.activeSubject = null;
    renderAllSubjectViews();
    return;
  }

  state.subjects.forEach((s) => {
    const opt = document.createElement("option");
    opt.value = s.id;
    opt.textContent = `${s.code} — ${s.name}`;
    sel.appendChild(opt);
  });

  const targetId = preferId && state.subjects.some((s) => s.id === preferId) ? preferId : state.subjects[0].id;
  sel.value = targetId;
  await selectActiveSubject(targetId);
}

async function selectActiveSubject(subjectId) {
  if (!subjectId) return;
  state.activeSubject = await api(`/api/subjects/${subjectId}`);
  const bData = await api(`/api/bundles?subject_id=${subjectId}`);
  state.bundles = bData.bundles || [];
  state.activeBundle = state.bundles[0] || null;
  state.activeSetIdx = 0;
  renderAllSubjectViews();
}

$("#select-year").addEventListener("change", () => loadSubjects());
$("#select-sem").addEventListener("change", () => loadSubjects());
$("#select-subject").addEventListener("change", (e) => selectActiveSubject(e.target.value));

function renderAllSubjectViews() {
  const s = state.activeSubject;
  const badges = $("#topbar-subject-badges");
  if (!s) {
    badges.innerHTML = `<span class="badge badge-slate">Select or add a subject</span>`;
    return;
  }
  badges.innerHTML = `
    <span class="badge badge-indigo">${escapeHtml(s.code)}</span>
    <span class="badge badge-slate">${s.modules.length} Modules</span>
    <span class="badge badge-amber">${s.pyqs.length} PYQs</span>
    <span class="badge badge-emerald">${s.questions.length} Questions</span>
  `;
  renderVault();
  renderGeneratorSidebar();
  renderGeneratedBundle();
  prepareBuilderDefaults();
  renderEvaluatorSubjectContext();
}

// ---------------- TAB 1: VAULT & PYQS ----------------
function renderVault() {
  const s = state.activeSubject;
  if (!s) return;
  $("#vault-subject-title").textContent = `${s.code} — ${s.name}`;
  $("#vault-subject-sub").textContent = `Year ${s.year} · Semester ${s.semester} · ${s.scheme} · ${s.questions.length} indexed questions`;
  $("#vault-mod-count").textContent = `${s.modules.length} Modules`;
  $("#vault-pyq-count").textContent = `${s.pyqs.length} Papers`;

  // Modules — no upload button per module, just display info
  const modList = $("#vault-modules-list");
  modList.innerHTML = "";
  s.modules.forEach((m) => {
    const row = document.createElement("div");
    row.className = "module-row";
    const topicsHtml = (m.key_topics || []).slice(0, 6).map((t) => `<span class="topic-tag">${escapeHtml(t)}</span>`).join("");
    const hasNotes = Boolean(m.filename) || m.char_count > 0 || (m.key_topics && m.key_topics.length > 0);
    const summaryText =
      m.summary && !m.summary.startsWith("Upload notes")
        ? m.summary
        : (m.filename ? `Notes indexed (${m.filename})` : "Syllabus topics & notes indexed.");
    row.innerHTML = `
      <div class="module-row-top">
        <div>
          <strong>Module ${m.module_no}:</strong> ${escapeHtml(m.title)}
          <div class="muted small">${hasNotes ? escapeHtml(summaryText) : "Pending notes upload above."}</div>
        </div>
        <span class="badge ${hasNotes ? "badge-emerald" : "badge-slate"}">${hasNotes ? "Notes Indexed" : "Pending"}</span>
      </div>
      ${topicsHtml ? `<div class="topic-tags">${topicsHtml}</div>` : ""}
    `;
    modList.appendChild(row);
  });

  // Hotspots
  const hsList = $("#vault-hotspots-list");
  hsList.innerHTML = "";
  if (!s.hotspots.length) {
    hsList.innerHTML = `<div class="empty-mini">Upload PYQ papers to compute topic importance weights.</div>`;
  } else {
    const maxFreq = Math.max(...s.hotspots.map((h) => h.frequency), 1);
    s.hotspots.slice(0, 7).forEach((h) => {
      const pct = Math.round((h.frequency / maxFreq) * 100);
      const item = document.createElement("div");
      item.className = "hotspot-item";
      item.innerHTML = `
        <div class="hotspot-top">
          <span>${escapeHtml(h.topic)}</span>
          <span class="badge badge-amber">${h.frequency}x PYQ · Mod ${h.modules.join(",")}</span>
        </div>
        <div class="progress-bar"><div class="progress-fill" style="width:${pct}%"></div></div>
      `;
      hsList.appendChild(item);
    });
  }

  // PYQs
  const pyqList = $("#vault-pyqs-list");
  pyqList.innerHTML = "";
  if (!s.pyqs.length) {
    pyqList.innerHTML = `<div class="empty-mini">No PYQ papers uploaded yet.</div>`;
  } else {
    s.pyqs.forEach((p) => {
      const div = document.createElement("div");
      div.className = "module-row";
      div.innerHTML = `
        <div class="module-row-top">
          <div>
            <strong>${escapeHtml(p.session)}</strong> <span class="muted small">(${escapeHtml(p.filename)})</span>
            <div class="muted small">${p.extracted_questions} questions parsed</div>
          </div>
          <span class="badge badge-emerald">Indexed</span>
        </div>
      `;
      pyqList.appendChild(div);
    });
  }

  renderVaultBank();
}

function renderVaultBank() {
  const s = state.activeSubject;
  if (!s) return;
  const container = $("#vault-question-bank");
  container.innerHTML = "";
  let list = s.questions;
  if (state.vaultFilter === "descriptive") list = list.filter((q) => !q.is_mcq);
  if (state.vaultFilter === "omr") list = list.filter((q) => q.is_mcq);
  if (state.vaultFilter === "diagram") list = list.filter((q) => q.has_diagram || q.diagram_data_url);

  if (!list.length) {
    container.innerHTML = `<div class="empty-mini">No questions match this filter.</div>`;
    return;
  }

  list.slice(0, 36).forEach((q) => {
    const card = document.createElement("div");
    card.className = "q-card";
    const optsHtml = q.is_mcq && q.options.length
      ? `<div class="small muted">${q.options.map((o, i) => `<div>${String.fromCharCode(65 + i)}) ${escapeHtml(o)}</div>`).join("")}</div>`
      : "";
    const diagHtml = q.diagram_data_url ? `<img class="q-card-diagram" src="${q.diagram_data_url}" alt="Diagram" />` : "";
    card.innerHTML = `
      <div>
        <div class="q-card-badges mb-sm">
          <span class="badge badge-indigo">Mod ${q.module_no}</span>
          <span class="badge badge-slate">${q.marks}M · ${q.bloom_level} · ${q.co}</span>
          ${q.is_pyq_hot ? `<span class="badge badge-amber">PYQ Hot</span>` : ""}
          ${q.is_mcq ? `<span class="badge badge-emerald">OMR MCQ</span>` : ""}
        </div>
        <div class="q-card-text">${escapeHtml(q.text)}</div>
        ${optsHtml}
        ${diagHtml}
      </div>
      <div class="module-row-top mt-sm">
        <span class="muted small">Used: ${q.usage_count}x · Drag Diagram Pad here to draw</span>
      </div>
    `;
    card.addEventListener("dragover", (e) => {
      if (isPadDrag(e)) { e.preventDefault(); card.classList.add("pad-drop-hover"); }
    });
    card.addEventListener("dragleave", () => card.classList.remove("pad-drop-hover"));
    card.addEventListener("drop", (e) => {
      if (isPadDrag(e)) {
        e.preventDefault();
        card.classList.remove("pad-drop-hover");
        selectQuestionForPad(q, "vault", null);
      }
    });
    container.appendChild(card);
  });
}

$$("#vault-bank-filter .pill").forEach((p) => {
  p.addEventListener("click", () => {
    $$("#vault-bank-filter .pill").forEach((x) => x.classList.remove("active"));
    p.classList.add("active");
    state.vaultFilter = p.dataset.filter;
    renderVaultBank();
  });
});

// Add Subject / Upload PYQ / Add Question Modals
$("#btn-open-add-subject").addEventListener("click", () => {
  $("#new-subj-year").value = $("#select-year").value;
  $("#new-subj-sem").value = $("#select-sem").value;
  openModal("modal-add-subject");
});

$("#form-add-subject").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = {
    year: parseInt($("#new-subj-year").value, 10),
    semester: parseInt($("#new-subj-sem").value, 10),
    code: $("#new-subj-code").value,
    name: $("#new-subj-name").value,
    default_format: $("#new-subj-format").value,
  };
  const created = await api("/api/subjects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  closeModal("modal-add-subject");
  $("#select-year").value = String(created.year);
  $("#select-sem").value = String(created.semester);
  toast(`Added ${created.code} — ${created.name}!`);
  await loadSubjects(created.id);
});

$("#btn-open-upload-pyq").addEventListener("click", () => openModal("modal-upload-pyq"));
$("#form-upload-pyq").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.activeSubject) return;
  const file = $("#pyq-file-input").files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("session", $("#pyq-session-input").value);
  fd.append("file", file);
  const res = await api(`/api/subjects/${state.activeSubject.id}/upload-pyq`, { method: "POST", body: fd });
  closeModal("modal-upload-pyq");
  toast(`PYQ indexed: ${res.added_questions} new questions parsed!`);
  await selectActiveSubject(state.activeSubject.id);
});

$("#btn-open-add-question").addEventListener("click", () => openModal("modal-add-question"));
$("#cq-is-mcq").addEventListener("change", (e) => {
  $("#cq-mcq-fields").style.display = e.target.checked ? "block" : "none";
  if (e.target.checked) $("#cq-marks").value = "1";
});
$("#form-add-question").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.activeSubject) return;
  const isMcq = $("#cq-is-mcq").checked;
  const modNo = parseInt($("#cq-mod").value, 10);
  const bloom = $("#cq-bloom").value;
  const payload = {
    id: "",
    subject_id: state.activeSubject.id,
    module_no: modNo,
    text: $("#cq-text").value,
    marks: parseInt($("#cq-marks").value, 10),
    bloom_level: bloom,
    category: bloom === "L1" || bloom === "L2" ? "basic" : bloom === "L3" ? "numerical" : "hots",
    co: `CO${modNo}`,
    po_list: ["PO1", "PO2"],
    is_mcq: isMcq,
    options: isMcq ? [0, 1, 2, 3].map((i) => $(`#cq-opt-${i}`).value || `Option ${i + 1}`) : [],
    correct_option: isMcq ? parseInt($("#cq-correct").value, 10) : 0,
  };
  await api(`/api/subjects/${state.activeSubject.id}/questions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  closeModal("modal-add-question");
  toast("Custom question added to bank!");
  await selectActiveSubject(state.activeSubject.id);
});

// ---------------- TAB 2: AI PAPER GENERATOR & MULTI-SET ----------------
function applyModuleCoverageToCheckboxes() {
  const sel = $("#gen-module-coverage");
  if (!sel) return;
  const val = sel.value;
  const boxes = $$("#gen-modules-checks input[type='checkbox']");
  $$("#gen-modules-checks .mod-half-tag").forEach((t) => t.remove());
  if (val === "custom") return;
  const num = parseFloat(val);
  const fullCount = Math.floor(num);
  const hasHalf = num - fullCount >= 0.4;
  const totalMods = hasHalf ? fullCount + 1 : fullCount;
  boxes.forEach((cb) => {
    const mNo = parseInt(cb.value, 10);
    cb.checked = mNo <= totalMods;
    if (hasHalf && mNo === totalMods) {
      const tag = document.createElement("span");
      tag.className = "mod-half-tag";
      tag.textContent = "½";
      cb.parentElement.appendChild(tag);
    }
  });
}

function setupGeneratorControls() {
  $$("#gen-mode-group .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#gen-mode-group .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.genMode = btn.dataset.mode;
      if (state.genMode === "SEE") $("#gen-marks").value = "100";
      if (state.genMode === "CIE") $("#gen-marks").value = "40";
      if (state.genMode === "OMR") $("#gen-marks").value = "20";
    });
  });

  $$("#gen-sets-group .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#gen-sets-group .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.genSets = parseInt(btn.dataset.sets, 10);
    });
  });

  $$("#gen-view-tabs .pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#gen-view-tabs .pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.genView = btn.dataset.view;
      renderGeneratedBundle();
    });
  });

  $("#gen-module-coverage")?.addEventListener("change", applyModuleCoverageToCheckboxes);

  $("#btn-generate-paper").addEventListener("click", async () => {
    if (!state.activeSubject) return;
    const mods = $$("#gen-modules-checks input:checked").map((el) => parseInt(el.value, 10));
    if (!mods.length) {
      toast("Select at least 1 module!");
      return;
    }
    const covVal = $("#gen-module-coverage")?.value || "custom";
    const halfMods = [];
    if (covVal !== "custom") {
      const num = parseFloat(covVal);
      if (num - Math.floor(num) >= 0.4) {
        halfMods.push(Math.ceil(num));
      }
    }
    const payload = {
      subject_id: state.activeSubject.id,
      exam_mode: state.genMode,
      total_marks: parseInt($("#gen-marks").value, 10) || 100,
      selected_modules: mods,
      half_modules: halfMods,
      module_coverage: covVal === "custom" ? null : parseFloat(covVal),
      num_sets: state.genSets,
      exam_title:
        state.genMode === "SEE"
          ? `Semester ${state.activeSubject.semester} B.E./B.Tech. Degree Examination`
          : state.genMode === "OMR"
          ? `Semester ${state.activeSubject.semester} Objective OMR Assessment`
          : `Semester ${state.activeSubject.semester} Internal Assessment (CIE)`,
      session_label: $("#gen-session").value,
      prioritize_pyqs: $("#gen-prioritize-pyq").checked,
    };
    const bundle = await api("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.activeBundle = bundle;
    state.activeSetIdx = 0;
    toast(`Generated ${bundle.sets.length} shuffled set(s) (Gen #${bundle.generation_number})!`);
    await selectActiveSubject(state.activeSubject.id);
    state.activeBundle = bundle;
    renderGeneratedBundle();
  });

  $("#btn-print-paper").addEventListener("click", () => window.print());
}

function renderGeneratorSidebar() {
  const s = state.activeSubject;
  if (!s) return;
  $("#gen-cooldown-status").textContent = `Generation #${s.gen_counter + 1} · Non-Repeat Guard Active`;
  const checks = $("#gen-modules-checks");
  const prevChecked = new Set(
    $$("#gen-modules-checks input:checked").map((el) => parseInt(el.value, 10))
  );
  const hadBoxes = checks.children.length > 0;
  checks.innerHTML = "";
  s.modules.forEach((m) => {
    const lbl = document.createElement("label");
    lbl.className = "mod-chip";
    const isChecked = hadBoxes ? prevChecked.has(m.module_no) : true;
    lbl.innerHTML = `<input type="checkbox" value="${m.module_no}" ${isChecked ? "checked" : ""} /> M${m.module_no}`;
    lbl.querySelector("input").addEventListener("change", () => {
      if ($("#gen-module-coverage")) $("#gen-module-coverage").value = "custom";
      $$("#gen-modules-checks .mod-half-tag").forEach((t) => t.remove());
    });
    checks.appendChild(lbl);
  });
  applyModuleCoverageToCheckboxes();

  const hist = $("#gen-history-list");
  hist.innerHTML = "";
  if (!state.bundles.length) {
    hist.innerHTML = `<div class="muted small">No generated papers yet for ${escapeHtml(s.code)}.</div>`;
  } else {
    state.bundles.slice(0, 6).forEach((b) => {
      const div = document.createElement("div");
      div.className = "history-item";
      div.innerHTML = `<strong>Gen #${b.generation_number} · ${b.exam_mode} (${b.total_marks}M)</strong><div class="muted">${b.sets.length} Set(s) · ${escapeHtml(b.session_label)}</div>`;
      div.addEventListener("click", () => {
        state.activeBundle = b;
        state.activeSetIdx = 0;
        renderGeneratedBundle();
      });
      hist.appendChild(div);
    });
  }
}

function renderGeneratedBundle() {
  const bundle = state.activeBundle;
  const toolbar = $("#gen-stage-toolbar");
  const empty = $("#gen-empty-state");
  const out = $("#gen-paper-render");

  if (!bundle) {
    toolbar.style.display = "none";
    empty.style.display = "block";
    out.innerHTML = "";
    return;
  }

  toolbar.style.display = "flex";
  empty.style.display = "none";

  const setTabs = $("#gen-set-tabs");
  setTabs.innerHTML = "";
  bundle.sets.forEach((st, idx) => {
    const btn = document.createElement("button");
    btn.className = `set-tab ${idx === state.activeSetIdx ? "active" : ""}`;
    btn.textContent = `${st.set_label} (${st.set_code})`;
    btn.addEventListener("click", () => {
      state.activeSetIdx = idx;
      renderGeneratedBundle();
    });
    setTabs.appendChild(btn);
  });

  const activeSet = bundle.sets[state.activeSetIdx] || bundle.sets[0];

  if (state.genView === "audit") {
    const a = activeSet.audit;
    out.innerHTML = `
      <div class="card">
        <div class="card-head">
          <h2>VTU OBE Compliance Audit — ${escapeHtml(activeSet.set_label)}</h2>
          <span class="badge ${a.is_compliant ? "badge-emerald" : "badge-amber"}">Score: ${a.score}/100</span>
        </div>
        <div class="grid-two-col">
          <div>
            <p><strong>Marks Check:</strong> ${a.total_marks} / ${a.target_marks} Marks</p>
            <p><strong>LOTS (L1–L2) vs HOTS (L3–L6):</strong> ${a.lots_percent}% / ${a.hots_percent}%</p>
            <p><strong>PO Coverage:</strong> ${a.po_coverage.join(", ")}</p>
          </div>
          <div>
            <strong>CO Distribution:</strong>
            <div class="chip-row mt-sm">
              ${Object.entries(a.co_distribution).map(([k, v]) => `<span class="badge badge-indigo">${k}: ${v}M</span>`).join("")}
            </div>
            <strong class="mt-sm" style="display:block;">Module Balance:</strong>
            <div class="chip-row mt-sm">
              ${Object.entries(a.module_marks).map(([k, v]) => `<span class="badge badge-slate">${k}: ${v}M</span>`).join("")}
            </div>
          </div>
        </div>
        ${(a.warnings.length || a.coach_tips.length)
          ? `<div class="divider"></div><div class="coach-list">${[...a.warnings, ...a.coach_tips].map((w) => `<div class="coach-item warn">${escapeHtml(w)}</div>`).join("")}</div>`
          : `<div class="divider"></div><div class="coach-item">All VTU CO, PO, Module &amp; Bloom's rules satisfied.</div>`
        }
      </div>
    `;
    return;
  }

  if (state.genView === "key") {
    const isOmr = bundle.exam_mode === "OMR";
    out.innerHTML = `
      <div class="vtu-sheet">
        <div class="vtu-title-block">
          <h3>Scheme of Evaluation &amp; Model Answer Key (${escapeHtml(activeSet.set_label)} · ${escapeHtml(activeSet.set_code)})</h3>
          <div>${escapeHtml(bundle.subject_code)} — ${escapeHtml(bundle.subject_name)}</div>
        </div>
        ${isOmr ? `
          <div class="chip-row mb-sm" style="margin-bottom:14px;">
            ${Object.entries(activeSet.omr_answer_key).map(([qno, ans]) => `<span class="badge badge-emerald">${qno}: ${ans}</span>`).join("")}
          </div>
        ` : ""}
        <table class="vtu-table">
          <thead><tr><th>Q.No</th><th>Model Answer &amp; Step-Marking Rubric</th><th>M</th><th>CO</th></tr></thead>
          <tbody>
            ${activeSet.slots.map((sl) => {
              const q = sl.question;
              const steps = (q.rubric_steps || []).length
                ? `<ul>${q.rubric_steps.map((st) => `<li>${escapeHtml(st)}</li>`).join("")}</ul>`
                : "";
              const ans = q.is_mcq && q.options.length
                ? `<strong>Key: ${String.fromCharCode(65 + q.correct_option)}) ${escapeHtml(q.options[q.correct_option])}</strong>`
                : escapeHtml(q.model_answer || "Conceptually valid derivation/explanation.");
              return `<tr>
                <td class="vtu-col-num">${sl.question_no}${sl.part !== "mcq" ? `(${sl.part})` : ""}</td>
                <td><div>${ans}</div>${steps}</td>
                <td class="vtu-col-mlc">${q.marks}</td>
                <td class="vtu-col-mlc">${q.co}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>
    `;
    return;
  }

  // Official VTU Question Paper View
  const usnBoxes = Array.from({ length: 10 }, () => `<div class="usn-cell"></div>`).join("");
  const isOmr = bundle.exam_mode === "OMR";

  let rowsHtml = "";
  if (isOmr) {
    rowsHtml = activeSet.slots
      .map((sl) => {
        const q = sl.question;
        const opts = q.options
          .map((o, idx) => `<div style="margin-top:3px;"><strong>${String.fromCharCode(65 + idx)})</strong> ${escapeHtml(o)}</div>`)
          .join("");
        return `
          <tr>
            <td class="vtu-col-num">${sl.question_no}</td>
            <td>
              <div>${escapeHtml(q.text)}</div>
              <div style="display:grid; grid-template-columns:1fr 1fr; gap:4px 16px; margin-top:6px;">${opts}</div>
            </td>
            <td class="vtu-col-mlc">${q.marks}</td>
            <td class="vtu-col-mlc">${q.bloom_level}</td>
            <td class="vtu-col-mlc">${q.co}</td>
          </tr>
        `;
      })
      .join("");
  } else {
    let lastMod = null;
    let lastBranchOr = false;
    activeSet.slots.forEach((sl, idx) => {
      if (sl.module_no !== lastMod) {
        const modHeading = sl.module_label || `Module – ${sl.module_no}`;
        rowsHtml += `<tr class="vtu-module-row"><td colspan="5">${escapeHtml(modHeading)}</td></tr>`;
        lastMod = sl.module_no;
        lastBranchOr = false;
      } else if (sl.is_or_branch && !lastBranchOr) {
        rowsHtml += `<tr class="vtu-or-row"><td colspan="5">OR</td></tr>`;
        lastBranchOr = true;
      }
      const q = sl.question;
      const showQNo = idx === 0 || activeSet.slots[idx - 1].question_no !== sl.question_no ? sl.question_no : "";
      const diagImg = q.diagram_data_url ? `<img class="q-inline-diagram" src="${q.diagram_data_url}" alt="Question Diagram" />` : "";
      rowsHtml += `
        <tr class="vtu-q-row" data-slot-idx="${idx}">
          <td class="vtu-col-num">${showQNo} ${sl.part}.</td>
          <td>
            <div>${escapeHtml(q.text)}</div>
            ${diagImg}
          </td>
          <td class="vtu-col-mlc">${q.marks}</td>
          <td class="vtu-col-mlc">${q.bloom_level}</td>
          <td class="vtu-col-mlc">${q.co}</td>
        </tr>
      `;
    });
  }

  out.innerHTML = `
    <div class="vtu-sheet">
      <div class="vtu-header-top">
        <div class="badge badge-indigo">${escapeHtml(activeSet.set_label)} · ${escapeHtml(activeSet.set_code)}</div>
        <div class="vtu-usn-box">
          <span>USN</span>
          <div class="usn-cells">${usnBoxes}</div>
        </div>
      </div>
      <div class="vtu-title-block">
        <h2>${escapeHtml(bundle.exam_title)}, ${escapeHtml(bundle.session_label)}</h2>
        <h3>${escapeHtml(bundle.subject_code)} — ${escapeHtml(bundle.subject_name)}</h3>
      </div>
      <div class="vtu-meta-bar">
        <span>Time: ${escapeHtml(bundle.duration_label)}</span>
        <span>Max. Marks: ${bundle.total_marks}</span>
      </div>
      <div class="vtu-notes">
        <strong>Note:</strong> 1. ${isOmr ? "Shade the most appropriate option (A/B/C/D) on the OMR sheet." : "Answer any FIVE full questions, choosing ONE full question from each module."}
        &nbsp;&nbsp; 2. <em>M: Marks, L: Bloom's level, C: Course outcomes.</em>
      </div>
      <table class="vtu-table">
        <thead>
          <tr>
            <th class="vtu-col-num">Q.No</th>
            <th>Question</th>
            <th class="vtu-col-mlc">M</th>
            <th class="vtu-col-mlc">L</th>
            <th class="vtu-col-mlc">C</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
  `;

  $$(".vtu-q-row").forEach((row) => {
    row.addEventListener("dragover", (e) => {
      if (isPadDrag(e)) { e.preventDefault(); row.classList.add("pad-drop-hover"); }
    });
    row.addEventListener("dragleave", () => row.classList.remove("pad-drop-hover"));
    row.addEventListener("drop", (e) => {
      if (isPadDrag(e)) {
        e.preventDefault();
        row.classList.remove("pad-drop-hover");
        const idx = parseInt(row.dataset.slotIdx, 10);
        const slot = activeSet.slots[idx];
        if (slot) selectQuestionForPad(slot.question, "bundle", slot);
      }
    });
  });
}

// ---------------- TAB 3: MANUAL DRAG & DROP BUILDER ----------------
function setupBuilderControls() {
  $("#bld-mode").addEventListener("change", (e) => {
    if (e.target.value === "SEE") $("#bld-marks").value = "100";
    if (e.target.value === "CIE") $("#bld-marks").value = "40";
    if (e.target.value === "OMR") $("#bld-marks").value = "20";
  });

  $("#bld-mod-filter").addEventListener("change", (e) => {
    state.builderModFilter = e.target.value;
    renderBuilderSource();
  });

  $$("#bld-cat-filter .pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#bld-cat-filter .pill").forEach((x) => x.classList.remove("active"));
      btn.classList.add("active");
      state.builderCatFilter = btn.dataset.cat;
      renderBuilderSource();
    });
  });

  $("#btn-prepare-builder").addEventListener("click", prepareBuilderWorkspace);
  $("#btn-print-manual").addEventListener("click", () => window.print());
  $("#btn-toggle-write-panel").addEventListener("click", () => {
    const panel = $("#bld-write-panel");
    const open = panel.style.display === "none";
    panel.style.display = open ? "block" : "none";
    if (open) syncWriteSlotOptions();
  });
  $("#btn-close-write-panel").addEventListener("click", () => {
    $("#bld-write-panel").style.display = "none";
  });
  $("#btn-apply-written-q").addEventListener("click", applyWrittenQuestion);
}

function syncWriteSlotOptions() {
  const sel = $("#bld-write-target-slot");
  if (!sel) return;
  sel.innerHTML = `<option value="__new__">➕ Add as New Question Slot</option>`;
  state.builderSlots.forEach((sl, idx) => {
    sel.innerHTML += `<option value="${idx}">${sl.question_no}${sl.part !== "mcq" ? `(${sl.part})` : ""} · Mod ${sl.module_no} (${sl.question.marks}M)</option>`;
  });
}

async function applyWrittenQuestion() {
  const s = state.activeSubject;
  if (!s) return;
  const text = $("#bld-write-text").value.trim();
  if (!text) { toast("Please write your question text first."); return; }
  const targetVal = $("#bld-write-target-slot").value;
  const modNo = parseInt($("#bld-write-mod").value, 10) || 1;
  const marks = parseInt($("#bld-write-marks").value, 10) || 10;
  const bloom = $("#bld-write-bloom").value || "L2";
  const co = $("#bld-write-co").value || `CO${modNo}`;
  const saveToBank = $("#bld-write-save-bank").checked;

  let qObj = {
    id: `custom_${Date.now()}`,
    subject_id: s.id,
    module_no: modNo,
    text,
    marks,
    bloom_level: bloom,
    co,
    po_list: ["PO1", "PO2"],
    category: bloom === "L1" || bloom === "L2" ? "basic" : (bloom === "L3" ? "numerical" : "medium"),
    has_diagram: false,
    diagram_data_url: null,
    is_mcq: false,
    options: [],
    correct_option: 0,
    model_answer: "",
    rubric_steps: [],
    usage_count: 0,
    is_pyq_hot: false,
  };

  if (saveToBank) {
    try {
      const saved = await api(`/api/subjects/${s.id}/questions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          module_no: modNo,
          text,
          marks,
          bloom_level: bloom,
          co,
          category: qObj.category,
          is_mcq: false,
        }),
      });
      qObj = saved;
      s.questions.push(saved);
      renderBuilderSource();
    } catch (err) {
      // keep local custom question even if bank save fails
    }
  }

  if (targetVal === "__new__" || !state.builderSlots.length) {
    const nextNum = state.builderSlots.length + 1;
    state.builderSlots.push({
      slot_id: `bld_custom_${Date.now()}`,
      question_no: `Q.${nextNum}`,
      part: "a",
      module_no: modNo,
      is_or_branch: false,
      guidance: "Custom Written Question",
      question: qObj,
    });
  } else {
    const idx = parseInt(targetVal, 10);
    if (state.builderSlots[idx]) {
      state.builderSlots[idx].question = qObj;
      state.builderSlots[idx].module_no = modNo;
    }
  }

  $("#bld-write-text").value = "";
  $("#bld-write-panel").style.display = "none";
  renderBuilderSlots();
  runBuilderAudit();
  syncWriteSlotOptions();
  toast("Custom question applied! Drag ✏️ Diagram Pad onto it anytime to draw.");
}

function prepareBuilderDefaults() {
  const s = state.activeSubject;
  if (!s) return;
  const sel = $("#bld-mod-filter");
  sel.innerHTML = `<option value="all">All Modules</option>`;
  s.modules.forEach((m) => {
    sel.innerHTML += `<option value="${m.module_no}">Module ${m.module_no}</option>`;
  });
  renderBuilderSource();
  if (!state.builderSlots.length || state.builderSlots[0]?.question?.subject_id !== s.id) {
    prepareBuilderWorkspace();
  }
}

function renderBuilderSource() {
  const s = state.activeSubject;
  if (!s) return;
  const list = $("#bld-source-list");
  list.innerHTML = "";
  const mode = $("#bld-mode").value;
  let qs = s.questions.filter((q) => (mode === "OMR" ? q.is_mcq : !q.is_mcq));
  if (state.builderModFilter !== "all") {
    qs = qs.filter((q) => String(q.module_no) === state.builderModFilter);
  }
  if (state.builderCatFilter !== "all") {
    qs = qs.filter((q) => q.category === state.builderCatFilter);
  }

  if (!qs.length) {
    list.innerHTML = `<div class="empty-mini">No questions in this filter.</div>`;
    return;
  }

  qs.forEach((q) => {
    const el = document.createElement("div");
    el.className = "drag-item";
    el.draggable = true;
    el.innerHTML = `
      <div class="q-card-badges mb-sm">
        <span class="badge badge-indigo">M${q.module_no}</span>
        <span class="badge badge-slate">${q.marks}M · ${q.bloom_level}</span>
        <span class="badge badge-emerald">${q.category}</span>
        ${q.is_pyq_hot ? `<span class="badge badge-amber">PYQ</span>` : ""}
      </div>
      <div>${escapeHtml(q.text.slice(0, 140))}${q.text.length > 140 ? "..." : ""}</div>
    `;
    el.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("text/plain", q.id);
    });
    list.appendChild(el);
  });
}

function prepareBuilderWorkspace() {
  const s = state.activeSubject;
  if (!s) return;
  const mode = $("#bld-mode").value;
  const targetMarks = parseInt($("#bld-marks").value, 10) || 100;
  const slots = [];
  const mods = mode === "SEE" ? [1, 2, 3, 4, 5] : [1, 2];

  if (mode === "OMR") {
    const mcqs = s.questions.filter((q) => q.is_mcq);
    const count = Math.min(10, Math.max(5, Math.floor(targetMarks / 2)));
    for (let i = 0; i < count; i++) {
      const q = mcqs[i % Math.max(1, mcqs.length)] || s.questions[0];
      slots.push({
        slot_id: `bld_omr_${i + 1}`,
        question_no: `Q.${i + 1}`,
        part: "mcq",
        module_no: q ? q.module_no : 1,
        is_or_branch: false,
        guidance: `Objective Slot ${i + 1} (${q?.bloom_level || "L2"})`,
        question: JSON.parse(JSON.stringify(q)),
      });
    }
  } else {
    const guidanceLabels = ["1. Basic (L1–L2)", "2. Numerical / App (L3)", "3. Medium / Analytical (L4)"];
    let qNo = 1;
    mods.forEach((m) => {
      const mPool = s.questions.filter((q) => !q.is_mcq && q.module_no === m);
      const q1a = mPool[0] || s.questions[0];
      const q1b = mPool[1] || q1a;
      const q2a = mPool[2] || q1b;
      const q2b = mPool[3] || q1a;
      [
        { qno: `Q.${qNo}`, part: "a", or: false, q: q1a, g: guidanceLabels[0] },
        { qno: `Q.${qNo}`, part: "b", or: false, q: q1b, g: guidanceLabels[1] },
        { qno: `Q.${qNo + 1}`, part: "a", or: true, q: q2a, g: guidanceLabels[0] },
        { qno: `Q.${qNo + 1}`, part: "b", or: true, q: q2b, g: guidanceLabels[2] },
      ].forEach((item, idx) => {
        const cloned = JSON.parse(JSON.stringify(item.q));
        cloned.marks = mode === "SEE" ? 10 : Math.max(5, Math.round(targetMarks / (mods.length * 2)));
        slots.push({
          slot_id: `bld_m${m}_${idx}`,
          question_no: item.qno,
          part: item.part,
          module_no: m,
          is_or_branch: item.or,
          guidance: item.g,
          question: cloned,
        });
      });
      qNo += 2;
    });
  }

  state.builderSlots = slots;
  renderBuilderSource();
  renderBuilderSlots();
  runBuilderAudit();
  syncWriteSlotOptions();
}

function renderBuilderSlots() {
  const container = $("#bld-slots-container");
  container.innerHTML = "";
  const slots = state.builderSlots;
  if (!slots.length) return;
  $("#bld-slot-summary").textContent = `${slots.length} Slots Ready`;

  const grouped = {};
  slots.forEach((sl, idx) => {
    grouped[sl.module_no] = grouped[sl.module_no] || [];
    grouped[sl.module_no].push({ sl, idx });
  });

  Object.entries(grouped).forEach(([modNo, list]) => {
    const box = document.createElement("div");
    box.className = "slot-module-group";
    box.innerHTML = `<strong>Module ${modNo} (CO${modNo})</strong>`;

    list.forEach(({ sl, idx }) => {
      const q = sl.question;
      const drop = document.createElement("div");
      drop.className = "drop-slot";
      const diagImg = q.diagram_data_url ? `<img class="q-card-diagram mt-sm" src="${q.diagram_data_url}" alt="Diagram" />` : "";
      drop.innerHTML = `
        <div class="drop-slot-head">
          <span>${sl.question_no}${sl.part !== "mcq" ? `(${sl.part})` : ""} ${sl.is_or_branch ? '<span class="badge badge-slate">OR</span>' : ""} · <span class="muted">${escapeHtml(sl.guidance || "")}</span></span>
          <span class="badge badge-indigo">${q.marks}M · ${q.bloom_level} · ${q.co}</span>
        </div>
        <div class="q-card-text">${escapeHtml(q.text)}</div>
        ${diagImg}
        <div class="slot-inline-editor no-print" style="display:none;">
          <textarea class="slot-edit-text" rows="2">${escapeHtml(q.text)}</textarea>
          <div class="form-row-3 mt-sm">
            <input type="number" class="slot-edit-marks" value="${q.marks}" min="1" max="20" title="Marks" />
            <select class="slot-edit-bloom">
              ${["L1","L2","L3","L4","L5","L6"].map(l => `<option value="${l}" ${q.bloom_level === l ? "selected" : ""}>${l}</option>`).join("")}
            </select>
            <select class="slot-edit-co">
              ${["CO1","CO2","CO3","CO4","CO5"].map(c => `<option value="${c}" ${q.co === c ? "selected" : ""}>${c}</option>`).join("")}
            </select>
          </div>
          <div class="module-row-top mt-sm">
            <button type="button" class="btn btn-sm btn-primary slot-save-edit-btn">💾 Save</button>
            <button type="button" class="btn btn-sm btn-outline slot-cancel-edit-btn">Cancel</button>
          </div>
        </div>
        <div class="module-row-top mt-sm no-print">
          <span class="muted small">Drop question to replace · Drag Diagram Pad to draw</span>
          <button type="button" class="btn btn-sm btn-outline slot-edit-btn">✏️ Edit Text</button>
        </div>
      `;

      drop.addEventListener("dragover", (e) => {
        e.preventDefault();
        if (isPadDrag(e)) {
          drop.classList.add("pad-drop-hover");
        } else {
          drop.classList.add("drag-over");
        }
      });
      drop.addEventListener("dragleave", () => {
        drop.classList.remove("drag-over");
        drop.classList.remove("pad-drop-hover");
      });
      drop.addEventListener("drop", (e) => {
        e.preventDefault();
        drop.classList.remove("drag-over");
        drop.classList.remove("pad-drop-hover");
        if (isPadDrag(e)) {
          selectQuestionForPad(sl.question, "builder", sl);
          return;
        }
        const qid = e.dataTransfer.getData("text/plain");
        const found = state.activeSubject.questions.find((x) => x.id === qid);
        if (found) {
          const prevMarks = sl.question.marks;
          sl.question = JSON.parse(JSON.stringify(found));
          if (!sl.question.marks) sl.question.marks = prevMarks;
          renderBuilderSlots();
          runBuilderAudit();
          syncWriteSlotOptions();
          toast(`Replaced ${sl.question_no}(${sl.part})!`);
        }
      });

      const editor = drop.querySelector(".slot-inline-editor");
      drop.querySelector(".slot-edit-btn").addEventListener("click", () => {
        editor.style.display = editor.style.display === "none" ? "block" : "none";
      });
      drop.querySelector(".slot-cancel-edit-btn").addEventListener("click", () => {
        editor.style.display = "none";
      });
      drop.querySelector(".slot-save-edit-btn").addEventListener("click", () => {
        const newText = drop.querySelector(".slot-edit-text").value.trim();
        if (!newText) { toast("Question text cannot be empty."); return; }
        sl.question.text = newText;
        sl.question.marks = parseInt(drop.querySelector(".slot-edit-marks").value, 10) || sl.question.marks;
        sl.question.bloom_level = drop.querySelector(".slot-edit-bloom").value;
        sl.question.co = drop.querySelector(".slot-edit-co").value;
        renderBuilderSlots();
        runBuilderAudit();
        syncWriteSlotOptions();
        toast(`Updated ${sl.question_no}(${sl.part})!`);
      });
      box.appendChild(drop);
    });

    container.appendChild(box);
  });
}

async function runBuilderAudit() {
  const s = state.activeSubject;
  if (!s || !state.builderSlots.length) return;
  const mode = $("#bld-mode").value;
  const targetMarks = parseInt($("#bld-marks").value, 10) || 100;
  const mods = Array.from(new Set(state.builderSlots.map((x) => x.module_no)));
  const audit = await api("/api/audit-manual", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      subject_id: s.id,
      exam_mode: mode,
      target_marks: targetMarks,
      selected_modules: mods,
      slots: state.builderSlots.map(({ guidance, ...rest }) => rest),
    }),
  });

  $("#bld-compliance-score").textContent = `${audit.score}%`;
  $("#bld-compliance-label").textContent = audit.is_compliant ? "VTU Compliant" : "Needs Adjustment";
  $("#bld-marks-status").textContent = `${audit.total_marks} / ${audit.target_marks} Marks`;
  $("#bld-bloom-ratio").textContent = `${audit.lots_percent}% / ${audit.hots_percent}%`;
  $("#bld-bloom-bar").style.width = `${audit.hots_percent}%`;

  $("#bld-co-chips").innerHTML = Object.entries(audit.co_distribution)
    .map(([co, m]) => `<span class="badge badge-indigo">${co}: ${m}M</span>`)
    .join("");
  $("#bld-po-chips").innerHTML = audit.po_coverage
    .map((po) => `<span class="badge badge-emerald">${po}</span>`)
    .join("");

  const msgs = [...audit.warnings, ...audit.coach_tips];
  $("#bld-coach-messages").innerHTML = msgs.length
    ? msgs.map((m) => `<div class="coach-item warn">${escapeHtml(m)}</div>`).join("")
    : `<div class="coach-item">Great balance! All COs, POs, and Bloom's targets meet VTU rules.</div>`;
}

// ---------------- SIDEBAR DIAGRAM PAD ----------------
function isPadDrag(e) {
  const types = Array.from(e.dataTransfer?.types || []);
  return types.includes("application/x-diagram-pad") || e.dataTransfer?.getData("text/plain") === "__DIAGRAM_PAD__";
}

function selectQuestionForPad(questionObj, sourceType, slotObj = null) {
  state.selectedQuestion = { q: questionObj, source: sourceType, slotObj };
  // Open sidebar pad if not already open
  const panel = $("#sidebar-trackpad-panel");
  panel.classList.add("open");
  // Show question label
  const lbl = $("#trackpad-selected-q-label");
  lbl.innerHTML = `<strong>Selected:</strong> <span style="color:#cbd5e1;">${escapeHtml(questionObj.text.slice(0, 90))}${questionObj.text.length > 90 ? "…" : ""}</span>`;
  // Load existing diagram if any
  const canvas = $("#sidebar-diagram-canvas");
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  if (questionObj.diagram_data_url) {
    const img = new Image();
    img.onload = () => ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    img.src = questionObj.diagram_data_url;
  }
  toast("Question selected — draw in the sidebar Diagram Pad, then click Attach.");
}

function setupSidebarDiagramPad() {
  const dragBtn = $("#btn-open-trackpad-sidebar");
  if (dragBtn) {
    dragBtn.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("application/x-diagram-pad", "1");
      e.dataTransfer.setData("text/plain", "__DIAGRAM_PAD__");
      e.dataTransfer.effectAllowed = "copy";
      document.body.classList.add("pad-dragging");
    });
    dragBtn.addEventListener("dragend", () => {
      document.body.classList.remove("pad-dragging");
      $$(".pad-drop-hover").forEach((el) => el.classList.remove("pad-drop-hover"));
    });
  }

  const canvas = $("#sidebar-diagram-canvas");
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  // Toolbar tool selection
  $$(".sidebar-trackpad-panel .pad-tool").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".sidebar-trackpad-panel .pad-tool").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.sidebarPadTool = btn.dataset.tool;
    });
  });

  function saveUndo() {
    if (state.sidebarPadUndoStack.length > 20) state.sidebarPadUndoStack.shift();
    state.sidebarPadUndoStack.push(ctx.getImageData(0, 0, canvas.width, canvas.height));
  }

  function getPos(e) {
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / rect.width) * canvas.width,
      y: ((e.clientY - rect.top) / rect.height) * canvas.height,
    };
  }

  function placeStamp(tool, x, y) {
    const color = $("#sidebar-pad-color").value;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 1.8;
    if (tool === "stamp-state") {
      ctx.beginPath(); ctx.arc(x, y, 16, 0, Math.PI * 2); ctx.stroke();
    } else if (tool === "stamp-accept") {
      ctx.beginPath(); ctx.arc(x, y, 18, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.arc(x, y, 12, 0, Math.PI * 2); ctx.stroke();
    } else if (tool === "stamp-arrow") {
      ctx.beginPath();
      ctx.moveTo(x - 24, y); ctx.lineTo(x + 24, y);
      ctx.lineTo(x + 16, y - 5); ctx.moveTo(x + 24, y); ctx.lineTo(x + 16, y + 5);
      ctx.stroke();
    } else if (tool === "stamp-box") {
      ctx.strokeRect(x - 28, y - 14, 56, 28);
    } else if (tool === "stamp-resistor") {
      ctx.beginPath();
      ctx.moveTo(x - 28, y); ctx.lineTo(x - 16, y);
      ctx.lineTo(x - 11, y - 8); ctx.lineTo(x - 3, y + 8);
      ctx.lineTo(x + 5, y - 8); ctx.lineTo(x + 13, y + 8);
      ctx.lineTo(x + 18, y); ctx.lineTo(x + 28, y);
      ctx.stroke();
    }
  }

  canvas.addEventListener("pointerdown", (e) => {
    const { x, y } = getPos(e);
    saveUndo();
    if (state.sidebarPadTool.startsWith("stamp-")) {
      placeStamp(state.sidebarPadTool, x, y);
      return;
    }
    state.sidebarPadDrawing = true;
    state.sidebarPadLastX = x;
    state.sidebarPadLastY = y;
  });

  canvas.addEventListener("pointermove", (e) => {
    if (!state.sidebarPadDrawing) return;
    const { x, y } = getPos(e);
    ctx.beginPath();
    ctx.moveTo(state.sidebarPadLastX, state.sidebarPadLastY);
    ctx.lineTo(x, y);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (state.sidebarPadTool === "eraser") {
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 12;
    } else {
      ctx.strokeStyle = $("#sidebar-pad-color").value;
      ctx.lineWidth = 2;
    }
    ctx.stroke();
    state.sidebarPadLastX = x;
    state.sidebarPadLastY = y;
  });

  window.addEventListener("pointerup", () => { state.sidebarPadDrawing = false; });

  $("#sidebar-pad-undo").addEventListener("click", () => {
    if (state.sidebarPadUndoStack.length) {
      ctx.putImageData(state.sidebarPadUndoStack.pop(), 0, 0);
    }
  });
  $("#sidebar-pad-clear").addEventListener("click", () => {
    saveUndo();
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  });
  $("#sidebar-pad-close").addEventListener("click", () => {
    $("#sidebar-trackpad-panel").classList.remove("open");
    state.selectedQuestion = null;
  });
  $("#btn-open-trackpad-sidebar").addEventListener("click", () => {
    const panel = $("#sidebar-trackpad-panel");
    panel.classList.toggle("open");
    if (!state.selectedQuestion) {
      $("#trackpad-selected-q-label").innerHTML = `<span class="muted small">Click any question's <strong>🖊 Select for Diagram Pad</strong> button first, then draw here.</span>`;
    }
  });

  // Save / attach diagram to selected question
  $("#sidebar-pad-save").addEventListener("click", async () => {
    if (!state.selectedQuestion) {
      toast("No question selected! Click '🖊 Select for Diagram Pad' on a question first.");
      return;
    }
    const { q, source, slotObj } = state.selectedQuestion;
    const dataUrl = canvas.toDataURL("image/png");
    q.diagram_data_url = dataUrl;
    q.has_diagram = true;

    if (state.activeSubject && q.id) {
      try {
        await api(`/api/subjects/${state.activeSubject.id}/questions/${q.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ diagram_data_url: dataUrl }),
        });
      } catch { /* synthetic/slot question — stays in-memory */ }
    }

    toast("Diagram attached to question!");
    $("#sidebar-trackpad-panel").classList.remove("open");
    state.selectedQuestion = null;
    // Refresh the relevant view
    if (source === "vault") renderVaultBank();
    if (source === "bundle") renderGeneratedBundle();
    if (source === "builder") { renderBuilderSlots(); runBuilderAudit(); }
  });
}

// Keep old openPadForQuestion for modal-based usage (from main pad modal if still used)
function openPadForQuestion(questionObj, sourceType, slotObj = null) {
  selectQuestionForPad(questionObj, sourceType, slotObj);
}

// Keep setupDiagramPad stub (old modal pad — no longer primary but keep for compatibility)
function setupDiagramPad() {
  setupSidebarDiagramPad();
}

// ---------------- TAB 4: AUTO PAGE-TURN CAMERA EVALUATOR ----------------
function setupEvaluatorControls() {
  $$("#eval-mode-group .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#eval-mode-group .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.evalMode = btn.dataset.evalmode;
    });
  });

  $("#btn-start-camera").addEventListener("click", toggleCamera);
  $("#btn-snap-evaluate").addEventListener("click", () => captureAndEvaluate(false));
  $("#btn-simulate-flip").addEventListener("click", () => captureAndEvaluate(true));
  $("#btn-evaluate-booklet")?.addEventListener("click", evaluateCapturedBooklet);
  $("#btn-stop-session").addEventListener("click", stopCameraSession);
  $("#eval-file-upload").addEventListener("change", handleBatchFileUpload);
  $("#btn-next-student").addEventListener("click", () => {
    const cur = $("#eval-usn").value;
    const m = cur.match(/^(.*?)(\d+)$/);
    if (m) {
      const nextNum = String(parseInt(m[2], 10) + 1).padStart(m[2].length, "0");
      $("#eval-usn").value = `${m[1]}${nextNum}`;
    }
    $("#eval-page-num").value = "1";
    state.capturedBookletPages = [];
    renderBookletQueue();
    state.prevFrameData = null;
    state.motionSeen = false;
    state.stillTicks = 0;
    toast(`Switched to next student: ${$("#eval-usn").value}`);
  });
}

function renderEvaluatorSubjectContext() {
  const s = state.activeSubject;
  if (!s) return;
  $("#eval-subject-badge").textContent = `Subject: ${s.code} — ${s.name}`;
  const sel = $("#eval-bundle-select");
  sel.innerHTML = `<option value="">Subject Default Rubric</option>`;
  state.bundles.forEach((b) => {
    sel.innerHTML += `<option value="${b.bundle_id}">Gen #${b.generation_number} · ${b.exam_mode} (${b.total_marks}M)</option>`;
  });
  refreshGradebook();
}

async function toggleCamera() {
  const video = $("#eval-video");
  if (state.cameraStream) {
    stopCameraSession();
    return;
  }
  try {
    state.cameraStream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 960 } },
    });
    video.srcObject = state.cameraStream;
    $("#btn-start-camera").textContent = "📷 Camera Live";
    $("#btn-start-camera").disabled = true;
    $("#btn-stop-session").style.display = "inline-flex";
    $("#cam-auto-status").textContent = "Camera open — flip pages continuously";
    startAutoFlipWatcher();
  } catch (err) {
    toast("Camera permission denied — use Simulate Page Flip or Upload Page(s).");
  }
}

function stopCameraSession() {
  if (state.cameraStream) {
    state.cameraStream.getTracks().forEach((t) => t.stop());
    state.cameraStream = null;
  }
  clearInterval(state.autoFlipTimer);
  state.prevFrameData = null;
  state.motionSeen = false;
  state.stillTicks = 0;
  $("#btn-start-camera").textContent = "📷 Open Camera";
  $("#btn-start-camera").disabled = false;
  $("#btn-stop-session").style.display = "none";
  $("#cam-auto-status").textContent = "Session Ended";
  $("#stability-fill").style.width = "0%";
  toast("Camera session stopped.");
}

// Blank page detection: returns true if >85% pixels are near-white
function isBlankFrame(ctx, w, h) {
  const data = ctx.getImageData(0, 0, w, h).data;
  let lightPixels = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (data[i] > 230 && data[i + 1] > 230 && data[i + 2] > 230) lightPixels++;
  }
  return lightPixels / (w * h) > 0.85;
}

function startAutoFlipWatcher() {
  const video = $("#eval-video");
  const probe = document.createElement("canvas");
  probe.width = 80; probe.height = 60;
  const pCtx = probe.getContext("2d");

  clearInterval(state.autoFlipTimer);
  // Persistent watcher — stays alive until stopCameraSession() is called
  state.autoFlipTimer = setInterval(() => {
    if (!state.cameraStream || !$("#eval-auto-flip").checked || state.evaluatingBusy) return;
    if (video.readyState < 2) return;
    pCtx.drawImage(video, 0, 0, 80, 60);

    if (state.prevFrameData) {
      const frame = pCtx.getImageData(0, 0, 80, 60).data;
      let diff = 0;
      for (let i = 0; i < frame.length; i += 4) {
        diff += Math.abs(frame[i] - state.prevFrameData[i]);
      }
      const avgDiff = diff / (80 * 60);

      if (avgDiff > 14) {
        state.motionSeen = true;
        state.stillTicks = 0;
        $("#cam-auto-status").textContent = "Flipping page...";
        $("#stability-fill").style.width = "10%";
      } else if (state.motionSeen && avgDiff < 5) {
        state.stillTicks += 1;
        const pct = Math.min(100, state.stillTicks * 20);
        $("#stability-fill").style.width = `${pct}%`;
        $("#cam-auto-status").textContent = `Page settling (${pct}%)...`;
        if (state.stillTicks >= 5) {
          state.motionSeen = false;
          state.stillTicks = 0;
          captureAndEvaluate(false, true);  // fromAutoFlip=true for blank guard
        }
      } else if (!state.motionSeen) {
        $("#cam-auto-status").textContent = "Ready — flip next page";
      }
      state.prevFrameData = new Uint8ClampedArray(frame);
    } else {
      const frame = pCtx.getImageData(0, 0, 80, 60).data;
      state.prevFrameData = new Uint8ClampedArray(frame);
    }
  }, 220);
}

// Content-based visual pixel analysis for captured/uploaded answer sheets
function analyzeCanvasContent(ctx, w, h) {
  const data = ctx.getImageData(0, 0, w, h).data;
  let inkPixels = 0;
  let brightnessSum = 0;
  let linesWithInk = 0;
  const zoneInk = [0, 0, 0];
  const zoneH = Math.floor(h / 3);

  for (let y = 0; y < h; y++) {
    let rowInk = 0;
    const zIdx = y < zoneH ? 0 : (y < zoneH * 2 ? 1 : 2);
    for (let x = 0; x < w; x++) {
      const idx = (y * w + x) * 4;
      const r = data[idx], g = data[idx + 1], b = data[idx + 2];
      const lum = 0.299 * r + 0.587 * g + 0.114 * b;
      brightnessSum += lum;
      // Dark ink or colored pen/diagram stroke
      const maxDiff = Math.max(Math.abs(r - g), Math.abs(g - b), Math.abs(r - b));
      if (lum < 195 || maxDiff > 28) {
        inkPixels++;
        rowInk++;
        zoneInk[zIdx]++;
      }
    }
    if (rowInk > w * 0.015) linesWithInk++;
  }

  const totalPx = w * h;
  const inkCoveragePct = (inkPixels / totalPx) * 100;
  const textLineDensity = linesWithInk / h;
  const activeZones = zoneInk.filter((c) => (c / (w * zoneH)) > 0.008).length;
  // Detect diagram presence if localized high-contrast non-horizontal strokes or colored strokes exist
  const diagramDetected = activeZones >= 2 && inkCoveragePct > 2.2 && textLineDensity < 0.72;

  return {
    ink_coverage_pct: Number(inkCoveragePct.toFixed(2)),
    text_line_density: Number(textLineDensity.toFixed(3)),
    diagram_detected: diagramDetected,
    active_zones: activeZones,
    brightness_mean: Number((brightnessSum / totalPx).toFixed(1)),
  };
}

async function captureAndEvaluate(isSimulated = false, fromAutoFlip = false) {
  if (!state.activeSubject || state.evaluatingBusy) return;

  const capCanvas = $("#eval-capture-canvas");
  const ctx = capCanvas.getContext("2d");
  capCanvas.width = 720;
  capCanvas.height = 540;
  const pageNum = parseInt($("#eval-page-num").value, 10) || 1;
  let simTranscript = "";

  if (isSimulated || !state.cameraStream) {
    ctx.fillStyle = "#fdfcf7";
    ctx.fillRect(0, 0, 720, 540);
    ctx.strokeStyle = "#cbd5e1";
    for (let y = 80; y < 500; y += 34) {
      ctx.beginPath(); ctx.moveTo(40, y); ctx.lineTo(680, y); ctx.stroke();
    }
    ctx.fillStyle = "#1e293b";
    ctx.font = "bold 17px JetBrains Mono, monospace";
    ctx.fillText(`USN: ${$("#eval-usn").value}  |  Page ${pageNum}  |  ${state.activeSubject.code}`, 42, 50);

    // Vary simulated written content so Basic vs Complex content analytics differ realistically
    const variant = pageNum % 3;
    ctx.font = "15px sans-serif";
    if (variant === 1) {
      simTranscript = "Basic definition of alphabet, string, language, and NFA to DFA state diagram conversion.";
      ctx.fillText("1a) Alphabet is a finite non-empty set of symbols. String is finite sequence.", 46, 108);
      ctx.fillText("Language L is a subset of Sigma*. Power of alphabet Sigma^k.", 46, 142);
      ctx.fillText("2a) NFA with epsilon transitions converted to equivalent DFA below:", 46, 178);
      ctx.strokeStyle = "#4f46e5"; ctx.lineWidth = 2.5;
      ctx.beginPath(); ctx.arc(130, 260, 24, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.arc(280, 260, 24, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.arc(430, 260, 26, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.arc(430, 260, 19, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(154, 260); ctx.lineTo(256, 260); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(304, 260); ctx.lineTo(404, 260); ctx.stroke();
      ctx.fillStyle = "#1e293b"; ctx.font = "bold 13px monospace";
      ctx.fillText("q0", 122, 265); ctx.fillText("q1", 272, 265); ctx.fillText("q2", 422, 265);
    } else if (variant === 2) {
      simTranscript = "Regular expression, pumping lemma proof, context free grammar derivation and parse tree.";
      ctx.fillText("3a) Regular Expression (0+1)*011* constructed and minimized.", 46, 108);
      ctx.fillText("4a) Pumping Lemma: Assume L = {a^n b^n} is regular with pumping length p.", 46, 142);
      ctx.fillText("Choose w = a^p b^p, split w = xyz where |xy| <= p and |y| >= 1.", 46, 176);
      ctx.fillText("Pumping y^2 gives a^(p+k) b^p not in L, contradiction! Hence not regular.", 46, 210);
      ctx.fillText("5b) CFG S -> aSb | epsilon derivation tree and ambiguity check.", 46, 244);
      ctx.fillText("Leftmost derivation: S => aSb => aaSbb => aabb.", 46, 278);
    } else {
      simTranscript = "Short basic answer only: definition of Turing machine and halting problem.";
      ctx.fillText("7a) Turing Machine M = (Q, Sigma, Gamma, delta, q0, B, F).", 46, 108);
      ctx.fillText("Tape head moves Left or Right.", 46, 142);
    }
  } else {
    ctx.drawImage($("#eval-video"), 0, 0, 720, 540);
  }

  // ---- BLANK PAGE GUARD: skip empty / all-white frames ----
  if (fromAutoFlip && !isSimulated && isBlankFrame(ctx, 720, 540)) {
    $("#cam-auto-status").textContent = "Blank page skipped — flip next page";
    $("#stability-fill").style.width = "0%";
    toast("Blank page detected and skipped.");
    return;
  }

  const visualMetrics = analyzeCanvasContent(ctx, 720, 540);
  const userTranscript = ($("#eval-answer-transcript")?.value || "").trim();
  const b64 = capCanvas.toDataURL("image/jpeg", 0.85);

  state.capturedBookletPages.push({
    page_number: pageNum,
    image_base64: b64,
    demo_transcript: userTranscript || simTranscript || null,
    visual_metrics: visualMetrics,
  });

  $("#eval-page-num").value = String(pageNum + 1);
  $("#stability-fill").style.width = "0%";
  renderBookletQueue();
  if (state.cameraStream) {
    $("#cam-auto-status").textContent = `Snapped Page ${pageNum} — flip next page or Finish`;
  } else {
    $("#cam-auto-status").textContent = `Snapped Page ${pageNum} (${state.capturedBookletPages.length} total)`;
  }
  toast(`Page ${pageNum} snapped (${visualMetrics.ink_coverage_pct}% ink). Flip next page or click Finish & Evaluate!`);
}

function renderBookletQueue() {
  const queue = $("#eval-booklet-queue");
  const evalBtn = $("#btn-evaluate-booklet");
  const pages = state.capturedBookletPages;
  if (evalBtn) {
    evalBtn.textContent = `✅ Finish & Evaluate Booklet (${pages.length})`;
    evalBtn.disabled = pages.length === 0;
  }
  if (!queue) return;
  if (!pages.length) {
    queue.innerHTML = `<div class="muted small">Show the answer book to the camera and flip pages — each turn snaps a page here. Click <strong>Finish &amp; Evaluate Booklet</strong> once all pages are snapped.</div>`;
    return;
  }
  queue.innerHTML = "";
  pages.forEach((p, idx) => {
    const thumb = document.createElement("div");
    thumb.className = "booklet-thumb";
    thumb.innerHTML = `
      <button type="button" class="thumb-del" title="Remove page">✕</button>
      <img src="${p.image_base64}" alt="Page ${p.page_number}" />
      <div><strong>Pg ${p.page_number}</strong> · ${p.visual_metrics?.ink_coverage_pct ?? 0}%</div>
    `;
    thumb.querySelector(".thumb-del").addEventListener("click", () => {
      state.capturedBookletPages.splice(idx, 1);
      renderBookletQueue();
    });
    queue.appendChild(thumb);
  });
}

async function evaluateCapturedBooklet() {
  if (!state.activeSubject || !state.capturedBookletPages.length || state.evaluatingBusy) return;
  if (state.cameraStream) {
    stopCameraSession();
  }
  state.evaluatingBusy = true;
  $("#cam-auto-status").textContent = `Analyzing ${state.capturedBookletPages.length} pages together...`;
  try {
    const res = await api("/api/evaluate/booklet", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        subject_id: state.activeSubject.id,
        bundle_id: $("#eval-bundle-select").value || null,
        usn: $("#eval-usn").value.trim() || "1VT22CS001",
        mode: state.evalMode,
        lenient_concept_mode: $("#eval-lenient-mode").checked,
        pages: state.capturedBookletPages,
      }),
    });
    renderLatestEvaluation(res);
    const totalPgs = state.capturedBookletPages.length;
    state.capturedBookletPages = [];
    $("#eval-page-num").value = "1";
    renderBookletQueue();
    await refreshGradebook();
    toast(`Booklet (${totalPgs} pages) evaluated: ${res.page_total}/${res.page_max} Marks!`);
  } finally {
    state.evaluatingBusy = false;
    $("#cam-auto-status").textContent = "Booklet evaluation complete";
  }
}

async function handleBatchFileUpload(e) {
  const files = Array.from(e.target.files || []);
  if (!files.length || !state.activeSubject) return;
  let pageNum = parseInt($("#eval-page-num").value, 10) || 1;
  const userTranscript = ($("#eval-answer-transcript")?.value || "").trim();

  for (const file of files) {
    const b64 = await new Promise((resolve) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result);
      r.readAsDataURL(file);
    });

    const visualMetrics = await new Promise((resolve) => {
      const img = new Image();
      img.onload = () => {
        const c = document.createElement("canvas");
        c.width = 720; c.height = 540;
        const cctx = c.getContext("2d");
        cctx.drawImage(img, 0, 0, 720, 540);
        resolve(analyzeCanvasContent(cctx, 720, 540));
      };
      img.onerror = () => resolve(null);
      img.src = b64;
    });

    state.capturedBookletPages.push({
      page_number: pageNum,
      image_base64: b64,
      demo_transcript: userTranscript || null,
      visual_metrics: visualMetrics,
    });
    pageNum += 1;
  }
  $("#eval-page-num").value = String(pageNum);
  renderBookletQueue();
  e.target.value = "";
  await evaluateCapturedBooklet();
}

function renderLatestEvaluation(ev) {
  $("#eval-engine-badge").textContent = ev.engine_used;
  const ca = ev.content_analytics || {};
  const wrap = $("#eval-latest-result");
  wrap.innerHTML = `
    <div class="module-row-top mb-sm">
      <div><strong>USN: ${escapeHtml(ev.detected_usn)}</strong> · ${ev.page_number} Page(s) Analyzed</div>
      <span class="badge badge-emerald">${ev.page_total} / ${ev.page_max} Marks</span>
    </div>
    <p class="small muted">${escapeHtml(ev.extracted_summary)}</p>
    <div class="q-card-badges mb-sm">
      <span class="badge badge-indigo">Basic (L1–L2): ${ca.basic_awarded ?? 0}/${ca.basic_max ?? 0}M</span>
      <span class="badge badge-amber">Complex (L3–L6): ${ca.complex_awarded ?? 0}/${ca.complex_max ?? 0}M</span>
      <span class="badge badge-slate">Avg Ink: ${ca.ink_coverage_pct ?? 0}%</span>
      <span class="badge ${ca.diagram_detected ? "badge-emerald" : "badge-slate"}">${ca.diagram_detected ? "Diagram Verified" : "Text Answers"}</span>
    </div>
    ${ev.question_scores.map((qs) => `
      <div class="eval-score-card">
        <div class="module-row-top">
          <span><strong>${escapeHtml(qs.question_ref)} (${escapeHtml(qs.co)})</strong> <span class="badge badge-slate">${escapeHtml(qs.answer_complexity || "Basic")}</span> <span class="badge badge-indigo">${escapeHtml(qs.pages_spanned || "Page 1")}</span></span>
          <span class="badge badge-indigo"><span class="qs-val">${qs.awarded_marks}</span> / ${qs.max_marks} M</span>
        </div>
        <div class="small mt-sm"><strong>Concept:</strong> ${escapeHtml(qs.concept_match)} · <strong>Diagram:</strong> ${escapeHtml(qs.diagram_status)}</div>
        <div class="small muted">${escapeHtml(qs.feedback)}</div>
        <div class="mt-sm">
          <label class="small muted">Faculty Override Slider:</label>
          <input type="range" class="override-slider" min="0" max="${qs.max_marks}" step="0.5" value="${qs.awarded_marks}" data-ev="${ev.eval_id}" data-qref="${escapeHtml(qs.question_ref)}" />
        </div>
      </div>
    `).join("")}
  `;

  $$(".override-slider").forEach((slider) => {
    slider.addEventListener("change", async (e) => {
      const updated = await api(`/api/evaluate/${slider.dataset.ev}/override`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question_ref: slider.dataset.qref, new_marks: parseFloat(e.target.value) }),
      });
      renderLatestEvaluation(updated);
      await refreshGradebook();
      toast("Faculty mark override saved!");
    });
  });
}

async function refreshGradebook() {
  if (!state.activeSubject) return;
  const gb = await api(`/api/gradebook/${state.activeSubject.id}`);
  $("#eval-pages-count").textContent = `${gb.total_pages_scanned} Pages Graded`;

  const cb = gb.content_breakdown || {};
  const cxWrap = $("#eval-complexity-analytics");
  if (cxWrap) {
    cxWrap.innerHTML = `
      <div class="analytics-stat-box">
        <div class="stat-lbl">Basic Answers (L1–L2)</div>
        <div class="stat-val">${cb.basic_pct ?? 0}%</div>
        <div class="stat-sub">${cb.basic_awarded ?? 0} / ${cb.basic_max ?? 0} Marks</div>
      </div>
      <div class="analytics-stat-box">
        <div class="stat-lbl">Complex Answers (L3–L6)</div>
        <div class="stat-val">${cb.complex_pct ?? 0}%</div>
        <div class="stat-sub">${cb.complex_awarded ?? 0} / ${cb.complex_max ?? 0} Marks</div>
      </div>
      <div class="analytics-stat-box">
        <div class="stat-lbl">Avg Written Density</div>
        <div class="stat-val">${cb.avg_ink_coverage_pct ?? 0}%</div>
        <div class="stat-sub">Content-based grading</div>
      </div>
    `;
  }

  const coWrap = $("#eval-co-attainment");
  const coEntries = Object.entries(gb.co_attainment || {});
  coWrap.innerHTML = coEntries.length
    ? coEntries.map(([co, pct]) => `
      <div class="hotspot-item">
        <div class="hotspot-top"><span>${co} Attainment</span><span class="badge badge-emerald">${pct}%</span></div>
        <div class="progress-bar"><div class="progress-fill" style="width:${pct}%"></div></div>
      </div>
    `).join("")
    : `<div class="empty-mini">Scan or simulate answer pages to populate live CO Attainment %.</div>`;

  const tbody = $("#gradebook-tbody");
  tbody.innerHTML = gb.students.length
    ? gb.students.map((st) => {
        const pct = st.total_max > 0 ? ((st.total_awarded / st.total_max) * 100).toFixed(1) : "0.0";
        return `
          <tr>
            <td><strong>${escapeHtml(st.usn)}</strong></td>
            <td>${st.pages}</td>
            <td><span class="badge badge-slate">${st.mode.toUpperCase()}</span></td>
            <td><strong>${st.total_awarded}</strong> / ${st.total_max}</td>
            <td>${pct}%</td>
            <td><span class="badge ${st.flagged ? "badge-amber" : "badge-emerald"}">${st.flagged ? "Needs Review" : "Verified"}</span></td>
          </tr>
        `;
      }).join("")
    : `<tr><td colspan="6" class="empty-mini">No student papers evaluated yet for ${escapeHtml(state.activeSubject.code)}.</td></tr>`;
}

init();
