import unittest
from unittest.mock import patch

from playwright.sync_api import Error, expect, sync_playwright

import main


ALERT_FORM = """
<main>
  <button>新增</button>
  <input aria-label="輸入告警名稱">
  <button aria-pressed="false" onclick="this.setAttribute('aria-pressed', 'true')">低</button>
  <button role="tab" aria-selected="true">告警設定</button>
  <button role="tab" aria-selected="false" onclick="this.setAttribute('aria-selected', 'true')">發送設定</button>
  <table><tbody>
    <tr><td>時間</td></tr><tr><td>1</td></tr><tr><td>2</td></tr><tr><td>3</td></tr>
  </tbody></table>
  <div class="MuiAutocomplete-root" id="application-picker">
    <input id="application-input" placeholder="選擇應用系統" onclick="menu.hidden = !menu.hidden">
    <ul role="listbox" id="application-menu" hidden>
      <li role="option" aria-selected="false" onclick="selectApplication(this)">QA System</li>
      <li role="option" aria-selected="false" aria-disabled="true">Archived</li>
    </ul>
  </div>
  <button onclick="openRecipients()">選擇接收者</button>
  <dialog id="recipients" aria-label="選擇接收者">
    <input placeholder="搜尋">
    <label id="test-account" hidden><input type="checkbox">qa@example.test</label>
    <button onclick="recipients.close()">確認</button>
    <button onclick="recipients.close()">取消</button>
  </dialog>
</main>
<script>
  const menu = document.querySelector("#application-menu");
  function selectApplication(option) {
    option.setAttribute("aria-selected", String(option.getAttribute("aria-selected") !== "true"));
    menu.hidden = true;
    document.querySelector("#application-input").removeAttribute("placeholder");
  }
  function openRecipients() {
    document.querySelector("#test-account").hidden = !menu.querySelector('[aria-selected="true"]');
    document.querySelector("#recipients").showModal();
  }
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") menu.hidden = true;
  });
</script>
"""


class NotificationSystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        try:
            cls.browser = playwright.chromium.launch(channel="chrome", headless=True)
        except Error as error:
            raise unittest.SkipTest("需要本機 Chrome 驗證應用系統與接收者的操作順序") from error
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.set_content(ALERT_FORM)
        token = main.recipient_account_for_run.set("qa@example.test")
        self.addCleanup(main.recipient_account_for_run.reset, token)

    def run_alert(self):
        with patch.object(main, "open_menu"), patch.object(main, "expect_route"):
            return main.check_alert_draft(
                self.page, label="週期告警", route="/periodic-alert/create", periodic=True,
            )

    def test_clicks_application_before_looking_up_recipient(self):
        self.assertEqual(self.run_alert(), {
            "applications": ["QA System"], "recipient_account": "qa@example.test",
        })
        self.assertTrue(self.page.locator("#test-account input").is_checked())

    def test_clicks_recipient_chip_and_confirms_it_in_delivery_list(self):
        self.page.locator("#application-picker").evaluate("""picker => {
          picker.insertAdjacentHTML("afterend", '<ul id="delivery-list"></ul>');
          document.querySelector("#test-account").outerHTML =
              '<button type="button" id="test-account" class="MuiChip-root" hidden>qa@example.test</button>';
          const chip = document.querySelector("#test-account");
          chip.addEventListener("click", () => chip.dataset.selected = "true");
          const confirm = document.querySelector("#recipients button:nth-last-child(2)");
          confirm.addEventListener("click", () => {
            if (chip.dataset.selected === "true") {
              document.querySelector("#delivery-list").innerHTML = "<li>qa@example.test</li>";
            }
          });
        }""")
        self.assertEqual(self.run_alert(), {
            "applications": ["QA System"], "recipient_account": "qa@example.test",
        })
        expect(self.page.locator("#delivery-list li")).to_have_text("qa@example.test")

    def test_missing_application_field_skips_before_switching_to_delivery(self):
        self.page.locator("#application-picker").evaluate("(element) => element.remove()")
        with self.assertRaisesRegex(main.CaseSkipped, "未提供應用系統選項"):
            self.run_alert()
        expect(self.page.get_by_role("tab", name="發送設定")).to_have_attribute("aria-selected", "false")

    def test_only_disabled_applications_skips_before_switching_to_delivery(self):
        self.page.get_by_role("option", name="QA System", include_hidden=True).evaluate("(element) => element.remove()")
        with self.assertRaisesRegex(main.CaseSkipped, "沒有可選擇的應用系統"):
            self.run_alert()
        expect(self.page.get_by_role("tab", name="發送設定")).to_have_attribute("aria-selected", "false")

    def test_specified_application_replaces_other_selection(self):
        self.page.locator("#application-menu").evaluate("""menu => {
          menu.insertAdjacentHTML("beforeend",
            '<li role="option" aria-selected="true" onclick="selectApplication(this)">Another System</li>');
        }""")
        token = main.application_system_for_run.set("QA System")
        self.addCleanup(main.application_system_for_run.reset, token)
        self.assertEqual(self.run_alert()["applications"], ["QA System"])
        expect(self.page.locator("#application-menu [aria-selected=true]")).to_have_text("QA System")

    def test_unknown_application_skips_without_selecting_an_alternative(self):
        token = main.application_system_for_run.set("Missing System")
        self.addCleanup(main.application_system_for_run.reset, token)
        with self.assertRaisesRegex(main.CaseSkipped, "指定應用系統「Missing System」"):
            self.run_alert()
        expect(self.page.locator("#application-menu [aria-selected=true]")).to_have_count(0)


if __name__ == "__main__":
    unittest.main()
