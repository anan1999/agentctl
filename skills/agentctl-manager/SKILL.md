---
name: agentctl-manager
description: 開發前規劃多代理分工，依難度、可用模型與技能分派，記錄實際執行結果，管理或回復 agentctl 角色設定。一般問答及已分派的子任務不啟動新團隊。
---

# 開發分工與驗收

主代理先核對使用者範圍、既有腳本、可用子代理名額與 list_agent_models。使用目前專案的 agentctl.py 或本機安裝位置。以下是 PowerShell 範例，在其他環境替換路徑。摘要不放機密。

    $ctl = "$HOME/Documents/ChatGPT/agentctl/agentctl.py"
    $mgr = "$HOME/.codex/skills/skillctl-manager/scripts/manage.py"
    python -B -X utf8 $mgr list --target Codex | python -B -X utf8 $ctl plan "任務摘要" --skills - --slots 3 --save

無 skillctl 時略過管線及 --skills。技能建議只供比對，按管理狀態及適用範圍核實後才讀取。已知變更範圍可加 --files、--modules、--dependencies。--slots 填 1 至 3。若預設模型與本次可用能力不符，先用暫存 JSON 將可用模型名稱對應至強度陣列，加 --models 路徑。核對 fallback 和 downgraded，說明替代或降級。若不能接受降級用 --strict。沒有可用模型或工具時說明限制並手動規劃。

依風險核對分級，必要時用 --level simple、standard、complex 或 critical 修正並說明。先簡述角色、模型與強度，指定各自檔案和驗收條件。主代理承接其餘工作。只要求規劃時停在此處。

依 phase 分派，使用 spawn_agent，指定 model、reasoning_effort 和 fork_turns="none"，只傳必要背景與權限邊界，子代理不再分派。同階段沒有相依時才並行。實作結束後交獨立唯讀審查，主代理整合並重跑驗收。名額不足時重用合適代理或主代理接手。計畫不授予部署或提交權限。

記下 --save 的 id。只有確認啟動後才以 record ID ROLE running --model MODEL --effort EFFORT 記錄，不確定的選項省略。依實際結果執行 record ID ROLE succeeded 或 failed。未啟動而確定略過的角色用 skipped。前階段全數結束才記錄下一階段。stats --days 30 僅統計已回報的狀態，不推算用量或費用。記錄失敗時回報缺口，不補造結果。

用 roles list、models list、list 查看角色、模型、完整設定。roles set、roles remove、configure FILE 或 rollback 先預覽，再於授權範圍內用同一命令加 --apply TOKEN，並用 doctor 和代表性 plan 核對。history 顯示最近更新的 20 份計畫。


有明確授權且使用者已提供可信本機 adapter 時，可用 run --run-id ID --adapter PATH 預覽，再加 --task-file PATH --execute 執行。adapter 需自行處理權限、工作目錄與產出。若已透過原生 Codex 工具派工，依實際結果使用 record。

用 benchmark CASES --min-accuracy N 重播人工標記的分級案例。compare FILE 比較同一批任務的品質、耗時、費用及覆蓋率。recommend-policy --days 30 --min-samples 10 僅使用可確認實際模型與強度的結果。建議先以配對樣本驗證，經授權再預覽設定變更。不以觀察成功率宣稱因果關係。

用同一任務與驗收規格比較兩種策略時，各用獨立的計畫 ID。完成外部驗收才使用 verify ID --passed 或 --failed，並提供 --verifier 規格版本。compare FILE --from-plans 接收 id、baseline 計畫 ID、candidate 計畫 ID 的陣列。執行成功不能直接登記為驗收通過。費用未知時保留缺值，具明確門檻時可加 --min-pairs 和 --max-regressions。

要測試增加測試 Agent 的效果，可先用 trial create TASK --case ID --repo DIR --verifier FILE 建立兩組計畫。確認各組從同一提交、使用相同任務及驗收規格。用 trial 回傳的 verifier 指紋登記各組驗收。使用 compare MANIFEST --from-plans 評估，保存樣本數和費用覆蓋率。
