/* Hermes Profile Control — client */
(() => {
  const state = {
    data: null,
    tab: localStorage.getItem("pc_tab") || "overview",
    selectedProfile: null,
    deferredPrompt: null,
  };

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

  function toast(msg) {
    const t = $("#toast");
    if (!t) return;
    t.textContent = msg;
    t.classList.remove("hide");
    clearTimeout(toast._tm);
    toast._tm = setTimeout(() => t.classList.add("hide"), 3200);
  }

  function setStamp(text) {
    const stamp = $("#scan-stamp");
    if (stamp) stamp.textContent = text;
  }

  function fmtTime(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      return d.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return iso;
    }
  }

  // Resolve against <base href> so plugin prefix always works
  const ROOT = (() => {
    try {
      const baseEl = document.querySelector("base");
      const href = (baseEl && baseEl.href) || document.baseURI || location.href;
      const u = new URL(href, location.href);
      // directory form
      let path = u.pathname;
      if (!path.endsWith("/")) path = path.replace(/\/[^/]*$/, "/");
      if (path.includes("/api/plugins/profile-control")) {
        const m = path.match(/^(.*\/api\/plugins\/profile-control)(?:\/|$)/);
        if (m) return m[1];
      }
      return path.replace(/\/+$/, "") || "";
    } catch {
      const m = location.pathname.match(/^(.*\/api\/plugins\/profile-control)(?:\/|$)/);
      return m ? m[1] : "";
    }
  })();

  function url(path) {
    if (!path) return ROOT ? ROOT + "/" : "/";
    if (/^https?:\/\//i.test(path)) return path;
    // "api/inventory" relative to plugin root
    if (path.startsWith("/api/")) {
      return `${ROOT}${path}`;
    }
    if (path.startsWith("/")) {
      return `${ROOT}${path}`;
    }
    return `${ROOT}/${path}`;
  }

  async function api(path, opts = {}) {
    const target = url(path);
    let r;
    try {
      r = await fetch(target, {
        credentials: "same-origin",
        cache: "no-store",
        headers: { Accept: "application/json", "Content-Type": "application/json", ...(opts.headers || {}) },
        ...opts,
      });
    } catch (netErr) {
      throw new Error(`network error calling ${target}`);
    }
    if (r.status === 401 || r.status === 403) {
      setStamp("auth required — re-open from dashboard");
      throw new Error("unauthorized — log into Hermes dashboard, then reopen Profile Control");
    }
    const text = await r.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      throw new Error(`bad JSON from ${target} (${r.status}): ${text.slice(0, 120)}`);
    }
    if (!r.ok) throw new Error(data.error || data.detail || r.statusText || `HTTP ${r.status}`);
    return data;
  }

  async function load(force = false) {
    setStamp(force ? "scanning…" : "refreshing…");
    const q = force ? "?force=1" : "";
    const data = await api(`/api/inventory${q}`);
    if (!data || !Array.isArray(data.profiles)) {
      throw new Error("inventory payload missing profiles");
    }
    state.data = data;
    try {
      renderAll();
    } catch (err) {
      console.error("renderAll failed", err);
      setStamp("loaded · render error");
      toast(String(err.message || err));
      throw err;
    }
    return data;
  }

  function setTab(name) {
    state.tab = name;
    localStorage.setItem("pc_tab", name);
    $$(".tab").forEach((t) => {
      const on = t.dataset.tab === name;
      t.classList.toggle("active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
    $$(".panel").forEach((p) => {
      const on = p.id === `tab-${name}`;
      p.classList.toggle("active", on);
      if (p.hasAttribute("hidden") || p.hidden !== undefined) p.hidden = !on;
    });
    closeSidebar();
  }

  function openSidebar() {
    $("#sidebar").classList.add("open");
    $("#scrim").hidden = false;
  }
  function closeSidebar() {
    $("#sidebar").classList.remove("open");
    $("#scrim").hidden = true;
  }

  function capsForProfile(profileId) {
    return (state.data.capabilities || []).filter((c) => c.profile_id === profileId);
  }

  /** Per-profile readiness used by overview table + profile cards. */
  function profileReadiness(p) {
    const caps = capsForProfile(p.id);
    const total = caps.length;
    const verified = caps.filter((c) => c.state === "verified").length;
    const blocked = caps.filter((c) => c.state === "blocked").length;
    const pct = total ? Math.round((verified / total) * 100) : 0;
    const group = (p.group_name || "").toUpperCase();
    const gw = p.gateway_state || "stopped";
    const isDefault = !!(p.is_default || p.id === "default");
    const note = p.status_note || p.description || "";

    let label = "Ready";
    let tone = "ready"; // ready | attention | blocked | stopped | legacy

    if (group === "LEGACY") {
      label = isDefault ? "Quarantine" : "Legacy";
      tone = "legacy";
    } else if (blocked > 0) {
      label = "Blocked";
      tone = "blocked";
    } else if (pct < 80) {
      label = "Attention";
      tone = "attention";
    } else if (gw !== "running" && !isDefault) {
      label = "Stopped";
      tone = "stopped";
    } else {
      label = "Ready";
      tone = "ready";
    }

    return { total, verified, blocked, pct, label, tone, note, group, gw };
  }

  /** Sidebar status-dot: green running/ready, red blocked/attention, gray stopped/legacy */
  function profileStatusTone(p) {
    if (p.gateway_state === "label" || p.virtual) return "legacy";
    const r = profileReadiness(p);
    if (r.tone === "blocked" || r.tone === "attention") return r.tone;
    if ((p.group_name || "").toUpperCase() === "LEGACY") return "legacy";
    if (p.gateway_state === "running") return "ready";
    return "stopped";
  }

  function statusDotHtml(tone) {
    if (tone === "ready" || tone === "running") return `<span class="status-dot" title="${escapeAttr(tone)}"></span>`;
    if (tone === "blocked" || tone === "attention") return `<span class="status-dot bad" title="${escapeAttr(tone)}"></span>`;
    return `<span class="status-dot gray" title="${escapeAttr(tone)}"></span>`;
  }

  function barToneClass(tone) {
    if (tone === "blocked") return "bad";
    if (tone === "attention") return "warn";
    return "";
  }

  function statePillClass(tone) {
    if (tone === "ready") return "verified";
    if (tone === "blocked") return "blocked";
    if (tone === "attention") return "attention";
    return "deactivated";
  }

  function renderSidebar() {
    const groupsEl = $("#side-groups");
    if (!groupsEl || !state.data) return;
    const groups = { ...(state.data.groups || {}) };
    // Ensure known group order
    const order = ["FRIENDLIES", "OWNED", "SCRUTINY", "LEGACY"];
    const keys = [...order.filter((k) => groups[k]?.length), ...Object.keys(groups).filter((k) => !order.includes(k))];
    // Also include meta-only labels not in inventory profiles
    const liveIds = new Set((state.data.profiles || []).map((p) => p.id));
    const metaOnly = (state.data.meta_profiles || []).filter((m) => !liveIds.has(m.id));
    for (const m of metaOnly) {
      const g = m.group_name || "OWNED";
      if (!groups[g]) groups[g] = [];
      if (!groups[g].some((p) => p.id === m.id)) {
        groups[g].push({
          id: m.id,
          display_name: m.display_name || m.id,
          status_note: m.status_note || "",
          gateway_state: "label",
          group_name: g,
          virtual: true,
        });
      }
      if (!keys.includes(g)) keys.push(g);
    }

    groupsEl.innerHTML = keys
      .map((g) => {
        const items = groups[g] || [];
        if (!items.length) return "";
        return `
          <div class="group">
            <div class="group-h"><span class="status-dot ${g === "LEGACY" || g === "SCRUTINY" ? (g === "SCRUTINY" ? "bad" : "gray") : ""}"></span>${escapeHtml(g)}</div>
            ${items
              .map((p) => {
                const tone = profileStatusTone(p);
                const running = p.gateway_state === "running";
                let badge;
                if (p.gateway_state === "label") {
                  badge = `<span class="badge stopped">label</span>`;
                } else if (tone === "blocked") {
                  badge = `<span class="badge blocked">blocked</span>`;
                } else if (tone === "attention") {
                  badge = `<span class="badge blocked">attention</span>`;
                } else if (running) {
                  badge = `<span class="badge">running</span>`;
                } else if (tone === "legacy") {
                  badge = `<span class="badge stopped">legacy</span>`;
                } else {
                  badge = `<span class="badge stopped">stopped</span>`;
                }
                return `
                <button class="p-item ${state.selectedProfile === p.id ? "active" : ""}" data-profile="${escapeAttr(p.id)}" type="button">
                  <div class="p-name">${statusDotHtml(tone)}<span>${escapeHtml(p.display_name || p.id)}</span>${badge}</div>
                  <div class="p-note">${escapeHtml(p.status_note || p.description || p.model || "")}</div>
                </button>`;
              })
              .join("")}
          </div>`;
      })
      .join("");

    $$(".p-item", groupsEl).forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedProfile = btn.dataset.profile;
        setTab("profiles");
        renderProfiles();
        renderSidebar();
        const card = document.getElementById(`profile-${btn.dataset.profile}`);
        if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });

    const gw = state.data.gateway || {};
    const gp = $("#gateway-pill");
    if (gp) gp.textContent = `gateway ${gw.state || "unknown"} · agents ${gw.active_agents ?? "—"}`;
  }

  function renderDistChart(el, profiles, caps) {
    if (!el) return;
    const rows = profiles
      .map((p) => ({
        id: p.id,
        name: p.display_name || p.id,
        count: caps.filter((c) => c.profile_id === p.id).length,
      }))
      .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
    const max = Math.max(1, ...rows.map((r) => r.count));
    const total = rows.reduce((n, r) => n + r.count, 0);

    const totalEl = $("#dist-total");
    if (totalEl) totalEl.textContent = `${total} total`;

    if (!rows.length) {
      el.innerHTML = `<div class="muted small">No profiles yet</div>`;
      return;
    }

    // Matches CSS: .dist-row → .dist-name | .dist-track>.dist-bar | .dist-count
    el.innerHTML = rows
      .map((r) => {
        const pct = Math.round((r.count / max) * 100);
        return `
          <div class="dist-row" data-profile="${escapeAttr(r.id)}">
            <div class="dist-name" title="${escapeAttr(r.name)}">${escapeHtml(r.name)}</div>
            <div class="dist-track" aria-hidden="true">
              <div class="dist-bar" style="width:${pct}%"></div>
            </div>
            <div class="dist-count">${r.count}</div>
          </div>`;
      })
      .join("");
  }

  function renderReadyTable(el, profiles) {
    if (!el) return;
    const bodyRows = (profiles || [])
      .map((p) => {
        const r = profileReadiness(p);
        const name = p.display_name || p.id;
        const barCls = barToneClass(r.tone);
        const pill = statePillClass(r.tone);
        return `
          <tr data-profile="${escapeAttr(p.id)}">
            <td>
              <div class="ready-profile">${escapeHtml(name)}</div>
              <div class="muted small">${escapeHtml(p.id)}</div>
            </td>
            <td>
              <span class="state ${escapeAttr(pill)}"><span class="dot"></span>${escapeHtml(r.label)}</span>
            </td>
            <td>
              <strong>${r.verified}</strong><span class="muted">/${r.total}</span>
              ${r.blocked ? `<div class="muted small">${r.blocked} blocked</div>` : ""}
            </td>
            <td>
              <div style="display:flex;align-items:center;gap:8px">
                <div class="ready-track" title="${r.pct}% verified">
                  <div class="ready-bar ${barCls}" style="width:${r.pct}%"></div>
                </div>
                <span class="ready-pct">${r.pct}%</span>
              </div>
            </td>
            <td class="ready-note">${escapeHtml(r.note || "—")}</td>
          </tr>`;
      })
      .join("");

    // #ready-table may be a div host or a <table>
    if (el.tagName === "TABLE") {
      let tbody = el.tBodies?.[0] || el.querySelector("tbody");
      if (!tbody) {
        el.innerHTML = `
          <thead>
            <tr>
              <th>Profile</th>
              <th>State</th>
              <th>Verified</th>
              <th>Evidence</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody></tbody>`;
        tbody = el.querySelector("tbody");
      }
      tbody.innerHTML = bodyRows || `<tr><td colspan="5" class="muted">No profiles</td></tr>`;
      return;
    }

    el.innerHTML = `
      <table class="ready-table">
        <thead>
          <tr>
            <th>Profile</th>
            <th>State</th>
            <th>Verified</th>
            <th>Evidence</th>
            <th>Note</th>
          </tr>
        </thead>
        <tbody>
          ${bodyRows || `<tr><td colspan="5" class="muted">No profiles</td></tr>`}
        </tbody>
      </table>`;
  }

  function renderOverview() {
    const profiles = state.data.profiles || [];
    const caps = state.data.capabilities || [];
    const s = state.data.stats || {};
    const gw = state.data.gateway || {};
    const verifiedCount = caps.filter((c) => c.state === "verified").length;
    const blockedCount = caps.filter((c) => c.state === "blocked").length;
    const running = profiles.filter((p) => p.gateway_state === "running").length;

    const statGrid = $("#stat-grid");
    if (statGrid) {
      // Matches cream metric cards: icon circle + k/v/s
      statGrid.innerHTML = `
        <div class="stat">
          <div class="metric-icon" aria-hidden="true">P</div>
          <div>
            <div class="k">Profiles</div>
            <div class="v">${s.profile_count ?? profiles.length}</div>
            <div class="s">${running} running</div>
          </div>
        </div>
        <div class="stat">
          <div class="metric-icon teal" aria-hidden="true">C</div>
          <div>
            <div class="k">Capabilities</div>
            <div class="v">${s.capability_count ?? caps.length}</div>
            <div class="s">MCP · platform · skills</div>
          </div>
        </div>
        <div class="stat">
          <div class="metric-icon good" aria-hidden="true">✓</div>
          <div>
            <div class="k">Verified</div>
            <div class="v">${verifiedCount}</div>
            <div class="s">of ${caps.length} capabilities</div>
          </div>
        </div>
        <div class="stat">
          <div class="metric-icon bad" aria-hidden="true">!</div>
          <div>
            <div class="k">Blocked</div>
            <div class="v">${blockedCount}</div>
            <div class="s">${blockedCount ? "needs attention" : "none blocked"}</div>
          </div>
        </div>
      `;
    }

    // Optional platforms strip in #overview-cards (if present)
    const cards = $("#overview-cards");
    if (cards) {
      const platforms = gw.platforms || {};
      const platHtml = Object.entries(platforms)
        .map(([name, info]) => {
          const st = (info && info.state) || "unknown";
          const cls = st === "connected" ? "" : st === "error" ? "bad" : "gray";
          return `<span class="pill ${cls}"><span class="dot"></span>${escapeHtml(name)} · ${escapeHtml(st)}</span>`;
        })
        .join(" ");
      if (Object.keys(platforms).length) {
        cards.innerHTML = `
          <div class="card">
            <div class="card-h"><h2>Connected platforms</h2></div>
            <div class="meta-row">${platHtml}</div>
          </div>`;
      } else {
        cards.innerHTML = "";
      }
    }

    renderDistChart($("#dist-chart"), profiles, caps);
    renderReadyTable($("#ready-table"), profiles);

    const ev = $("#overview-events");
    if (ev) {
      ev.innerHTML =
        (state.data.events || [])
          .slice(0, 8)
          .map((e) => `<li><div class="ts">${fmtTime(e.ts)} · ${escapeHtml(e.kind)}</div><div class="msg">${escapeHtml(e.message)}</div></li>`)
          .join("") || "<li class='muted'>No events yet</li>";
    }
  }

  function renderProfiles() {
    const list = $("#profile-list");
    if (!list) return;
    const profiles = state.data.profiles || [];
    list.innerHTML = profiles
      .map((p) => {
        const selected = state.selectedProfile === p.id;
        const r = profileReadiness(p);
        const gwTone = p.gateway_state === "running" ? "verified" : "deactivated";
        const barCls = barToneClass(r.tone);
        return `
        <article class="profile-card cream ${selected ? "active" : ""}" id="profile-${escapeAttr(p.id)}">
          <div class="row gap" style="justify-content:space-between">
            <div>
              <h3>${escapeHtml(p.display_name || p.id)}</h3>
              <div class="muted">${escapeHtml(p.status_note || p.description || "")}</div>
            </div>
            <div class="profile-badges" style="display:flex;flex-direction:column;align-items:flex-end;gap:6px">
              <span class="state ${escapeAttr(statePillClass(r.tone))}"><span class="dot"></span>${escapeHtml(r.label)}</span>
              <span class="state ${gwTone}"><span class="dot"></span>${escapeHtml(p.gateway_state || "stopped")}</span>
            </div>
          </div>
          <div class="meta-row">
            <span class="chip">${escapeHtml(p.model || "no model")}</span>
            <span class="chip gray">${escapeHtml(p.provider || "provider?")}</span>
            <span class="chip green">${p.skill_count} skills</span>
            <span class="chip">${(p.mcp_servers || []).length} MCP</span>
            <span class="chip gray">${p.session_count} sessions</span>
            <span class="chip">${escapeHtml(p.group_name || "OWNED")}</span>
            <span class="chip cyan">${r.verified}/${r.total} · ${r.pct}%</span>
          </div>
          <div class="ready-track profile-ready-bar" style="width:100%;margin:8px 0 10px" title="${r.pct}% verified">
            <div class="ready-bar ${barCls}" style="width:${r.pct}%"></div>
          </div>
          <div class="muted small">path: <code>${escapeHtml(p.path)}</code></div>
          <div class="actions">
            <button class="btn ghost" data-edit-profile="${escapeAttr(p.id)}" type="button">Edit label</button>
            <button class="btn ghost" data-filter-caps="${escapeAttr(p.id)}" type="button">View capabilities</button>
          </div>
        </article>`;
      })
      .join("");

    $$("[data-edit-profile]", list).forEach((btn) => {
      btn.addEventListener("click", () => openProfileEditor(btn.dataset.editProfile));
    });
    $$("[data-filter-caps]", list).forEach((btn) => {
      btn.addEventListener("click", () => {
        $("#cap-profile").value = btn.dataset.filterCaps;
        setTab("capabilities");
        renderCapabilities();
      });
    });
  }

  function fillCapFilters() {
    const sel = $("#cap-profile");
    if (!sel) return;
    const current = sel.value || "all";
    const opts = ['<option value="all">All profiles</option>'].concat(
      (state.data.profiles || []).map((p) => `<option value="${escapeAttr(p.id)}">${escapeHtml(p.display_name || p.id)}</option>`)
    );
    sel.innerHTML = opts.join("");
    sel.value = [...sel.options].some((o) => o.value === current) ? current : "all";
  }

  function renderCapabilities() {
    fillCapFilters();
    const q = (($("#cap-q") && $("#cap-q").value) || "").toLowerCase();
    const profile = ($("#cap-profile") && $("#cap-profile").value) || "all";
    const cls = ($("#cap-class") && $("#cap-class").value) || "all";
    const st = ($("#cap-state") && $("#cap-state").value) || "all";
    let caps = state.data.capabilities || [];
    if (profile !== "all") caps = caps.filter((c) => c.profile_id === profile);
    if (cls !== "all") caps = caps.filter((c) => c.class === cls);
    if (st !== "all") caps = caps.filter((c) => c.state === st);
    if (q) {
      caps = caps.filter(
        (c) =>
          c.capability.toLowerCase().includes(q) ||
          (c.mcp || "").toLowerCase().includes(q) ||
          (c.approval_gate || "").toLowerCase().includes(q) ||
          c.profile_id.toLowerCase().includes(q) ||
          c.id.toLowerCase().includes(q)
      );
    }
    const pname = Object.fromEntries((state.data.profiles || []).map((p) => [p.id, p.display_name || p.id]));
    const tbody = $("#cap-table tbody");
    if (!tbody) return;
    tbody.innerHTML = caps
      .map(
        (c) => `
      <tr data-cap="${escapeAttr(c.id)}">
        <td class="cap-id">${escapeHtml(c.id)}</td>
        <td>${escapeHtml(pname[c.profile_id] || c.profile_id)}</td>
        <td><span class="chip gray">${escapeHtml(c.class)}</span></td>
        <td><strong>${escapeHtml(c.capability)}</strong></td>
        <td class="hide-sm muted">${escapeHtml(c.mcp || "—")}</td>
        <td class="hide-md gate">${escapeHtml(c.approval_gate || "")}</td>
        <td><span class="state pill ${escapeAttr(c.state)}"><span class="dot"></span>${escapeHtml(c.state)}</span></td>
      </tr>`
      )
      .join("");
    $$("tr[data-cap]", tbody).forEach((tr) => {
      tr.addEventListener("click", () => openCapEditor(tr.dataset.cap));
    });
    const foot = $("#cap-foot");
    if (foot) foot.textContent = `${caps.length} shown · tap a row to edit gate/state`;
  }

  function renderSkills() {
    const q = (($("#skill-q") && $("#skill-q").value) || "").toLowerCase();
    let skills = state.data.skills || [];
    if (q) {
      skills = skills.filter(
        (s) =>
          s.name.toLowerCase().includes(q) ||
          (s.category || "").toLowerCase().includes(q) ||
          (s.description || "").toLowerCase().includes(q) ||
          s.profile_id.toLowerCase().includes(q)
      );
    }
    const max = 200;
    const slice = skills.slice(0, max);
    const list = $("#skill-list");
    if (!list) return;
    list.innerHTML =
      slice
        .map(
          (s) => `
      <div class="skill-card cream">
        <div class="cat">${escapeHtml(s.category || "general")} · ${escapeHtml(s.profile_id)}</div>
        <div class="name">${escapeHtml(s.name)}</div>
        <div class="muted small">${escapeHtml(s.description || "")}</div>
      </div>`
        )
        .join("") +
      (skills.length > max ? `<div class="muted">Showing ${max} of ${skills.length}. Refine filter.</div>` : "");
  }

  function renderEvents() {
    const list = $("#event-list");
    if (!list) return;
    list.innerHTML = (state.data.events || [])
      .map((e) => `<li><div class="ts">${fmtTime(e.ts)} · ${escapeHtml(e.kind)}</div><div class="msg">${escapeHtml(e.message)}</div></li>`)
      .join("") || "<li class='muted'>No events</li>";
  }

  function renderAll() {
    if (!state.data) {
      setStamp("no data");
      return;
    }
    setStamp(`scanned ${fmtTime(state.data.scanned_at)} · ${state.data.stats?.skill_count ?? 0} skills`);
    renderSidebar();
    renderOverview();
    renderProfiles();
    renderCapabilities();
    renderSkills();
    renderEvents();
    setTab(state.tab || "overview");
  }

  function openProfileEditor(id) {
    const p = (state.data.profiles || []).find((x) => x.id === id);
    const meta = (state.data.meta_profiles || []).find((x) => x.id === id);
    const f = $("#form-profile");
    f.id.value = id;
    f.display_name.value = (p && p.display_name) || (meta && meta.display_name) || id;
    f.group_name.value = (p && p.group_name) || (meta && meta.group_name) || "OWNED";
    f.status_note.value = (p && p.status_note) || (meta && meta.status_note) || "";
    $("#dlg-profile").showModal();
  }

  function openCapEditor(id) {
    const c = (state.data.capabilities || []).find((x) => x.id === id);
    if (!c) return;
    const f = $("#form-cap");
    f.id.value = id;
    $("#cap-dlg-title").textContent = `${c.id} · ${c.capability}`;
    f.state.value = c.state || "verified";
    f.approval_gate.value = c.approval_gate || "";
    f.notes.value = c.notes || "";
    f.enabled.checked = c.enabled !== false;
    $("#dlg-cap").showModal();
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .split("&").join("&amp;")
      .split("<").join("&lt;")
      .split(">").join("&gt;")
      .split('"').join("&quot;");
  }
  function escapeAttr(s) {
    return escapeHtml(s).split("'").join("&#39;");
  }

  // Events
  const on = (sel, ev, fn) => {
    const el = $(sel);
    if (el) el.addEventListener(ev, fn);
  };
  on("#btn-menu", "click", openSidebar);
  on("#scrim", "click", closeSidebar);
  $$(".tab").forEach((t) => t.addEventListener("click", () => setTab(t.dataset.tab)));
  on("#btn-refresh", "click", async () => {
    try {
      await api("/api/refresh", { method: "POST", body: "{}" });
      await load(true);
      toast("Rescanned live inventory");
    } catch (e) {
      toast(e.message || "Refresh failed");
    }
  });
  ["input", "change"].forEach((ev) => {
    const bind = (id, fn) => {
      const el = $(id);
      if (el) el.addEventListener(ev, fn);
    };
    bind("#cap-q", renderCapabilities);
    bind("#cap-profile", renderCapabilities);
    bind("#cap-class", renderCapabilities);
    bind("#cap-state", renderCapabilities);
    bind("#skill-q", renderSkills);
  });

  on("#form-profile", "submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      await api("/api/profile-meta", {
        method: "POST",
        body: JSON.stringify({
          id: f.id.value,
          display_name: f.display_name.value,
          group_name: f.group_name.value,
          status_note: f.status_note.value,
        }),
      });
      closeDialog("dlg-profile");
      await load(true);
      toast("Profile label saved");
    } catch (err) {
      toast(err.message);
    }
  });

  on("#form-cap", "submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      await api("/api/capability-meta", {
        method: "POST",
        body: JSON.stringify({
          id: f.id.value,
          state: f.state.value,
          approval_gate: f.approval_gate.value,
          notes: f.notes.value,
          enabled: f.enabled.checked,
        }),
      });
      closeDialog("dlg-cap");
      await load(true);
      toast("Capability updated");
    } catch (err) {
      toast(err.message);
    }
  });

  on("#btn-add-label", "click", () => {
    const f = $("#form-add");
    if (f) f.reset();
    const dlg = $("#dlg-add");
    if (dlg) dlg.showModal();
  });

  // Cancel must be type=button — submit+required blocks cancel on empty fields
  function closeDialog(id) {
    const dlg = document.getElementById(id);
    if (!dlg) return;
    if (typeof dlg.close === "function") dlg.close();
    else dlg.removeAttribute("open");
  }
  $$("[data-close-dialog]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      closeDialog(btn.getAttribute("data-close-dialog"));
    });
  });
  // Backdrop click closes
  ["dlg-add", "dlg-profile", "dlg-cap"].forEach((id) => {
    const dlg = document.getElementById(id);
    if (!dlg) return;
    dlg.addEventListener("click", (e) => {
      const rect = dlg.getBoundingClientRect();
      const inDialog =
        rect.top <= e.clientY &&
        e.clientY <= rect.top + rect.height &&
        rect.left <= e.clientX &&
        e.clientX <= rect.left + rect.width;
      if (!inDialog) closeDialog(id);
    });
  });

  on("#form-add", "submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      await api("/api/profiles", {
        method: "POST",
        body: JSON.stringify({
          id: f.id.value,
          display_name: f.display_name.value,
          group_name: f.group_name.value,
          status_note: f.status_note.value,
        }),
      });
      closeDialog("dlg-add");
      f.reset();
      await load(true);
      toast("Fleet label added");
    } catch (err) {
      toast(err.message);
    }
  });

  // PWA install
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    state.deferredPrompt = e;
    const bi = $("#btn-install");
    if (bi) bi.classList.remove("hide");
    maybeShowBanner();
  });

  async function triggerInstall() {
    if (state.deferredPrompt) {
      state.deferredPrompt.prompt();
      const choice = await state.deferredPrompt.userChoice;
      state.deferredPrompt = null;
      $("#btn-install").classList.add("hide");
      $("#install-banner").classList.add("hide");
      toast(choice.outcome === "accepted" ? "Installed" : "Install dismissed");
      return;
    }
    showIosHint();
  }

  function isIos() {
    return /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  }
  function isStandalone() {
    return window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  }
  function showIosHint() {
    $("#install-hint").textContent = "iOS: tap Share → Add to Home Screen";
    $("#install-banner").classList.remove("hide");
    $("#banner-install").classList.add("hide");
  }
  function maybeShowBanner() {
    if (isStandalone()) return;
    if (localStorage.getItem("pc_install_dismissed") === "1") return;
    if (state.deferredPrompt || isIos()) {
      if (isIos()) showIosHint();
      else {
        $("#install-hint").textContent = "Install for a standalone app on your phone or tablet.";
        $("#banner-install").classList.remove("hide");
      }
      $("#install-banner").classList.remove("hide");
    }
  }
  on("#btn-install", "click", triggerInstall);
  on("#banner-install", "click", triggerInstall);
  on("#banner-dismiss", "click", () => {
    localStorage.setItem("pc_install_dismissed", "1");
    const b = $("#install-banner");
    if (b) b.classList.add("hide");
  });

  // Install manifest with credentials (static <link rel=manifest> is fetched cookieless → 401)
  async function installManifestLink() {
    try {
      const r = await fetch(url("/manifest.webmanifest"), {
        credentials: "same-origin",
        cache: "no-store",
      });
      if (!r.ok) return;
      const data = await r.json();
      // Rewrite icon paths to absolute plugin URLs
      if (Array.isArray(data.icons)) {
        data.icons = data.icons.map((icon) => ({
          ...icon,
          src: url(icon.src.startsWith("/") ? icon.src : `/${icon.src.replace(/^\.\//, "")}`),
        }));
      }
      if (data.start_url) data.start_url = url(data.start_url === "/" ? "/" : data.start_url);
      if (data.scope) data.scope = url(data.scope === "/" ? "/" : data.scope);
      const blob = new Blob([JSON.stringify(data)], { type: "application/manifest+json" });
      const blobUrl = URL.createObjectURL(blob);
      let link = document.querySelector('link[rel="manifest"]');
      if (!link) {
        link = document.createElement("link");
        link.rel = "manifest";
        document.head.appendChild(link);
      }
      link.href = blobUrl;
    } catch (e) {
      console.warn("[profile-control] manifest skip", e);
    }
  }

  // Kill any old service workers that cached broken shells
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.getRegistrations().then((regs) => {
      regs.forEach((r) => r.unregister().catch(() => {}));
    });
    if (window.caches && caches.keys) {
      caches.keys().then((keys) => keys.forEach((k) => caches.delete(k)));
    }
    // one-shot register of inert SW to clear old caches, then it unregisters itself
    navigator.serviceWorker.register("sw.js?v=7").catch(() => {});
  }

  // Auto-refresh living data
  setInterval(() => {
    if (state.data) load(false).catch(() => {});
  }, 30000);

  // boot
  maybeShowBanner();
  setStamp("loading…");
  console.info("[profile-control] ROOT=", ROOT, "baseURI=", document.baseURI);
  installManifestLink();
  load(true)
    .then((d) => {
      console.info("[profile-control] inventory ok", d.stats);
      toast(`Loaded ${d.stats?.profile_count ?? 0} profiles · ${d.stats?.skill_count ?? 0} skills`);
    })
    .catch((e) => {
      console.error("[profile-control] load failed", e);
      setStamp("load failed — tap ↻");
      toast(e.message || "Failed to load inventory");
    });
})();
