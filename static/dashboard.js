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
if (configuration) {
  const alerts = configuration.querySelector('input[name="category"][value="alerts"]');
  const recipient = configuration.querySelector("#recipient-account");
  const recipientDialog = configuration.querySelector("#recipient-dialog");
  const recipientEntry = configuration.querySelector("#recipient-entry");
  const application = configuration.querySelector("#application-system");
  const applicationDialog = configuration.querySelector("#application-dialog");
  const applicationEntry = configuration.querySelector("#application-entry");
  const changePassword = configuration.querySelector("#change-password");
  const newPassword = configuration.querySelector("#TEST_CHANGE_PASSWORD");
  const newPasswordField = configuration.querySelector("#change-password-field");
  const start = configuration.querySelector("#start-test");
  let applicationConfirmed = false;

  function showPassword(toggle, visible) {
    const input = document.getElementById(toggle.dataset.passwordToggle);
    const label = configuration.querySelector(`label[for="${input.id}"]`).textContent;
    input.type = visible ? "text" : "password";
    toggle.textContent = visible ? "隱藏" : "顯示";
    toggle.setAttribute("aria-label", toggle.textContent + label);
  }

  function updatePasswordField() {
    const enabled = changePassword.checked;
    newPasswordField.hidden = !enabled;
    newPassword.disabled = !enabled;
    newPassword.required = enabled;
    if (!enabled) {
      newPassword.value = "";
      showPassword(newPasswordField.querySelector("[data-password-toggle]"), false);
    }
    start.disabled = enabled && !newPassword.value.trim();
  }

  for (const toggle of configuration.querySelectorAll("[data-password-toggle]")) {
    toggle.addEventListener("click", () => {
      showPassword(toggle, document.getElementById(toggle.dataset.passwordToggle).type === "password");
    });
  }
  changePassword.addEventListener("change", updatePasswordField);
  newPassword.addEventListener("input", updatePasswordField);
  window.addEventListener("pageshow", updatePasswordField);
  updatePasswordField();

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
      configuration.requestSubmit(start);
    } finally {
      applicationConfirmed = false;
    }
  });
  configuration.addEventListener("submit", (event) => {
    updatePasswordField();
    if (start.disabled || recipientDialog.open || applicationDialog.open) {
      event.preventDefault();
    } else if (alerts.checked && !applicationConfirmed) {
      event.preventDefault();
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
  filters.hidden = false;
  for (const button of buttons) {
    button.addEventListener("click", () => {
      for (const item of buttons) item.setAttribute("aria-pressed", String(item === button));
      for (const row of cases) {
        row.hidden = button.dataset.filter !== "all" && row.dataset.result !== button.dataset.filter;
      }
      empty.hidden = cases.some((row) => !row.hidden);
    });
  }
}

const preview = document.querySelector("#preview");
if (preview && typeof preview.showModal === "function") {
  const title = document.querySelector("#preview-title");
  const image = document.querySelector("#preview-image");
  const error = document.querySelector("#preview-error");
  image.addEventListener("load", () => { image.hidden = false; });
  image.addEventListener("error", () => { error.hidden = false; });
  preview.addEventListener("close", () => { image.removeAttribute("src"); });
  for (const link of document.querySelectorAll("[data-preview]")) {
    link.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      title.textContent = link.dataset.preview;
      image.alt = title.textContent;
      image.hidden = true;
      error.hidden = true;
      image.src = link.href;
      preview.showModal();
    });
  }
}
