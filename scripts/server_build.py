import csv
import hashlib
import json
import os
import re
import time
import zipfile
from collections import Counter, defaultdict

ROOT = "/srv/cbeta-library"
VERSION = "2026-12"
VER_DIR = os.path.join(ROOT, "source", VERSION)
ZIP_PATH = os.path.join(VER_DIR, "archives", "cbeta-text.zip")
SPLIT_ROOT = os.path.join(VER_DIR, "split")
MERGED_ROOT = os.path.join(VER_DIR, "merged")
META_DIR = os.path.join(VER_DIR, "metadata")
MANIFEST_PATH = os.path.join(ROOT, "manifests", f"{VERSION}.sha256")

EXPECTED_SIZE = 354819821
EXPECTED_WORKS = 4921
EXPECTED_TXT = 22242
EXPECTED_YAML = 4921
EXPECTED_CANONS = 26

INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_title(title: str, max_len: int = 60) -> str:
    s = INVALID_CHARS.sub("_", (title or "").strip())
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


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    t0 = time.time()
    assert os.path.exists(ZIP_PATH), f"Missing {ZIP_PATH}"
    sz = os.path.getsize(ZIP_PATH)
    assert sz == EXPECTED_SIZE, f"Size mismatch: {sz} != {EXPECTED_SIZE}"
    print(f"Verified zip size: {sz} bytes", flush=True)

    os.makedirs(SPLIT_ROOT, exist_ok=True)
    os.makedirs(MERGED_ROOT, exist_ok=True)
    os.makedirs(META_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(MANIFEST_PATH), exist_ok=True)

    print("Running full CRC32 testzip()...", flush=True)
    works = defaultdict(list)
    file_sizes = {}
    with zipfile.ZipFile(ZIP_PATH, "r") as z:
        bad = z.testzip()
        assert bad is None, f"Corrupted entry: {bad}"
        infos = z.infolist()
        print(f"testzip() PASSED: {len(infos)} entries ({time.time()-t0:.1f}s)", flush=True)

        print(f"Extracting into {SPLIT_ROOT} (stripping top-level cbeta-text/ prefix)...", flush=True)
        for info in infos:
            parts = info.filename.split("/")
            assert parts[0] == "cbeta-text", f"Unexpected root: {info.filename}"
            rel = "/".join(parts[1:])
            if not rel:
                continue
            target = os.path.join(SPLIT_ROOT, rel)
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            assert len(parts) == 4, f"Unexpected entry: {info.filename}"
            _, canon, work_id, name = parts
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info, "r") as src, open(target, "wb") as dst:
                while True:
                    buf = src.read(1024 * 1024)
                    if not buf:
                        break
                    dst.write(buf)
            works[(canon, work_id)].append(name)
            file_sizes[rel] = info.file_size

    canons = sorted({c for c, _ in works})
    assert len(canons) == EXPECTED_CANONS, f"Canon count mismatch: {len(canons)}"
    assert len(works) == EXPECTED_WORKS, f"Work count mismatch: {len(works)}"

    print(f"Merging {len(works)} works into {MERGED_ROOT}...", flush=True)
    total_txt = 0
    total_yaml = 0
    headers_stripped = 0
    dup_headers = 0
    index_rows = []
    publish_dates = Counter()

    for idx, (canon, work_id) in enumerate(sorted(works.keys()), 1):
        names = works[(canon, work_id)]
        yaml_name = f"{work_id}.yaml"
        assert yaml_name in names
        total_yaml += 1

        txt_names = sorted(n for n in names if n.endswith(".txt"))
        assert txt_names
        total_txt += len(txt_names)

        work_dir = os.path.join(SPLIT_ROOT, canon, work_id)
        with open(os.path.join(work_dir, yaml_name), "r", encoding="utf-8") as f:
            meta = parse_simple_yaml(f.read())
        publish_dates[meta.get("publish_date", "")] += 1

        title = meta.get("title", "")
        safe_title = sanitize_title(title)
        merged_name = f"{work_id}_{safe_title}.txt" if safe_title else f"{work_id}.txt"
        merged_dir = os.path.join(MERGED_ROOT, canon)
        os.makedirs(merged_dir, exist_ok=True)
        merged_path = os.path.join(merged_dir, merged_name)

        work_bytes = 0
        parts_out = []
        for j, tn in enumerate(txt_names):
            tp = os.path.join(work_dir, tn)
            fsize = os.path.getsize(tp)
            assert fsize == file_sizes[f"{canon}/{work_id}/{tn}"], f"Size mismatch: {tp}"
            work_bytes += fsize
            with open(tp, "r", encoding="utf-8") as f:
                content = f.read()
            if j == 0:
                parts_out.append(content.rstrip("\n"))
            else:
                stripped = strip_cbeta_header(content)
                if stripped != content:
                    headers_stripped += 1
                parts_out.append(stripped.rstrip("\n"))

        merged_text = "\n\n".join(parts_out) + "\n"
        if merged_text.count("#----------------------------------------------------------------------") != 2:
            dup_headers += 1
        with open(merged_path, "w", encoding="utf-8", newline="\n") as out:
            out.write(merged_text)
        merged_size = os.path.getsize(merged_path)
        assert merged_size > 0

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
            "split_dir": f"split/{canon}/{work_id}",
            "merged_txt": f"merged/{canon}/{merged_name}",
        })

    assert total_txt == EXPECTED_TXT, f"TXT mismatch: {total_txt}"
    assert total_yaml == EXPECTED_YAML, f"YAML mismatch: {total_yaml}"
    assert dup_headers == 0, f"Unexpected header count in {dup_headers} merged files"

    index_csv = os.path.join(META_DIR, "INDEX.csv")
    index_json = os.path.join(META_DIR, "INDEX.json")
    with open(index_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(index_rows[0].keys()))
        w.writeheader()
        w.writerows(index_rows)
    with open(index_json, "w", encoding="utf-8") as f:
        json.dump(index_rows, f, ensure_ascii=False, indent=2)

    # Atomic symlink source/latest -> 2026-12
    latest = os.path.join(ROOT, "source", "latest")
    tmp_link = latest + ".tmp"
    if os.path.lexists(tmp_link):
        os.unlink(tmp_link)
    os.symlink(VERSION, tmp_link)
    os.replace(tmp_link, latest)

    # Write manifest sha256
    manifest_files = [
        (ZIP_PATH, f"source/{VERSION}/archives/cbeta-text.zip"),
        (index_csv, f"source/{VERSION}/metadata/INDEX.csv"),
        (index_json, f"source/{VERSION}/metadata/INDEX.json"),
    ]
    lines = []
    for full, rel in manifest_files:
        lines.append(f"{sha256_file(full)}  {rel}\n")
    with open(MANIFEST_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)

    print(f"DONE in {time.time()-t0:.1f}s")
    print(f"Canons={len(canons)}, Works={len(works)}, SplitTXT={total_txt}, YAML={total_yaml}, MergedTXT={len(index_rows)}")
    print(f"HeadersStripped={headers_stripped}, DupHeaderFiles={dup_headers}, PublishDates={dict(publish_dates)}")
    print("MANIFEST:")
    for l in lines:
        print(" ", l.strip())


if __name__ == "__main__":
    main()
