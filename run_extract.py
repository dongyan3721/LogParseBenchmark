"""
多语言日志提取与知识库入库入口脚本
基于 ExtractorRegistry 协议与注册中心，实现全自动的多语言探测与提取分发。
新增提取器只需满足 BaseLogExtractor 抽象协议并注册，即可被本脚本即插即用调用。

用法示例：
    # 提取单个指定仓库
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo kafka
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo minio
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo kubernetes
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --repo zookeeper

    # 提取 repos 目录下的所有开源仓库
    /opt/miniconda3/envs/torchdl/bin/python run_extract.py --all
"""

import os
import sys
import argparse
import time
from typing import Optional

# 将当前根目录添加到模块搜索路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.extractor import ExtractorRegistry
from src.storage.db import KnowledgeBaseDB
from src.config import get_config


def load_repo_version(repo_name: str) -> Optional[dict]:
    """从 repos/REGISTRY.tsv 读取仓库版本登记信息 (由 scripts/clone_repo.sh 写入)"""
    registry = os.path.join("repos", "REGISTRY.tsv")
    if not os.path.exists(registry):
        return None
    try:
        with open(registry, "r", encoding="utf-8") as f:
            lines = [ln.rstrip("\n") for ln in f if ln.strip()]
    except Exception:
        return None
    if not lines:
        return None
    header = lines[0].split("\t")
    for ln in lines[1:]:
        cols = ln.split("\t")
        if cols and cols[0] == repo_name:
            row = dict(zip(header, cols))
            return {
                "url": row.get("url"),
                "commit_sha": row.get("commit"),
                "short_sha": row.get("short_sha"),
                "branch": row.get("branch"),
                "tag": row.get("tag"),
                "commit_date": row.get("commit_date"),
            }
    return None


def run_extraction(target_repo: str, db: KnowledgeBaseDB):
    repo_path = os.path.join("repos", target_repo)
    if not os.path.exists(repo_path):
        print(f"[-] 目标仓库目录不存在: {repo_path}")
        return

    # 登记该仓库的版本号 (来源 commit/tag)，便于后续维护追溯与去重
    version_info = load_repo_version(target_repo)
    if version_info:
        db.upsert_repo_version(target_repo, **version_info)
        print(f"\n==================================================")
        print(f"[*] 开始扫描仓库: {target_repo} ({repo_path})")
        print(f"[*] 版本号: {version_info.get('short_sha') or version_info.get('commit_sha')}"
              f"{'  tag=' + version_info['tag'] if version_info.get('tag') else ''}"
              f"  branch={version_info.get('branch')}")
        print(f"==================================================")
    else:
        print(f"\n==================================================")
        print(f"[*] 开始扫描仓库: {target_repo} ({repo_path})")
        print(f"[!] 未在 repos/REGISTRY.tsv 中找到版本登记信息 (可执行 scripts/clone_repo.sh 克隆以自动登记)")
        print(f"==================================================")

    # 通过提取器注册中心自动探测该仓库包含的所有支持语言并获取提取器类
    extractor_classes = ExtractorRegistry.get_extractors_for_repo(repo_path)
    if not extractor_classes:
        print(f"[!] 警告: 未在仓库 {target_repo} 中检测到当前已支持的语言源文件。")
        supported = ExtractorRegistry.list_supported_languages()
        print(f"    当前系统支持的语言: {supported}")
        return

    entries = []
    t0 = time.time()

    for ext_cls in extractor_classes:
        print(f"[*] 激活 [{ext_cls.language.upper()}] 提取器 ({ext_cls.__name__})...")
        extractor = ext_cls(repo_name=target_repo, repo_path=repo_path)
        sub_entries = extractor.extract_repo()
        entries.extend(sub_entries)

    extract_time = time.time() - t0
    print(f"[+] 仓库 [{target_repo}] 提取完成！总耗时: {extract_time:.2f} 秒，共提取到 {len(entries)} 条日志")

    if entries:
        t1 = time.time()
        inserted = db.insert_batch(entries)
        save_time = time.time() - t1
        print(f"[+] 成功写入 SQLite 数据库 ({db.db_path})！写入/更新: {inserted} 条，耗时: {save_time:.2f} 秒")


def main():
    cfg = get_config()
    parser = argparse.ArgumentParser(description="LogParseBenchmark 多语言日志知识库提取工具")
    parser.add_argument("--repo", type=str, default="zookeeper", help="指定要提取的仓库名称 (例如 zookeeper, kafka, minio, kubernetes)")
    parser.add_argument("--all", action="store_true", help="自动提取 repos 目录下的所有仓库")
    parser.add_argument("--db", type=str, default=cfg.get("storage.db_path", "data/knowledge_base.db"), help="SQLite 数据库输出路径")
    parser.add_argument("--jsonl", type=str, default=cfg.get("storage.jsonl_path", "data/knowledge_base.jsonl"), help="JSONL 导出路径")
    args = parser.parse_args()

    db = KnowledgeBaseDB(db_path=args.db)

    print(f"[*] 当前已注册支持的日志抽取语言: {ExtractorRegistry.list_supported_languages()}")

    if args.all:
        repos_dir = "repos"
        for item in sorted(os.listdir(repos_dir)):
            full_path = os.path.join(repos_dir, item)
            if os.path.isdir(full_path) and not item.startswith("."):
                run_extraction(item, db)
    else:
        run_extraction(args.repo, db)

    # 导出全量 JSONL
    exported = db.export_to_jsonl(args.jsonl)
    print(f"\n[+] 全量数据已同步导出至 JSONL 文件: {args.jsonl} (共 {exported} 条记录)")

    # 刷新各仓库条目计数并展示版本登记
    db.refresh_repo_entry_counts()
    versions = db.get_repo_versions()
    if versions:
        print("\n---------------- 开源项目版本登记 ----------------")
        for v in versions:
            tag = f" tag={v['tag']}" if v.get('tag') else ""
            print(f"  {v['repo']:<16} {str(v.get('short_sha') or '-'):<10}{tag:<18} "
                  f"条目={v.get('entry_count', 0):>6}  branch={v.get('branch') or '-'}")
        print("-----------------------------------------------------")

    # 打印数据库总体统计
    stats = db.get_stats()
    print("\n---------------- 知识库统计汇总 ----------------")
    print(f"总日志条目数: {stats['total_entries']}")
    print(f"按仓库分布  : {stats['by_repo']}")
    print(f"按级别分布  : {stats['by_level']}")
    print(f"持久化钩子总数: {stats['total_bound_hooks']}")
    print(f"钩子按仓库分布: {stats['hooks_by_repo']}")
    print("------------------------------------------------\n")


if __name__ == "__main__":
    main()
