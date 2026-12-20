# 台账工具

示例中 `DEEPFETCH_ROOT` 为 `deepfetch_v4/` 的绝对目录，`OUTPUT_DIR` 为本次运行宿主动态指定的 `public_output_root`（**严禁把 `$PWD` 当作交付目录**）。宿主运行时会自动设置 `META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT=public_output_root`：设置该环境变量时 `--out-dir` 为可选（省略默认取该环境变量），若显式传入 `--out-dir` 且解析后与该环境变量不一致，所有子命令会在入口立刻报错退出；未设置该环境变量时 `--out-dir` 必填。具体参数以各子命令 `--help` 为准。

## 初始化与发现登记

```bash
python3 "$DEEPFETCH_ROOT/scripts/papers.py" init \
  --out-dir "$OUTPUT_DIR" --topic-file "/absolute/prompt.txt" \
  --interpretation "当前任务的简洁检索解释" \
  --concept "检索概念一" --concept "检索概念二" \
  --intensity medium
```

`upsert` 接受一项发现记录、数组、`{"papers": [...], "limitations": [...]}` 或完整 `deepfetch.openalex.v4` search／get 信封。新台账保留 `paper_version` 与 `discovery_origins`，相同已核实标识与相同 `paper_version`（含同为 `unverified`）再次录入自动匹配更新并累积[台账契约](papers-json.md)所定义的补充发现回执；不同版本（含 `unverified` 与已确认版本）不自动合并，也可显式指定现有 `paper_id`；完整 ID 由工具生成，不手写版本后缀。工具移除雷达专属字段并写入元数据；主智能体仍须筛选实际保留条目，按台账契约填写 `summary`、`evidence_level`、`basis`、`why_included`、`uncertainty`。`update-run` 保存单调递增的主动检索秒数、实际维度和停止理由。

## 全文与 Reader

对已核实的 Acquisition 结果登记正文，或记录获取失败：

```bash
python3 "$DEEPFETCH_ROOT/scripts/papers.py" register-fulltext \
  --out-dir "$OUTPUT_DIR" --paper-id "openalex:W123" \
  --file "/absolute/provider/result.pdf"

python3 "$DEEPFETCH_ROOT/scripts/papers.py" record-failure \
  --out-dir "$OUTPUT_DIR" --paper-id "openalex:W123" \
  --code "oa_not_found" --detail "不含凭据的简短失败原因" \
  [--material-limitation "可选：写入 papers.json 的运行级局限"]
```

`--paper-id` 使用 `papers.py upsert` 返回的 clean 学术 ID（如 `openalex:W123`；仅同篇多版本冲突时自动拼 `@v2` / `@v3`）；`record-failure` 用于 Acquisition 返回 `missing` 或获取失败时登记私有失败记录，并按需附加 `--material-limitation`。单次运行最多登记 10 篇不同论文的全文；额外发现仍可作为元数据占位。替换同篇已登记／分配论文的文件不另占名额，首次 Reader 分配后的名额规则见[角色契约](agents.md)。

```bash
python3 "$DEEPFETCH_ROOT/scripts/papers.py" prepare-readers \
  --out-dir "$OUTPUT_DIR" --task "当前研究问题"

python3 "$DEEPFETCH_ROOT/scripts/papers.py" apply-reader \
  --out-dir "$OUTPUT_DIR" --result "/absolute/reader-patch.json" [--dry-run]
```

任务带精确 `patch_template` 和绝对 `reading_contract_path`。各 Reader 只修改自身 patch，由合并命令负责并发写入；提交前可传 `--dry-run` 做无副作用自检（一次性返回全部校验错误，不修改 `papers.json` 或私有状态）。

## 完成验证

主智能体将 `summary.md` 写入 `$OUTPUT_DIR`（即 `public_output_root`，严禁写在 `$PWD`）后运行：

```bash
python3 "$DEEPFETCH_ROOT/scripts/papers.py" finalize --out-dir "$OUTPUT_DIR" \
  --literature-access-mode "$LITERATURE_ACCESS_MODE"
```

`validate` 检查进行中的稀疏台账；`validate --final` 只检查最终门槛，不清理。**宿主正式运行终态严禁给 `finalize` 传递 `--keep-debug-state`**：宿主导入器严格校验公开根目录仅含 `{"papers.json", "summary.md", "fulltext"}`，保留 `.deepfetch/` 会导致整包导入被拒（`deepfetch_public_artifacts_invalid`）；`--keep-debug-state` 仅限离线本地调试。完成条件是公开文件与阅读状态一致、引用可解析，工具校验通过；命令成功不替代综述内容核查。

`LITERATURE_ACCESS_MODE` 使用本请求宿主确认的有效模式。`provided_only` 校验要求 `dimensions_used=[]`、`active_search_elapsed_seconds=0`，不要求不存在的外部检索概念或发现维度。外部发现模式按最终完成态区分要求：`complete` 须记录全部 3 个维度（`text_queries`、`literature_roles`、`citation_graph`）；`limited` 允许记录实际开展的非空维度子集（至少 1 维，不强制凑齐 3 维）；`honest_empty` 允许 `[]` 或实际尝试过的子集。宿主导入独立使用已核验模式，不信任模型自行选择校验模式。

根据覆盖与研究价值决定完成发现时，调用 `update-run --stopping-reason "实际理由"`，用重复的 `--freeze-paper-id` 指明仍在获取的目标；工具同时冻结已登记全文及已分配 Reader 的论文。`--elapsed` 如实记录累计用时，允许超出建议预算，经过时间本身不冻结目标。记录停止理由后只允许冻结目标完成获取／阅读或同文重试，不允许扩展冻结集合、晋升候补或新增发现条目。纯等人不增加 `--elapsed`。
