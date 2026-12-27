import os
import sys
import time
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

URL = "https://cbdata.dila.edu.tw/stable/download/cbeta-text.zip"
EXPECTED_SIZE = 354819821
EXPECTED_ETAG = '"15261eed-66072f72197de"'
CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB
WORKERS = 6

SCRATCH = r"C:\Users\Administrator\.gemini\antigravity\brain\7d74e1c1-1969-44f8-86cf-a13bac41f1a2\scratch"
CHUNK_DIR = os.path.join(SCRATCH, "chunks")
OUT_ZIP = r"c:\Users\Administrator\Desktop\佛经txt汇出\cbeta-text.zip"

os.makedirs(CHUNK_DIR, exist_ok=True)
os.makedirs(os.path.dirname(OUT_ZIP), exist_ok=True)

chunks = []
offset = 0
idx = 0
while offset < EXPECTED_SIZE:
    end = min(offset + CHUNK_SIZE - 1, EXPECTED_SIZE - 1)
    chunks.append((idx, offset, end))
    offset = end + 1
    idx += 1

print(f"Total size: {EXPECTED_SIZE} bytes, {len(chunks)} chunks of up to {CHUNK_SIZE // (1024*1024)} MB, workers={WORKERS}", flush=True)


def download_chunk(item):
    i, start, end = item
    expected_len = end - start + 1
    final_path = os.path.join(CHUNK_DIR, f"chunk_{i:03d}.bin")
    part_path = final_path + ".part"

    if os.path.exists(final_path) and os.path.getsize(final_path) == expected_len:
        return i, expected_len, True, 0.0

    for attempt in range(1, 8):
        t0 = time.time()
        cmd = [
            "curl.exe",
            "-sS",
            "-L",
            "--fail",
            "--connect-timeout", "20",
            "--max-time", "300",
            "--retry", "2",
            "--retry-delay", "3",
            "-H", f"If-Range: {EXPECTED_ETAG}",
            "-r", f"{start}-{end}",
            "-w", "%{http_code} %{size_download}",
            "-o", part_path,
            URL,
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=330)
            dt = time.time() - t0
            out = (res.stdout or "").strip().split()
            code = out[0] if len(out) >= 1 else "0"
            got = int(out[1]) if len(out) >= 2 else 0
            actual = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            if res.returncode == 0 and code == "206" and got == expected_len and actual == expected_len:
                if os.path.exists(final_path):
                    os.remove(final_path)
                os.replace(part_path, final_path)
                return i, expected_len, False, dt
            print(f"[chunk {i:03d}] attempt {attempt} failed: rc={res.returncode} code={code} got={got} actual={actual}/{expected_len} err={res.stderr.strip()[:120]}", flush=True)
        except Exception as e:
            print(f"[chunk {i:03d}] attempt {attempt} exc: {e}", flush=True)
        time.sleep(min(20, 2 * attempt))

    raise RuntimeError(f"Chunk {i:03d} failed after 7 attempts")


t_start = time.time()
done_bytes = 0
done_count = 0

with ThreadPoolExecutor(max_workers=WORKERS) as ex:
    futures = [ex.submit(download_chunk, c) for c in chunks]
    for fut in as_completed(futures):
        i, length, cached, dt = fut.result()
        done_bytes += length
        done_count += 1
        elapsed = time.time() - t_start
        avg_kbs = (done_bytes / elapsed / 1024) if elapsed > 0 else 0
        pct = done_bytes * 100.0 / EXPECTED_SIZE
        tag = "CACHED" if cached else f"{length/max(dt,0.01)/1024:.1f} KB/s"
        if done_count <= 3 or done_count % 4 == 0 or done_count == len(chunks):
            eta = (EXPECTED_SIZE - done_bytes) / max(done_bytes / max(elapsed, 0.01), 1)
            print(f"[{done_count:02d}/{len(chunks):02d}] chunk {i:03d} ok ({tag}) | {done_bytes/1024/1024:.1f}/{EXPECTED_SIZE/1024/1024:.1f} MB ({pct:.1f}%) | avg {avg_kbs:.1f} KB/s | ETA {eta/60:.1f}m", flush=True)

print("Assembling final zip...", flush=True)
tmp_zip = OUT_ZIP + ".assembling"
written = 0
with open(tmp_zip, "wb") as out:
    for i, start, end in chunks:
        p = os.path.join(CHUNK_DIR, f"chunk_{i:03d}.bin")
        with open(p, "rb") as f:
            while True:
                buf = f.read(4 * 1024 * 1024)
                if not buf:
                    break
                out.write(buf)
                written += len(buf)

assert written == EXPECTED_SIZE, f"Size mismatch: {written} != {EXPECTED_SIZE}"
if os.path.exists(OUT_ZIP):
    os.remove(OUT_ZIP)
os.replace(tmp_zip, OUT_ZIP)
print(f"DONE assembling {OUT_ZIP}: {written} bytes in {time.time() - t_start:.1f}s", flush=True)
