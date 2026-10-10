#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
脏模板清理脚本 (clean_dirty_templates.py)
=====================================================================
清理 SQLite 知识库中"日志模板占位符未归一化"的脏数据。

背景
----
知识库的金标模板约定：所有动态槽位必须统一通配为 <*>。
若模板里仍残留各语言原始的格式化占位符（SLF4J 的 {}、printf 的 %s、
C# string.Format 的 {0}、TS 的 ${} 等），则：

1. 模板 <> 通配符数量 (param_count) 与实际动态参数个数不一致，
   破坏"槽位数量以模板实际 <*> 为准"的生成契约；
2. Drain 等解析器评测时会把这些字面量当作固定文本，
   导致模板聚类失真、GA/PA 等指标失真；
3. 下游参数合成会认为该模板"无槽位"，从而跳过 LLM 学习。

本脚本按上述契约识别脏模板并清理：
1. 预检 (默认 dry-run)：列出命中的脏模板与统计，不改动数据库；
2. 清理 (--apply)：先整库备份，再删除 log_entries 中的脏条目；
3. 连带清理 slot_hooks：删除与脏模板同 log_id / 同 template 的槽位钩子，
   使这些模板回归"槽位未覆盖"状态，等待下次抽取/大模型重新填充；
4. 同步重建 FTS5 虚表，保证检索索引与主表一致。

典型成因（对应提取器缺陷，修复提取器后重跑 run_extract.py 即可自动补回）
----------------------------------------------------------------------
- JavaLogExtractor: 字符串拼接实参 ("..." + "...") 走 BinaryOperation 分支时，
  未把字面量段中的 {} 替换为 <*>，也未按 {} 数量裁剪实参列表；
- GoLogExtractor: 标准库 fmt.Errorf / fmt.Sprintf 等纯构造调用被误判为日志；
- CSharpLogExtractor: string.Format("{0}", x) 的索引占位未归一；
- TypeScriptLogExtractor: 模板字符串 ${expr} 形态未归一。

用法
--------------------------------------------------------------------
    # 1) 预检：只看统计与样本，不动数据库（默认行为，推荐先跑这步）
    python scripts/clean_dirty_templates.py

    # 2) 只看某几个仓库的脏数据
    python scripts/clean_dirty_templates.py --repo kafka --repo zookeeper

    # 3) 正式清理（全库，执行前自动备份到 data/backups/）
    python scripts/clean_dirty_templates.py --apply

    # 4) 正式清理并连带删除脏模板对应的槽位钩子（默认行为，钩子会被重新学习）
    python scripts/clean_dirty_templates.py --apply --with-hooks

    # 5) 使用自定义知识库路径
    python scripts/clean_dirty_templates.py --db data/knowledge_base.db --apply

    # 6) 只想看每类脏数据的样本（便于人工确认规则是否误伤）
    python scripts/clean_dirty_templates.py --samples 10

    # 7) 连同低置信残片一起清理（如无任何可读字符的 ASCII-art / 符号碎片）
    python scripts/clean_dirty_templates.py --apply --include-low-confidence

说明
--------------------------------------------------------------------
- 规则分两档置信度：
  * 高置信 (默认清理)：{} / %s / {0} / ${} 等未归一的格式化占位符，
    这类模板必然破坏"槽位数以 <*> 为准"的生成契约；
  * 低置信 (需 --include-low-confidence)：无任何可读字符的残片 (ASCII-art 等)，
    多为注释块误抽，删除无害但默认保留以便人工复核。
- --apply 前会自动整库备份，备份文件带时间戳，误删可手动回滚：
  cp data/backups/knowledge_base_YYYYmmdd_HHMMSS.db data/knowledge_base.db
- 脚本幂等：清理干净后重复执行，命中数为 0。
- 退出码：0 = 正常；1 = 清理过程发生数据库异常。
"""

import os
import re
import sys
import shutil
import sqlite3
import argparse
import datetime
from collections import Counter, defaultdict
from typing import List, Tuple, Dict, Any, Optional

# --------------------------------------------------------------------------
# 脏模板识别规则：规则名 -> (正则, 说明, 是否高置信)
# 命中任一规则即视为脏模板；低置信规则需配合 --include-low-confidence 一并清理
# --------------------------------------------------------------------------

# printf 动词识别：排除 %% 转义与孤立字面百分号 (如 "AOF on <*>% growth")。
# 判定方式：形如 %[flags][width][.prec][len]conv，且 conv 必须是真实动词字符集。
_PRINTF_VERB_CHARS = "diouxXeEfFgGaAcspn"
_PRINTF_VERB_RE = re.compile(
    r'%(?:%|[-+ #0]*\d*(?:\.\d+)?(?:hh?|ll?|[Ljzt])?[' + _PRINTF_VERB_CHARS + r'])'
)

# 误报豁免：命中这些特征的模板视为"源码中的字面文案"，不做清理。
# 典型场景：
#   - Kafka SASL: "Received %x01 response ..."  (%x 是协议帧前缀字面量)
#   - Java: "%nHere are the top Read paths:"   (%n 是 java.util.logging 行分隔符)
#   - Redis: "AOF on <*>% growth"              (字面百分号)
#   - ATS:  "conditions must be embraced in %%{}" (%% 转义 + 花括号文案)
FALSE_POSITIVE_HINTS = re.compile(
    r'%[nx]'      # %n 行分隔符 / %x 十六进制协议前缀
    r'|%%'        # 已转义的字面百分号
    r'|\B%(?![-+ #0-9.*]*[' + _PRINTF_VERB_CHARS + r'])'  # 孤立百分号 (前后非动词)
)


def is_false_positive(template: str) -> bool:
    """判断模板中的残留占位符是否实为源码字面文案 (误报豁免)"""
    return bool(FALSE_POSITIVE_HINTS.search(template))

DIRTY_RULES: List[Tuple[str, Any, str, bool]] = [
    ("slf4j_placeholder", re.compile(r'\{\}'),
     "SLF4J 空花括号占位符未归一为 <*>", True),
    ("printf_verb", _PRINTF_VERB_RE,
     "printf 动词未归一为 <*> (如 %s / %d / %w)", True),
    ("dotnet_index_placeholder", re.compile(r'\{\d+\}'),
     "C# string.Format 索引占位未归一为 <*> (如 {0})", True),
    ("ts_template_literal", re.compile(r'\$\{'),
     "TS 模板字符串插值未归一为 <*> (${expr})", True),
]

# 低置信规则：模板本身语义残缺或疑似误抽，可能混入可保留条目，需显式开启清理
LOW_CONFIDENCE_RULES: List[Tuple[str, Any, str]] = [
    ("no_readable_chars", re.compile(r'^[^A-Za-z0-9\u4e00-\u9fff]+$', re.MULTILINE),
     "模板无任何可读字符 (疑似 ASCII-art / 符号残片)"),
]

# 与占位符无关但同样不可用的模板：归一化后长度过短，无法承载有效语义
MIN_TEMPLATE_LEN = 2


def humanize(n: int) -> str:
    return f"{n:,}"


def load_db(db_path: str) -> sqlite3.Connection:
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"知识库文件不存在: {db_path}")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def backup_db(db_path: str, backup_dir: str) -> str:
    """整库备份，带时间戳，返回备份文件路径"""
    os.makedirs(backup_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = os.path.join(backup_dir, f"{os.path.basename(db_path).rsplit('.', 1)[0]}_{stamp}.db")
    shutil.copy2(db_path, dst)
    return dst


def scan_dirty(
    conn: sqlite3.Connection,
    repos: Optional[List[str]] = None,
    include_low_confidence: bool = False
) -> Tuple[List[sqlite3.Row], Counter, Counter, Dict[str, List[sqlite3.Row]], Counter]:
    """
    扫描脏模板。
    include_low_confidence=True 时额外纳入低置信规则命中项。
    返回: (脏条目列表, 规则命中计数, 按仓库计数, 按规则样本, 误报豁免计数)
    """
    sql = "SELECT log_id, repo, file_path, template, param_count FROM log_entries"
    params: List[Any] = []
    if repos:
        sql += f" WHERE repo IN ({','.join('?' * len(repos))})"
        params.extend(repos)

    rows = conn.execute(sql, params).fetchall()

    rules = list(DIRTY_RULES)
    if include_low_confidence:
        rules += [(name, pat, desc, False) for name, pat, desc in LOW_CONFIDENCE_RULES]

    dirty: List[sqlite3.Row] = []
    rule_counter: Counter = Counter()
    repo_counter: Counter = Counter()
    fp_counter: Counter = Counter()
    samples: Dict[str, List[sqlite3.Row]] = defaultdict(list)

    for row in rows:
        template = row["template"] or ""
        # 归一化后过短，无语义价值（如纯符号、空白）
        if template.strip() and len(template.strip()) < MIN_TEMPLATE_LEN:
            dirty.append(row)
            rule_counter["too_short"] += 1
            repo_counter[row["repo"]] += 1
            samples["too_short"].append(row)
            continue

        for name, pattern, _desc, _high in rules:
            if pattern.search(template):
                # 误报豁免: 残留符号实为源码字面文案 (如 %n 行分隔符、%% 转义、孤立 %)
                if is_false_positive(template):
                    fp_counter[name] += 1
                    break
                dirty.append(row)
                rule_counter[name] += 1
                repo_counter[row["repo"]] += 1
                samples[name].append(row)
                break

    return dirty, rule_counter, repo_counter, dict(samples), fp_counter


def clean(
    conn: sqlite3.Connection,
    dirty: List[sqlite3.Row],
    with_hooks: bool = True
) -> Dict[str, int]:
    """删除脏条目，并按需连带清理槽位钩子"""
    deleted_entries = 0
    deleted_hooks = 0

    cursor = conn.cursor()
    for row in dirty:
        # 删除 FTS5 虚表对应行 (log_id)
        cursor.execute("DELETE FROM log_entries_fts WHERE log_id = ?", (row["log_id"],))
        cursor.execute("DELETE FROM log_entries WHERE log_id = ?", (row["log_id"],))
        deleted_entries += cursor.rowcount

        if with_hooks:
            cursor.execute("DELETE FROM slot_hooks WHERE log_id = ?", (row["log_id"],))
            deleted_hooks += cursor.rowcount
            cursor.execute("DELETE FROM slot_hooks WHERE template = ?", (row["template"],))
            deleted_hooks += cursor.rowcount

    conn.commit()
    return {"entries": deleted_entries, "hooks": deleted_hooks}


def print_report(
    dirty: List[sqlite3.Row],
    rule_counter: Counter,
    repo_counter: Counter,
    samples: Dict[str, List[sqlite3.Row]],
    sample_limit: int,
    total: int,
    fp_counter: Optional[Counter] = None
) -> None:
    print("=" * 72)
    print("      🧹 LogParseBenchmark: 脏模板预检报告 (Clean Dirty Templates)")
    print("=" * 72)
    print(f"[·] 知识库总条目数        : {humanize(total)}")
    print(f"[·] 命中脏模板            : {humanize(len(dirty))} 条 "
          f"({len(dirty) / total * 100:.2f}%)" if total else "[·] 命中脏模板            : 0 条")

    if not dirty:
        print("\n[+] 未发现脏模板，知识库模板契约完好。")
        return

    print("\n[·] 按规则分布:")
    rule_desc = {name: desc for name, _p, desc, _h in DIRTY_RULES}
    rule_desc["too_short"] = "模板归一化后过短，无语义价值"
    for name, pat, desc in LOW_CONFIDENCE_RULES:
        rule_desc[name] = desc + " [低置信]"
    for name, cnt in rule_counter.most_common():
        print(f"    - {name:<26} {humanize(cnt):>8} 条   ({rule_desc.get(name, '')})")

    if fp_counter:
        print(f"\n[·] 误报豁免 (源码字面文案，不清理) : {humanize(sum(fp_counter.values()))} 条"
              f"  明细: {dict(fp_counter)}")

    print("\n[·] 按仓库分布:")
    for repo, cnt in repo_counter.most_common():
        print(f"    - {repo:<26} {humanize(cnt):>8} 条")

    if sample_limit > 0:
        print(f"\n[·] 脏模板样本 (每类最多 {sample_limit} 条):")
        for name, rows in samples.items():
            print(f"\n    ▸ {name}  [{rule_desc.get(name, '')}]")
            for row in rows[:sample_limit]:
                tmpl = (row["template"] or "").replace("\n", "\\n")
                if len(tmpl) > 88:
                    tmpl = tmpl[:88] + "..."
                print(f"      - {tmpl}")
                print(f"        └─ {row['log_id'][:76]}")


def main():
    parser = argparse.ArgumentParser(
        description="清理知识库中占位符未归一化的脏日志模板 (默认预检，不改库)"
    )
    parser.add_argument("--db", type=str, default="data/knowledge_base.db",
                        help="知识库 SQLite 路径 (默认: data/knowledge_base.db)")
    parser.add_argument("--repo", dest="repos", action="append", default=None,
                        help="只处理指定仓库，可重复传入 (如 --repo kafka --repo zookeeper)")
    parser.add_argument("--apply", action="store_true",
                        help="真正执行清理 (默认为 dry-run 预检，仅打印统计)")
    parser.add_argument("--with-hooks", dest="with_hooks", action="store_true", default=True,
                        help="连带删除脏模板对应的 slot_hooks 槽位钩子，使其回归未覆盖状态 (默认开启)")
    parser.add_argument("--no-hooks", dest="with_hooks", action="store_false",
                        help="保留脏模板对应的槽位钩子")
    parser.add_argument("--samples", type=int, default=5,
                        help="每类脏模板打印的样本条数，0 表示不打印 (默认: 5)")
    parser.add_argument("--include-low-confidence", dest="low_confidence", action="store_true",
                        help="同时清理低置信项 (如无任何可读字符的 ASCII-art 残片，默认不清理)")
    parser.add_argument("--backup-dir", type=str, default="data/backups",
                        help="清理前整库备份目录 (默认: data/backups)")
    args = parser.parse_args()

    conn = load_db(args.db)
    try:
        total = conn.execute("SELECT COUNT(*) AS c FROM log_entries").fetchone()["c"]
        dirty, rule_counter, repo_counter, samples, fp_counter = scan_dirty(
            conn, args.repos, include_low_confidence=args.low_confidence
        )

        scope = f"仓库范围: {', '.join(args.repos)}" if args.repos else "仓库范围: 全库"
        print(f"[·] 数据库             : {args.db}")
        print(f"[·] {scope}")
        print(f"[·] 执行模式           : {'清理 (--apply)' if args.apply else '预检 (dry-run，加 --apply 才真正删除)'}")
        print(f"[·] 连带清理槽位钩子   : {'是' if args.with_hooks else '否'}")
        print("-" * 72)

        print_report(dirty, rule_counter, repo_counter, samples, args.samples, total, fp_counter)

        if not dirty:
            print("\n[+] 无需清理，退出。")
            return

        if not args.apply:
            print(f"\n[i] 以上 {humanize(len(dirty))} 条为预检结果，数据库未做任何改动。")
            print(f"[i] 确认无误后执行: python scripts/clean_dirty_templates.py --apply")
            return

        # 备份 -> 清理
        backup_path = backup_db(args.db, args.backup_dir)
        print(f"\n[+] 已整库备份: {backup_path}")

        result = clean(conn, dirty, with_hooks=args.with_hooks)
        after = conn.execute("SELECT COUNT(*) AS c FROM log_entries").fetchone()["c"]

        print(f"[+] 清理完成:")
        print(f"    - 删除脏模板条目    : {humanize(result['entries'])} 条")
        print(f"    - 删除槽位钩子记录  : {humanize(result['hooks'])} 条")
        print(f"    - 库内总条目        : {humanize(total)} -> {humanize(after)}")

        remaining, rc, _rc, _s, _fp = scan_dirty(conn, args.repos, include_low_confidence=args.low_confidence)
        print(f"[+] 复查: 剩余脏模板 {humanize(len(remaining))} 条 (规则命中: {dict(rc)})")

        print("\n[i] 后续建议:")
        print("    1. 修复对应提取器缺陷后重跑 `python run_extract.py --all` 补回这些条目；")
        print("       Java 拼接分支 {} 归一化缺陷修复前，kafka/zookeeper 会在重抽时再次产生脏模板。")
        print(f"    2. 如需回滚: cp {backup_path} {args.db}")
        print("=" * 72)

    except Exception as e:
        print(f"[!] 清理过程异常: {e}")
        sys.exit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()