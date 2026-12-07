# LogParseBenchmark

[中文](README.md) · **English**

LogParseBenchmark extracts templates from logging statements in open-source projects and fills their parameter slots to generate messages with gold templates and character offsets. It can also label real logs by aligning messages with a specific source revision.

## Generate a benchmark from source

Run these commands from the repository root. The example uses Python 3.12 and Git.

```sh
python -m pip install javalang PyYAML requests numpy alembic pytest
bash scripts/clone_repo.sh minio https://github.com/minio/minio
python run_extract.py --repo minio
python run_normal_distribution.py --repo minio --n_templates 8 --n_generated 40 --no_llm --eval
```

The extractors cover Java, Go, Python, C/C++, C#, TypeScript and Rust. A SQLite knowledge base stores logging statements and slot hooks. The `--no_llm` option reuses available parameter generators, and `--eval` runs Drain on the generated logs. Outputs include raw logs, LogHub-style structured CSVs and JSON records with half-open character offsets `[start, end)`. See [config.yml](config.yml) for configuration.

## Choose a workflow

| Task | Entry point and inputs |
| --- | --- |
| Generate a scenario-specific benchmark | `run_pipeline.py --query "..."` retrieves logging statements for a search query and generates logs. |
| Build a cross-project training corpus | `run_transfer_corpus.py` extracts literal format strings from designated source projects. The optional LLM step returns JSON value pools. The program assembles messages locally and reconstructs each template from the annotated spans. |
| Label real Mihomo logs | `run_align_mihomo.py` aligns local logs against a matching Git checkout and skips ambiguous matches. |
| Extend the extractors, add slot hooks or maintain the knowledge base | See the [architecture](docs/ARCHITECTURE.md), [detailed guide](docs/guide.zh-CN.md) (both in Chinese) and [SQL scripts](scripts/sql). |

The cross-project workflow needs source checkouts with Git metadata. Place the designated revisions under `repos/`, then run extraction and generation against the same output directory. The [source corpus notes](docs/SOURCE_ONLY_TRANSFER.md) (Chinese) describe the donor projects, split rules, optional LLM settings and alignment procedure.

```sh
python run_transfer_corpus.py --stage extract --repos repos --output output/transfer
python run_transfer_corpus.py --stage generate --output output/transfer
python -m pytest -q tests
```
