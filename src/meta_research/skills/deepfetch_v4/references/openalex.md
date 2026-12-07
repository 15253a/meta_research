# 文献发现入口

默认发现来源为 OpenReview、OpenAlex 和 Web。OpenReview 用于公开投稿及评审讨论；OpenAlex 提供可复核的元数据查询、精确身份解析和引文邻域；Web Search 补充术语、近期或弱索引工作、综述、基准、命名方法及台账中显现的缺口。来源本身不直接判定质量。主智能体负责查询、锚点、方向、深度、相关性与停止判断。

## OpenReview

使用原生 Web Search 以 `site:openreview.net` 加研究概念、精确论文标题或会议名称定向查询，再 Open/Fetch 结果中的公开论文页面。核实标题、作者、会议、投稿或接收状态及页面所示版本；保存准确 forum URL 至 `metadata.source_urls`。按实际可读范围区分论文摘要、评审意见、作者回应与决定，评审分数或接收状态不代替独立科学阅读。

沿下文的身份核验与台账规则，使用已核实 DOI、arXiv 或 OpenAlex 标识登记同一确认版本；只有 OpenReview forum ID 时保留为带原始链接的研究笔记，继续核验，不把 forum ID 填入其它标识字段或仅凭相似标题合并。无相关结果、页面不可读或需要登录时记录实际限制，继续其它可用来源；入选正文仍交 Acquisition 和 Reader。

## OpenAlex

`scripts/openalex.py` 不保存运行状态，返回规范元数据和明确引文方向。按研究语言和领域选择实际查询；例：

```bash
python3 "$DEEPFETCH_ROOT/scripts/openalex.py" search \
  --query "unsupervised domain adaptation EEG emotion recognition" \
  --query "cross-subject EEG affective computing transfer" \
  --limit 25 --output "$OUTPUT_DIR/.deepfetch/openalex-search.json"

python3 "$DEEPFETCH_ROOT/scripts/openalex.py" get \
  "doi:10.xxxx/example" "W1234567890" \
  --output "$OUTPUT_DIR/.deepfetch/openalex-works.json"

python3 "$DEEPFETCH_ROOT/scripts/openalex.py" citations \
  --seed "W1234567890" --seed "doi:10.xxxx/example" \
  --direction both --limit 50 \
  --output "$OUTPUT_DIR/.deepfetch/openalex-citations.json"
```

明确维度需要时使用 `--from-year`、`--to-year`、重复 `--work-type` 或 `--sort FIELD:asc|desc`，精确参数查 `--help`。search／get 信封为 `deepfetch.openalex.v4`；向 `papers.py upsert` 传精确 get 或筛选后保留的 works，不把整页噪声直接登记。最终交接前补足有限预理解，引文邻域仍是供选择的线索。

已有 `OPENALEX_API_KEY` 时由运行环境提供，客户端在输出和错误中隐去；不要把密钥写进研究材料。若 OpenAlex 仍返回 429 或需要秒级核验预印本编号，可直接使用免密钥的 `scripts/arxiv.py` 并发检索或批量校验 arXiv ID 与标题：

```bash
python3 "$DEEPFETCH_ROOT/scripts/arxiv.py" search \
  --query "time series explainability dynamic masks" --limit 10 \
  --output "$OUTPUT_DIR/.deepfetch/arxiv-search.json"

python3 "$DEEPFETCH_ROOT/scripts/arxiv.py" get 1703.01365 2106.05303 \
  --output "$OUTPUT_DIR/.deepfetch/arxiv-works.json"
```

## Web 覆盖检查

发现陌生术语或稀疏结果时用 Web Search 补查。冻结精读集合前，对当前台账和已见候选做一次有界检查：先重新考虑相关但未登记的候选，再查询重要缺口，避免重复宽查询。维度可包括任务设置、方法族、同义术语、综述／分类／教程／基准／数据集、参考文献中的经典方法、精确方法名、近期预印本和反证或比较研究。

关键缺口已有代表性占位，且新增表达主要返回重复或无关内容时可停止；候选数量本身不证明覆盖。主动检索预算约束工作，不另设查询次数门槛。

## 接纳一条 Web 线索

1. 核实精确学术标题及至少一项身份来源，例如 DOI、arXiv、OpenAlex、OpenReview、PubMed、会议录、仓储或出版商论文页。
2. 可行时用 OpenAlex 规范元数据；没有记录仍可保留已核实 DOI 或 arXiv 身份的论文。只有标题的线索先留在研究笔记。
3. 按 DOI、arXiv 或 OpenAlex 的已核实身份及同一确认版本去重；相似标题不合并，预印本与正式版、arXiv 不同版本分开。
4. 仅填写标题、摘要、引文上下文或元数据实际支持的预理解。
5. 入选正文交给 Acquisition 和 Reader，不在主上下文展开全文科学阅读。

博客、新闻、实验室列表和搜索片段可指向论文，不能代替学术记录；不作为论文登记，也不把片段伪装成 `metadata.abstract`。有身份价值的 URL 放入 `metadata.source_urls`。
