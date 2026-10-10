-- ============================================================================
-- 04_pending_templates.sql
-- 待补钩子清单: 列出所有"有槽位但尚无持久化钩子"的模板 (即必须走 LLM 请求的集合)
-- 用于配合 run_normal_distribution.py --unset 抽样, 或人工评估 LLM 调用量
--
-- 用法:
--   # 查看待补最多的软件
--   sqlite3 -header -column data/knowledge_base.db < scripts/sql/04_pending_templates.sql
--
--   # 只看某个软件, 改 WHERE 里的 repo (支持 LIKE 通配, 如 'kafka%')
-- ============================================================================

.headers on
.mode column
.width 16 10 10 10 12 60

-- 4.1 按软件汇总待补钩子的规模 (预估 LLM 请求量)
SELECT
    e.repo                                                        AS repo,
    COUNT(*)                                                      AS pending_templates,
    SUM(e.param_count)                                            AS pending_slots,
    COUNT(DISTINCT e.template)                                    AS pending_uniq_templates
FROM log_entries e
LEFT JOIN slot_hooks h ON h.log_id = e.log_id
WHERE e.param_count > 0
  AND h.log_id IS NULL
GROUP BY e.repo
ORDER BY pending_slots DESC;

-- 4.2 待补钩子的具体清单 (前 50 条示例, 按槽位数降序, 优先补高价值模板)
SELECT
    e.repo                                                        AS repo,
    e.param_count                                                 AS slots,
    e.log_level                                                   AS level,
    e.class_name                                                  AS class,
    e.template                                                    AS template
FROM log_entries e
LEFT JOIN slot_hooks h ON h.log_id = e.log_id
WHERE e.param_count > 0
  AND h.log_id IS NULL
ORDER BY e.repo, e.param_count DESC
LIMIT 50;