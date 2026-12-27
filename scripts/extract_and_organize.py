import csv
import json
import os
import re
import time
import zipfile
import zlib
from collections import defaultdict

BASE_DIR = r"c:\Users\Administrator\Desktop\佛经txt汇出"
ZIP_PATH = os.path.join(BASE_DIR, "cbeta-text.zip")
EXTRACT_ROOT = os.path.join(BASE_DIR, "cbeta-text")
MERGED_ROOT = os.path.join(BASE_DIR, "按经合并txt")
INDEX_CSV = os.path.join(BASE_DIR, "INDEX.csv")
INDEX_JSON = os.path.join(BASE_DIR, "INDEX.json")

EXPECTED_SIZE = 354819821
EXPECTED_WORKS = 4921
EXPECTED_TXT = 22242
EXPECTED_YAML = 4921
EXPECTED_CANONS = 26

INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_title(title: str, max_len: int = 60) -> str:
    s = INVALID_WIN_CHARS.sub("_", (title or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .")
    return s


def parse_simple_yaml(text: str) -> dict:
    data = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line == "---" or line.startswith("#"):
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip()
            if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                v = v[1:-1]
            data[k] = v
    return data


def strip_cbeta_header(text: str) -> str:
    lines = text.splitlines(keepends=True)
    if lines and lines[0].startswith("#---"):
        for i in range(1, min(len(lines), 20)):
            if lines[i].startswith("#---"):
                j = i + 1
                while j < len(lines) and lines[j].strip() == "":
                    j += 1
                return "".join(lines[j:])
    return text


def crc32_file(path: str) -> int:
    crc = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            crc = zlib.crc32(chunk, crc)
    return crc & 0xFFFFFFFF


def main():
    t0 = time.time()
    assert os.path.exists(ZIP_PATH), f"Missing {ZIP_PATH}"
    actual_size = os.path.getsize(ZIP_PATH)
    assert actual_size == EXPECTED_SIZE, f"Zip size mismatch: {actual_size} != {EXPECTED_SIZE}"
    print(f"Verified zip size: {actual_size} bytes", flush=True)

    print("Running full CRC32 testzip() on all 32,111 entries...", flush=True)
    with zipfile.ZipFile(ZIP_PATH, "r") as z:
        bad = z.testzip()
        assert bad is None, f"Corrupted zip entry: {bad}"
        infos = z.infolist()
        print(f"testzip() PASSED! Entries: {len(infos)} ({time.time()-t0:.1f}s)", flush=True)

        print(f"Extracting to {BASE_DIR}...", flush=True)
        t_ext = time.time()
        z.extractall(BASE_DIR)
        print(f"Extraction finished ({time.time()-t_ext:.1f}s)", flush=True)

        # Build work index from zip entries
        works = defaultdict(list)
        file_sizes = {}
        for info in infos:
            if info.is_dir():
                continue
            parts = info.filename.split("/")
            assert len(parts) == 4 and parts[0] == "cbeta-text", f"Unexpected entry: {info.filename}"
            _, canon, work_id, name = parts
            works[(canon, work_id)].append(name)
            file_sizes[info.filename] = info.file_size

    canons = sorted({c for c, _ in works})
    assert len(canons) == EXPECTED_CANONS, f"Canon count mismatch: {len(canons)}"
    assert len(works) == EXPECTED_WORKS, f"Work count mismatch: {len(works)}"

    print(f"Merging {len(works)} works into {MERGED_ROOT} and building INDEX...", flush=True)
    t_m = time.time()
    os.makedirs(MERGED_ROOT, exist_ok=True)
    total_txt = 0
    total_yaml = 0
    total_txt_bytes = 0
    empty_merged = []
    index_rows = []
    headers_stripped = 0

    for idx, (canon, work_id) in enumerate(sorted(works.keys()), 1):
        names = works[(canon, work_id)]
        yaml_name = f"{work_id}.yaml"
        assert yaml_name in names, f"Missing yaml for {canon}/{work_id}"
        total_yaml += 1

        txt_names = sorted(n for n in names if n.endswith(".txt"))
        assert txt_names, f"No txt files for {canon}/{work_id}"
        total_txt += len(txt_names)

        work_dir = os.path.join(EXTRACT_ROOT, canon, work_id)
        yaml_path = os.path.join(work_dir, yaml_name)
        meta = parse_simple_yaml(open(yaml_path, "r", encoding="utf-8").read())

        title = meta.get("title", "")
        safe_title = sanitize_title(title)
        merged_name = f"{work_id}_{safe_title}.txt" if safe_title else f"{work_id}.txt"
        canon_merged_dir = os.path.join(MERGED_ROOT, canon)
        os.makedirs(canon_merged_dir, exist_ok=True)
        merged_path = os.path.join(canon_merged_dir, merged_name)

        work_bytes = 0
        parts_out = []
        for j, tn in enumerate(txt_names):
            tp = os.path.join(work_dir, tn)
            fsize = os.path.getsize(tp)
            assert fsize == file_sizes[f"cbeta-text/{canon}/{work_id}/{tn}"], f"Size mismatch: {tp}"
            work_bytes += fsize
            content = open(tp, "r", encoding="utf-8").read()
            if j == 0:
                parts_out.append(content.rstrip("\n"))
            else:
                stripped = strip_cbeta_header(content)
                if stripped != content:
                    headers_stripped += 1
                parts_out.append(stripped.rstrip("\n"))

        total_txt_bytes += work_bytes
        merged_text = "\n\n".join(parts_out) + "\n"
        with open(merged_path, "w", encoding="utf-8", newline="\n") as out:
            out.write(merged_text)

        merged_size = os.path.getsize(merged_path)
        if merged_size == 0:
            empty_merged.append(merged_path)

        index_rows.append({
            "canon": canon,
            "work_id": work_id,
            "title": title,
            "source": meta.get("source", ""),
            "publish_date": meta.get("publish_date", ""),
            "last_modified": meta.get("last_modified", ""),
            "punctuation": meta.get("punctuation", ""),
            "juan_files": len(txt_names),
            "split_txt_bytes": work_bytes,
            "merged_txt_bytes": merged_size,
            "split_dir": f"cbeta-text/{canon}/{work_id}",
            "merged_txt": f"按经合并txt/{canon}/{merged_name}",
        })

        if idx % 1000 == 0 or idx == len(works):
            print(f"  Merged {idx}/{len(works)} works ({time.time()-t_m:.1f}s)", flush=True)

    assert total_txt == EXPECTED_TXT, f"TXT count mismatch: {total_txt} != {EXPECTED_TXT}"
    assert total_yaml == EXPECTED_YAML, f"YAML count mismatch: {total_yaml} != {EXPECTED_YAML}"
    assert not empty_merged, f"Empty merged files: {empty_merged[:5]}"

    # Write INDEX.csv (UTF-8 with BOM for Windows Excel) and INDEX.json
    fields = list(index_rows[0].keys())
    with open(INDEX_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(index_rows)

    with open(INDEX_JSON, "w", encoding="utf-8") as f:
        json.dump(index_rows, f, ensure_ascii=False, indent=2)

    # Cross-check CRC32 against user-uploaded T0003.txt.zip and downloaded T0279.txt.zip
    samples = [
        ("T", "T0003", r"C:\Users\Administrator\.gemini\antigravity\brain\7d74e1c1-1969-44f8-86cf-a13bac41f1a2\.user_uploaded\media_1797666124730_468bcf5a.zip"),
        ("T", "T0279", r"C:\Users\Administrator\.gemini\antigravity\brain\7d74e1c1-1969-44f8-86cf-a13bac41f1a2\scratch\T0279.txt.zip"),
    ]
    for canon, work_id, sample_zip in samples:
        if os.path.exists(sample_zip):
            checked = 0
            with zipfile.ZipFile(sample_zip) as sz:
                for info in sz.infolist():
                    if info.filename.endswith("-toc.txt"):
                        continue
                    p = os.path.join(EXTRACT_ROOT, canon, work_id, info.filename)
                    assert os.path.exists(p), f"Missing {p}"
                    assert os.path.getsize(p) == info.file_size, f"Size mismatch on {p}"
                    assert crc32_file(p) == info.CRC, f"CRC mismatch on {p}"
                    checked += 1
            print(f"CRC32 EXACT MATCH vs {os.path.basename(sample_zip)}: {checked}/{checked} files verified!", flush=True)

    # Per-canon summary
    by_c = defaultdict(lambda: [0, 0, 0])
    for r in index_rows:
        by_c[r["canon"]][0] += 1
        by_c[r["canon"]][1] += r["juan_files"]
        by_c[r["canon"]][2] += r["split_txt_bytes"]

    print("\n=== SUMMARY ===")
    print(f"Canons: {len(canons)}, Works: {len(works)}, Split TXT: {total_txt}, YAML: {total_yaml}, Merged TXT: {len(index_rows)}")
    print(f"Total split TXT size: {total_txt_bytes/1024/1024:.2f} MB, headers stripped on juan 2..N: {headers_stripped}")
    print(f"Total elapsed: {time.time()-t0:.1f}s")
    for c in sorted(by_c):
        wcnt, jcnt, bcnt = by_c[c]
        print(f"  {c:<4} works={wcnt:>4}  juan_txt={jcnt:>5}  size_MB={bcnt/1024/1024:>6.2f}")


if __name__ == "__main__":
    main()
