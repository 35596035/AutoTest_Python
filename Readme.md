# DAM+ 網頁功能點擊測試

測試網頁左上角會顯示目前提交最近的可達 Git 標籤，例如「版本 1.0.0」。Windows 執行檔會顯示封裝當下的版號。

## Windows 執行檔

雙擊專案根目錄的 `DAM-Test.exe`，本機測試台會自動在預設瀏覽器開啟。選好測試分類並按「開始測試」，再於 Playwright 開啟的 Chrome 視窗手動輸入驗證碼並登入。測試期間請保持執行檔的終端機視窗開啟。

執行檔內含 Python 與程式套件，測試使用電腦已安裝的 Google Chrome。站台與帳號設定可從執行檔旁的 `.env` 讀取，也可在測試台填寫。執行紀錄和截圖會存入同層的 `screenshots`，保留期限預設七天。

修改程式後，可以在 Windows 重新封裝。製作方式使用 [Playwright 的 PyInstaller 封裝流程](https://playwright.dev/python/docs/library#pyinstaller)。

```powershell
python -m pip install -r requirements-web.txt "pyinstaller>=6.21,<7"
python build_exe.py
```

## Docker 啟動

在專案根目錄使用 Docker Desktop 的 Linux 容器模式，或已安裝 Docker Engine 及 Compose 2.24 以上的環境。

```powershell
docker compose up --build -d
```

開啟 [測試台](http://127.0.0.1:8765/)，選取分類並開始測試。在結果頁點「開啟測試瀏覽器」，或直接開啟 [容器瀏覽器](http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale)。看到 DAM 登入頁後，手動輸入驗證碼並登入。兩個連接埠都僅開放給本機。

Compose 會在啟動時讀取同層的 `.env`。也可以直接在測試台輸入站台、帳號、網域及密碼。容器內建 Chromium，並需要能連線到 DAM 站台。容器時區預設為 `Asia/Taipei`，可用 `DAM_TZ` 調整。 [Playwright Docker 文件](https://playwright.dev/python/docs/docker)

執行紀錄、截圖與上次設定存放在 Docker 的 `screenshots` 資料卷。可用下列命令匯出紀錄及停止測試台。

```powershell
docker compose cp dam-test:/app/screenshots ./docker-screenshots
docker compose down
```

## 本機測試網站

```powershell
python -m pip install -r requirements-web.txt
python web_app.py
```

開啟 [本機測試台](http://127.0.0.1:8765/)。在頁面填寫站台網址、測試帳號與密碼，選擇測試分類後按「開始測試」，再到測試開啟的 Chrome 視窗手動輸入驗證碼並登入。測試台一次執行一組測試。所選分類會一併執行對應的新增、編輯、刪除及 DAM 規格案例。

設定頁和結果頁右上角可切換「淺色」或「深色」。首次開啟時跟隨系統外觀，手動切換後會記住此瀏覽器的選擇。

桌面版上方可切換「執行測試」及「歷史紀錄」。設定頁可用分類或案例名稱搜尋，按分類旁的案例數展開明細，也能一次全選或清除分類。「開始測試」旁會顯示本次選取的分類數及所含案例數。

每個分類旁的「截圖」預設勾選。按「開始測試」會依各分類勾選儲存案例畫面、成功提示及操作結果。按「無截圖測試」會對這次選取的全部分類停用截圖，並保留通過、失敗與略過原因。關閉個別分類的截圖後，該分類仍會照常執行。

測試成功啟動時會自動儲存設定。下次可按「套用上次設定」，帶入站台、帳號、網域、角色、分類、截圖、應用系統及接收者，再視需要調整後啟動。測試密碼和變更用密碼須當次填寫或依原條件沿用環境設定。

首次失敗的案例會從首頁重新執行一次。報告保留首次失敗與重試的明細，並以重試結果計數。首次略過的案例直接記錄原因；若首次失敗而重試因測資不足等原因略過，案例仍計為失敗。

在「測試範圍」旁可選擇系統管理員、安控管理員、稽核人員或使用者。選定角色後，只會顯示並執行該角色適用的分類。預設「全部分類」會顯示所有分類。登入時請使用符合所選角色的測試帳號。

按「排程與告警」旁的「設定」可填入接收者的完整帳號或 Email。選取該分類並按「開始測試」時，可指定這次使用的應用系統。測試會使用完整名稱比對，找不到指定系統或接收者時會在報告註明原因。應用系統留白會採用原有選擇方式，排程接收者留白會沿用登入帳號。

頁面會從目前的環境變數或 `.env` 帶入預設網址、帳號與網域。下列設定會將帳號及網域分別帶入兩個欄位。

```dotenv
TEST_USERNAME=helen.chen
COMPANY_NAME=abc.com
```

Playwright 會在 DAM 登入頁的下拉選單選取 `COMPANY_NAME` 指定的完整網域，再填入 `TEST_USERNAME` 與測試密碼。找不到指定網域時，執行紀錄會顯示原因。網域留白時會保留登入頁目前選項。

畫面顯示「已讀到環境密碼」時，使用預設站台、帳號與網域即可留白。測試台會在送出後沿用環境密碼，並讓輸入欄保持空白。勾選「變更密碼或第一次使用者登入」後，必須填寫變更用密碼才能開始測試。實際密碼變更由使用者在 DAM 站台登入流程完成。表單上的密碼欄位可以切換顯示，設定只用於當次執行。

完成後會自動顯示通過、失敗與略過案例，可點選案例截圖、成功提示或操作結果圖在頁面內預覽。在預覽中可按「上一張」、「下一張」或鍵盤左右方向鍵切換目前篩選範圍的圖片。「執行紀錄」會讀取 `screenshots/` 既有的 `summary.json`，即使命令列產生的報告也能查看。結果和圖片保存在原本的資料夾，因此這版啟動時無需 MySQL。

測試台會在啟動和開啟執行紀錄時清理超過七天的紀錄與截圖。網頁測試以完成或中止時間計算，命令列報告以 `summary.json` 的修改時間計算。可在啟動時調整保留天數，例如保留十四天。

```powershell
python web_app.py --retention-days 14
```

### 參考畫面後續待補

| 項目 | 待補內容 |
| --- | --- |
| 單一案例執行 | 目前按分類執行。待執行器支援案例識別碼及前置依賴後，加入逐項勾選與分類部分選取。 |
| 匯入腳本 | 支援貼上文字和匯入 `.txt`、`.md`。先預覽文字對應到哪些現有案例，並提示無法對應的項目。 |
| 權限測試策略 | 目前可依手動選擇的角色篩選測試分類。待補登入後的角色權限驗證、「無權限時略過」設定，以及驗證允許和拒絕的案例。 |
| 接收者設定條件 | 支援單一案例選取後，依實際所選的排程或告警案例決定是否需要接收者。 |
| 結果明細格式 | 補上各案例的操作步驟、預期結果與實際結果欄位。現有明細可查看斷言、錯誤與截圖。 |
| 端到端測試覆蓋 | 待確認測資與預期結果後，補上報表匯出、法規套用、事件結案、簽核執行，以及排程儲存、啟用與寄送驗證。 |

參考畫面另列帳號管理、角色權限及敏感資料遮罩。現行系統管理測試範圍是稽核日誌。

## 命令列執行

使用既有的 `.env` 與 Chrome 執行 `main.py`。程式會選取設定的網域並填入測試帳號與密碼，請在開啟的 Chrome 視窗輸入驗證碼並按「登入」。登入後會依功能順序自動操作。

直接執行 `python main.py` 會跑全部分類，包含 DAM 規格書案例，並各新增及儲存一筆測試報表、圖表、資料集和條件集。新增、編輯、刪除案例會另外建立臨時資料，編輯後核對識別碼，再刪除該案例建立的資料並重新查找確認。指定 `--category` 時，可以加上 `--crud` 執行對應的新增、編輯、刪除案例，或用既有的 `--create-report`、`--create-chart`、`--create-classification` 執行會保留結果的新增案例。

```powershell
python -m pip install playwright python-dotenv
python main.py --list
python main.py
python main.py --category reports --category charts
python main.py --category reports --create-report
python main.py --category charts --create-chart
python main.py --category classification --create-classification
python main.py --category dashboards --category reports --category charts --category classification --category regulations --crud
python main.py --category reports --category classification --category alerts --dam-spec
python main.py --category alerts --dam-spec --recipient-account qa@example.test
```

| 分類 | `--category` | 驗證內容 |
| --- | --- | --- |
| 首頁與側邊選單 | `home` | 收合、展開、回首頁 |
| 儀表板 | `dashboards` | 等資料庫狀態儀表板載入後截圖，另驗證臨時儀表板的新增、改名及刪除 |
| 報表查詢 | `reports` | SQL 執行報表、回傳值查詢，以及報表新增、改名及刪除 |
| 統計圖表 | `charts` | 搜尋並開啟 SQL 執行次數趨勢圖，核對資料庫使用者的分組筆數，以及圖表新增、改名及刪除 |
| 資料分類 | `classification` | 資料集與條件集清單，以及各自的新增、改名及刪除 |
| 法規 | `regulations` | 法規清單，以及臨時法規的新增、改名及刪除 |
| 排程與告警 | `alerts` | 排程類型切換與取消、週期告警時間預覽、即時告警觸發條件草稿及歷史紀錄 |
| 事件管理 | `events` | 事件審核、審核歷程及處理中／結案狀態篩選 |
| 簽核流程 | `approval` | 簽核流程清單、草稿輸入、知會預設值及取消 |
| 系統管理 | `system` | 稽核日誌清單 |

每次執行會在 `screenshots` 下建立含時間戳記的資料夾，依分類儲存畫面，並在 `summary.json` 記錄通過、失敗和略過的案例。可用 `--output` 指定輸出位置，使用 `--login-timeout` 調整登入等待秒數。若站台未提供系統資源或節點資源儀表板，對應案例會標記為略過。個別案例失敗後會繼續執行，整次執行以結束碼 `1` 回報失敗。

新增或刪除完成後，程式會等網站右下角的成功提示顯示，再另外截取當前視窗。以報表為例，`reports/report-crud-create-status.png` 和 `reports/report-crud-delete-status.png` 分別記錄創建及刪除成功。儀表板、圖表、資料集及條件集也使用相同命名方式。法規頁透過清單更新呈現結果，會截取新增後找到該筆資料、刪除後查無該筆資料的清單。`summary.json` 的 `status_screenshots` 和 `result_screenshots` 分別記錄提示及清單截圖路徑，`screenshot` 記錄案例最後的畫面。操作截圖取得失敗時，測試仍會繼續核對資料，並在 `operation_screenshot_errors` 記下原因。

新增報表會從人、事、時、地、物各隨機加入一個欄位，以過去 30 分鐘執行查詢，再以含時間戳記的名稱儲存。程式會重新開啟報表核對設定，在該次執行資料夾下儲存 `reports/create-report.png`，並在 `summary.json` 記錄報表名稱、所選欄位及查詢時段。

新增圖表會建立直條圖，從「欄位與資料集」的「人」將「資料庫使用者」拖到 X 軸，再將「次數」拖到 Y 軸。選擇過去 30 分鐘後重整，儲存並重新開啟圖表核對兩軸。這個站台重新開啟圖表時會顯示預設的過去 15 分鐘。程式會在該次執行資料夾下儲存 `charts/create-chart.png`，並在 `summary.json` 記錄圖表名稱、軸欄位及兩個時段。

圖表筆數案例會重整相同設定的直條圖，逐組核對查詢回應中的繪圖數列、資料表格和畫面上的「檢視圖表資料」。無資料或合計為零時會在結果記錄略過原因。筆數或回應格式不符時會判為失敗。

資料分類新增案例會將資料集的「欄位」選為「資料庫使用者」，加入自訂資料 `test`。條件集會把「資料庫使用者」拖入條件區，將 `IS` 改成 `EXIST`。兩筆資料以含時間戳記的名稱儲存，再從各自的清單重新開啟核對。核對後回到清單，把該筆名稱填入「搜尋」，確認只顯示該筆資料再截圖。執行資料夾會保留 `classification/create-dataset.png`、`classification/create-filter-set.png` 及 `summary.json`。

## DAM 規格書案例

直接執行 `python main.py`，或在測試台勾選報表查詢、資料分類及排程與告警，即會執行各分類的 DAM 規格案例。使用命令列指定分類時，加上 `--dam-spec` 即可一併執行。新增案例依據 [DAM+ 測試規格書](https://app.notion.com/p/DAM-4327efec525380a3b46dfcb06aa8018d?source=copy_link)。

| 分類 | 驗證內容 |
| --- | --- |
| 報表查詢 | 複製 SQL 執行報表，核對 `(copy)` 和成功提示，補齊人、事、時、地、物欄位後重新開啟。以相同的固定起訖時間測試欄位加減號、自訂條件、資料集 `IN SET`／`NOT IN SET`、條件集、修改引用值、移除後回到基準，以及儲存後重開。 |
| 資料分類 | 從 DAM 下拉選單讀取五個分類的欄位，逐欄建立帶當次時間戳記的資料集，重新開啟核對欄位。另檢查切換欄位時清空前一個欄位的選取值。 |
| 排程與告警 | 週期性及一次性排程各填寫一張草稿，核對排程設定、CSV 發送設定、接收者及總覽後取消。實際儲存寄送排程、啟用、執行及歷史紀錄驗證會列為略過。 |

報表查詢前會先將結果表格右下角的「每頁顯示數量」設為 1000。在測試網頁按「報表查詢」旁的「設定」，依測試瀏覽器的時區輸入絕對開始與結束時間，再按「套用設定」。此時段用於「規格書｜複製報表、套用條件與核對查詢結果」。兩欄皆留白時，先查固定的 15 分鐘，查無資料時延長至同一結束時間的 24 小時。

若筆數達到 `REPORT_ROW_LIMIT`，固定結束時間並在原查詢區間內縮短時段，找到有資料且低於門檻的時段後，再逐筆核對。指定的時段、每次查詢的時段與筆數，以及最後核對的時段，會分別寫入 `summary.json` 的 `requested_time_range`、`baseline_attempts` 和 `time_range`。指定區間查無資料或以分鐘為單位仍找不到可用時段時，結果會註明略過原因。

```powershell
python main.py --case reports/dam-report-filters --report-start 2026-12-29T10:00 --report-end 2026-12-29T11:00
```

每個欄位需要至少一筆應命中及一筆應排除的紀錄，測試會優先驗證「資料庫客戶端 PORT」。比較時核對查詢回應及畫面總筆數，也逐筆比對報表紀錄識別值。同筆數但紀錄不同、後端回報分片失敗或查詢逾時，皆會判為失敗。測資不足或規格尚未定義的空值行為，會在 `summary.json` 的子案例明細標示原因。

建立單值資料集或修改參照的資料集時，「SQL 執行狀態」和「時」分類欄位會從「可選資料」選取與報表基準相同的值。若清單找不到該值，對應子檢查會記錄略過原因。

規格書案例會在清理時核對測試資料的名稱及識別碼。摘要中的 `data.checks` 記錄個別斷言與清理結果，操作成功提示會依序截圖。已執行的略過案例也會保留當時的頁面截圖，原因會顯示在案例明細。規格書的「建立簽核設定」目前只有章節標題，簽核仍使用既有的草稿案例。

## 原有的錄製工具筆記

前置動作+套件說明
```bash
python -m pip --version
python -m pip install playwright
```
- ocr 透過tesseract.exe來辨識簡易圖片內容 (因效果不好暫時改為手動輸入驗證碼)
- path 建立資料夾套件
- palywright 自動化測試關鍵套件, 且搭配codegn參數, 使用錄製操作完成自動化測試需求

輸出檔案, 並開始錄製
- 加入 `--ignore-https-errors` 參數，告訴 Playwright 強制忽略憑證錯誤即可
```python
python -m playwright codegen --channel=chrome --ignore-https-errors -o 120_v1.py https://192.168.170.120:32000/login
```
