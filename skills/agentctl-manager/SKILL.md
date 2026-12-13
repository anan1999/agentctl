---
name: agentctl-manager
description: 開發前規劃多代理分工，依難度選擇子代理模型與思考強度，或查詢、修改及回復 agentctl 角色設定。一般問答及已分派的子任務不啟動新團隊。
---

# 開發分工

主代理先確認使用者範圍、既有技能與腳本、可動用的子代理名額。用 list_agent_models 核對本次可用模型及強度。以不含機密的任務摘要執行，已知檔數可加 --files N。

    python -B -X utf8 "$HOME/Documents/ChatGPT/agentctl/agentctl.py" plan "任務摘要" --slots 3 --save

--slots 填 1 到 3 個子代理名額。預設模型是本機設定。若與環境不符，把可用清單寫入暫存 JSON（模型名稱對應支援強度陣列），加 --models 路徑 重算。核對 fallback，說明替代或降級。若無法指定模型則沿用環境預設並說明。缺工具或無名額時說明限制，按相同責任手動規劃。

分類僅供輔助。依實際風險、相依性與使用者要求，用 --level simple、standard、complex 或 critical 修正並說明。先簡述分工、模型與強度，將各角色對應到具體檔案和驗收條件。主代理負責未分派工作，小改動親自實作後交 reviewer。僅規劃的要求到此為止。

執行開發時依 phase 先後呼叫 spawn_agent，指定 model、reasoning_effort 和 fork_turns="none"，只傳必要背景、權限邊界與檔案，子代理不再分派。同階段無相依性才並行。等變更完成後才交獨立唯讀審查。名額不足時重用合適代理或由主代理接手，保留獨立檢查。主代理整合並重跑驗收。區分已規劃、已啟動及已驗證，計畫不授予部署或提交權限。

管理時以 list 查看設定，doctor 檢查結構，history 查最近 20 筆已保存計畫。修改前將 list 匯出為 UTF-8 JSON，編輯副本後用 configure FILE 預覽，回復用 rollback 預覽。確認符合要求才以同一命令加 --apply TOKEN 套用，再執行 doctor 和代表性 plan。不要把計畫當成模型使用量或執行成功紀錄。
