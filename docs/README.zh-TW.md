# WoWs-Mini-Relpay-Ru

[简体中文](../README.md) | **繁體中文** | [Русский](README.ru.md) | [English](README.en.md)

專為俄服《戰艦世界》（**Mir Korabley / Lesta**，`.korablireplay`）寫的小地圖重播渲染工具。

![渲染效果預覽](preview.gif)

---

## 如何使用

1. 前往右側 [Releases](https://github.com/starmiaoa/WoWs-Mini-Relpay-Ru/releases) 下載適合自己的 Windows 版本（提供三種選擇）：
   - **Windows 安裝程式（推薦）**：`WoWs-Mini-Relpay-Ru-vX.Y.Z-Setup-win64.exe`，點開安裝即可，會自動建立開始功能表與桌面捷徑。
   - **免安裝綠色可攜包**：`WoWs-Mini-Relpay-Ru-vX.Y.Z-win64.7z` 或 `WoWs-Mini-Relpay-Ru-vX.Y.Z-win64.zip`，**先解壓縮**到任意資料夾，再雙擊 `WoWs-Mini-Relpay-Ru.exe`。
2. 打開後會自動找到你安裝的俄服正式服 / PT 測試服並列出 `replays` 裡的 `.korablireplay`（如果沒有找到，點一下右上角「選擇目錄」自己指定即可）。
3. 勾選你想產生的場次，或者把 `.korablireplay` 檔案直接拖進視窗裡。
4. 右側選好 16:9 標準解析度（`720p` / 預設 `1K 1920×1080` / `2K` / `4K`）和影格率（預設 **`25fps`**，可選 `25` / `30` / `60` fps；影格率與倍速解耦，調高只會提升畫面流暢度，不會加速戰局進度），點擊 **「開始產生」**。
5. 等進度條跑完，程式會自動打開這次按時間建好的輸出資料夾，影片都在裡面。

> 首次打開時程式會在背景順手從你本機遊戲目錄裡提取一次地圖、圖示和本地化詞庫（大概幾秒鐘），以後就不用再等了。  
> 預設播放速度對齊原專案 `20×` 戰局倍速；想調整倍速（支援 `0.5×` 慢 2 倍至 `4×` 快 4 倍），或改圖層開關、匯出關鍵影格、換主題與語言，點頂部的 **「進階」** 或 **「設定」** 分頁即可。

---

## 相容性與特性

- **完整相容 Mir Korabley `26.11.1` / `26.12.0`**：採用基於結構錨點的 `0x1D` 玩家列表解析方案，可抵禦後續遊戲版本更新造成的欄位偏移。
- **一體化主角狀態與消耗品/勳帶面板**：左下角採用全高三段色血條頂欄（直接顯示艦名與即時血量），向下無縫串聯核心戰績、主角消耗品狀態欄（官方圖示、快捷鍵、剩餘次數、啟動倒數與冷卻進度條）及官方主勳帶統計。
- **即時雙向交火傷害明細**：右下角雙欄即時統計「我對誰造成了多少傷害」與「誰對我造成了多少傷害」（依單艦傷害排行，含總交火船數與合計傷害，且可在 GUI「進階」分頁或 CLI 獨立開關）。
- **精準單艦雷達/水聽探測圈與更清晰的小地圖船名**：自動依單艦變體半徑繪製小地圖雷達/水聽探測圈，並最佳化小地圖艦名為無描邊純色清晰顯示。
- **提前離場重播準確處理**：自動偵測主視角於戰局結束前退出對局的情況，結尾顯示中性的「重播結束」橫幅與退出時比分（若 Block 1 中已記錄官方戰後結果則於副標題同步註明），不再根據中途比分猜測勝負。

---

## 遊戲、中文化 mod 或軟體更新了怎麼辦？

不用重新下載折騰，大多數更新在軟體裡點一下就能完成：

- **遊戲大版本更新後**：打開軟體 → 切到 **「設定」** → 點 **「重新同步目前客戶端資料」**（幾秒完成）。
- **只是更新了中文化 mod 船名**：切到 **「設定」** → 點 **「僅更新中文化詞庫」**（1 秒完成）。
- **軟體本身有新版本時**：切到 **「關於」** → 點 **「檢查更新」**，發現新版後直接點 **「快速拉取更新」** 即可自動下載並套用最新 GitHub Release（保留本機 `data/` 快取與 `output/` 影片）。

如果是非常少見的底層大改導致協議解析報錯，可以參考 [UPDATING.md](../UPDATING.md) 裡的排查說明，或者直接提 Issue 並附上一場新版 `.korablireplay`。

---

## 開發者原始碼執行與命令列

如果你想改程式碼或者用命令列批次跑，推薦使用 [uv](https://docs.astral.sh/uv/)（依賴裡已經自帶獨立 FFmpeg，不需要設定系統環境變數）：

```powershell
git clone https://github.com/starmiaoa/WoWs-Mini-Relpay-Ru.git
cd WoWs-Mini-Relpay-Ru
uv sync --extra dev

# 1. 啟動圖形介面
.\.venv\Scripts\korabli-minimap.exe gui

# 2. 從本機俄服客戶端同步資料
.\.venv\Scripts\korabli-minimap.exe sync --game-dir "D:\Games\Korabli"

# 3. 命令列直接渲染單個重播
.\.venv\Scripts\korabli-minimap.exe render "D:\Games\Korabli\replays\xxx.korablireplay" `
  -o "output\battle.mp4" --resolution 1920x1080 --fps 25 --speed 1.0 --lang zh_TW

# 4. 只解析查看戰報資訊（不出影片）
.\.venv\Scripts\korabli-minimap.exe inspect "D:\Games\Korabli\replays\xxx.korablireplay"

# 5. 打包免環境綠色版 EXE 與發布壓縮包（ZIP / 7z）
.\.venv\Scripts\python.exe scripts\build_release.py

# 6. 執行自動化測試
.\.venv\Scripts\pytest.exe -v
```

---

## 致謝

- 畫面佈局與渲染思路參考了 [WoWs-Builder-Team/minimap_renderer](https://github.com/WoWs-Builder-Team/minimap_renderer)
- 側邊艦隊面板風格參考了 BattleFrame 的 Tactical-Tech 模組
- 中文船名與字體預設讀取玩家本機安裝的本地化 mod（如 澪刻 LocalizedKorabli）

---

## 開源授權

本專案採用 [GNU General Public License v3.0 (GPL-3.0)](../LICENSE) 授權條款開源。
