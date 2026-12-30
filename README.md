# agentctl

[Skill 成對實測與週報](docs/daily.md) · 按版本比較有無指引的得分與 Token，將測試用量和日常用量分開。

[Codex 日常工作流程](docs/daily.md) · 可選擇為本機 Git 專案啟用匿名代號、Hook 健康檢查與桌面版 Token 補帳。

[預算管理與自動選擇](docs/budget.md) · `anan-agentctl budget protect` 啟用共用保護。`auto` 預設只預覽，執行前檢查訂閱或單次贈額確認。額度不明即停止，不自動換來源。

[Pi + Codex subscription](docs/pi-adapter.md) · [Matched skillctl review](https://github.com/anan1999/codex-token-lab/tree/main/cases/pi-codex-review)

Try a single text review through Pi with a pinned skill inventory. The optional adapter uses a pre-existing subscription login. Planning and offline fixtures need no model access.

[Harness Adapter v1 · 跨工具串接](docs/harness-v1.md) · [English quickstart](README.en.md) · [Changelog](CHANGELOG.md) · [三專案離線範例](docs/integration.md)

agentctl is an offline CLI for planning coding-agent teams and keeping an execution record. Turn a task summary into an inspectable plan with roles, model and reasoning-effort proposals, and a phase order. A lead agent can dispatch the plan and record what ran, or you can execute a saved plan through an explicitly configured local adapter. The planner uses only the Python 3.10+ standard library.

用一段任務摘要產生可檢查的角色、模型、思考強度與執行順序。可由 Codex 主代理派工及回報，也可用明確指定的本機 adapter 執行已保存的計畫。agentctl 本身無模型服務依賴。

## 從技能版本追到測試結果

搭配 [skillctl](https://github.com/anan1999/skillctl) 和 [Codex Token Lab](https://github.com/anan1999/codex-token-lab)，你可以在計畫中留下技能指紋，並逐次檢查兩個方案的正確率與輸入 token 差異。[執行離線範例](docs/integration.md) 只需要 Python 3.10+ 和三份原始碼，不會呼叫模型。已安裝其他同名工具時，請在獨立虛擬環境使用 `anan-agentctl`。

[查看真實的配對案例](https://github.com/anan1999/codex-token-lab/blob/main/cases/skillctl-review/README.md)。用 `agentctl compare` 核對同一筆技能更新的九次 Codex 審查，九次都答對。相較兩版完整檔案，傳入 skillctl 差異每次少用 10,811 個輸入 Token（37.03%）。相較 Git 差異，平均只少 14 個（0.08%）。案例附逐次用量與離線驗證指令。

## 快速開始

從包含 `pyproject.toml` 的版本安裝後就能呼叫 `agentctl`。

```sh
python -m pip install .
agentctl --version
agentctl plan "新增 CSV 匯出功能"
```

包含套件設定的 Git 版本也可用 `pipx install git+https://github.com/anan1999/agentctl.git@REF` 或 `uv tool install git+https://github.com/anan1999/agentctl.git@REF` 安裝。請將 REF 換成實際的分支、標籤或提交。

也可以在 checkout 內直接執行。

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

## 自動執行已保存的計畫

```text
agentctl run --run-id PLAN_ID --adapter adapter.json
agentctl run --run-id PLAN_ID --adapter adapter.json --task-file task.txt --execute
```

將 PLAN_ID 換成 `plan --save` 傳回的 ID。adapter.json 格式為 `{"argv":["/absolute/path/to/python","/absolute/path/to/demo_adapter.py"]}`。Windows 使用絕對的 `.exe` 路徑，在 JSON 內使用正斜線或將反斜線轉義。可先用 [示範 adapter](examples/demo_adapter.py) 試跑，無需模型帳號。

預設只預覽。執行時才讀取 UTF-8 任務檔，透過標準輸入將任務及角色資料提供給每個 adapter。adapter 的退出碼 0 表示成功。adapter 如需產出審查報告或修改檔案，應明確設定各角色的輸出位置、工作目錄與權限。並行修改請由 adapter 分配獨立工作目錄。agentctl 自動執行時以退出碼判定 adapter 結果，每次呼叫會保留本機耗時。確認實際模型與推理強度的 adapter 可將 `{"actual_model":"MODEL","actual_effort":"high"}` 寫到環境變數 `AGENTCTL_RESULT_FILE` 指向的暫存 JSON。內容上限 4096 bytes，缺少或格式錯誤時維持未知。Token 和費用仍需由執行環境或外部驗收提供。

用 `--max-parallel` 控制同一階段的執行數，`--timeout` 控制單一 adapter 程序的秒數。前一階段失敗會略過後續階段。請只執行自己信任的 adapter，因為它會以目前帳號的權限執行。每份計畫只能自動執行一次。重試時建立新計畫以保留原本結果。

## 評估分級與派工策略

```sh
agentctl benchmark examples/routing-benchmark.json --min-accuracy 1
agentctl recommend-policy --days 30 --min-samples 10
agentctl compare examples/paired-results.json
```

benchmark 讀取人工標記的 JSON 案例，輸出準確率及混淆矩陣。有門檻時未達標會回傳非零退出碼。對你自己的任務，以未參與規則調整的案例驗收。

recommend-policy 在同難度及角色下，對照目前預設與歷史中其他實際模型及強度。每組都須有足夠的終態樣本。成功率是回報結果的觀察值。請再用相同任務、相同驗收方式做配對比較，確認適合你的專案後才預覽調整設定。

compare 比較同一批任務在兩個策略下的外部驗收結果。每筆包含唯一案例 ID、baseline 及 candidate，兩組都需回報 passed。elapsed_ms 和 cost 可省略，平均值只計算兩組都提供該指標的配對。費用請統一幣別或單位。[範例](examples/paired-results.json)是合成測資。

### 直接比較已驗收的計畫

兩組策略各自建立並執行一份計畫。確認使用相同任務、相同起始資料及驗收規格，再分別登記驗收結果。用一個穩定的驗收版本識別碼，例如 `report-tests-v1`，辨識結果所依據的規格。

```sh
agentctl verify BASELINE_ID --passed --verifier report-tests-v1
agentctl verify CANDIDATE_ID --failed --verifier report-tests-v1
agentctl compare pair-manifest.json --from-plans --min-pairs 1 --max-regressions 0
```

把兩個 ID 換成實際的計畫 ID。`pair-manifest.json` 格式為 `[{"id":"case-01","baseline":"BASELINE_ID","candidate":"CANDIDATE_ID"}]`。同一計畫只能出現在清單一次。每組配對必須使用相同的 verifier，驗收結果僅能登記一次。驗收傳回值由你提供，退出碼與 CLI 紀錄無法代替獨立驗收。

新版本的 `run` 記錄從第一階段開始至最後一階段結束的全程耗時，自動保留並行帶來的時間差。若用其他工具執行，或有同口徑的端到端計時，可在 verify 加 `--elapsed-ms N`。費用需用 `--cost N --cost-unit UNIT` 提供，兩邊皆有費用的配對必須使用相同單位。缺少耗時或費用時，對應指標的配對數會減少。

`--min-pairs` 和 `--max-regressions` 是可選的發布門檻。regression 指基準通過而候選未通過，其他案例的改善不會抵銷這個計數。門檻未達時仍輸出結果並回傳非零退出碼。上例刻意用失敗結果展示門檻攔截。

## 用 trial 建立兩組可比較的計畫

```sh
agentctl trial create "修正 CSV 加總" --case csv-sum-01 --level standard --repo . --verifier tests/verify.py
agentctl trial show TRIAL_ID
```

`--repo` 需指向乾淨的 Git 工作樹根目錄。`--verifier` 指向已凍結的驗收腳本或驗收規格。指令記下 Git 提交和該檔案的 SHA-256 指紋，建立基準組及候選組的計畫與配對清單。兩組採用相同的 implementer 和 reviewer 設定，候選組多一位 tester。兩組均分配實作角色，可由同一種模型及強度分別執行。

在各自的工作目錄從同一提交開始，用同一份任務與驗收規格完成兩組執行。trial 不建立工作目錄、不發派 Agent，也不執行驗收腳本。若驗收工具另需資料或依賴，可把它們的雜湊加入單一規格檔並傳入該檔。完成外部驗收後執行 `verify PLAN_ID --passed --verifier-file FILE` 或 `--failed`，讓工具用同一檔案重新比對指紋。也可用 `--verifier HASH` 提供試驗回傳的指紋。最後以 `compare MANIFEST --from-plans` 評估兩組結果。多份試驗清單可用 `--include OTHER_MANIFEST` 併入同一次比較，各案例 ID 必須唯一。核對起始資料和驗收腳本仍與登記時一致。

## 驗證

`python -B -X utf8 -m unittest -v` 使用隔離的暫存設定。若異常中止留下 policy.lock 或 plans/ID.lock，或前次程序殘留的 running，先確認沒有寫入程序再移除對應的空鎖目錄。逾時只約束直接啟動的 adapter 程序，衍生程序由 adapter 負責清理。已有紀錄的計畫請依實際結果補登，或另建計畫重跑。

[Diagnose a stale Codex thread and preview evidence-based skill suggestions](docs/daily.md).

[Use the stable runtime, gated context, project memory and subscription-only routes](docs/daily.md).
