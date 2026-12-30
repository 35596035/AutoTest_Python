const themePicker = document.querySelector(".theme-picker");
if (themePicker) {
  const themeButtons = themePicker.querySelectorAll("[data-theme-choice]");
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    for (const button of themeButtons) {
      button.setAttribute("aria-pressed", String(button.dataset.themeChoice === theme));
    }
  }

  applyTheme(document.documentElement.dataset.theme);
  for (const button of themeButtons) {
    button.addEventListener("click", () => {
      const theme = button.dataset.themeChoice;
      applyTheme(theme);
      try {
        localStorage.setItem("dam-test-theme", theme);
      } catch {}
    });
  }
  themePicker.hidden = false;
}

const configuration = document.querySelector("#test-configuration");
const workspaceTabs = document.querySelectorAll("[data-workspace-view]");
function updateWorkspaceNavigation() {
  const view = !configuration || location.hash === "#history" ? "history" : "test";
  for (const tab of workspaceTabs) {
    if (tab.dataset.workspaceView === view) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
}
window.addEventListener("hashchange", updateWorkspaceNavigation);
updateWorkspaceNavigation();

if (configuration) {
  const recipient = configuration.querySelector("#recipient-account");
  const recipientDialog = configuration.querySelector("#recipient-dialog");
  const recipientEntry = configuration.querySelector("#recipient-entry");
  const application = configuration.querySelector("#application-system");
  const applicationDialog = configuration.querySelector("#application-dialog");
  const applicationEntry = configuration.querySelector("#application-entry");
  const changePassword = configuration.querySelector("#change-password");
  const newPassword = configuration.querySelector("#TEST_CHANGE_PASSWORD");
  const newPasswordField = configuration.querySelector("#change-password-field");
  const reportCase = configuration.querySelector("[data-report-spec]");
  const reportDialog = configuration.querySelector("#report-dialog");
  const reportStart = configuration.elements.namedItem("report_start");
  const reportEnd = configuration.elements.namedItem("report_end");
  const reportStartEntry = configuration.querySelector("#report-start");
  const reportEndEntry = configuration.querySelector("#report-end");
  const reportRangeError = configuration.querySelector("#report-range-error");
  const saveReportSettings = configuration.querySelector("#save-report-settings");
  const start = configuration.querySelector("#start-test");
  const startWithoutScreenshots = configuration.querySelector("#start-without-screenshots");
  const scope = [...configuration.querySelectorAll("[data-scope-group]")].map((group) => ({
    group,
    input: group.querySelector('input[name="category"]'),
    name: group.querySelector("[data-scope-name]").textContent.trim(),
    cases: [...group.querySelectorAll('input[name="case"]')],
    expand: group.querySelector("[data-scope-expand]"),
  }));
  const alerts = scope.find(({ input }) => input.value === "alerts");
  const scopeTotal = configuration.querySelector("#scope-total");
  const scopeRole = configuration.querySelector("#scope-role");
  const scopeSearch = configuration.querySelector("#scope-search");
  const scopeEmpty = configuration.querySelector("#scope-empty");
  let applicationConfirmed = false;
  let pendingStart = start;

  function showPassword(toggle, visible) {
    const input = document.getElementById(toggle.dataset.passwordToggle);
    const label = configuration.querySelector(`label[for="${input.id}"]`).textContent;
    input.type = visible ? "text" : "password";
    toggle.textContent = visible ? "隱藏" : "顯示";
    toggle.setAttribute("aria-label", toggle.textContent + label);
  }

  function updateRunControls() {
    const enabled = changePassword.checked;
    newPasswordField.hidden = !enabled;
    newPassword.disabled = !enabled;
    newPassword.required = enabled;
    if (!enabled) {
      newPassword.value = "";
      showPassword(newPasswordField.querySelector("[data-password-toggle]"), false);
    }
    const reportSelected = reportCase.checked && !reportCase.disabled;
    reportStart.disabled = !reportSelected;
    reportEnd.disabled = !reportSelected;
    const disabled = (enabled && !newPassword.value.trim()) ||
      !scope.some(({ input }) => !input.disabled && (input.checked || input.indeterminate));
    start.disabled = disabled;
    startWithoutScreenshots.disabled = disabled;
  }

  function updateSelection() {
    let selected = 0;
    let available = 0;
    for (const { input, name, cases, expand } of scope) {
      const count = cases.filter((item) => item.checked).length;
      input.checked = count === cases.length;
      input.indeterminate = count > 0 && !input.checked;
      expand.querySelector("[data-group-count]").textContent = `${count} / ${cases.length}`;
      expand.setAttribute("aria-label", `${name}，已選 ${count} 項，共 ${cases.length} 項案例`);
      if (!input.disabled) {
        selected += count;
        available += cases.length;
      }
    }
    scopeTotal.textContent = `已選 ${selected} / ${available} 項案例`;
    updateRunControls();
  }

  function updateScopeSearch() {
    const query = scopeSearch.value.trim().toLocaleLowerCase();
    let matched = false;
    for (const { group, input, name, cases } of scope) {
      const found = !query || name.toLocaleLowerCase().includes(query) ||
        cases.some((item) => item.labels[0].textContent.toLocaleLowerCase().includes(query));
      group.classList.toggle("scope-filtered", !found);
      matched ||= !input.disabled && found;
    }
    scopeEmpty.hidden = matched;
  }

  function updateRoleScope() {
    const allowed = scopeRole.selectedOptions[0]?.dataset.categories?.split(" ");
    for (const { group, input, cases } of scope) {
      input.disabled = !!allowed && !allowed.includes(input.value);
      for (const item of cases) item.disabled = input.disabled;
      group.hidden = input.disabled;
    }
    updateScopeSearch();
    updateSelection();
  }

  for (const toggle of configuration.querySelectorAll("[data-password-toggle]")) {
    toggle.addEventListener("click", () => {
      showPassword(toggle, document.getElementById(toggle.dataset.passwordToggle).type === "password");
    });
  }
  changePassword.addEventListener("change", updateRunControls);
  newPassword.addEventListener("input", updateRunControls);
  window.addEventListener("pageshow", updateRoleScope);
  for (const { input, cases, expand } of scope) {
    input.addEventListener("change", () => {
      for (const item of cases) item.checked = input.checked;
      updateSelection();
    });
    for (const item of cases) item.addEventListener("change", updateSelection);
    expand.addEventListener("click", () => {
      const list = document.getElementById(expand.getAttribute("aria-controls"));
      list.hidden = !list.hidden;
      expand.setAttribute("aria-expanded", String(!list.hidden));
    });
  }
  scopeRole.addEventListener("change", updateRoleScope);
  scopeSearch.addEventListener("input", updateScopeSearch);
  for (const [selector, checked] of [["#scope-select-all", true], ["#scope-clear", false]]) {
    configuration.querySelector(selector).addEventListener("click", () => {
      for (const { input, cases } of scope) {
        if (input.disabled) continue;
        for (const item of cases) item.checked = checked;
      }
      updateSelection();
    });
  }
  updateRoleScope();
  configuration.elements.namedItem("case_preferences").disabled = false;

  configuration.querySelector("#apply-last-settings").addEventListener("click", () => {
    const settings = JSON.parse(configuration.querySelector("#last-settings-data").textContent);
    for (const name of [
      "BASE_URL", "TEST_USERNAME", "COMPANY_NAME", "recipient_account", "application_system", "report_start", "report_end",
    ]) {
      configuration.elements.namedItem(name).value = settings[name] ?? "";
    }
    scopeRole.value = settings.role ?? "";
    if (scopeRole.selectedIndex === -1) scopeRole.value = "";
    const categories = new Set(settings.categories);
    const caseIds = Array.isArray(settings.case_ids) ? new Set(settings.case_ids) : null;
    const screenshotCategories = new Set(settings.screenshot_categories);
    for (const { group, input, cases } of scope) {
      for (const item of cases) {
        item.checked = caseIds ? caseIds.has(item.value) : categories.has(input.value);
      }
      group.querySelector('input[name="screenshot_category"]').checked = screenshotCategories.has(input.value);
    }
    changePassword.checked = settings.change_password === true;
    for (const toggle of configuration.querySelectorAll("[data-password-toggle]")) {
      document.getElementById(toggle.dataset.passwordToggle).value = "";
      showPassword(toggle, false);
    }
    scopeSearch.value = "";
    updateRoleScope();
    configuration.querySelector("#last-settings-status").textContent = "已套用上次測試設定。";
  });

  function validateReportRange() {
    let message = "";
    if (!reportStartEntry.validity.valid || !reportEndEntry.validity.valid) {
      message = "請填寫有效的日期與時間，精確到分鐘。";
    } else if (Boolean(reportStartEntry.value) !== Boolean(reportEndEntry.value)) {
      message = "請同時填寫報表的開始時間與結束時間。";
    } else if (reportStartEntry.valueAsNumber >= reportEndEntry.valueAsNumber) {
      message = "報表結束時間必須晚於開始時間。";
    }
    reportRangeError.textContent = message;
    reportRangeError.hidden = !message;
    saveReportSettings.disabled = !!message;
    return !message;
  }

  reportStartEntry.addEventListener("input", validateReportRange);
  reportEndEntry.addEventListener("input", validateReportRange);
  reportDialog.addEventListener("close", () => {
    reportStartEntry.disabled = true;
    reportEndEntry.disabled = true;
  });
  configuration.querySelector("#report-settings").addEventListener("click", () => {
    reportStartEntry.disabled = false;
    reportEndEntry.disabled = false;
    reportStartEntry.value = reportStart.value;
    reportEndEntry.value = reportEnd.value;
    validateReportRange();
    reportDialog.showModal();
    reportStartEntry.focus();
  });
  saveReportSettings.addEventListener("click", () => {
    if (!validateReportRange()) return;
    reportStart.value = reportStartEntry.value;
    reportEnd.value = reportEndEntry.value;
    reportDialog.close();
  });

  configuration.querySelector("#recipient-settings").addEventListener("click", () => {
    recipientEntry.value = recipient.value;
    recipientDialog.showModal();
    recipientEntry.focus();
  });
  configuration.querySelector("#save-recipient").addEventListener("click", () => {
    recipient.value = recipientEntry.value.trim();
    recipientDialog.close();
  });
  for (const close of configuration.querySelectorAll("[data-close-dialog]")) {
    close.addEventListener("click", () => close.closest("dialog").close());
  }
  for (const [input, confirmation] of [[recipientEntry, "#save-recipient"], [applicationEntry, "#confirm-application"]]) {
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.isComposing) {
        event.preventDefault();
        configuration.querySelector(confirmation).click();
      }
    });
  }

  configuration.querySelector("#confirm-application").addEventListener("click", () => {
    application.value = applicationEntry.value.trim();
    applicationDialog.close();
    applicationConfirmed = true;
    try {
      configuration.requestSubmit(pendingStart);
    } finally {
      applicationConfirmed = false;
    }
  });
  configuration.addEventListener("submit", (event) => {
    updateRunControls();
    if (start.disabled || reportDialog.open || recipientDialog.open || applicationDialog.open) {
      event.preventDefault();
    } else if (!alerts.input.disabled && (alerts.input.checked || alerts.input.indeterminate) && !applicationConfirmed) {
      event.preventDefault();
      pendingStart = event.submitter || start;
      applicationEntry.value = application.value;
      applicationDialog.showModal();
      applicationEntry.focus();
    }
  });
}

const progress = document.querySelector("[data-state-url]");
if (progress) {
  const statusBadge = document.querySelector("#run-status");
  const message = document.querySelector("#run-message");
  async function checkState() {
    try {
      const response = await fetch(progress.dataset.stateUrl, { cache: "no-store" });
      if (!response.ok) throw new Error("Unable to read run state");
      const { state, label, message: detail } = await response.json();
      if (state === "complete" || state === "aborted") {
        window.location.reload();
        return;
      }
      if (progress.dataset.state !== state) {
        progress.dataset.state = state;
        statusBadge.className = "badge " + state;
        statusBadge.textContent = label;
        message.textContent = detail;
      }
    } catch {
      // Retry while the local server reconnects.
    }
    window.setTimeout(checkState, 1500);
  }
  window.setTimeout(checkState, 1500);
}

const filters = document.querySelector(".filters");
if (filters) {
  const cases = [...document.querySelectorAll("[data-result]")];
  const buttons = [...filters.querySelectorAll("[data-filter]")];
  const empty = document.querySelector("#empty-filter");
  const filteredCount = document.querySelector("#filtered-case-count");
  filters.hidden = false;
  for (const button of buttons) {
    button.addEventListener("click", () => {
      for (const item of buttons) item.setAttribute("aria-pressed", String(item === button));
      for (const row of cases) {
        row.hidden = button.dataset.filter !== "all" && row.dataset.result !== button.dataset.filter;
      }
      const count = cases.filter((row) => !row.hidden).length;
      if (filteredCount) filteredCount.textContent = `${count} 筆`;
      empty.hidden = count > 0;
    });
  }
}

const preview = document.querySelector("#preview");
if (preview && typeof preview.showModal === "function") {
  const title = document.querySelector("#preview-title");
  const image = document.querySelector("#preview-image");
  const error = document.querySelector("#preview-error");
  const previous = document.querySelector("#preview-previous");
  const next = document.querySelector("#preview-next");
  const position = document.querySelector("#preview-position");
  const links = [...document.querySelectorAll("[data-preview]")];
  let gallery = [];
  let current = 0;

  function showScreenshot(index) {
    const link = gallery[index];
    if (!link) return;
    current = index;
    title.textContent = link.dataset.preview;
    image.alt = title.textContent;
    image.hidden = true;
    error.hidden = true;
    position.textContent = `${index + 1} / ${gallery.length}`;
    previous.disabled = index === 0;
    next.disabled = index === gallery.length - 1;
    if (document.activeElement === previous && previous.disabled) next.focus();
    else if (document.activeElement === next && next.disabled) previous.focus();
    preview.scrollTop = 0;
    image.src = link.href;
  }

  image.addEventListener("load", () => { if (preview.open) image.hidden = false; });
  image.addEventListener("error", () => { if (preview.open) error.hidden = false; });
  previous.addEventListener("click", () => showScreenshot(current - 1));
  next.addEventListener("click", () => showScreenshot(current + 1));
  preview.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      showScreenshot(current + (event.key === "ArrowLeft" ? -1 : 1));
    }
  });
  preview.addEventListener("close", () => { image.removeAttribute("src"); });
  for (const link of links) {
    link.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      gallery = links.filter((item) => !item.closest("[hidden]"));
      preview.showModal();
      showScreenshot(gallery.indexOf(link));
    });
  }
}
