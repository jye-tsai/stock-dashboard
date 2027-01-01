# -*- coding: utf-8 -*-
"""notify.py ─ 抓完資料後推 LINE（Messaging API push）。
訊息 = 盤後數據摘要（chips/data/latest.json）＋ 庫存段（repo 根目錄 data.json：每檔收盤 / 今日% / 未實現，加總計）。

需 GitHub Secrets：LINE_CHANNEL_TOKEN（Channel access token）、LINE_USER_ID（你的 userId）；任一缺少就靜默跳過。
LINE Notify 已於 2025 年停止服務，故改用 Messaging API。免費方案每月 200 則，所以 chips.yml 只在 15:40 排程那班呼叫。

同一交易日只通知一次：送出後把日期寫進 chips/data/notified.json（workflow 會一起 commit）。
用法：python chips/scripts/notify.py [--dry-run]     --dry-run 只印訊息不送、不寫標記。

data.json 是前端同一把 AES-256-GCM 金鑰混淆的（防君子不防小人，金鑰本來就在公開的 app.js 裡），這裡用 cryptography 解開。
損益公式與 scripts/calc.js 對齊：成本 / 市值四捨五入到元、賣出成本 = 市值 ×（證交稅率 + 手續費率 × 折數）、未實現 = 市值 − 成本 − 賣出成本。"""
import os, sys, json, math, base64, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import read_json, write_json, tw_now                    # 共用小工具(見 common.py)
try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # Windows 主控台 cp950 印不出 emoji，本機 --dry-run 預覽用
except Exception: pass

DRY = "--dry-run" in sys.argv
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
DATA_DIR = os.path.join(ROOT, "chips", "data")
MARK = os.path.join(DATA_DIR, "notified.json")
OBF_KEY = base64.b64decode("3Nr6TNQZewwC/3wye+lwc60BCeWcaPRmQddHyAbS+uc=")
DEFAULT_TAX = 0.003

def js_round(x):            # JS Math.round：.5 往正無限大
    return math.floor(x + 0.5)

def fmt(n):                 # 千分位整數，帶正負
    return f"{int(js_round(n)):+,}"

def fmt2(n):
    return f"{n:,.2f}"

def today_tpe():
    return tw_now().strftime("%Y-%m-%d")

# ── 盤後數據段 ──
def chips_lines():
    p = os.path.join(DATA_DIR, "latest.json")
    if not os.path.exists(p): return ["🐶 盤後數據尚未產生"], None
    t = read_json(p) or {}
    ix, i, f = t.get("index") or {}, t.get("inst") or {}, (t.get("txf") or {}).get("外資") or {}
    mr, tr = t.get("mtx_retail") or {}, t.get("tmf_retail") or {}
    L = [f"🐶 {t['date']} 盤後"]
    if ix: L.append(f"加權 {ix['close']:,} {ix['chg']:+,}　量 {ix['amount_yi']:,} 億")
    if i: L.append(f"外資現貨 {i.get('外資', 0):+.0f} 億｜法人 {i.get('合計', 0):+.0f}")
    if f: L.append(f"外資期貨淨 {f['net']:+,}" + (f"（{f.get('day_net', 0):+,}）" if f.get("day_net") is not None else ""))
    if mr and tr: L.append(f"小台 {mr['ratio_pct']:+.2f}%　微台 {tr['ratio_pct']:+.2f}%")
    if t.get("pc"): L.append(f"P/C(OI) {t['pc'].get('oi_ratio_pct')}%")
    kd = t.get("kd") or {}                                            # 大盤日 KD;反彈提醒成立時放在最上面(門檻在 chips/kd_alert.json)
    if kd.get("alert"): L.insert(1, kd["alert"])
    dr = t.get("derisk") or {}                                        # 減碼警報(2027-01-01):成立 / 警報中 / 解除放最上面,平常只在 🎯 後面帶一行
    dr_top = bool(dr.get("active") or dr.get("event"))
    if dr_top: L[1:1] = [dr["head"], "　" + dr["short"]]
    if kd.get("text"): L.append(kd["text"])
    pr = kd.get("prob") or {}                                         # 反彈目標機率:只帶滿足區兩條,訊息保持精簡
    for r in [x for x in pr.get("rows") or [] if x["name"].startswith("滿足區")]:
        L.append(f"📈 {r['name']} {r['target']:,}:20日內 {r['p20'][0]}~{r['p20'][1]}%" + (f"｜比破 {pr['floor']:,} 先到 {r['first']}%" if r.get("first") is not None else ""))
    en = kd.get("entry") or {}                                        # 進場點位檢討(2026-12-21):狀態 + 建議回檔區
    if en.get("status"):
        L.append("🎯 " + en["status"])
        au = en.get("auto")
        if au and au["from"] != au["to"]: L.append(f"🎯 買回區自動調整 {au['from'][0]:,}～{au['from'][1]:,} → {au['to'][0]:,}～{au['to'][1]:,}（明天起）")
        elif en.get("zone"): L.append(f"🎯 買回區 {en['zone'][0]:,}～{en['zone'][1]:,}（這波反彈 0.5～0.618 回檔）")
    if dr.get("head") and not dr_top: L += [dr["head"], "　" + dr["short"]]
    el = t.get("entry_lights") or {}                                  # 進場燈號(2027-01-01):跟減碼警報放一起
    if el.get("head"): L += [el["head"], "　" + el["short"]]
    MISS = {"inst": "外資現貨", "margin": "融資餘額", "opt": "選擇權", "pc": "P/C", "index": "加權指數",
            "mtx_retail": "小台散戶", "tmf_retail": "微台散戶", "txf.外資": "外資台指期"}
    miss = t.get("missing") or []; core = [MISS.get(k, k) for k in miss if k != "margin"]
    if core: L.append("⚠ 盤後尚未完整公布:" + "、".join(core) + ",後續班次自動更新(最晚明早盤前)")
    if "margin" in miss: L.append("融資餘額待 21:30 更新(沿用前一交易日)")
    ins = (t.get("insight") or {}).get("lines") or []
    if ins: L += ["── 解讀 ──"] + ins            # 價量 / 籌碼衍生解讀(fetch_all 算好存在 json,這裡只轉貼;全部帶,訊息上限 4900 字綽綽有餘)
    pg = t.get("panghu") or {}
    if pg.get("version") == 4 and pg.get("aspects"):     # 胖虎指標 v4:四面向現況描述;有極端事件才附歷史紀錄
        L += ["── 胖虎指標(現況描述) ──"] + ([pg["headline"]] if pg.get("headline") else []) + [f"{a['name']}:{a['short']}" for a in pg["aspects"]]
        SH = {"gap60": "乖離", "vol_ratio": "量能", "foreign20_pct": "外資", "fut_chg20": "期貨20日", "retail": "散戶", "pc": "P/C", "twd20": "台幣", "rv20": "波動"}
        if pg.get("position"): L.append("歷史位置:" + "・".join(f"{SH.get(x['k'], x['name'])} P{x['p']}" for x in pg["position"]))
        for e in pg.get("events") or []:
            L.append(f"⚠ {e['name']}:{e['text']}" + (f"(近 10 日第 {e['day']} 次)" if e.get("day", 1) > 1 else ""))
            if e.get("history_text"): L.append("　" + e["history_text"])
    return L, t.get("date")

# ── 庫存段 ──
def load_data_json():
    p = os.path.join(ROOT, "data.json")
    if not os.path.exists(p): return None
    return decode_data_json(read_json(p))

def decode_data_json(raw):
    """明文 / v1({enc:1,iv,ct} 整包一行)/ v2({enc:2,quotes,head,hist[]} 逐筆 iv‖ct,見 scripts/codec.js)都解成同一個明文 dict"""
    if not (isinstance(raw, dict) and raw.get("enc")): return raw
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    aes = AESGCM(OBF_KEY)
    if raw["enc"] == 1:
        iv, ct = base64.b64decode(raw["iv"]), base64.b64decode(raw["ct"])   # ct 尾 16 bytes 是 tag，AESGCM.decrypt 吃的正是這格式
        return json.loads(aes.decrypt(iv, ct, None).decode("utf-8"))
    def open_(b64):
        all_ = base64.b64decode(b64)
        return json.loads(aes.decrypt(all_[:12], all_[12:], None).decode("utf-8"))
    d = open_(raw["head"])
    quotes = raw.get("quotes") or {}
    for h in d.get("holdings") or []:
        q = quotes.get(h.get("code"))
        if q: h.update(q)
    d["history"] = [open_(x) for x in raw.get("hist") or []]
    for k in ("updated", "priceUpdated"):
        if k in raw: d[k] = raw[k]
    return d

def holding_amounts(h, fees):
    f = fees or {}
    fee_rate, fee_disc, tax = f.get("feeRate", 0), f.get("feeDiscount", 0), (f.get("taxRates") or {})
    lots = h.get("lots") or 0
    cost = js_round((h.get("cost") or 0) * 1000 * lots)
    mv = js_round((h.get("price") or 0) * 1000 * lots)
    tax_rate = tax[h.get("type")] if tax.get(h.get("type")) is not None else DEFAULT_TAX
    sell = js_round(mv * (tax_rate + fee_rate * fee_disc))
    return cost, mv, mv - cost - sell

def prev_snapshot(d, today):
    """前一交易日的 history(今天之前最後一筆)"""
    return next((h for h in reversed(d.get("history") or []) if str(h.get("date", "")) < today), None)

def new_lots(h, prev):
    """今天新增的張數與買進價(同 scripts/calc.js newLots):比前一交易日 lots 快照;舊快照沒 lots 時,
    prices 沒這檔 = 前一天沒持有 → 整檔算新買;都沒資料 → 當作沒新增。加碼由均價推回買進價。"""
    lots = float(h.get("lots") or 0); a = lots
    if prev and isinstance(prev.get("lots"), dict): a = float(prev["lots"].get(h.get("code")) or 0)
    elif prev and isinstance(prev.get("prices"), dict) and not (prev["prices"].get(h.get("code")) or 0) > 0: a = 0
    add = lots - a if lots > a else 0
    if not add: return 0, 0
    px = float(h.get("cost") or 0)
    c0 = float((prev.get("costs") or {}).get(h.get("code")) or 0) if prev else 0
    if a > 0 and c0 > 0:
        p = (px * lots - c0 * a) / add
        if p > 0: px = p
    if not px > 0: px = h.get("prevClose") or h.get("price") or 0
    return add, px

def holdings_lines(d):
    today = today_tpe()
    hs = [h for h in (d.get("holdings") or []) if (h.get("lots") or 0) > 0 and (h.get("price") or 0) > 0]
    if not hs: return []
    L = ["── 庫存 ──"]
    prev = prev_snapshot(d, today)
    t_cost = t_mv = t_un = 0; day_chg = day_base = 0; ex_cnt = 0
    for h in hs:
        cost, mv, un = holding_amounts(h, d.get("fees"))
        t_cost += cost; t_mv += mv; t_un += un
        pc = h.get("prevClose") or 0
        ex = h.get("exDiv") or {}
        add, px = new_lots(h, prev)                                   # 今天新增的張數用買進價,其餘用昨收(同 calc.js newLots)
        old = h["lots"] - add
        if ex and str(ex.get("date")) == today and (ex.get("amount") or 0) > 0:
            pc -= ex["amount"]
            if old > 0: ex_cnt += 1
        day = ""
        if pc > 0 and old > 0:
            day_chg += js_round((h["price"] - pc) * 1000 * old); day_base += js_round(pc * 1000 * old)
        if add > 0:
            day_chg += js_round((h["price"] - px) * 1000 * add); day_base += js_round(px * 1000 * add)
        if pc > 0: day = f" {((h['price'] / pc) - 1) * 100:+.2f}%"     # 個股今日漲跌%:照市場(相對昨收)
        name = (h.get("name") or "")[:6]
        st, tg = h.get("stop") or 0, h.get("target") or 0                  # 自己設的停損 / 目標價:觸到就標出來(盤中另有即時提醒)
        mk = f"　⚠ 低於停損 {fmt2(st)}" if st > 0 and h["price"] <= st else f"　🎯 達目標 {fmt2(tg)}" if tg > 0 and h["price"] >= tg else ""
        L.append(f"{h.get('code','')} {name}　{fmt2(h['price'])}{day}　{fmt(un)}（{(un / cost * 100) if cost else 0:+.1f}%）{mk}")
    realized, dividend = d.get("已實現損益") or 0, d.get("股息收入") or 0
    total_ret = t_un + realized + dividend
    L.append("──")
    if day_base: L.append(f"今日損益 {fmt(day_chg)}（{day_chg / day_base * 100:+.2f}%）" + (f"　※{ex_cnt} 檔除息已調整" if ex_cnt else ""))
    L.append(f"總市值 {t_mv:,}｜未實現 {fmt(t_un)}")
    L.append(f"總報酬 {fmt(total_ret)}（{(total_ret / t_cost * 100) if t_cost else 0:+.2f}%）")
    pu = d.get("priceUpdated") or ""
    if pu: L.append(f"市價時間 {pu}")
    # 盤後才發這則:市價不是今天 13:30 以後的 = 盤中排程今天沒跑完(2026-10-02 Cloudflare cron 被換掉就是這樣)
    if pu[:10] != today or pu[11:16] < "13:30":
        L.append(f"⚠ 今日股價沒更新到收盤（最後 {pu or '無'}），上面是舊價；請檢查 Cloudflare 排程")
    return L

def stop_lines(d):
    """停損價(scripts/stops.mjs 盤後照成本算好寫回 data.json;自己設較緊的也列)。使用者 2027-01-01 要求每天算"""
    hs = [h for h in (d.get("holdings") or []) if (h.get("lots") or 0) > 0 and (h.get("price") or 0) > 0 and (h.get("stop") or 0) > 0]
    if not hs: return []
    L = ["── 停損價(照成本)──"]
    for h in hs:
        gap = (h["price"] / h["stop"] - 1) * 100; own = "" if h.get("stopAuto") == h["stop"] else "・自設"
        L.append(f"{h.get('code','')} {(h.get('name') or '')[:6]}　{fmt2(h['stop'])}{own}（" + (f"還差 {(1 - h['stop'] / h['price']) * 100:.1f}%" if gap > 0 else "⚠ 已跌破") + "）")
    return L

def watch_lines(d, title="── 觀察(等買回)──"):
    """holdings 裡 watch:true 的標的(張數 0、只看價):盤後 / 盤前 LINE 都帶一行價格。使用者 2026-12-19 要求追蹤 00878、0050"""
    ws = [h for h in (d.get("holdings") or []) if h.get("watch") and (h.get("price") or 0) > 0]
    if not ws: return []
    L = [title]
    for h in ws:
        pc = h.get("prevClose") or 0
        day = f"（{((h['price'] / pc) - 1) * 100:+.2f}%）" if pc > 0 else ""
        L.append(f"{h.get('code','')} {(h.get('name') or '')[:6]}　{fmt2(h['price'])}{day}")
    return L

def trades_lines(d):
    """今日進出:比對前一交易日 history 的張數快照(update-prices.mjs 寫入 history[].lots)。
    張數減少 = 賣、增加 = 買;已實現只在有賣出時顯示(今日 已實現損益 − 前一交易日 history.real)。
    買進價由均價推回:(新均價×新張數 − 舊均價×舊張數) ÷ 加碼張數(要使用者有更新均價才準)。沒快照或沒進出 → []"""
    today = today_tpe()
    prev = next((h for h in reversed(d.get("history") or []) if str(h.get("date", "")) < today and isinstance(h.get("lots"), dict)), None)
    if not prev: return []
    old_lots = prev["lots"]
    fl = lambda x: f"{x:,.3f}".rstrip("0").rstrip(".")                # 張數:5 / 2.33 / 0.5(零股)
    names = {h.get("code"): (h.get("name") or "")[:10] for h in (d.get("holdings") or [])}
    buys, sells = [], []
    cur = {h.get("code"): h for h in (d.get("holdings") or []) if h.get("code")}
    for code in sorted(set(old_lots) | set(cur)):
        h = cur.get(code) or {}
        a, b = float(old_lots.get(code) or 0), float(h.get("lots") or 0)
        if abs(b - a) < 1e-9: continue
        nm = names.get(code, "")
        if b < a:
            sells.append(f"賣 {code} {nm} {fl(a - b)} 張" + ("（全部）" if b == 0 else f"（剩 {fl(b)} 張）"))
        else:
            _, px = new_lots(h, prev)
            add = f"買 {code} {nm} {fl(b - a)} 張"
            if px > 0 and (a == 0 or (prev.get("costs") or {}).get(code)):
                add += f" @{fl(px)}（{js_round(px * 1000 * (b - a)):,}）"
            if a > 0: add += f"（共 {fl(b)} 張）"
            buys.append(add)
    if not buys and not sells: return []
    L = ["── 今日進出 ──"] + sells + buys
    if sells:
        real = (d.get("已實現損益") or 0) - (prev.get("real") or 0)
        L.append(f"今日已實現 {fmt(real)}")
    return L

def main():
    tok, uid = os.getenv("LINE_CHANNEL_TOKEN"), os.getenv("LINE_USER_ID")
    if not DRY and (not tok or not uid):
        print("notify: 無 LINE secrets，略過"); return
    lines, chip_date = chips_lines()
    mark = read_json(MARK, {})
    latest = read_json(os.path.join(DATA_DIR, "latest.json"), {}) or {}
    kd_alert = (latest.get("kd") or {}).get("alert")
    dr = latest.get("derisk") or {}
    dr_alert = dr["head"] + "\n　" + dr["short"] if dr.get("event") else None      # 減碼警報今天成立 / 解除
    if not DRY and chip_date and mark.get("last") == chip_date:
        # 當天已發過:只有「反彈提醒 / 減碼警報是後面班次才算出來」(早班高低月表還沒更新)時補發一則短訊,其餘照舊略過
        todo = [(k, x) for k, x in (("kd", kd_alert), ("derisk", dr_alert)) if x and mark.get(k) != chip_date]
        if todo:
            import requests
            r = requests.post("https://api.line.me/v2/bot/message/push",
                              headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                              json={"to": uid, "messages": [{"type": "text", "text": f"🐶 {chip_date} 盤後補充\n" + "\n".join(x for _, x in todo)}]}, timeout=20)
            print("notify: 提醒補發", r.status_code, r.text[:120])
            if r.status_code == 200:
                mark.update({k: chip_date for k, _ in todo}); write_json(MARK, mark)
            return
        print(f"notify: {chip_date} 已通知過，略過"); return
    try:
        d = load_data_json()
        if d and chip_date:                                         # 今天的檢討(2027-01-02):有沒有照計畫、有沒有違反 5 條;放在日期與警報後面
            try:
                from daily_plan import lines_for
                rv = lines_for("post", chip_date); at = next((i for i, x in enumerate(lines) if x.startswith("加權 ")), 1); lines[at:at] = rv + ["────"]
            except Exception as e: print("notify: 今天的檢討略過", repr(e))
        if d: lines += holdings_lines(d) + stop_lines(d) + watch_lines(d) + trades_lines(d)
    except Exception as e:
        lines.append(f"（庫存段讀取失敗：{e.__class__.__name__}）"); print("notify: holdings error", repr(e))
    story = (read_json(os.path.join(DATA_DIR, "latest.json"), {}) or {}).get("story") or {}
    if story.get("lines"):                                          # 說書人(chips/story.json 關閉就沒有這段)
        lines += [f"── 📜 說書人({story.get('world', '')})──"] + story["lines"]
    quota = (None, None)
    if not DRY:                                                     # LINE 本月用量(免費 200 則);這則也算進去所以 +1
        import requests
        from common import line_quota
        quota = line_quota(requests.get, tok)
        if quota[0] is not None: lines.append(f"📮 LINE 本月 {quota[0] + 1}/{quota[1] or '∞'}")
    site = os.getenv("SITE_URL", "")
    if site: lines.append(site)
    text = "\n".join(lines)
    if DRY: print(text); return                                       # repo 公開,執行紀錄別人看得到 → 只有本機試跑才印全文(含庫存)
    print(f"notify: 訊息 {len(lines)} 行、{len(text)} 字(內容含庫存,不印)")
    import requests
    msgs = [{"type": "text", "text": text[:4900]}]
    card = os.path.join(DATA_DIR, f"card_post_{chip_date.replace('/', '')}.png") if chip_date else None
    if card and site and os.path.exists(card):                   # 先圖後文字;圖要等 Pages 部署完才抓得到,逾時就只發文字
        from render_card import card_url_when_live, image_message
        url = card_url_when_live(card, site, int(os.getenv("CARD_WAIT", "240")))
        if url: msgs.insert(0, image_message(url)); print("notify: 圖卡", url)
        else: print("notify: 圖卡還沒部署好,只發文字")
    r = requests.post("https://api.line.me/v2/bot/message/push",
                      headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                      json={"to": uid, "messages": msgs}, timeout=20)
    print("notify:", r.status_code, r.text[:120])
    if r.status_code == 200 and quota[0] is not None:
        from common import save_line_usage
        save_line_usage(os.path.join(DATA_DIR, "line_usage.json"), quota[0] + 1, quota[1])
    if r.status_code == 200 and chip_date:
        write_json(MARK, {"last": chip_date, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                          **({"kd": chip_date} if kd_alert else {}), **({"derisk": chip_date} if dr_alert else {})})   # 原子寫入

if __name__ == "__main__":
    main()
