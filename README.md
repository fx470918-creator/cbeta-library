# 藏經閣（CBETA Library）

CBETA 佛典阅览室、整经 Markdown 译文管理后台，以及 **2026-12 / 2026.R3** 版全部 **26 个藏经、4,921 部佛典原文**（不含校注）。

## 仓库结构

```text
├── app/
│   ├── server.py               # 纯 Python 3 标准库 Web 服务（零第三方依赖）
│   ├── md_parser.py            # 整经 Markdown 解析器（#–### 归一化目录、#### 小标题、偈颂块、杂句过滤、编码自动识别）
│   └── static/
│       ├── index.html          # 阅读室页面（宣纸金栏 / 敦煌古藏 / 清净莲青 / 绀纸金字）
│       ├── style.css           # 古籍双线鎏金书页与四角回纹样式
│       ├── app.js              # 阅读室前端（繁简通搜、原文/译文切换、防下载/反爬虫凭证）
│       ├── admin.html          # 整经 .md 译文管理后台
│       ├── admin.css           # 后台样式（含 T 藏 2,457 部色块进度视图）
│       ├── admin.js            # 后台前端（单档/批量 .md/.zip 上传、实时目录预览、T 藏色块/列表管理）
│       ├── t2s.js              # 繁简通搜模块（含「佛說」前缀容错）
│       └── t2s.json            # 经名用字繁简映射表
├── deploy/
│   └── cbeta-reader.service    # systemd 部署配置（低权限 cbeta 用户、source 只读隔离）
├── docs/
│   ├── SERVER_README.md        # 服务器目录隔离规范
│   └── TRANSLATIONS_README.md  # 译文库层级与对齐约定
├── metadata/
│   ├── INDEX.csv               # 全部 4,921 部经索引（UTF-8-SIG）
│   └── INDEX.json              # 全部 4,921 部经索引（JSON）
├── scripts/
│   ├── download_cbeta.py       # 官方 cbeta-text.zip 分块续传下载脚本
│   ├── extract_and_organize.py # 本地 CRC32 校验、解压与按经合并脚本
│   └── server_build.py         # 服务器端解压、合并与 SHA-256 清单生成脚本
└── source/
    └── 2026-12/
        └── merged/             # 全部 26 藏经、4,921 部按经合并纯文本原文（不含校注）
```

> **分卷原文整库包 `cbeta-text.zip`（`338.38 MiB`）**：因超过 GitHub 普通文件 `100 MiB` 上限，已作为 **Release `v2026-12` 附件** 上传，内含全部 `22,242` 个分卷 `.txt` 与 `4,921` 个 `.yaml`（SHA-256: `d847c16a42f2972ae21f86df636745ac9ad0dac61bfe1a0d98832d06ed2ad9cc`）。

## 安全说明

本仓库**不包含**任何服务器密码、`auth.json`、`reader_secret.key`、`audit.jsonl`、备份文件或私有译文。部署新环境时，请自行生成 `app-data/auth.json`（PBKDF2-HMAC-SHA256 加盐哈希）。

## 原文版权

CBETA 电子佛典资料依据中华电子佛典协会（CBETA）版权宣告自由流通，详情见各经文头部 `#【其他事項】` 说明。
