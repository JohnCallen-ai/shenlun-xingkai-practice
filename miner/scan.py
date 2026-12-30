# -*- coding: utf-8 -*-
"""报纸 PDF -> 金句候选（纯规则，无大模型）

用法：
    python scan.py --auto            # 处理 cursor 里还没合并过的所有日期
    python scan.py --date 2026-12-17 # 只处理某一天
    python scan.py --date 2026-12-17 --top 60 --min-score 5

输入： <报纸目录>\\{人民日报,江西日报}\\{YYYY-MM-DD}\\*.pdf（默认 %USERPROFILE%\\Desktop\\报纸，路径可用 --paper-root 覆盖）
输出： data/candidates/candidates-{date}.json

流程：按页头识别版名 -> 过滤版面(广告/体育/国际/健康/资讯/副刊/专版) -> 只取正文块(字号<=12.5)
      -> 切句 -> 规则打分 -> 去重 -> 输出候选（含出处、上下文、页面标题/栏目列表）
"""
import argparse, glob, json, os, re, sys, datetime

try:
    import pymupdf
except Exception:
    import fitz as pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
CAND_DIR = os.path.join(DATA, "candidates")
DEFAULT_PAPER_ROOT = os.path.join(os.path.expanduser("~"), "Desktop", "报纸")
PAPERS = ["人民日报", "江西日报"]

# 版名白名单（按长度优先匹配）
PAGE_NAMES = ["民主政治", "特别报道", "乡村振兴", "要闻", "评论", "理论", "政治", "经济", "社会",
              "法治", "文化", "科技", "生态", "党建", "民生", "政文", "教育", "观察", "视点",
              "综合", "专版", "特刊", "广告", "体育", "国际", "副刊", "健康", "资讯", "行业"]
EXCLUDED_PAGES = {"广告", "体育", "国际", "副刊", "特刊", "专版", "健康", "资讯", "行业", "综合", "教育"}
PARA_PAGES = {"评论", "理论", "要闻"}   # 限时抄写段落只从评论/理论/要闻版取
PARA_BAD = re.compile(r"记者|本报|本报讯|新华社|电（|讯（|网讯|编辑|摄|图片|版次|原标题|（图|□|■|｜")

VALUE = re.compile(r"根本|关键|前提|基础|底色|试金石|要义|动力|保障|支撑|基石|核心|生命线|题中之义|必然要求|重要抓手|着力点|落脚点|出发点|风向标|压舱石|定盘星")
PATTERNS = [
    ("是…的…", re.compile(r"是.{2,16}的(根本|关键|前提|基础|底色|试金石|要义|保障|支撑|动力|核心|生命线)")),
    ("才能/唯有", re.compile(r"(才能|方能|唯有|只有)")),
    ("越…越…", re.compile(r"越.{1,12}越")),
    ("既要…又要…", re.compile(r"既要.{1,24}又要")),
    ("不仅…更…", re.compile(r"(不仅|不但).{1,24}(更要|更|还)")),
    ("以…为…", re.compile(r"以.{1,14}为")),
    ("说到底", re.compile(r"说到底|归根到底|归根结底|从根本上看")),
    ("是…也是…", re.compile(r"是.{2,14}，?也是")),
    ("要+动词", re.compile(r"要(坚持|把|以|在|让|善于|敢于|勇于)")),
    ("关键在", re.compile(r"(关键|要害|核心|难点|堵点)在")),
]
BAD = re.compile(r"[0-9０-９%％]|记者|本报|本报讯|新华社|电（|讯（|网讯|编辑|报道|摄|图片|版次|同比|环比|增长|亿元|万元|亩|公里|周年|届|月\d+日|\d+月|上午|下午|会议指出|会议认为|开幕式|会见|会谈|致辞|市委|省委|县委|区委|市委书记|省委书记|他指出|她指出|表示[，：]|说道|坦言|直言|告诉记者|介绍说|据介绍|据了解|笑着说|感慨|回忆|坦言道|他问|有人问|解释[，：]|说[，：]“")
BAD_TAIL = re.compile(r"[：:，、；]$")
AUTHORITY = re.compile(r"(总书记|习近平|主席).{0,8}(指出|强调|要求|嘱托|讲话)")

FOOTER_MARK = re.compile(r"责任编辑|本版|邮箱|社址|定价|零售|发行|统一连续出版物号|邮发代号|摘编自|地址：|电话|邮编|投稿|数据来源|版式|视觉")


def norm_text(s):
    s = re.sub(r"[ \t\r\n\u3000]+", "", s or "")
    return s


def core_len(s):
    return len(re.sub(r"[，。；、！？：:“”‘’\"'（）()《》\-—…·]", "", s))


def detect_page_name(header_text):
    best = ""
    for name in PAGE_NAMES:
        if name in header_text and len(name) > len(best):
            best = name
    return best


def split_sentences(text):
    parts = re.split(r"(?<=[。！？])", text)
    out = []
    for p in parts:
        p = p.strip()
        if p and p[-1] in "。！？":
            out.append(p)
    return out


def sanitize_sentence(s):
    """清理跨栏/跨段造成的引号碎片与残句，返回 None 表示丢弃。"""
    if not s:
        return None
    s = re.sub(r'^[”’"、，。；：）】》]+', "", s.strip())
    # 只有右引号没有左引号：丢掉右引号前的碎片
    if s.count("”") > s.count("“") and "”" in s:
        s = s[s.index("”") + 1:].strip()
    # 只有左引号没有右引号：去掉开头的左引号
    if s.count("“") > s.count("”") and s.startswith("“"):
        s = s[1:].strip()
    s = re.sub(r'^[”’"、，。；：）】》]+', "", s)
    s = s.rstrip("“‘，；、")
    if len(s) < 8 or s[-1] not in "。！？":
        return None
    if s[-1] == "？":
        return None  # 不要问句
    body = s.rstrip("。！？")
    first_clause = re.split(r"[，；、：]", body)[0]
    if len(first_clause) <= 3:
        return None  # 开头是残词（如“度，”“平、对等”的”））
    if core_len(s) < 12 or core_len(s) > 60:
        return None
    if "……" in s or "…" in s:
        return None
    return s


def score_sentence(s, is_first=False):
    n = core_len(s)
    flags = []
    sc = 0
    if 12 <= n <= 48:
        sc += 2; flags.append("长度")
    if VALUE.search(s):
        sc += 2; flags.append("价值词")
    pats = [name for name, rx in PATTERNS if rx.search(s)]
    sc += min(len(pats), 2)
    flags += ["式:" + p for p in pats[:2]]
    # 对仗 / 排比
    anti = 0
    if "，" in s:
        halves = re.split(r"[，；]", s.rstrip("。！？"))
        if len(halves) >= 2 and abs(len(halves[0]) - len(halves[1])) <= 2 and len(halves[0]) >= 5:
            anti = 1
        if len(halves) >= 3:
            ls = [len(x) for x in halves if len(x) >= 4]
            if len(ls) >= 3 and max(ls) - min(ls) <= 2:
                anti = 2
    if anti:
        sc += anti; flags.append("对仗" if anti == 1 else "排比")
    # 四字格连用
    if len(re.findall(r"[\u4e00-\u9fff]{4}[、，；]", s)) >= 2:
        sc += 1; flags.append("四字格")
    if re.search(r"[“”‘’「」]", s):
        sc += 1; flags.append("引号")
    if is_first:
        sc += 1; flags.append("段首")
    if BAD.search(s) or BAD_TAIL.search(s):
        sc -= 4; flags.append("新闻标记")
    return sc, flags, anti, pats


def extract_paragraphs(clean, min_len=150, max_len=340):
    """把同一正文块里的连续整句拼成 180-320 字的段落（遇到被丢弃的残句就断开）。"""
    segs, cur = [], []
    for s, _ in clean:
        if s is None:
            if cur: segs.append(cur); cur = []
            continue
        cur.append(s)
    if cur: segs.append(cur)
    out = []
    for seg in segs:
        buf, L = [], 0
        for x in seg:
            if L + len(x) > max_len and L >= min_len:
                out.append("".join(buf)); buf = []; L = 0
            buf.append(x); L += len(x)
        if min_len <= L <= max_len:
            out.append("".join(buf))
    return out


def block_text(block):
    return norm_text("".join(sp["text"] for ln in block.get("lines", []) for sp in ln.get("spans", [])))


def block_max_size(block):
    sizes = [sp["size"] for ln in block.get("lines", []) for sp in ln.get("spans", []) if sp.get("text", "").strip()]
    return max(sizes) if sizes else 0.0


def process_pdf(pdf_path, paper, date_str, top_n, min_score, exclude_markers):
    doc = pymupdf.open(pdf_path)
    page_h = doc[0].rect.height if doc.page_count else 800
    out_cands = []
    out_paras = []
    pages_info = []
    for pno in range(doc.page_count):
        page = doc[pno]
        ph = page.rect.height
        dd = page.get_text("dict")
        blocks = []
        for b in dd.get("blocks", []):
            if b.get("type") != 0:
                continue
            txt = block_text(b)
            if not txt:
                continue
            blocks.append({"bbox": b["bbox"], "text": txt, "size": block_max_size(b),
                           "w": b["bbox"][2] - b["bbox"][0], "h": b["bbox"][3] - b["bbox"][1]})
        # 页头
        header_txt = "".join(b["text"] for b in blocks if b["bbox"][3] <= 70)
        page_name = detect_page_name(header_txt) if header_txt else ""
        pages_info.append({"page": pno + 1, "page_name": page_name, "blocks": len(blocks)})
        if page_name in EXCLUDED_PAGES or not page_name:
            continue
        # 标题 / 栏目
        titles, columns = [], []
        for b in blocks:
            if b["bbox"][1] <= 70 or b["bbox"][3] >= ph - 40:
                continue
            horizontal = b["w"] >= b["h"] * 1.2
            if not horizontal:
                continue
            if b["size"] >= 20 and 4 <= len(b["text"]) <= 36 and not b["text"].startswith("（"):
                titles.append(b["text"])
            elif 13 <= b["size"] < 20 and len(b["text"]) <= 14 and ("■" in b["text"] or len(b["text"]) <= 8):
                t = b["text"].replace("■", "").replace("R", "").strip()
                if t and t not in columns:
                    columns.append(t)
        # 正文块
        body = []
        for b in blocks:
            if b["bbox"][1] <= 70 or b["bbox"][3] >= ph - 40:
                continue
            if b["size"] > 12.5:
                continue
            t = b["text"]
            if len(t) < 15:
                continue
            if FOOTER_MARK.search(t):
                continue
            if exclude_markers and exclude_markers.search(t):
                continue
            body.append(b)
        # 按阅读顺序（先列后行）粗略排序
        body.sort(key=lambda b: (round(b["bbox"][0] / 130), b["bbox"][1]))
        # 去重：同一段落在相邻块重复出现
        seen_blocks = set()
        para_idx = 0
        for b in body:
            key = b["text"][:40]
            if key in seen_blocks:
                continue
            seen_blocks.add(key)
            para_idx += 1
            sents = split_sentences(b["text"])
            clean = []
            for si, raw in enumerate(sents):
                s = sanitize_sentence(raw)
                clean.append((s, si == 0))
            if page_name in PARA_PAGES:
                for pt in extract_paragraphs(clean):
                    if PARA_BAD.search(pt):
                        continue
                    if not (140 <= core_len(pt) <= 340):
                        continue
                    out_paras.append({
                        "paper": paper, "date": date_str, "page": pno + 1, "page_name": page_name,
                        "para": para_idx, "text": pt, "len": len(pt),
                        "page_titles": titles[:8], "_order": len(out_paras),
                    })
            for si, (s, is_first) in enumerate(clean):
                if not s:
                    continue
                sc, flags, anti, pats = score_sentence(s, is_first=is_first)
                if AUTHORITY.search(s):
                    sc += 1
                    flags.append("权威引语")
                    # 权威引语不因“指出：”类标记被扣分：补回
                    if "新闻标记" in flags:
                        sc += 4
                        flags.remove("新闻标记")
                if sc < min_score:
                    continue
                prev_raw = clean[si - 1][0] if si > 0 else ""
                next_raw = clean[si + 1][0] if si + 1 < len(clean) else ""
                out_cands.append({
                    "paper": paper, "date": date_str, "page": pno + 1, "page_name": page_name,
                    "para": para_idx, "sent": si + 1, "score": sc, "flags": flags,
                    "text": s, "len": core_len(s),
                    "prev": prev_raw or "",
                    "next": next_raw or "",
                    "page_titles": titles[:8], "page_columns": columns[:6],
                    "_order": len(out_cands),
                })
    doc.close()
    # 同文去重（保留分高、分同取先出现）
    uniq = {}
    for c in out_cands:
        k = re.sub(r"[，。；、！？：“”‘’\"'（）()《》\s]", "", c["text"])[:80]
        old = uniq.get(k)
        if old is None or c["score"] > old["score"]:
            uniq[k] = c
    cands = list(uniq.values())
    cands.sort(key=lambda c: (-c["score"], c["len"], c["_order"]))
    cands = cands[:top_n]
    for c in cands:
        c.pop("_order", None)
    # 段落去重（按前60字）并挑靠 250 字的
    pu = {}
    for x in out_paras:
        k = re.sub(r"[，。；、！？：“”‘’\"'（）()《》\s]", "", x["text"])[:60]
        if k not in pu:
            pu[k] = x
    paras = sorted(pu.values(), key=lambda x: (abs(x["len"] - 250), x["page"], x["_order"]))[:12]
    return cands, pages_info, paras


def list_date_dirs(paper_root):
    """返回 {date: {paper: [pdf paths]}}"""
    res = {}
    for paper in PAPERS:
        base = os.path.join(paper_root, paper)
        if not os.path.isdir(base):
            continue
        for d in os.listdir(base):
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                continue
            p = os.path.join(base, d)
            if not os.path.isdir(p):
                continue
            pdfs = sorted(glob.glob(os.path.join(p, "*.pdf")))
            if pdfs:
                res.setdefault(d, {})[paper] = pdfs
    return res


def load_cursor():
    p = os.path.join(DATA, "cursor.json")
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return {"merged_dates": []}


def run_date(date_str, papers_map, paper_root, top_n, min_score, exclude_markers):
    all_c = []
    all_p = []
    papers_info = []
    for paper in PAPERS:
        pdfs = papers_map.get(paper) or []
        if not pdfs:
            continue
        pdf = pdfs[0]
        c, pinfo, pp = process_pdf(pdf, paper, date_str, top_n, min_score, exclude_markers)
        all_c += c
        all_p += pp
        papers_info.append({"paper": paper, "pdf": pdf, "pages": pinfo})
    # 全局再按分数排序，重编 id
    all_c.sort(key=lambda c: (-c["score"], c["len"], c["paper"]))
    prefix = {"人民日报": "RM", "江西日报": "JX"}
    for i, c in enumerate(all_c):
        c["id"] = "%s-%s-%02d-%03d" % (prefix.get(c["paper"], "XX"), date_str.replace("-", ""), c["page"], i + 1)
    all_p.sort(key=lambda x: (abs(x["len"] - 250), x["paper"], x["page"]))
    all_p = all_p[:16]
    for i, x in enumerate(all_p):
        x.pop("_order", None)
        x["id"] = "P-%s-%s-%02d" % (prefix.get(x["paper"], "XX"), date_str.replace("-", ""), i + 1)
    doc = {"date": date_str, "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
           "params": {"top_n": top_n, "min_score": min_score},
           "papers": papers_info, "candidates": all_c, "paragraphs": all_p}
    os.makedirs(CAND_DIR, exist_ok=True)
    out = os.path.join(CAND_DIR, "candidates-%s.json" % date_str)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return out, all_c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--date", default="")
    ap.add_argument("--paper-root", default=DEFAULT_PAPER_ROOT)
    ap.add_argument("--top", type=int, default=60)
    ap.add_argument("--min-score", type=int, default=5)
    ap.add_argument("--exclude", default="")
    a = ap.parse_args()
    exclude_markers = re.compile(a.exclude) if a.exclude else None
    dmap = list_date_dirs(a.paper_root)
    if not dmap:
        print("NO_PAPERS: 未找到任何报纸 PDF，路径=%s" % a.paper_root)
        return 0
    dates = []
    if a.date:
        dates = [a.date] if a.date in dmap else []
    elif a.auto:
        cur = load_cursor()
        done = set(cur.get("merged_dates") or [])
        dates = sorted(d for d in dmap if d not in done)
    else:
        ap.print_help(); return 0
    if not dates:
        print("NO_NEW: 没有需要处理的报纸（已合并 %s）" % ",".join(sorted(set(load_cursor().get("merged_dates") or []))))
        return 0
    for d in dates:
        out, cands = run_date(d, dmap[d], a.paper_root, a.top, a.min_score, exclude_markers)
        from collections import Counter
        cc = Counter(c["paper"] for c in cands)
        high = sum(1 for c in cands if c["score"] >= 6)
        print("SCANNED %s -> %d 条候选 (%s; >=6分 %d) -> %s" % (
            d, len(cands), ", ".join("%s %d" % (k, v) for k, v in cc.items()), high, out))
        try:
            np = len(json.load(open(out, encoding="utf-8")).get("paragraphs") or [])
        except Exception:
            np = 0
        print("        段落候选 %d 段（评论/理论版，180-320字，用于限时抄写）" % np)
    return 0


if __name__ == "__main__":
    sys.exit(main())
