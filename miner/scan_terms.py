# -*- coding: utf-8 -*-
"""报纸 PDF -> 申论规范词候选（纯规则 + 统计，无大模型 API）

用法：
    python scan_terms.py --auto                # 只处理 terms_cursor 里还没扫过的日期
    python scan_terms.py --date 2026-12-17     # 只处理某一天
    python scan_terms.py --auto --top 80 --min-freq 8 --window 45

原理：
1) 复用 scan.py 的版面过滤逻辑，只取正文块（跳过广告/体育/国际/副刊等）；
2) 对汉字串做 2~7 字 n-gram 统计：频次、跨日期/跨版面出现、凝固度(PMI)、左右自由度(信息熵)；
3) 黑名单过滤：地名/机构/人名/数字单位/泛词/虚词开头结尾；
4) 只对「本批新日期」产出候选 data/candidates/term-candidates-{date}.json（带原句上下文与出处）。
统计口径为最近 window 天内本地已有报纸（默认 45 天），快照写入 data/term_stats.json。
"""
import argparse, datetime, glob, json, math, os, re, sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scan as sq  # noqa: E402  复用版面白名单 / 剔除规则 / 文本工具

try:
    import pymupdf
except Exception:
    import fitz as pymupdf

ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
CAND_DIR = os.path.join(DATA, "candidates")
TERMS_JSON = os.path.join(DATA, "terms.json")
CURSOR = os.path.join(DATA, "terms_cursor.json")
STATS = os.path.join(DATA, "term_stats.json")
CACHE_DIR = os.path.join(HERE, "cache")
DEFAULT_PAPER_ROOT = os.path.join(os.path.expanduser("~"), "Desktop", "报纸")
PAPERS = sq.PAPERS

NMIN, NMAX = 4, 8
CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
SENT_SPLIT = re.compile(r"[^。！？；]+[。！？；]?")

# 泛词 / 停用词（整词匹配直接丢弃）
STOP = set("""
我们 他们 你们 自己 大家 人们 一个 一些 一种 一起 一样 一直 一定 一般 一切 这个 那个 这些 那些 这样 那样 这里 那里
什么 怎么 怎样 为什么 因为 所以 但是 不过 而且 然后 如果 虽然 以及 同时 此外 另外 目前 现在 今天 今年 明年 去年 日前 近日
时间 时候 地方 地区 城市 农村 国家 社会 世界 中国 我国 本国 本地 全省 全市 全国 各地 双方 多方 各方 有关 相关 各级 各部门
发展 建设 工作 问题 情况 水平 方面 推动 推进 加强 坚持 完善 提升 提高 实现 促进 保障 服务 管理 治理 改革 创新 开放 合作
进行 开展 通过 根据 按照 依据 围绕 结合 面对 针对 关于 对于 由于 为了 以便 从而 进而 因此 因而 于是 并且 或者 还是
必须 需要 应该 应当 可以 能够 可能 已经 正在 将要 即将 不断 持续 全面 深入 切实 进一步 有效 积极 扎实 认真 充分 更好 更多
更大 更高 更强 更加 很多 许多 不少 大量 广泛 普遍 共同 一致 重要 重大 主要 基本 根本 关键 核心 重点 难点 热点 焦点
指出 强调 表示 要求 认为 提出 介绍 说 记者 本报 报道 消息 新闻 编辑 人民 群众 干部 领导 党员 组织 单位 部门 地方 基层
第一 第二 第三 首先 其次 再次 最后 之一 其中 期间 以来 之后 之前 同时 又是 也是 就是 还是 只是 不仅 不但 而是 不是
""".split())

BAD_START = set("的了和与及等是在为把这将被将对从向于而并且或就都也还很太更最又再才只不没要会能可该其所之此")
BAD_END = set("的了和与及等是在为把这将被将对从向于而并且或就都也还很太更最又再才只不没要会能可该其所之此")
# 虚词结尾（单字，排除在词内但不在词尾）
BAD_END_STRICT = set("的了着过吗呢吧啊呀哦嘛和与及等是在为把这将被将对从向于而并且或就都也还很太更最又再才只不没要会能可该其所之此")

# 机构 / 地名 / 职务 / 媒体后缀（整词以这些结尾直接丢弃）
INST_SUFFIX = re.compile(
    r"(省|市|县|区|乡|镇|村|街道|社区|居委会|村委会|政府|党委|纪委|监委|人大|政协|法院|检察院|公安局|派出所|"
    r"局|厅|委|办|部|院|所|中心|公司|集团|银行|大学|学院|学校|中学|小学|医院|协会|学会|基金会|联合会|委员会|"
    r"日报|晚报|时报|商报|新闻网|电视台|广播|通讯社|出版社|杂志|期刊|书记|市长|省长|县长|区长|乡长|镇长|村长|"
    r"主任|部长|局长|厅长|院长|校长|所长|董事长|总经理|经理|记者|编辑|教授|院士|研究员|大使|发言人)$"
)
# 以动词/副词开头的短语（不是名词性术语）
BAD_PREFIX = re.compile(
    r"^(持续|不断|深入|全面|切实|着力|推动|推进|加快|加强|坚持|坚决|大力|积极|稳妥|有序|扎实|有效|充分|更好|进一步|深化|"
    r"优化|打造|培育|构建|完善|健全|强化|夯实|实现|促进|提升|提高|扩大|拓展|增强|凝聚|激发|释放|破解|解决|应对|防范|化解|"
    r"保障|改善|增进|维护|确保|抓好|做好|落实|开展|实施|进行|转化为|转为|成为|作为|属于|包括|存在|出现|取得|达到|逐步|"
    r"有助于|有利于|关系到|事关|涉及|围绕|聚焦|以|把|对|在|将|向|从|与|和|及|为|是|有)"
)
UNIT_BAD = re.compile(r"[0-9０-９]|亿元|万元|千元|美元|亿吨|万吨|万亩|亿亩|公里|千米|平方米|立方米|公斤|公斤|千瓦|兆瓦|个百分点|同比|环比")
TERM_SUFFIX = re.compile(
    r"(化|性|型|式|机制|体系|能力|思维|理念|工程|行动|战略|格局|路径|抓手|高地|底座|共同体|生产力|经济|产业|市场|平台|载体|"
    r"纽带|桥梁|引擎|动能|优势|红利|空间|模式|方式|方法|制度|政策|法规|条例|准则|规范|标准|规则|规划|方案|计划|清单|台账|"
    r"闭环|链条|链|生态|文明|福祉|获得感|幸福感|安全感|振兴|富裕|强国|大市场|现代化|治理|法治|民主|自信|人才|教育|科技|"
    r"创新|改革|开放|发展|建设|党建|安全|民生|精神|经验|功夫|导向|观念|目标|任务|要求|责任|担当|情怀|视野|境界|共识|"
    r"合力|活力|动力|定力|韧劲|本领|素养|风尚|环境|氛围|土壤|基石|支柱|命脉|根基|灵魂|血脉|基因|密码|钥匙|短板|弱项|"
    r"瓶颈|堵点|痛点|难点|焦点|热点|风险|挑战|机遇|趋势|态势|全局|新局|变局|布局|蓝图|答卷|课题|命题|故事|形象|名片|"
    r"品牌|标杆|典范|样板|示范|试点|先行区|示范区|阵地|堡垒|旗帜|坐标|标尺|压舱石|定盘星|增长极|增长点|着力点|落脚点|"
    r"出发点|切入点|结合点|平衡点|关键点|制高点|主动权|话语权|新质|要素|资源|能源|粮食|城市|乡村|基层|数字|智能|绿色|"
    r"低碳|循环|公平|正义|秩序|信用|诚信|文化|旅游|健康|养老|托育|就业|住房|消费|投资|贸易|金融|财政|税收|营商|产权|"
    r"专利|质量|效率|人口|老龄化|生育|儿童|青年|妇女|残疾人|退役军人|中和|碳达峰|碳中和)$"
)

# 政策语境词（上下文里出现算加分信号，仅用于 flags/评分）
CUE = re.compile(r"坚持|推进|深化|构建|完善|健全|强化|夯实|统筹|打造|培育|赋能|着力|加快|推动|发展|建设|提升|优化|治理|改革|创新|保障|促进|格局|机制|体系|战略|路径|抓手|高地|示范|试点")

# 公开的与第三方向量库可能重复的热词不做白名单，统一按词表去重


def load_json(p, default=None):
    if not os.path.exists(p):
        return default
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(p, obj, indent=1):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent)


def norm(s):
    return re.sub(r"\s+", "", s or "")


def list_date_dirs(root):
    res = {}
    for paper in PAPERS:
        base = os.path.join(root, paper)
        if not os.path.isdir(base):
            continue
        for d in os.listdir(base):
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                continue
            pdfs = sorted(glob.glob(os.path.join(base, d, "*.pdf")))
            if pdfs:
                res.setdefault(d, {})[paper] = pdfs[0]
    return res


def extract_blocks(pdf_path, paper, date_str):
    """复用 scan.py 的版面/正文过滤，返回正文块列表（不保留标题/图片）。"""
    out = []
    doc = pymupdf.open(pdf_path)
    try:
        for pno in range(doc.page_count):
            page = doc[pno]
            ph = page.rect.height
            dd = page.get_text("dict")
            blocks = []
            for b in dd.get("blocks", []):
                if b.get("type") != 0:
                    continue
                txt = sq.block_text(b)
                if not txt:
                    continue
                blocks.append({"bbox": b["bbox"], "text": txt, "size": sq.block_max_size(b),
                               "w": b["bbox"][2] - b["bbox"][0], "h": b["bbox"][3] - b["bbox"][1]})
            header_txt = "".join(b["text"] for b in blocks if b["bbox"][3] <= 70)
            page_name = sq.detect_page_name(header_txt) if header_txt else ""
            if not page_name or page_name in sq.EXCLUDED_PAGES:
                continue
            seen = set()
            for b in blocks:
                if b["bbox"][1] <= 70 or b["bbox"][3] >= ph - 40:
                    continue
                if b["size"] > 12.5:
                    continue
                if len(b["text"]) < 15:
                    continue
                if sq.FOOTER_MARK.search(b["text"]):
                    continue
                key = b["text"][:40]
                if key in seen:
                    continue
                seen.add(key)
                out.append({"paper": paper, "date": date_str, "page": pno + 1,
                            "page_name": page_name, "text": b["text"]})
    finally:
        doc.close()
    return out


def entropy(counter):
    tot = sum(counter.values())
    if tot <= 0:
        return 0.0
    return -sum((c / tot) * math.log(c / tot) for c in counter.values())


def bad_term(t):
    if t in STOP:
        return "泛词"
    if t[0] in BAD_START or t[-1] in BAD_END_STRICT:
        return "虚词边界"
    if not TERM_SUFFIX.search(t):
        return "无术语形态"
    if BAD_PREFIX.search(t):
        return "动词短语开头"
    if INST_SUFFIX.search(t):
        return "机构/地名"
    if UNIT_BAD.search(t):
        return "数字单位"
    # 单字重复 / 明显叠字
    if len(set(t)) <= 1:
        return "叠字"
    return ""


def run_mining(days_map, window=45, top=80, min_freq=8, min_pmi=3.0, min_ent=0.8, max_days_ctx=3):
    all_dates = sorted(days_map.keys())
    if not all_dates:
        return None
    latest = datetime.date.fromisoformat(all_dates[-1])
    cutoff = (latest - datetime.timedelta(days=window)).isoformat()
    corpus_dates = [d for d in all_dates if d >= cutoff]
    docs = []
    for d in corpus_dates:
        for paper, pdf in days_map[d].items():
            cache_p = os.path.join(CACHE_DIR, "%s-%s.json" % (paper, d))
            cached = load_json(cache_p, None)
            if isinstance(cached, list) and cached:
                docs.extend(cached)
                continue
            try:
                got = extract_blocks(pdf, paper, d)
                docs.extend(got)
                save_json(cache_p, got, indent=0)
            except Exception as e:
                print("WARN: 解析失败 %s %s: %s" % (paper, d, e), file=sys.stderr)

    uni = Counter()
    ng = {n: Counter() for n in range(2, NMAX + 1)}
    npos = 0
    for doc in docs:
        for r in CJK_RUN.findall(doc["text"]):
            L = len(r)
            npos += L
            uni.update(r)
            up = min(NMAX, L)
            for n in range(2, up + 1):
                c = ng[n]
                for i in range(L - n + 1):
                    c[r[i:i + n]] += 1

    # 高频 n-gram 阈值过滤（不保留长尾，减少内存与后续计算）
    for n in range(2, NMAX + 1):
        if n < NMIN:
            ng[n] = Counter({k: v for k, v in ng[n].items() if v >= 2})
        else:
            ng[n] = Counter({k: v for k, v in ng[n].items() if v >= min_freq})

    # 汇总高频 n-gram
    stats = {}
    for n in range(NMIN, NMAX + 1):
        for t, c in ng[n].items():
            if c >= min_freq:
                if bad_term(t):
                    continue
                stats[t] = {"n": n, "freq": c, "left": Counter(), "right": Counter(),
                            "days": set(), "pages": set()}
    if not stats:
        return {"corpus_dates": corpus_dates, "docs": len(docs), "npos": npos, "terms": [], "scored": []}

    # 第二遍：左右邻字、出现日期/版面
    for doc in docs:
        dkey = doc["date"]
        pkey = "%s|%d" % (dkey, doc["page"])
        for r in CJK_RUN.findall(doc["text"]):
            L = len(r)
            for n in range(NMIN, min(NMAX, L) + 1):
                for i in range(L - n + 1):
                    t = r[i:i + n]
                    st = stats.get(t)
                    if st is None:
                        continue
                    st["left"][r[i - 1] if i > 0 else "^"] += 1
                    st["right"][r[i + n] if i + n < L else "$"] += 1
                    st["days"].add(dkey)
                    st["pages"].add(pkey)

    def cnt(sub):
        if len(sub) == 1:
            return uni.get(sub, 0)
        return ng.get(len(sub), {}).get(sub, 0)

    # 过滤 + 打分
    existing = {norm(x.get("term", "")) for x in (load_json(TERMS_JSON, {}) or {}).get("terms", [])}
    scored = []
    for t, st in stats.items():
        freq = st["freq"]
        ndays = len(st["days"])
        npages = len(st["pages"])
        if ndays < 2 and npages < 2:
            continue
        # 凝固度
        pmi = 99.0
        for i in range(1, st["n"]):
            l, r = t[:i], t[i:]
            cl, cr = cnt(l), cnt(r)
            if cl == 0 or cr == 0:
                pmi = -99.0
                break
            pmi = min(pmi, math.log(freq * npos / float(cl * cr)))
        if pmi < min_pmi:
            continue
        # 自由度
        hl = entropy(st["left"])
        hr = entropy(st["right"])
        ent = min(hl, hr)
        if ent < min_ent:
            continue
        flags = []
        if TERM_SUFFIX.search(t):
            flags.append("术语后缀")
        if ndays >= 3:
            flags.append("跨日%d天" % ndays)
        if npages >= 4:
            flags.append("跨版%d页" % npages)
        if re.match(r"^(坚持|推进|深化|构建|完善|健全|强化|夯实|统筹|打造|培育|加快|推动|发展|提升|优化|治理|促进)", t):
            flags.append("政策动宾")
        score = min(freq, 40) + 4 * min(ndays, 10) + 0.8 * min(pmi, 12) + 2 * min(ent, 3) + 3 * len(flags)
        scored.append({"term": t, "freq": freq, "days": ndays, "pages": npages,
                       "pmi": round(pmi, 2), "entropy": round(ent, 2), "score": round(score, 1),
                       "flags": flags, "in_lib": t in existing,
                       "_stat": st})
    scored.sort(key=lambda x: (-x["score"], -x["freq"], x["term"]))
    # 去掉库内已有词（不占候选名额；仍写入 stats 供参考）
    fresh = [x for x in scored if not x["in_lib"]]
    return {"corpus_dates": corpus_dates, "docs": len(docs), "npos": npos, "terms": scored, "fresh": fresh, "docs_raw": docs}


def attach_contexts(cands, docs, per=3):
    """给候选补原句上下文 + 引号/列举标记。"""
    sents = []
    for doc in docs:
        for m in SENT_SPLIT.finditer(doc["text"]):
            s = m.group(0).strip()
            if 6 <= len(s) <= 120:
                sents.append((doc, s))
    for c in cands:
        t = c["term"]
        ctxs, quote_flag, list_flag = [], 0, 0
        for doc, s in sents:
            if t not in s:
                continue
            if ("“" + t in s) or ("”" + t in s):
                quote_flag += 1
            if ("、" + t in s) or (t + "、" in s):
                list_flag += 1
            if len(ctxs) < per and not any(x["sentence"] == s for x in ctxs):
                ctxs.append({"paper": doc["paper"], "date": doc["date"], "page": doc["page"],
                             "page_name": doc["page_name"], "sentence": s})
        c["contexts"] = ctxs
        fl = list(c.get("flags") or [])
        if quote_flag:
            fl.append("引号出现%d次" % quote_flag)
        if list_flag:
            fl.append("列举出现%d次" % list_flag)
        c["flags"] = fl


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--date", default="")
    ap.add_argument("--paper-root", default=DEFAULT_PAPER_ROOT)
    ap.add_argument("--window", type=int, default=45, help="统计窗口天数（默认45）")
    ap.add_argument("--top", type=int, default=80, help="每天输出候选数（默认80）")
    ap.add_argument("--min-freq", type=int, default=8)
    ap.add_argument("--min-pmi", type=float, default=3.0)
    ap.add_argument("--min-ent", type=float, default=0.8)
    a = ap.parse_args()

    dmap = list_date_dirs(a.paper_root)
    if not dmap:
        print("NO_PAPERS: 未找到任何报纸 PDF，路径=%s" % a.paper_root)
        return 0
    cur = load_json(CURSOR, {"scanned_dates": []})
    scanned = set(cur.get("scanned_dates") or [])
    if a.date:
        dates = [a.date] if a.date in dmap else []
    elif a.auto:
        dates = sorted(d for d in dmap if d not in scanned)
    else:
        ap.print_help()
        return 0
    if not dates:
        print("NO_NEW_TERMS: 没有需要处理的报纸（规范词已扫 %s）" % ",".join(sorted(scanned)))
        return 0

    res = run_mining(dmap, window=a.window, top=a.top, min_freq=a.min_freq, min_pmi=a.min_pmi, min_ent=a.min_ent)
    if not res:
        print("NO_PAPERS")
        return 0
    docs_raw = res.pop("docs_raw", [])
    fresh = res["fresh"]
    # 只保留与本批新日期有关的候选
    new_dates = set(dates)
    per_date = {d: [] for d in dates}
    for c in fresh[: max(a.top * 4, 300)]:
        st = c["_stat"]
        hit_dates = sorted(st["days"] & new_dates)
        if not hit_dates:
            continue
        for d in hit_dates:
            per_date[d].append(dict(c))
    for d in dates:
        cands = per_date[d]
        cands.sort(key=lambda x: (-x["score"], -x["freq"], x["term"]))
        cands = cands[: a.top]
        attach_contexts(cands, docs_raw, per=3)
        for i, c in enumerate(cands):
            c.pop("_stat", None)
            c["id"] = "TW-%s-%03d" % (d.replace("-", ""), i + 1)
        out = {"date": d, "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
               "params": {"window": a.window, "min_freq": a.min_freq, "min_pmi": a.min_pmi, "min_ent": a.min_ent,
                          "corpus_dates": res["corpus_dates"], "corpus_chars": res["npos"]},
               "candidates": cands}
        os.makedirs(CAND_DIR, exist_ok=True)
        p = os.path.join(CAND_DIR, "term-candidates-%s.json" % d)
        save_json(p, out, indent=1)
        print("SCANNED_TERMS %s -> %d 条候选 -> %s" % (d, len(cands), p))
        if cands:
            print("  TOP: " + "、".join("%s(%d)" % (c["term"], c["freq"]) for c in cands[:15]))

    # 统计快照 + 游标
    scanned.update(dates)
    save_json(CURSOR, {"scanned_dates": sorted(scanned), "updated": datetime.date.today().isoformat()})
    snap_terms = []
    for c in res["terms"][:300]:
        snap_terms.append({k: c[k] for k in ("term", "freq", "days", "pages", "pmi", "entropy", "score", "flags", "in_lib")})
    save_json(STATS, {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                      "window": a.window, "corpus_dates": res["corpus_dates"], "corpus_chars": res["npos"],
                      "docs": res["docs"], "terms": snap_terms})
    print("STATS: 语料 %d 天 / %d 块 / %d 字；通过规则 %d 个（库内已有 %d，新候选 %d）" % (
        len(res["corpus_dates"]), res["docs"], res["npos"], len(res["terms"]),
        len(res["terms"]) - len(fresh), len(fresh)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
