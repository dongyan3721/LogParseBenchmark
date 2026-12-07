# LogParseBenchmark

**中文** · [English](README.en.md)

LogParseBenchmark 从开源项目的日志打印语句中提取静态模板，用槽位生成规则填入参数，输出日志正文、金标模板和参数的字符区间。它也可以将本地运行日志与指定源码版本对齐。两种方式分别用于合成日志和标注真实日志。

## 从源码生成一批日志

在仓库根目录运行以下命令。示例使用 Python 3.12 和 Git。

```sh
python -m pip install javalang PyYAML requests numpy alembic pytest
bash scripts/clone_repo.sh minio https://github.com/minio/minio
python run_extract.py --repo minio
python run_normal_distribution.py --repo minio --n_templates 8 --n_generated 40 --no_llm --eval
```

提取器支持 Java、Go、Python、C/C++、C#、TypeScript 和 Rust。打印点和槽位钩子保存在 SQLite 知识库中。`--no_llm` 复用已有的参数生成规则，`--eval` 对生成的日志运行 Drain。基准输出包括原始日志、LogHub 风格的结构化 CSV 和记录半开区间 `[start, end)` 的明细 JSON。配置见 [config.yml](config.yml)。

## 选择实验入口

| 用途 | 入口与输入 |
| --- | --- |
| 按场景生成基准 | `run_pipeline.py --query "..."` 根据检索词选择打印点并生成日志。 |
| 构造跨项目训练语料 | `run_transfer_corpus.py` 从指定的非目标项目抽取字面量格式串。可选的 LLM 步骤只返回 JSON 值池。程序在本地组装日志并逐条还原模板。 |
| 标注真实 Mihomo 日志 | `run_align_mihomo.py` 将本地日志与匹配版本的 Git checkout 对齐，遇到歧义时跳过。 |
| 扩展提取器、钩子或维护知识库 | 参见[架构说明](docs/ARCHITECTURE.md)、[详细使用指南](docs/guide.zh-CN.md)和 [SQL 脚本](scripts/sql)。 |

跨项目流程需要保留 Git 元数据的源码 checkout。把指定版本的项目放在 `repos/`，先抽取再生成，两步使用同一输出目录。项目列表、切分规则、可选 LLM 配置和真实日志对齐示例见[源码语料说明](docs/SOURCE_ONLY_TRANSFER.md)。

```sh
python run_transfer_corpus.py --stage extract --repos repos --output output/transfer
python run_transfer_corpus.py --stage generate --output output/transfer
python -m pytest -q tests
```
