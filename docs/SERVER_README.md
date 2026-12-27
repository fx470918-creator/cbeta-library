# CBETA 佛典库（原文与译文隔离结构）

本目录位于 `/srv/cbeta-library/`，与服务器 `/opt/`、`/root/`、`/var/www/` 中原有项目**完全隔离**。

## 目录结构

```text
/srv/cbeta-library/
├── README.md                  # 本说明文件
├── source/                    # 【原文库】只读归档，请勿在此写入译文
│   ├── 2026-12/               # 按 CBETA 发行版本隔离（不含校注，UTF-8 纯文本）
│   │   ├── archives/
│   │   │   └── cbeta-text.zip # 官方原始整库包（338.38 MiB / 354,819,821 字节）
│   │   ├── split/             # 官方原样分卷（{藏经}/{经号}/{经号}_001.txt + {经号}.yaml）
│   │   ├── merged/            # 按经合并单文件（{藏经}/{经号}_{经名}.txt，仅保留一次头部信息）
│   │   └── metadata/
│   │       ├── INDEX.csv      # 全部 4,921 部经索引（UTF-8 with BOM）
│   │       └── INDEX.json     # 全部 4,921 部经索引（JSON，路径相对 source/2026-12/）
│   └── latest -> 2026-12      # 软链接，指向当前默认原文版本
├── translations/              # 【译文库】与 source/ 完全分离，互不冲突
│   ├── README.md              # 后续译文存放与命名规范
│   └── zh-CN/                 # 预留：简体中文译文
└── manifests/
    └── 2026-12.sha256         # 原文压缩包与索引文件 SHA-256 校验清单
```

## 原文数据概况（2026-12 / 2026.R3）

- **来源**：`https://cbdata.dila.edu.tw/stable/download/cbeta-text.zip`（与 `cbetaonline.dila.edu.tw` 导出「TXT / 整部经 / 不含校注」逐字节一致）
- **版本日期**：`2026-12`
- **校注**：不含校注
- **规模**：26 个藏经、4,921 部佛经、22,242 个分卷 `.txt`、4,921 个 `.yaml`、4,921 个合并 `.txt`
- **说明**：官方整库包不包含单经 `*-toc.txt` 目次文件；如需补充可另行存入 `source/2026-12/toc/`，不会影响现有文件。
- **建议**：将 `source/2026-12/` 视为只读基线；所有翻译、注释、校对、向量化等衍生数据请写入 `translations/`（或未来新增平级目录如 `derived/`、`indexes/`）。
