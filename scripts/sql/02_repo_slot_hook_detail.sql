-- ============================================================================
-- 02_repo_slot_hook_detail.sql
-- 分软件 x 槽位数 的钩子覆盖明细 (细粒度定位哪些槽位数还没被 LLM 覆盖)
--
-- 用法:
--   sqlite3 -header -column data/knowledge_base.db < scripts/sql/02_repo_slot_hook_detail.sql
--
-- 输出含义:
--   templates            该 (软件, 槽位数) 组合下的模板数
--   hooked               其中已有持久化钩子的模板数
--   unhooked             尚无钩子的模板数
--   missing_slots        仍待 LLM 填充的槽位总数 (= unhooked templates * 槽位数)
-- ============================================================================

.headers on
.mode column
.width 16 8 10 10 10 14

SELECT
    e.repo                                        AS repo,
    e.param_count                                 AS slots,
    COUNT(*)                                      AS templates,
    SUM(CASE WHEN h.log_id IS NOT NULL THEN 1 ELSE 0 END)
                                                    AS hooked,
    SUM(CASE WHEN e.param_count > 0
              AND h.log_id IS NULL THEN 1 ELSE 0 END) AS unhooked,
    SUM(CASE WHEN e.param_count > 0
              AND h.log_id IS NULL
             THEN e.param_count ELSE 0 END)       AS missing_slots
FROM log_entries e
LEFT JOIN slot_hooks h ON h.log_id = e.log_id
GROUP BY e.repo, e.param_count
ORDER BY e.repo, e.param_count;