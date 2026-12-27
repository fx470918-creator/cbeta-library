r"""
佛经译文 Markdown 解析器 — 与《佛经译文排版工具》sutra_pdf_engine.py 格式规范保持一致。
- 编码检测：utf-8-sig -> utf-8 -> gb18030 -> utf-8 (errors="replace")
- 章节标题：^(#{1,3})\s+(.+?)\s*$，自动归一化最小 # 数到第 0 级（最多 3 级缩进）
- 文内小标题：#### / ##### / ######（不进目录）
- 偈颂块：> 引用语法（优先）与 「...」 直角引号块语法（兼容旧 .txt）
- 过滤杂句 / 分隔线（is_noise_line）
- 无 #–### 标题时自动兜底为单篇
"""
import re

RE_CHAPTER = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
RE_BOLD_STRIP = re.compile(r"\*\*(.+?)\*\*")
RE_GATHA_QUOTE = re.compile(r"^>\s?(.*)$")
RE_CN_T_REF = re.compile(r"([A-Z]{1,4})\d{2,3}n([0-9A-Za-z]+)", re.IGNORECASE)
RE_WORK_REF = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,4}[a-z]?\d{2,4}[A-Za-z0-9]*)(?![A-Za-z0-9])")

NOISE_PATTERNS = [
    re.compile(r"^\*{3,}$"),
    re.compile(r"^-{3,}$"),
    re.compile(r"^下面为您.*"),
    re.compile(r"^好的，继续为您.*"),
    re.compile(r"^明白！经文中的.*"),
    re.compile(r"^以下是修改好的.*"),
    re.compile(r"^确认无误后.*"),
    re.compile(r"^（卷.+圆满.*"),
    re.compile(r"^（《.+圆满.*"),
    re.compile(r"^\*\*《.+全部翻译圆满.*"),
    re.compile(r"^如果您需要我为您.*"),
]

TITLE_ALIASES = [
    (("七佛经", "七佛經"), ("T", "T0002")),
    (("大悲经", "大悲經"), ("T", "T0380")),
    (("华严经", "華嚴經"), ("T", "T0279")),
]

SINGLE_END_PUNCT = tuple("。！？；：”」")


def decode_sutra_bytes(raw: bytes) -> tuple[str, str]:
    """Decode raw bytes following utf-8-sig -> utf-8 -> gb18030 -> utf-8 replace."""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
            return text.replace("\r\n", "\n").replace("\r", "\n"), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n"), "utf-8(replace)"


def strip_bold_marks(s: str) -> str:
    return RE_BOLD_STRIP.sub(r"\1", s).strip()


def is_noise_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    for pat in NOISE_PATTERNS:
        if pat.match(s):
            return True
    return False


def _extract_fallback_title(lines: list[str], fallback_title: str) -> tuple[str, list[str]]:
    first_idx = None
    for idx, raw in enumerate(lines):
        s = raw.strip()
        if not s or is_noise_line(s):
            continue
        first_idx = idx
        break
    if first_idx is None:
        return fallback_title or "全文", []
    first = lines[first_idx].strip()
    if len(first) <= 24 and not first.endswith(SINGLE_END_PUNCT):
        cleaned = first.strip("#* \t　《》")
        cleaned = strip_bold_marks(cleaned)
        if cleaned:
            return cleaned, lines[first_idx + 1:]
    return fallback_title or "全文", lines


def _parse_body_blocks(raw_lines: list[str]) -> tuple[list[dict], int, int]:
    """Parse lines inside one chapter into blocks: para | sub_heading | gatha."""
    blocks = []
    gatha_count = 0
    noise_count = 0
    i = 0
    n = len(raw_lines)

    while i < n:
        raw = raw_lines[i]
        s = raw.strip()
        if not s:
            i += 1
            continue
        if is_noise_line(s):
            noise_count += 1
            i += 1
            continue

        # 1) #### / ##### / ###### sub-heading (not in TOC, no page break)
        if s.startswith("####"):
            text = strip_bold_marks(s.lstrip("#").strip())
            if text:
                blocks.append({"type": "sub_heading", "text": text})
            i += 1
            continue

        # 2) > blockquote gatha block (recommended)
        mq = RE_GATHA_QUOTE.match(raw.lstrip())
        if mq and raw.lstrip().startswith(">"):
            g_lines = []
            while i < n:
                lr = raw_lines[i]
                ls = lr.strip()
                if not ls:
                    break
                if is_noise_line(ls):
                    noise_count += 1
                    i += 1
                    continue
                if ls.startswith(">"):
                    m = RE_GATHA_QUOTE.match(lr.lstrip())
                    g_lines.append(m.group(1) if m else ls[1:].lstrip())
                    i += 1
                else:
                    break
            if g_lines:
                blocks.append({"type": "gatha", "lines": g_lines})
                gatha_count += 1
            continue

        # 3) 「...」 corner-bracket gatha block (legacy .txt compatibility)
        if s.startswith("「"):
            g_lines = []
            while i < n:
                ls = raw_lines[i].strip()
                if not ls:
                    break
                if is_noise_line(ls):
                    noise_count += 1
                    i += 1
                    continue
                g_lines.append(ls)
                i += 1
                if ls.endswith("」"):
                    break
            if g_lines:
                blocks.append({"type": "gatha", "lines": g_lines})
                gatha_count += 1
            continue

        # 4) Normal paragraph (each non-empty line is one paragraph)
        blocks.append({"type": "para", "text": s})
        i += 1

    return blocks, gatha_count, noise_count


def parse_sutra_markdown(text: str, fallback_title: str = "") -> dict:
    """
    Parse a whole-sutra .md/.txt translation into normalized chapters and TOC metadata.
    Returns:
      {
        "has_headings": bool,
        "min_hash_level": int,
        "total_chapters": int,
        "total_chars": int,
        "gatha_blocks": int,
        "noise_filtered": int,
        "chapters": [
          {"index": 0, "level": 0, "raw_level": 3, "title": "...", "chars": 1234, "blocks": [...]}
        ]
      }
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    # Skip optional CBETA #--- header block if present
    start_idx = 0
    if lines and lines[0].startswith("#---"):
        for k in range(1, min(len(lines), 20)):
            if lines[k].startswith("#---"):
                start_idx = k + 1
                break
    lines = lines[start_idx:]

    # Scan for # / ## / ### chapter headings
    headings = []
    for idx, line in enumerate(lines):
        m = RE_CHAPTER.match(line)
        if m:
            hashes = m.group(1)
            raw_title = strip_bold_marks(m.group(2))
            if raw_title:
                headings.append((idx, len(hashes), raw_title))

    chapters = []
    total_gatha = 0
    total_noise = 0
    total_chars = 0

    if headings:
        min_level = min(h[1] for h in headings)
        # Keep any non-empty preface before the first heading if substantial
        pre_lines = lines[:headings[0][0]]
        pre_blocks, pre_g, pre_n = _parse_body_blocks(pre_lines)
        total_noise += pre_n
        if pre_blocks:
            total_gatha += pre_g
            ch_chars = sum(len(b["text"]) if "text" in b else sum(len(x) for x in b["lines"]) for b in pre_blocks)
            total_chars += ch_chars
            chapters.append({
                "index": 0,
                "level": 0,
                "raw_level": min_level,
                "title": "卷首",
                "chars": ch_chars,
                "blocks": pre_blocks,
            })

        for hi, (line_idx, raw_lv, ch_title) in enumerate(headings):
            end_idx = headings[hi + 1][0] if hi + 1 < len(headings) else len(lines)
            body_blocks, g_cnt, n_cnt = _parse_body_blocks(lines[line_idx + 1:end_idx])
            total_gatha += g_cnt
            total_noise += n_cnt
            norm_lv = min(raw_lv - min_level, 2)
            ch_chars = sum(len(b["text"]) if "text" in b else sum(len(x) for x in b["lines"]) for b in body_blocks)
            total_chars += ch_chars
            chapters.append({
                "index": len(chapters),
                "level": norm_lv,
                "raw_level": raw_lv,
                "title": ch_title,
                "chars": ch_chars,
                "blocks": body_blocks,
            })
        has_headings = True
    else:
        min_level = 0
        title, body_lines = _extract_fallback_title(lines, fallback_title)
        body_blocks, g_cnt, n_cnt = _parse_body_blocks(body_lines)
        total_gatha += g_cnt
        total_noise += n_cnt
        ch_chars = sum(len(b["text"]) if "text" in b else sum(len(x) for x in b["lines"]) for b in body_blocks)
        total_chars += ch_chars
        chapters.append({
            "index": 0,
            "level": 0,
            "raw_level": 0,
            "title": title,
            "chars": ch_chars,
            "blocks": body_blocks,
        })
        has_headings = False

    return {
        "has_headings": has_headings,
        "min_hash_level": min_level,
        "total_chapters": len(chapters),
        "total_chars": total_chars,
        "gatha_blocks": total_gatha,
        "noise_filtered": total_noise,
        "chapters": chapters,
    }


def _normalize_work_candidate(canon: str, num: str, works_map: dict):
    canon_u = canon.upper()
    if (canon_u, f"{canon_u}{num}") in works_map:
        return canon_u, f"{canon_u}{num}"
    if num.isdigit():
        padded = num.zfill(4)
        if (canon_u, f"{canon_u}{padded}") in works_map:
            return canon_u, f"{canon_u}{padded}"
    return None


def resolve_work_from_file(filename: str, text_head: str, works_map: dict):
    """
    Guess (canon, work_id) from filename or first 600 chars of text, matching:
    - T10n0279 / T01n0002 / T12n0380 -> (T, T0279) etc.
    - T0279 / X0123 / GAa001 -> exact lookup
    - Built-in aliases (七佛经/大悲经/华严经)
    """
    stem = filename.rsplit("/", 1)[-1]
    for source in (stem, (text_head or "")[:600]):
        for m in RE_CN_T_REF.finditer(source):
            hit = _normalize_work_candidate(m.group(1), m.group(2), works_map)
            if hit:
                return hit
        for m in RE_WORK_REF.finditer(source):
            cand = m.group(1)
            cm = re.match(r"^([A-Z]{1,4})", cand)
            if cm and (cm.group(1), cand) in works_map:
                return cm.group(1), cand
        for keywords, pair in TITLE_ALIASES:
            if any(k in source for k in keywords) and pair in works_map:
                return pair
    return None
