-- ============================================================================
-- 03_repo_hook_quality.sql
-- 钩子质量审计: 检查持久化钩子是否与模板槽位严格对齐 (自洽性体检)
--
-- 用法:
--   sqlite3 -header -column data/knowledge_base.db < scripts/sql/03_repo_hook_quality.sql
--
-- 健康度判定:
--   slot_mismatch   钩子定义数量 != 模板 <*> 数量  (会导致生成时槽位错位, 需清理)
--   orphan_hook     钩子指向的模板已不存在于 log_entries (模板被删, 钩子悬空)
--   zero_slot_hooked 0 槽模板却挂了钩子 (无意义, 可清理)
--   empty_hooks     hooks_json 为空或解析失败
-- ============================================================================

.headers on
.mode column
.width 18 14 12 14 14 16

-- 3.1 槽位数不匹配 (最严重: 会导致参数错位)
SELECT
    h.repo                                                        AS repo,
    COUNT(*)                                                      AS slot_mismatch,
    MIN(h.log_id)                                                 AS sample_log_id,
    MIN(h.template)                                               AS sample_template
FROM slot_hooks h
JOIN log_entries e ON e.log_id = h.log_id
WHERE json_array_length(h.hooks_json) <> e.param_count
GROUP BY h.repo
ORDER BY slot_mismatch DESC;

-- 3.2 悬空钩子 (对应模板已不存在)
SELECT
    h.repo                                                        AS repo,
    COUNT(*)                                                      AS orphan_hook
FROM slot_hooks h
LEFT JOIN log_entries e ON e.log_id = h.log_id
WHERE e.log_id IS NULL
GROUP BY h.repo
ORDER BY orphan_hook DESC;

-- 3.3 0 槽模板却挂了钩子
SELECT
    h.repo                                                        AS repo,
    COUNT(*)                                                      AS zero_slot_hooked
FROM slot_hooks h
LEFT JOIN log_entries e ON e.log_id = h.log_id
WHERE e.param_count = 0 OR e.template NOT LIKE '%<*>%'
GROUP BY h.repo
ORDER BY zero_slot_hooked DESC;

-- 3.4 空钩子 / 非法 JSON
SELECT
    h.repo                                                        AS repo,
    COUNT(*)                                                      AS empty_hooks
FROM slot_hooks h
WHERE h.hooks_json IS NULL
   OR TRIM(h.hooks_json) IN ('', '[]')
   OR json_valid(h.hooks_json) = 0
GROUP BY h.repo
ORDER BY empty_hooks DESC;

-- 3.5 钩子类型分布 (复用公共规则 vs LLM 定制代码)
SELECT
    h.repo                                                        AS repo,
    COUNT(*)                                                      AS total_hooks,
    SUM(CASE WHEN json_extract(j.value, '$.type') = 'hook_id' THEN 1 ELSE 0 END)
                                                                    AS reused_rules,
    SUM(CASE WHEN json_extract(j.value, '$.type') = 'code'    THEN 1 ELSE 0 END)
                                                                    AS custom_code
FROM slot_hooks h, json_each(h.hooks_json) j
GROUP BY h.repo
ORDER BY total_hooks DESC;