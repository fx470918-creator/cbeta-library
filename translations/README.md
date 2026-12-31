# 译文库存放规范

> **译文署名**：观山

`translations/` 与 `source/` 完全分离，避免与 CBETA 原文混淆或覆盖。

## 推荐层级结构

```text
translations/
└── {lang}/                      # 目标语言，如 zh-CN、en
    └── {edition_or_model}/      # 译本/批次/模型标识，如 baihua-v1、gemini-v1
        ├── split/               # 与 source/latest/split/ 一一对应的分卷译文
        │   └── {canon}/{work_id}/{work_id}_001.txt
        ├── merged/              # 与 source/latest/merged/ 一一对应的整经译文
        │   └── {canon}/{work_id}_{经名}.txt
        └── metadata/            # 译本说明、进度记录、术语表、INDEX.json
```

## 对齐键约定

- 使用 `{canon}`（如 `T`、`X`、`J`、`N`）+ `{work_id}`（如 `T0001`、`T0279`）+ 卷号（如 `001`）作为主键与 `source/latest/` 精确对齐。
- 多版本、多模型、多语言译文各自独立放在不同 `{lang}/{edition_or_model}/` 目录下，互不覆盖。
- 原文引用统一读取 `/srv/cbeta-library/source/latest/metadata/INDEX.json` 或 `source/latest/{split|merged}/`，不要原地修改原文文件。
