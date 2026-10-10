"""
LogHub 标准基准评测数据集生成流水线 (LogHub Benchmark Pipeline)

功能特性：
1. 槽位完全填充保证：严格从数据库中筛选槽位已 100% 具备持久化生成钩子的模板，实现零大模型成本、离线毫秒级极速生成；
2. 灵活分布模型 (--distribution):
   - normal: 离散正态分布 (高斯长尾仿真，各模板生成行数呈现自然长尾分布，总和严格等于 n_generated)
   - uniform: 均匀分布 (各模板平均分配生成行数，余数随机均衡分配，行数差异不超过 1)
3. 仓库排除过滤 (--exclude):
   - 支持逗号分隔排除指定开源系统仓库（例如 --exclude zookeeper 或 --exclude zookeeper,kafka）
4. Meta 信息溯源列 (Repo):
   - 导出的结构化 CSV (structured.csv) 与细粒度 CSV (detail.csv) 均包含 'Repo' 列，标明每个日志模板由哪个开源系统产生。
5. 闭环精度评测 (--eval):
   - 生成后可一键启动 Drain 解析器自动评测 GA, PA, FGA 等标准指标。

用法示例：
    # 1. 默认正态分布生成: 抽选 15 个完全填充模板，生成 60 行日志，排除 zookeeper 仓库并执行 Drain 评测
    /opt/miniconda3/envs/torchdl/bin/python run_benchmark.py --n_templates 15 --n_generated 60 --exclude zookeeper --eval

    # 2. 均匀分布生成: 抽选 10 个模板，生成 50 行日志，排除 zookeeper 和 kafka
    /opt/miniconda3/envs/torchdl/bin/python run_benchmark.py --n_template 10 --n_generate 50 --distribution uniform --exclude zookeeper,kafka --eval

    # 3. 允许同时抽选无参模板 (--include-zero-param)
    /opt/miniconda3/envs/torchdl/bin/python run_benchmark.py --n_templates 20 --n_generated 100 --include-zero-param --eval
"""

import os
import sys
import argparse
import time
import datetime
from typing import List, Optional

# 将当前根目录添加到 Python 搜索路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.benchmark.builder import BenchmarkBuilder
from src.evaluator.runner import EvaluationRunner
from src.config import get_config


def parse_args():
    cfg = get_config()
    parser = argparse.ArgumentParser(
        description="LogParseBenchmark: LogHub 标准评测基准数据集自动化生成脚本"
    )

    # 1. 核心数量参数 (支持单复数别名)
    parser.add_argument(
        "--n_templates", "--n_template",
        dest="n_templates",
        type=int,
        required=True,
        help="随机从知识库中筛选的模板条数 (必填)"
    )
    parser.add_argument(
        "--n_generated", "--n_generate",
        dest="n_generated",
        type=int,
        required=True,
        help="拟生成的总日志行数 (必填)"
    )

    # 2. 生成分布类型
    parser.add_argument(
        "-d", "--distribution",
        type=str,
        default="normal",
        choices=["normal", "uniform"],
        help="各模板行数分配分布类型: normal (离散高斯正态分布，默认) 或 uniform (均匀分布)"
    )

    # 3. 仓库排除过滤参数 (支持逗号分隔多个系统)
    parser.add_argument(
        "--exclude", "--exclude-repos", "--exclude-systems",
        dest="exclude",
        type=str,
        default=None,
        help="按开源系统仓库名称排除模板池，支持逗号分隔多个系统 (例如: --exclude zookeeper 或 --exclude zookeeper,kafka)"
    )

    # 4. 可选过滤与扩展参数
    parser.add_argument(
        "--repo",
        type=str,
        default=None,
        help="指定仅从特定系统仓库中抽样模板 (默认: None，从所有未排除仓库中混合抽样)"
    )
    parser.add_argument(
        "--repo-name",
        dest="repo_name",
        type=str,
        default=None,
        help="模板来源仓库名称模糊匹配"
    )
    parser.add_argument(
        "--include-zero-param",
        action="store_true",
        default=False,
        help="是否允许无参数模板 (0 槽位模板) 参与抽样 (默认: False，严格仅筛选槽位填充完全的模板)"
    )
    parser.add_argument(
        "--eval",
        action="store_true",
        help="是否在生成基准数据集后立即启动 Drain 解析器进行精度闭环评测"
    )
    parser.add_argument(
        "--dataset_name",
        type=str,
        default="",
        help="导出数据集文件名前缀 (默认根据分布与数量自动命名)"
    )
    parser.add_argument(
        "--output_dir",
        type=str,
        default=cfg.get("storage.output_dir", "output"),
        help=f"产物输出目录 (默认: {cfg.get('storage.output_dir', 'output')})"
    )
    parser.add_argument(
        "--sigma_ratio",
        type=float,
        default=cfg.get("benchmark.normal_distribution.sigma_ratio", 0.3),
        help="正态分布离散标准差系数 (默认: 0.3)"
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="自定义 YAML 配置文件路径"
    )

    return parser.parse_args()


def main():
    args = parse_args()
    t_start = time.time()
    run_ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    # 解析排除仓库列表
    exclude_repos: List[str] = []
    if args.exclude:
        exclude_repos = [r.strip().lower() for r in args.exclude.split(",") if r.strip()]

    # 格式化分布名称
    dist_label = "离散正态分布 (Normal Distribution)" if args.distribution == "normal" else "均匀分布 (Uniform Distribution)"

    print("=" * 65)
    print("      🚀 LogParseBenchmark: LogHub 标准基准评测数据集生成器     ")
    print("=" * 65)
    print(f"[*] 抽样模板数 (n_templates) : {args.n_templates} 个")
    print(f"[*] 拟生成总行数 (n_generated) : {args.n_generated} 行")
    print(f"[*] 行数分配模型 (distribution): {dist_label}")
    print(f"[*] 期望均值行数 (Mean/Tmpl)   : {args.n_generated / args.n_templates:.2f} 行/模板")
    print(f"[*] 来源仓库范围 (Repo Scope)  : {args.repo if args.repo else '全库多源混合 (All Repos)'}")
    print(f"[*] 排除仓库列表 (Exclude)     : {', '.join(exclude_repos) if exclude_repos else '(无)'}")
    print(f"[*] 槽位状态约束 (Slot Ready)  : 100% 槽位已填充 (Fully Hooked Only)")
    print(f"[*] 允许无参模板 (Zero Param)  : {'是 (--include-zero-param)' if args.include_zero_param else '否 (仅含槽位填充模板)'}")
    print(f"[*] 自动精度评测 (Drain Eval)  : {'开启 (--eval)' if args.eval else '关闭'}")
    print("-" * 65)

    # 1. 确定数据集文件名前缀
    if not args.dataset_name:
        repo_prefix = args.repo.lower() if args.repo else "benchmark"
        dist_tag = "norm" if args.distribution == "normal" else "unif"
        args.dataset_name = f"{repo_prefix}_{dist_tag}_T{args.n_templates}_G{args.n_generated}_{run_ts}"

    # 2. 初始化构建引擎并构建基准数据
    builder = BenchmarkBuilder(config_path=args.config)
    try:
        records = builder.build_benchmark(
            n_templates=args.n_templates,
            n_generated=args.n_generated,
            distribution=args.distribution,
            exclude_repos=exclude_repos,
            repo=args.repo,
            repo_name=args.repo_name,
            fully_hooked_only=True,
            include_zero_param=args.include_zero_param,
            sigma_ratio=args.sigma_ratio,
            use_llm=False
        )
    except Exception as e:
        print(f"\n[❌ 错误] 基准生成终止: {e}")
        sys.exit(1)

    # 3. 导出符合 LogHub 标准的交付物 (包含 Repo Meta 信息列)
    export_files = builder.export(
        records=records,
        dataset_name=args.dataset_name,
        output_dir=args.output_dir,
        include_repo_in_structured=True
    )

    # 4. 可选：自动执行 Drain 基准评测
    if args.eval:
        print("\n" + "-" * 65)
        print("[*] 正在执行闭环基准评测 (Baseline: Drain)...")
        runner = EvaluationRunner(config_path=args.config)
        runner.evaluate_csv(export_files["csv_path"])

    t_cost = time.time() - t_start
    print("-" * 65)
    print(f"[✔] 基准生成流水线执行完毕！总耗时: {t_cost:.2f} 秒")
    print(f"[✔] 交付文件清单 (均已包含 Repo Meta 信息列):")
    print(f"    • 标准金标 CSV (structured) : {export_files['csv_path']}")
    print(f"    • 细粒度 CSV (detail)       : {export_files['detail_csv_path']}")
    print(f"    • 原始日志文件 (raw log)    : {export_files['log_path']}")
    print(f"    • 细粒度 Span 实体集 (JSON)  : {export_files['json_path']}")
    print("=" * 65 + "\n")


if __name__ == "__main__":
    main()
