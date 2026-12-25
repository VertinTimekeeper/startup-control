(() => {
  "use strict";

  const token = document.querySelector('meta[name="startup-token"]').content;
  const state = {
    inventory: null,
    filter: "all",
    search: "",
    showManagedOff: false,
    busy: new Set(),
    loading: false,
  };

  const els = {
    summary: document.getElementById("summaryGrid"),
    launchdList: document.getElementById("launchdList"),
    launchdEmpty: document.getElementById("launchdEmpty"),
    managedList: document.getElementById("managedList"),
    managedEmpty: document.getElementById("managedEmpty"),
    resultCount: document.getElementById("resultCount"),
    launchSubtitle: document.getElementById("launchSubtitle"),
    managedCount: document.getElementById("managedCount"),
    updatedAt: document.getElementById("updatedAt"),
    filters: document.getElementById("filters"),
    search: document.getElementById("searchInput"),
    showManagedOff: document.getElementById("showManagedOff"),
    refresh: document.getElementById("refreshButton"),
    settings: document.getElementById("openSettingsButton"),
    toastStack: document.getElementById("toastStack"),
  };

  const icons = {
    agent: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="4" width="14" height="16" rx="3"/><path d="M9 9h6M9 13h6M9 17h3"/></svg>',
    service: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5 5 6.5v5.2c0 4 2.8 6.7 7 8 4.2-1.3 7-4 7-8V6.5l-7-3Z"/><path d="M9 12h6M12 9v6"/></svg>',
    lock: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="10" width="12" height="9" rx="2"/><path d="M8.5 10V8a3.5 3.5 0 0 1 7 0v2"/></svg>',
  };

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function basename(path) {
    if (!path) return "内置服务";
    const bits = path.split("/");
    return bits[bits.length - 1] || path;
  }

  async function api(path, payload) {
    const options = {
      method: payload === undefined ? "GET" : "POST",
      headers: { Accept: "application/json" },
      cache: "no-store",
    };
    if (payload !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.headers["X-Startup-Token"] = token;
      options.body = JSON.stringify(payload);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch (_error) {
      throw new Error("无法连接本机服务，请重新打开“启动项管家”。");
    }
    let data;
    try {
      data = await response.json();
    } catch (_error) {
      throw new Error("本机服务返回了无法识别的结果。");
    }
    if (!response.ok || data.ok === false) {
      throw new Error(data.error || "操作没有完成，请稍后重试。");
    }
    return data;
  }

  function toast(message, type = "success") {
    const node = document.createElement("div");
    node.className = `toast ${type === "error" ? "error" : ""}`;
    node.innerHTML = `<span class="toast-icon">${type === "error" ? "!" : "✓"}</span><span>${escapeHtml(message)}</span>`;
    els.toastStack.appendChild(node);
    window.setTimeout(() => {
      node.classList.add("leaving");
      window.setTimeout(() => node.remove(), 220);
    }, type === "error" ? 6500 : 3900);
  }

  function renderSummary() {
    const summary = state.inventory.summary;
    els.launchSubtitle.textContent = `来自 LaunchAgent 与 LaunchDaemon 的 ${summary.launchd_total} 个实际配置；${summary.launchd_controllable} 个可直接控制，${summary.launchd_blocked_by_btm} 个由 macOS 后台权限锁定。`;
    const cards = [
      {
        label: "已开启",
        value: summary.launchd_on,
        unit: `/ ${summary.launchd_total}`,
        foot: "会按登录、开机或触发条件启动",
      },
      {
        label: "当前已载入",
        value: summary.launchd_loaded,
        unit: "项",
        foot: "包含正在运行与等待触发的服务",
      },
      {
        label: "已关闭",
        value: summary.launchd_off,
        unit: "项",
        foot: "不会在下次登录或开机时自动启动",
      },
      {
        label: "macOS 已允许",
        value: summary.managed_allowed,
        unit: "项",
        foot: "App 登录项与后台活动，只读展示",
      },
    ];
    els.summary.innerHTML = cards.map((card) => `
      <div class="summary-card">
        <div class="summary-label"><i></i>${escapeHtml(card.label)}</div>
        <div class="summary-value">${card.value}<small>${escapeHtml(card.unit)}</small></div>
        <div class="summary-foot">${escapeHtml(card.foot)}</div>
      </div>
    `).join("");
  }

  function matchesFilter(item) {
    if (state.filter === "running" && !(item.enabled && item.loaded)) return false;
    if (state.filter === "on" && !item.enabled) return false;
    if (state.filter === "off" && item.enabled) return false;
    if (state.filter === "admin" && !item.needs_admin) return false;
    return true;
  }

  function matchesSearch(item) {
    if (!state.search) return true;
    const needle = state.search.toLocaleLowerCase();
    return [item.name, item.label, item.program, item.category, item.scope]
      .some((value) => String(value || "").toLocaleLowerCase().includes(needle));
  }

  function itemStatus(item) {
    if (item.blocked_by_btm) {
      return { className: "off", label: "系统已禁止", meta: "请到系统设置允许后台活动" };
    }
    if (!item.enabled) {
      return { className: "off", label: "已关闭", meta: "不会自动启动" };
    }
    if (!item.loaded) {
      return { className: "waiting", label: "已开启", meta: "等待系统载入" };
    }
    if (item.state === "running") {
      return { className: "running", label: "正在运行", meta: item.keep_alive ? "常驻 · 退出后自动恢复" : "当前进程活跃" };
    }
    if (["waiting", "not running", "exited", "spawn scheduled"].includes(item.state)) {
      return { className: "waiting", label: "等待触发", meta: item.run_at_load ? "已载入" : "按需启动" };
    }
    return { className: "waiting", label: "已载入", meta: "由系统调度" };
  }

  function renderLaunchd() {
    const items = state.inventory.launchd.filter(matchesFilter).filter(matchesSearch);
    els.resultCount.textContent = `显示 ${items.length} / ${state.inventory.launchd.length}`;
    els.launchdEmpty.hidden = items.length !== 0;
    els.launchdList.hidden = items.length === 0;
    els.launchdList.innerHTML = items.map((item) => {
      const status = itemStatus(item);
      const busy = state.busy.has(item.id);
      return `
        <article class="item-row" data-id="${escapeHtml(item.id)}">
          <div class="item-icon ${item.needs_admin ? "admin" : ""}" aria-hidden="true">
            ${item.needs_admin ? icons.service : icons.agent}
          </div>
          <div class="item-main">
            <div class="item-name-line">
              <span class="item-name" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</span>
              ${item.needs_admin ? '<span class="tag admin">管理员</span>' : ""}
              ${item.enabled && item.keep_alive ? '<span class="tag">自动重启</span>' : ""}
              ${item.blocked_by_btm ? '<span class="tag admin">系统锁定</span>' : ""}
            </div>
            <div class="item-label" title="${escapeHtml(item.label)}">${escapeHtml(item.label)}</div>
          </div>
          <div class="item-program">
            <span class="program-name" title="${escapeHtml(item.program)}">${escapeHtml(basename(item.program))}</span>
            <span class="program-meta">${escapeHtml(item.category)} · ${escapeHtml(item.scope)}启动</span>
          </div>
          <div class="item-status">
            <span class="status-line ${status.className}"><i class="status-dot"></i>${escapeHtml(status.label)}</span>
            <span class="status-meta">${escapeHtml(status.meta)}</span>
          </div>
          ${item.controllable ? `
            <label class="switch ${busy ? "busy" : ""}" title="${item.enabled ? "关闭" : "开启"} ${escapeHtml(item.name)}">
              <input type="checkbox" data-toggle="${escapeHtml(item.id)}" ${item.enabled ? "checked" : ""} ${busy ? "disabled" : ""} aria-label="${item.enabled ? "关闭" : "开启"} ${escapeHtml(item.name)}">
              <span class="switch-track"></span>
            </label>
          ` : `
            <span class="readonly-lock row-lock" title="由 macOS 的“允许在后台活动”权限管理" aria-label="由 macOS 系统设置管理">${icons.lock}</span>
          `}
        </article>
      `;
    }).join("");
  }

  function managedMatchesSearch(item) {
    if (!state.search) return true;
    const needle = state.search.toLocaleLowerCase();
    return [item.name, item.label, item.type_label, item.parent]
      .some((value) => String(value || "").toLocaleLowerCase().includes(needle));
  }

  function renderManaged() {
    const all = state.inventory.managed;
    const items = all
      .filter((item) => state.showManagedOff || item.enabled)
      .filter(managedMatchesSearch);
    const allowed = all.filter((item) => item.enabled).length;
    els.managedCount.textContent = `显示 ${items.length} 项 · 当前允许 ${allowed} 项`;
    els.managedEmpty.hidden = items.length !== 0;
    els.managedList.hidden = items.length === 0;
    const symbols = { app: "↗", login_item: "◆", background: "◌", service: "⚙" };
    els.managedList.innerHTML = items.map((item) => {
      const status = item.enabled ? "已允许" : (item.state === "blocked" ? "已禁止" : "已关闭");
      const sub = [item.type_label, item.parent].filter(Boolean).join(" · ");
      return `
        <article class="managed-card ${item.enabled ? "on" : "off"}">
          <span class="managed-symbol" aria-hidden="true">${symbols[item.managed_type] || "·"}</span>
          <div class="managed-copy">
            <span class="managed-name" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</span>
            <span class="managed-sub" title="${escapeHtml(sub)}">${escapeHtml(sub)}</span>
          </div>
          <span class="managed-state">${status}</span>
          <span class="readonly-lock" title="由 macOS 系统设置管理">${icons.lock}</span>
        </article>
      `;
    }).join("");
  }

  function render() {
    if (!state.inventory) return;
    renderSummary();
    renderLaunchd();
    renderManaged();
    const date = new Date(state.inventory.generated_at);
    const time = Number.isNaN(date.getTime())
      ? state.inventory.generated_at
      : date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
    els.updatedAt.textContent = `状态读取于 ${time}`;
  }

  async function loadInventory({ quiet = false } = {}) {
    if (state.loading) return;
    state.loading = true;
    if (!quiet) els.refresh.classList.add("spinning");
    try {
      const data = await api("/api/inventory", {});
      state.inventory = data.inventory;
      render();
    } catch (error) {
      if (!state.inventory) {
        els.updatedAt.textContent = "读取失败";
        els.summary.innerHTML = `<div class="summary-card summary-error"><div class="summary-label">读取失败</div><div class="summary-foot">${escapeHtml(error.message)}</div></div>`;
      }
      toast(error.message, "error");
    } finally {
      state.loading = false;
      els.refresh.classList.remove("spinning");
    }
  }

  async function toggle(id, enabled) {
    if (state.busy.has(id)) return;
    const item = state.inventory.launchd.find((entry) => entry.id === id);
    if (!item) return;
    if (!enabled && item.needs_admin) {
      const ok = window.confirm(`“${item.name}”会影响所有用户。关闭后，它现在就会停止，并且下次开机不会自动启动。\n\n继续时 macOS 会要求管理员授权。`);
      if (!ok) {
        render();
        return;
      }
    }
    state.busy.add(id);
    renderLaunchd();
    try {
      const data = await api("/api/toggle", { id, enabled });
      state.inventory = data.inventory;
      toast(`${item.name}：${data.message}`);
    } catch (error) {
      toast(`${item.name}：${error.message}`, "error");
      try {
        const latest = await api("/api/inventory", {});
        state.inventory = latest.inventory;
      } catch (_refreshError) {
        // The original error is the useful one; the manual refresh remains available.
      }
    } finally {
      state.busy.delete(id);
      render();
    }
  }

  els.filters.addEventListener("click", (event) => {
    const button = event.target.closest("[data-filter]");
    if (!button) return;
    state.filter = button.dataset.filter;
    els.filters.querySelectorAll("[data-filter]").forEach((entry) => {
      const active = entry === button;
      entry.classList.toggle("active", active);
      entry.setAttribute("aria-selected", String(active));
    });
    renderLaunchd();
  });

  els.search.addEventListener("input", () => {
    state.search = els.search.value.trim();
    renderLaunchd();
    renderManaged();
  });

  els.showManagedOff.addEventListener("change", () => {
    state.showManagedOff = els.showManagedOff.checked;
    renderManaged();
  });

  els.launchdList.addEventListener("change", (event) => {
    const input = event.target.closest("[data-toggle]");
    if (input) toggle(input.dataset.toggle, input.checked);
  });

  els.refresh.addEventListener("click", () => loadInventory());

  els.settings.addEventListener("click", async () => {
    try {
      const data = await api("/api/open-login-settings", {});
      toast(data.message);
    } catch (error) {
      toast(error.message, "error");
    }
  });

  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLocaleLowerCase() === "f") {
      event.preventDefault();
      els.search.focus();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.inventory && !state.busy.size) loadInventory({ quiet: true });
  });

  loadInventory();
})();
