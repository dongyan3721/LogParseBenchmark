-- ============================================================================
-- 05_maintenance_queries.sql
-- 日常维护操作集: 版本追溯、重复检测、脏数据定位
--
-- 用法:
--   sqlite3 -header -column data/knowledge_base.db < scripts/sql/05_maintenance_queries.sql
-- ============================================================================

.headers on
.mode column

-- 5.1 开源项目版本登记总览 (每次抽取自动写入 repo_versions)
SELECT
    repo,
    COALESCE(tag, '')                                             AS tag,
    COALESCE(short_sha, commit_sha, '-')                          AS version,
    COALESCE(branch, '-')                                         AS branch,
    COALESCE(entry_count, 0)                                      AS entries,
    COALESCE(last_extracted_at, '-')                              AS last_extracted
FROM repo_versions
ORDER BY entries DESC;

-- 5.2 重复模板检测: 同一模板文本在多个软件中重复出现 (跨语言同义模板, 可评估是否需要去重)
SELECT
    e.template                                                    AS template,
    COUNT(DISTINCT e.repo)                                        AS repo_count,
    COUNT(*)                                                      AS occurrences,
    GROUP_CONCAT(DISTINCT e.repo)                                 AS repos
FROM log_entries e
GROUP BY e.template
HAVING repo_count > 1
ORDER BY repo_count DESC, occurrences DESC
LIMIT 30;

-- 5.3 同仓库内 log_id 冲突检测 (log_id 应唯一, 冲突说明跨文件序号错位)
SELECT
    log_id,
    COUNT(*)                                                      AS duplicate_rows
FROM log_entries
GROUP BY log_id
HAVING COUNT(*) > 1
ORDER BY duplicate_rows DESC
LIMIT 20;

-- 5.4 脏模板定位: 模板中残留未归一化的格式化占位符
--     规则与 scripts/clean_dirty_templates.py 保持一致 (已豁免字面文案误报)
SELECT
    repo,
    COUNT(*)                                                      AS dirty_count,
    GROUP_CONCAT(DISTINCT log_level)                              AS levels,
    MIN(substr(template, 1, 80))                                  AS sample
FROM log_entries
WHERE template LIKE '%{}%'                                        -- SLF4J 空花括号
   OR template LIKE '%${%'                                        -- TS 模板串插值
   OR template GLOB '%{[0-9]*}%'                                   -- C# string.Format
   OR template GLOB '%*s%' OR template GLOB '%*d%'                 -- printf 动词
GROUP BY repo
ORDER BY dirty_count DESC;

-- 5.5 高价值但无钩子的模板 (多槽位 + ERROR/WARN 级, 最值得优先让 LLM 学习)
SELECT
    e.repo                                                        AS repo,
    e.param_count                                                 AS slots,
    COUNT(*)                                                      AS pending,
    MIN(e.template)                                               AS sample_template
FROM log_entries e
LEFT JOIN slot_hooks h ON h.log_id = e.log_id
WHERE e.param_count >= 2
  AND h.log_id IS NULL
  AND e.log_level IN ('ERROR', 'WARN')
GROUP BY e.repo, e.param_count
ORDER BY pending DESC
LIMIT 30;

-- 5.6 日志级别 x 软件 交叉分布 (评估各软件日志丰富度)
SELECT
    repo,
    COUNT(*)                                                      AS total,
    SUM(log_level = 'ERROR')                                      AS error,
    SUM(log_level = 'WARN')                                       AS warn,
    SUM(log_level = 'INFO')                                       AS info,
    SUM(log_level = 'DEBUG')                                      AS debug,
    SUM(log_level = 'TRACE')                                      AS trace
FROM log_entries
GROUP BY repo
ORDER BY total DESC;