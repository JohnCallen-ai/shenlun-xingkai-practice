# -*- coding: utf-8 -*-
"""把 picks（评审定稿）校验后并入金句库 golden.json，并重建 data.js。

用法：
    python merge.py --picks data/picks-2026-12-30.json
    python merge.py --picks data/picks-xxx.json --dates 2026-12-03,2026-12-07

校验：
1) 逐字回链：每条 text 必须能在候选池同 id 候选原文里找到（去空白、统一引号后子串校验）。
2) 去重：与库内已有金句字面相同或 2-gram Jaccard >= 0.8 视为重复，跳过。
3) 写库前备份 golden.json -> golden.bak.json；cursor.json 记录已合并日期。
"""
import argparse, datetime, json, os, re, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
CAND = os.path.join(DATA, "candidates")
GOLDEN = os.path.join(DATA, "golden.json")
CURSOR = os.path.join(DATA, "cursor.json")
PARAS = os.path.join(DATA, "paragraphs.json")
TERMS = os.path.join(DATA, "terms.json")
RUNS = os.path.join(ROOT, "runs")
DATA_JS = os.path.join(ROOT, "data.js")


def norm(s):
    s = (s or "")
    s = s.replace("“", "\"").replace("”", "\"").replace("‘", "'").replace("’", "'")
    s = re.sub(r"\s+", "", s)
    return s


def bigrams(s):
    s = norm(s)
    s = re.sub(r"[，。；、！？：:,.!?;\"'（）()《》\-—…·]", "", s)
    return set(s[i:i + 2] for i in range(max(0, len(s) - 1)))


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_json(p, default=None):
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def load_paragraphs_index():
    idx = {}
    if not os.path.isdir(CAND):
        return idx
    for fn in os.listdir(CAND):
        if fn.startswith("candidates-") and fn.endswith(".json"):
            d = load_json(os.path.join(CAND, fn), {})
            for c in d.get("paragraphs", []):
                idx[c["id"]] = c
    return idx


def load_candidates_index():
    idx = {}
    if not os.path.isdir(CAND):
        return idx
    for fn in os.listdir(CAND):
        if fn.startswith("candidates-") and fn.endswith(".json"):
            d = load_json(os.path.join(CAND, fn), {})
            for c in d.get("candidates", []):
                idx[c["id"]] = c
    return idx


def verify_verbatim(text, cand, pdf_cache=None):
    """逐字校验：picks.text 必须与候选原文完全一致（规整空白/引号后）。"""
    if not cand:
        return False
    return norm(text) == norm(cand.get("text", ""))


def rebuild_data_js(golden, terms, paras=None):
    """生成 data.js：window.PRACTICE_DATA = {...}; 供 index.html 以 file:// 直接加载。"""
    paras = paras or []
    payload = {
        "meta": {
            "updated": datetime.date.today().isoformat(),
            "quotes": len(golden.get("quotes", [])),
            "terms": len(terms.get("terms", [])),
            "pairs": len(terms.get("pairs", [])),
            "dictation": len(terms.get("dictation", [])),
            "paragraphs": len(paras),
        },
        "quotes": golden.get("quotes", []),
        "terms": terms.get("terms", []),
        "pairs": terms.get("pairs", []),
        "dictation": terms.get("dictation", []),
        "paragraphs": paras,
    }
    js = "window.PRACTICE_DATA = " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n"
    with open(DATA_JS, "w", encoding="utf-8") as f:
        f.write(js)
    return len(js)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--picks", required=True)
    ap.add_argument("--dates", default="", help="标记为已合并的报纸日期，逗号分隔；默认取 picks 里的日期")
    ap.add_argument("--run-note", default="")
    a = ap.parse_args()

    picks_path = a.picks if os.path.isabs(a.picks) else os.path.join(ROOT, a.picks)
    picks_doc = load_json(picks_path)
    if not picks_doc:
        print("ERR: picks 文件不存在或为空:", picks_path); return 1
    picks = picks_doc.get("picks", [])
    cidx = load_candidates_index()
    golden = load_json(GOLDEN, {"version": 1, "updated": "", "quotes": []})
    old_quotes = golden.get("quotes", [])
    old_bgs = [(q["id"], bigrams(q["text"])) for q in old_quotes]
    old_texts = {norm(q["text"]) for q in old_quotes}

    today = datetime.date.today().isoformat()
    accepted, rejected = [], []
    seq = len(old_quotes)
    for p in picks:
        pid = p.get("id", "")
        cand = cidx.get(pid)
        if not verify_verbatim(p.get("text", ""), cand):
            rejected.append((pid, "回链校验失败：候选池找不到或文字不一致"))
            continue
        n = norm(p["text"])
        if n in old_texts:
            rejected.append((pid, "与库内已有金句完全相同"))
            continue
        bg = bigrams(p["text"])
        dup = next((qid for qid, ob in old_bgs if jaccard(bg, ob) >= 0.8), None)
        if dup:
            rejected.append((pid, "与库内金句相似度过高(%s)" % dup))
            continue
        seq += 1
        src = cand
        q = {
            "id": "g-%s-%03d" % (src["date"].replace("-", ""), seq),
            "text": p["text"],
            "type": p.get("type", "观点"),
            "themes": p.get("themes", []),
            "use": p.get("use", []),
            "note": p.get("note", ""),
            "source": {"paper": src["paper"], "date": src["date"], "page": src["page"], "page_name": src["page_name"]},
            "rule_score": src.get("score", 0),
            "added": today,
            "src_id": pid,
        }
        accepted.append(q)
        old_texts.add(n)
        old_bgs.append((q["id"], bg))

    if accepted and os.path.exists(GOLDEN):
        shutil.copyfile(GOLDEN, os.path.join(DATA, "golden.bak.json"))
    golden["quotes"] = old_quotes + accepted
    golden["version"] = 1
    golden["updated"] = today
    golden["quote_count"] = len(golden["quotes"])
    with open(GOLDEN, "w", encoding="utf-8") as f:
        json.dump(golden, f, ensure_ascii=False, indent=1)

    # cursor
    cur = load_json(CURSOR, {"merged_dates": []})
    dates = [x.strip() for x in a.dates.split(",") if x.strip()] if a.dates else sorted(
        {p["source"]["date"] for p in accepted if p.get("source")})
    md = set(cur.get("merged_dates") or [])
    md.update(dates)
    cur["merged_dates"] = sorted(md)
    cur["updated"] = today
    with open(CURSOR, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=1)

    # 段落（限时抄写用）：picks_doc.paragraphs = [{id, text}]
    ppicks = picks_doc.get("paragraphs") or []
    para_doc = load_json(PARAS, {"version": 1, "count": 0, "paragraphs": []})
    old_paras = para_doc.get("paragraphs", [])
    pidx = load_paragraphs_index()
    old_p_texts = {norm(x["text"]) for x in old_paras}
    old_p_bgs = [bigrams(x["text"]) for x in old_paras]
    p_acc, p_rej = [], []
    pseq = len(old_paras)
    for pp in ppicks:
        pid = pp.get("id", "")
        pc = pidx.get(pid)
        if not pc or norm(pp.get("text", "")) != norm(pc.get("text", "")):
            p_rej.append((pid, "段落回链校验失败：段落候选池找不到或文字不一致"))
            continue
        n = norm(pp["text"])
        if n in old_p_texts:
            p_rej.append((pid, "段落已存在"))
            continue
        bg = bigrams(pp["text"])
        if any(jaccard(bg, ob) >= 0.8 for ob in old_p_bgs):
            p_rej.append((pid, "与已有段落相似度过高"))
            continue
        pseq += 1
        p_acc.append({
            "id": "p-%s-%03d" % (pc["date"].replace("-", ""), pseq),
            "text": pp["text"], "len": len(pp["text"]),
            "source": {"paper": pc["paper"], "date": pc["date"], "page": pc["page"], "page_name": pc["page_name"]},
            "added": today, "src_id": pid,
        })
        old_p_texts.add(n); old_p_bgs.append(bg)
    if p_acc:
        if os.path.exists(PARAS):
            shutil.copyfile(PARAS, os.path.join(DATA, "paragraphs.bak.json"))
        para_doc["paragraphs"] = old_paras + p_acc
        para_doc["version"] = 1
        para_doc["updated"] = today
        para_doc["count"] = len(para_doc["paragraphs"])
        with open(PARAS, "w", encoding="utf-8") as f:
            json.dump(para_doc, f, ensure_ascii=False, indent=1)

    # data.js
    terms = load_json(TERMS, {})
    js_len = rebuild_data_js(golden, terms, para_doc.get("paragraphs", []))

    # run log
    os.makedirs(RUNS, exist_ok=True)
    from collections import Counter
    by_date = Counter(q["source"]["date"] for q in accepted)
    by_type = Counter(q["type"] for q in accepted)
    by_theme = Counter(t for q in accepted for t in q["themes"])
    log = []
    log.append("# 金句入库记录 %s" % today)
    log.append("")
    log.append("- 定稿文件：`%s`" % os.path.relpath(picks_path, ROOT).replace("\\", "/"))
    log.append("- 本轮入库 **%d** 条；库内合计 **%d** 条" % (len(accepted), len(golden["quotes"])))
    log.append("- 按日期：%s" % "，".join("%s×%d" % (k, v) for k, v in sorted(by_date.items())))
    log.append("- 按类型：%s" % "，".join("%s×%d" % (k, v) for k, v in by_type.most_common()))
    log.append("- 按主题：%s" % "，".join("%s×%d" % (k, v) for k, v in by_theme.most_common()))
    if rejected:
        log.append("")
        log.append("## 被拒（%d）" % len(rejected))
        for pid, why in rejected:
            log.append("- %s：%s" % (pid, why))
    if a.run_note:
        log.append("")
        log.append("## 备注")
        log.append(a.run_note)
    log.append("")
    log.append("## 入库清单")
    for q in accepted:
        s = q["source"]
        log.append("- `%s` [%s] %s（%s %s 第%d版·%s）" % (
            q["id"], q["type"], q["text"], s["paper"], s["date"], s["page"], s["page_name"]))
    lp = os.path.join(RUNS, "%s.md" % today)
    para_log = []
    if p_acc or p_rej:
        para_log.append("")
        para_log.append("## 限时抄写段落（入库 %d / 被拒 %d）" % (len(p_acc), len(p_rej)))
        for q in p_acc:
            s2 = q["source"]
            para_log.append("- `%s` %d 字（%s %s 第%d版·%s）%s" % (q["id"], q["len"], s2["paper"], s2["date"], s2["page"], s2["page_name"], q["text"][:40] + "…"))
        for pid, why in p_rej:
            para_log.append("- REJECT %s：%s" % (pid, why))
    if not accepted and not rejected and os.path.exists(lp) and para_log:
        # 只追加段落小节，不覆盖当天已有的句子入库日志
        with open(lp, "a", encoding="utf-8") as f:
            f.write("\n".join(para_log) + "\n")
    else:
        log.extend(para_log)
        with open(lp, "w", encoding="utf-8") as f:
            f.write("\n".join(log) + "\n")

    print("ACCEPTED %d / REJECTED %d / TOTAL %d" % (len(accepted), len(rejected), len(golden["quotes"])))
    print("PARAS +%d / reject %d / TOTAL %d" % (len(p_acc), len(p_rej), len(para_doc.get("paragraphs", []))))
    for pid, why in p_rej:
        print("  PARA REJECT", pid, why)
    for pid, why in rejected:
        print("  REJECT", pid, why)
    print("data.js bytes:", js_len, "log:", lp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
