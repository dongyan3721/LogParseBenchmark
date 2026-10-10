-- ============================================================================
-- 01_repo_overview.sql
-- 分软件总览: 每个开源软件提供了多少条日志模板、槽位分布、钩子覆盖情况
--
-- 用法:
--   sqlite3 data/knowledge_base.db < scripts/sql/01_repo_overview.sql
--   sqlite3 -header -column data/knowledge_base.db < scripts/sql/01_repo_overview.sql
--
-- 指标说明:
--   total_templates  该软件入库的日志模板总数 (按 log_entries 行数计)
--   uniq_templates  去重后的唯一模板数 (同一模板可能出现在多个代码位置)
--   slot_total       全部模板的槽位总数 (所有 <*> 之和)
--   zero_slot        0 槽模板数 (纯静态日志, 无需 LLM 填充)
--   with_slot        有槽位模板数 (需要钩子才能生成日志行)
--   hooked           已有持久化钩子的模板数
--   unhooked         尚无钩子的模板数 (待 LLM 填充)
--   hook_rate        钩子覆盖率 = hooked / with_slot
-- ============================================================================

.headers on
.mode column
.width 16 10 10 8 8 10 10 10 10 10 18

SELECT
    e.repo                                                        AS repo,
    COUNT(*)                                                      AS total_templates,
    COUNT(DISTINCT e.template)                                    AS uniq_templates,
    SUM(e.param_count)                                            AS slot_total,
    SUM(CASE WHEN e.param_count = 0 THEN 1 ELSE 0 END)            AS zero_slot,
    SUM(CASE WHEN e.param_count > 0 THEN 1 ELSE 0 END)            AS with_slot,
    SUM(CASE WHEN h.log_id IS NOT NULL THEN 1 ELSE 0 END)         AS hooked,
    SUM(CASE WHEN e.param_count > 0
              AND h.log_id IS NULL THEN 1 ELSE 0 END)             AS unhooked,
    ROUND(
        100.0 * SUM(CASE WHEN h.log_id IS NOT NULL THEN 1 ELSE 0 END)
        / NULLIF(SUM(CASE WHEN e.param_count > 0 THEN 1 ELSE 0 END), 0),
    1)                                                            AS hook_rate_pct
FROM log_entries e
LEFT JOIN slot_hooks h ON h.log_id = e.log_id
GROUP BY e.repo
ORDER BY total_templates DESC;