# agentctl 0.2.0

Offline team planning and execution records for coding agents. Python 3.10+, standard library only.

用一段任務摘要產生可檢查的角色、模型、思考強度與執行順序。主代理或使用者負責派工和回報。CLI 不會啟動模型、讀取聊天紀錄或自動上傳資料。

## 快速開始

```sh
git clone https://github.com/anan1999/agentctl.git
cd agentctl
python agentctl.py doctor
python agentctl.py plan "開發一套多 Agent 管理工具" --modules 3 --slots 2 --save
python agentctl.py history
```

這個範例會分為 complex。第一階段讓 implementer 和 tester 分別負責程式和測試，第二階段由 reviewer 檢查整合後的變更。主代理保留目前對話的模型，負責分配檔案及最終驗收。實際分派前請核對模型、強度及權限。

| 難度 | 實作 | 測試 | 獨立審查 |
|---|---|---|---|
| simple | 主代理 | 主代理 | gpt-6-luna low |
| standard | gpt-6.2-sol medium | 主代理 | gpt-6.2-sol medium |
| complex | gpt-6.2-sol high | gpt-6-luna medium | gpt-6.3-astra high |
| critical | gpt-6.3-astra xhigh | gpt-6.2-sol high | gpt-6.3-astra xhigh |

分級使用中英文規則。高風險操作優先。跨模組重構、多代理開發、至少六個檔案、三個模組、三個相依項或有相依的兩個模組皆會提高難度。檔案、模組與相依項數由呼叫者用 --files、--modules、--dependencies 提供。可用 --level 修正誤判，detected 和 reasons 保留原始判斷。--slots 只限制同階段的子代理數（1 至 3）。角色說明中的唯讀要求需由執行環境落實。

## 模型與成本

`python agentctl.py models list` 顯示本機設定，請使用 --models 傳入本次平台實際支援的能力。以下費用是示範用的相對權重。

```sh
echo '{"fast":["medium"],"deep":["medium","high"]}' > models.json
echo '{"fast":1,"deep":5}' > costs.json
python agentctl.py plan "新增 CSV 匯出" --models models.json --strategy economy --costs costs.json --strict
```

優先找相同強度，其次是最近的較高強度，最後才降級。balanced 在同強度優先選原模型，economy 依提供的相對成本排序，須涵蓋全部可用模型。fallback 表示建議與原設定不同，downgraded 表示降低強度。--strict 拒絕降級。不同模型同名強度不保證相同品質。

## 角色及版本管理

```sh
python agentctl.py roles list
python agentctl.py roles set researcher "核對官方文件與版本差異" --level standard --model gpt-6.2-sol --effort medium
python agentctl.py roles remove implementer --level standard
```

上面是獨立的預覽範例。先核對 before、after，重跑要套用的命令並附上 `--apply TOKEN`，以預覽傳回值替換 TOKEN。set 改全域描述，指定難度再綁定該級的模型與強度。remove 不指定難度會刪除角色及所有綁定。每級最多 12 個角色，必須保留 reviewer。內建九個角色，只有各級選中的角色會列入計畫。

用 `list` 匯出完整 UTF-8 JSON，編輯副本後以 `configure FILE` 預覽，或以 `rollback` 預覽回復，均使用同樣的套用方式。最多保留 20 個舊版。已自訂的設定不會被新版預設值覆蓋。

## 記錄執行

以下以 standard 為例。將 PLAN_ID 換成 --save 傳回的 id，在各事件實際發生後逐一執行。請填入實際選定的模型與強度，未知時省略選項。

```sh
python agentctl.py plan "新增 CSV 匯出" --level standard --save
python agentctl.py record PLAN_ID implementer running --model gpt-6.2-sol --effort medium
python agentctl.py record PLAN_ID implementer succeeded
python agentctl.py record PLAN_ID reviewer running
python agentctl.py record PLAN_ID reviewer succeeded
python agentctl.py stats --days 30
```

未啟動可記 skipped，running 後可記 succeeded 或 failed。終態不可覆寫，各階段結束後才能開始下一階段。execution 只存明確回報的執行資料，時間是 UTC 登記時間。stats 依角色最近一次狀態更新時間統計，略過未回報的計畫。history 顯示最近更新的 20 份計畫。資料預設存於 ~/.config/agentctl，舊檔不會自動清除。計畫不存原始任務，角色說明請勿放入機密。全域選項 --home DIR、--json 放在子命令之前。

## Codex 與 skillctl

範例技能在 [skills/agentctl-manager](skills/agentctl-manager/SKILL.md)。依安裝位置調整呼叫路徑。搭配 [skillctl](https://github.com/anan1999/skillctl) 時，可直接串接清單，避免把含私人路徑的原始清單存進專案。

```powershell
python -B -X utf8 "$HOME/.codex/skills/skillctl-manager/scripts/manage.py" list --target Codex | python agentctl.py plan "跨模組重構並做固定測資驗收" --skills -
```

也可傳 --skills FILE。只推薦 current、local-only 且符合明確名稱或 [關鍵字規則](skill_catalog.py) 的技能。只保留名稱、建議角色和匹配方式。角色未排入時交主代理核對。CLI 不會安裝或執行技能。

## 驗證

`python -B -X utf8 -m unittest -v` 使用隔離的暫存設定。若異常中止留下 policy.lock 或 plans/ID.lock，先確認沒有寫入程序再移除對應的空鎖目錄。
