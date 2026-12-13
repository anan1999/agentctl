# agentctl

用 Python 3.10+ 規劃 Codex 子代理，不需額外套件。主代理沿用目前對話的模型，負責切分檔案、整合及驗收。此 CLI 離線產生建議，Codex 透過 agentctl-manager 執行分派。單獨執行 CLI 不會啟動模型。

## 在 PowerShell 使用

```powershell
$ctl = "$HOME/Documents/ChatGPT/agentctl/agentctl.py"
python -B -X utf8 $ctl plan "修正 README 錯字"
python -B -X utf8 $ctl plan "跨模組重構報表" --files 8 --slots 2 --save
python -B -X utf8 $ctl history
python -B -X utf8 $ctl doctor
```

| 難度 | 實作 | 測試 | 最後審查 |
|---|---|---|---|
| simple | 主代理 | 主代理 | gpt-6-luna low |
| standard | gpt-6.2-sol medium | 主代理 | gpt-6.2-sol medium |
| complex | gpt-6.2-sol high | gpt-6-luna medium | gpt-6.3-astra high |
| critical | gpt-6.3-astra xhigh | gpt-6.2-sol high | gpt-6.3-astra xhigh |

中英文規則會優先檢查高風險操作，再看跨模組、遷移或至少六個檔案等訊號。判斷不明時預設 standard。關鍵字可能漏判或誤判，可加 --level complex 等選項修正。phase 表示先後順序，--slots 限制同階段子代理數為 1 至 3。reviewer 在最後獨立執行。計畫不包含執行授權。

模型清單是本機快照。可用 --models models.json 提供本次能力，例如 `{"gpt-6.2-sol":["low","medium","high"]}`。先找同強度，再找較高強度，最後才降低。fallback 為 true 時比較 preferred 與實際建議。主代理需在派工前核對環境。

## 管理角色及版本

```powershell
python -B -X utf8 $ctl list | Out-File -Encoding utf8 policy-edit.json
# 編輯副本的 roles、levels 或 models，核對預覽前後差異
python -B -X utf8 $ctl configure policy-edit.json
python -B -X utf8 $ctl configure policy-edit.json --apply <替換成預覽的token>
python -B -X utf8 $ctl rollback
python -B -X utf8 $ctl rollback --apply <替換成回復預覽的token>
```

設定存於 ~/.config/agentctl/policy.json，最多保留 20 個舊版。寫入使用排他目錄 policy.lock。異常中止後若仍鎖定，先確認沒有寫入程序再移除空鎖目錄。--save 在 plans/ 留下計畫，省略原始任務文字，保留角色說明，請勿把敏感資訊寫入設定。history 顯示最近 20 筆，舊檔不會自動清除。全域選項 --home DIR 和 --json 放在子命令之前。

## 驗證

在本目錄執行 `python -B -X utf8 -m unittest -v`。測試使用隔離的暫存設定。Codex 技能來源位於 ~/.local/share/skillctl/authored/agentctl-manager，以 ~/.config/skillctl/agentctl-manager.json 管理，與 CLI 程式碼分開。
