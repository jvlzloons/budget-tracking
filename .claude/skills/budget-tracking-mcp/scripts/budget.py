#!/usr/bin/env python3
"""Helper for the user's Budget app MCP server (Budget v1.3, PHP ledger).

Talks JSON-RPC to the server directly, so it works even when the `budget`
MCP tools didn't load in the current Claude session.

Commands (run with --help on any of them):
  check                         is the server up? (it only runs while the Budget app is open)
  call TOOL [JSON]              call any server tool and print its JSON
  snapshot [--md]               accounts, investments, assets / liabilities / net worth
  history [--from D] [--to D]   ledger records with account and category names
  upload FILE [--apply]         upload the `pending` rows of the weekly entries table
  set-balances FILE [--apply]   bring accounts to real balances with "Balance reset" records
  whatif SYMBOL=PRICE ...       net worth if holdings were at these prices
  cost-basis --held Q --fill QTY@PRICE ...   avg cost from exchange fills

Writing commands are dry runs unless --apply is given. Every write uses a
deterministic requestId, so re-running the same command after a dropped
connection never creates duplicates (the server replays instead).
"""
import argparse
import datetime as dt
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

CACHE = os.path.join(os.path.expanduser("~"), ".cache", "budget-tracking-mcp", "url")
DEFAULT_URL = "http://192.168.254.137:8765/mcp"  # the device's LAN address changes; `check` rediscovers it


def _saved_url():
    try:
        return open(CACHE).read().strip() or None
    except OSError:
        return None


URL = os.environ.get("BUDGET_MCP_URL") or _saved_url() or DEFAULT_URL
BASE = os.environ.get("BUDGET_BASE_CURRENCY", "PHP")
PH = dt.timezone(dt.timedelta(hours=8))
NS = uuid.UUID("6f1d2a8e-5b0c-4a5e-9a51-2b7f0c9d4e31")  # namespace for requestIds
RESET = "Balance reset"
EPS = 0.005


class Offline(Exception):
    pass


class ToolError(Exception):
    pass


# --------------------------------------------------------------------- transport
_rpc_id = 0


def rpc(method, params):
    global _rpc_id
    _rpc_id += 1
    body = json.dumps({"jsonrpc": "2.0", "id": _rpc_id, "method": method, "params": params}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-06-18"})
    try:
        raw = urllib.request.urlopen(req, timeout=30).read().decode()
    except (urllib.error.URLError, OSError) as e:
        raise Offline(f"Budget server unreachable at {URL} ({e}). Ask the user to open the Budget app.")
    raw = raw.strip()
    if raw.startswith(("event:", "data:")):  # SSE framing
        raw = [ln[5:].strip() for ln in raw.splitlines() if ln.startswith("data:")][-1]
    return json.loads(raw)


def tool(name, args=None):
    r = rpc("tools/call", {"name": name, "arguments": args or {}})
    if "error" in r:
        raise ToolError(f"{name}: {r['error']}")
    res = r["result"]
    data = res.get("structuredContent")
    texts = [c["text"] for c in res.get("content", []) if c.get("type") == "text"]
    if data is None and texts:
        try:
            data = json.loads(texts[0])
        except ValueError:
            data = {"text": texts[0]}
    if res.get("isError"):
        raise ToolError(f"{name}: {json.dumps(data)[:500]}")
    return data


def paged(name, key, args=None, page=100):
    """Every page of a list tool. Limits above 100 are rejected by the server."""
    out, off = [], 0
    while True:
        chunk = tool(name, {**(args or {}), "limit": page, "offset": off}).get(key) or []
        out += chunk
        if len(chunk) < page:
            return out
        off += page


def server_up(timeout=3):
    u = urllib.parse.urlparse(URL)
    try:
        socket.create_connection((u.hostname, u.port or 80), timeout=timeout).close()
        return True
    except OSError:
        return False


# --------------------------------------------------------------------- model
def ledger():
    for lg in tool("get_balances", {"limit": 1}).get("ledgers", []):
        return lg
    raise ToolError("no ledger visible")


def accounts():
    """Accounts with balances; label disambiguates duplicate names, e.g. 'EastWest (debit)'."""
    rows = paged("get_balances", "balances")
    names = [r["account"] for r in rows]
    out = []
    for r in rows:
        label = r["account"] if names.count(r["account"]) == 1 else f"{r['account']} ({r['accountType']})"
        out.append({"id": r["accountId"], "name": r["account"], "label": label, "type": r["accountType"],
                    "balance": float(r["balance"]), "currency": r["currency"]})
    return out


def norm(s):
    return re.sub(r"[^a-z0-9&]+", " ", str(s).lower()).strip()


def account_lookup(accts):
    idx = {}
    for a in accts:
        for k in (a["label"], f"{a['name']} {a['type']}", f"{a['name']} ({a['type']})"):
            idx[norm(k)] = a
        if a["label"] == a["name"]:
            idx[norm(a["name"])] = a
    return idx


def categories():
    return paged("list_categories", "categories")


def category_lookup(cats):
    """(normalized name, kind) -> (categoryId, subcategoryId or None). 'Cat > Sub' selects a subcategory."""
    idx = {}
    for c in cats:
        idx[(norm(c["name"]), c["kind"])] = (c["id"], None)
        for s in c.get("subcategories") or []:
            for sep in (">", "/"):
                idx[(norm(f"{c['name']} {sep} {s['name']}"), c["kind"])] = (c["id"], s["id"])
    return idx


def fx_rates():
    """Base-currency value of 1 unit of each currency, using the app's own stored rates."""
    rates = {BASE: 1.0}
    for c in paged("query_data", "items", {"dataType": "currencies"}):
        r = c.get("exchangeRate")
        if r:
            rates[c["currency"]] = 1.0 / float(r)
    return rates


def investments(rates=None):
    rates = rates or fx_rates()
    out = []
    for x in paged("query_data", "items", {"dataType": "investments"}):
        fx = rates.get(x["currency"], 1.0)
        out.append({"name": x["name"], "code": x.get("code") or x["name"], "currency": x["currency"],
                    "qty": float(x["quantity"]), "avg": float(x.get("costPrice") or 0),
                    "cost": float(x.get("cost") or 0), "price": float(x.get("cachePrice") or 0),
                    "price_date": (x.get("cacheDate") or "")[:10], "value": float(x.get("cacheTotalValue") or 0),
                    "fx": fx, "value_base": float(x.get("cacheTotalValue") or 0) * fx})
    return out


def totals(accts, invs):
    cash = sum(a["balance"] for a in accts if a["balance"] > 0)
    liab = -sum(a["balance"] for a in accts if a["balance"] < 0)
    inv = sum(i["value_base"] for i in invs)
    return {"accounts": cash, "investments": inv, "assets": cash + inv, "liabilities": liab,
            "net_worth": cash + inv - liab}


def parse_when(s, default_time="12:00"):
    s = s.strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}))?$", s)
    if not m:
        raise ValueError(f"date '{s}' must be YYYY-MM-DD or 'YYYY-MM-DD HH:MM'")
    return dt.datetime.fromisoformat(f"{m.group(1)}T{m.group(2) or default_time}").replace(tzinfo=PH)


def qty(x):
    return f"{x:.8f}".rstrip("0").rstrip(".")


def money(x, cur=""):
    return f"{cur}{x:,.2f}"


def table(headers, rows, align=None):
    align = align or ["<"] * len(headers)
    w = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h)) for i, h in enumerate(headers)]
    line = lambda cells: "  ".join(f"{str(c):{a}{w[i]}}" for i, (c, a) in enumerate(zip(cells, align)))
    print(line(headers))
    print("  ".join("-" * x for x in w))
    for r in rows:
        print(line(r))


def md_table(headers, rows, right=()):
    print("| " + " | ".join(headers) + " |")
    print("|" + "|".join("---:" if i in right else "---" for i in range(len(headers))) + "|")
    for r in rows:
        print("| " + " | ".join(str(c) for c in r) + " |")


# --------------------------------------------------------------------- commands
def discover():
    """The app's device gets a new LAN address now and then. Probe the hosts this Mac
    already knows about (arp table) on the same port, and keep the one that answers as Budget."""
    global URL
    u = urllib.parse.urlparse(URL)
    port = u.port or 8765
    try:
        arp = os.popen("arp -an 2>/dev/null").read()
    except OSError:
        return None
    hosts = sorted(set(re.findall(r"\((\d+\.\d+\.\d+\.\d+)\) at [0-9a-f:]+", arp)) - {u.hostname})
    for h in hosts:
        try:
            socket.create_connection((h, port), timeout=1.5).close()
        except OSError:
            continue
        old, URL = URL, f"http://{h}:{port}{u.path or '/mcp'}"
        try:
            info = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "budget-tracking-mcp", "version": "1"}})["result"]["serverInfo"]
            if info.get("name") == "Budget":
                os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                open(CACHE, "w").write(URL)
                return URL
        except Exception:
            pass
        URL = old
    return None


def cmd_check(a):
    if not server_up():
        old = URL
        new = discover()
        if not new:
            print(f"OFFLINE: nothing is listening at {old} and no other device on the network answers as Budget. "
                  "The server only runs while the Budget app is open.")
            return 2
        print(f"MOVED: Budget is now at {new} (was {old}). Saved for this script; the `budget` MCP entry in "
              "Claude Code still points at the old address until it's updated.")
    info = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "budget-tracking-mcp", "version": "1"}})["result"]["serverInfo"]
    tools = rpc("tools/list", {})["result"]["tools"]
    lg = ledger()
    print(f"ONLINE: {info['name']} v{info['version']} — {len(tools)} tools — ledger '{lg['name']}' writeGranted={lg.get('writeGranted')}")
    return 0


def cmd_call(a):
    print(json.dumps(tool(a.tool, json.loads(a.json) if a.json else {}), indent=1, ensure_ascii=False))


def cmd_snapshot(a):
    rates = fx_rates()
    accts, invs = accounts(), investments(rates)
    t = totals(accts, invs)
    stamp = dt.datetime.now(PH).strftime("%d %b %Y, %H:%M PHT")
    if a.md:
        print(f"Verified through the Budget MCP on {stamp}.\n\n## Accounts ({BASE})\n")
        md_table(["Account", "Type", "Balance"],
                 [[x["label"], x["type"], money(x["balance"]) if x["type"] != "credit" or x["balance"] >= 0
                   else "owed " + money(-x["balance"])] for x in accts], right=(2,))
        print("\n## Investments\n")
        md_table(["Holding", "Quantity", "Avg cost", "Cost basis", "Price (date)", "Value", f"Value ({BASE})"],
                 [[i["name"], qty(i["qty"]), f"{i['avg']:,.2f} {i['currency']}", f"{i['cost']:,.2f}",
                   f"{i['price']:,.2f} ({i['price_date'] or 'manual'})", f"{i['value']:,.2f}", money(i["value_base"])]
                  for i in invs], right=(1, 2, 3, 4, 5, 6))
        fx = ", ".join(f"{k} {v:,.3f}" for k, v in rates.items() if k != BASE and any(i["currency"] == k for i in invs))
        print(f"\nApp exchange rates ({BASE} per unit): {fx or 'none needed'}\n\n## Totals\n")
        print(f"- Assets {money(t['assets'])} (accounts {money(t['accounts'])} + investments {money(t['investments'])})")
        print(f"- Liabilities {money(t['liabilities'])}\n- **Net worth {money(t['net_worth'])}**")
        return
    print(f"Snapshot {stamp}\n")
    table(["Account", "Type", "Balance"], [[x["label"], x["type"], money(x["balance"])] for x in accts], ["<", "<", ">"])
    print()
    table(["Holding", "Qty", "Avg cost", "Price", "as of", "Value", BASE],
          [[i["name"], qty(i["qty"]), f"{i['avg']:,.2f}", f"{i['price']:,.2f}", i["price_date"] or "manual",
            f"{i['value']:,.2f} {i['currency']}", money(i["value_base"])] for i in invs],
          ["<", ">", ">", ">", "<", ">", ">"])
    print(f"\nAssets {money(t['assets'])}  Liabilities {money(t['liabilities'])}  Net worth {money(t['net_worth'])}")


TT = {0: "ordinary", 1: "transfer", 2: "adjustment", 3: "fee", 4: "refund", 5: "reimbursement"}


def cmd_history(a):
    args = {"dataType": "transactions"}
    if a.frm:
        args["from"] = parse_when(a.frm, "00:00").isoformat()
    if a.to:
        args["until"] = parse_when(a.to, "23:59").isoformat()
    tx = paged("query_data", "items", args)
    names = {x["id"]: x["label"] for x in accounts()}
    cats = {c["id"]: c["name"] for c in categories()}
    rows = []
    for t in sorted(tx, key=lambda t: t["date"]):
        when = dt.datetime.fromisoformat(t["date"].replace("Z", "+00:00")).astimezone(PH)
        acct = names.get(f"{t.get('accountReference')}___defaultOwner__") or names.get((t.get("accountIds") or [""])[0], "?")
        rows.append([when.strftime("%Y-%m-%d %H:%M"), TT.get(t.get("transferType"), t.get("transferType")), t.get("kind"),
                     f"{float(t['amount']):,.2f}", acct, cats.get(t.get("categoryId"), "-"), t.get("remark") or ""])
    table(["When (PHT)", "Type", "Kind", "Amount", "Account", "Category", "Note"], rows,
          ["<", "<", "<", ">", "<", "<", "<"])
    print(f"\n{len(rows)} records")


# ---- weekly upload
def read_pending(path):
    lines = open(path, encoding="utf-8").read().split("\n")
    head = None
    rows = []
    for i, ln in enumerate(lines):
        if not ln.strip().startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        low = [norm(c) for c in cells]
        if head is None:
            if "date" in low and "kind" in low and any(c.startswith("amount") for c in low):
                head = {name: low.index(name) for name in low}
                head["amount"] = next(j for j, c in enumerate(low) if c.startswith("amount"))
            continue
        if set(ln.replace("|", "").strip()) <= set("-: "):
            continue
        get = lambda k: cells[head[k]] if k in head and head[k] < len(cells) else ""
        rows.append({"line": i, "cells": cells, "num": get(""), "date": get("date"), "kind": get("kind").lower(),
                     "amount": get("amount"), "category": get("category"), "account": get("account"),
                     "note": get("note"), "status": get("status")})
    if head is None:
        raise SystemExit(f"No entries table found in {path}")
    return lines, head, rows


def cmd_upload(a):
    lines, head, rows = read_pending(a.file)
    pending = [r for r in rows if r["status"].lower().startswith("pending")]
    if not pending:
        print("Nothing pending.")
        return 0
    lg = ledger()
    accts = accounts()
    aidx, cidx = account_lookup(accts), category_lookup(categories())
    plan, manual, problems = [], [], []
    for r in pending:
        ref = f"row {r['num'] or r['line']} ({r['date']} {r['amount']} {r['account']})"
        try:
            amt = float(re.sub(r"[^\d.]", "", r["amount"]))
            when = parse_when(r["date"])
        except ValueError as e:
            problems.append(f"{ref}: {e}")
            continue
        if r["kind"] == "transfer":
            manual.append(r)
            continue
        if r["kind"] not in ("expense", "income"):
            problems.append(f"{ref}: kind must be expense, income or transfer")
            continue
        acct = aidx.get(norm(r["account"]))
        cat = cidx.get((norm(r["category"]), r["kind"]))
        if not acct:
            problems.append(f"{ref}: unknown account '{r['account']}' (use one of: {', '.join(x['label'] for x in accts)})")
        if not cat:
            problems.append(f"{ref}: no {r['kind']} category '{r['category']}'")
        if amt <= 0:
            problems.append(f"{ref}: amount must be above 0")
        if acct and cat and amt > 0:
            plan.append({"row": r, "acct": acct, "cat": cat, "amount": round(amt, 2), "when": when,
                         "delta": round(amt if r["kind"] == "income" else -amt, 2)})
    if problems:
        print("Fix these rows first (nothing was uploaded):")
        for p in problems:
            print("  -", p)
        return 1
    table(["#", "Date", "Kind", "Amount", "Account", "Category", "Note"],
          [[p["row"]["num"], p["when"].strftime("%Y-%m-%d"), p["row"]["kind"], money(p["amount"]), p["acct"]["label"],
            p["row"]["category"], p["row"]["note"]] for p in plan], ["<", "<", "<", ">", "<", "<", "<"])
    by = {}
    for p in plan:
        by[p["acct"]["id"]] = by.get(p["acct"]["id"], 0) + p["delta"]
    print("\nExpected balances after upload:")
    table(["Account", "Now", "Change", "After"],
          [[x["label"], money(x["balance"]), f"{by[x['id']]:+,.2f}", money(x["balance"] + by[x["id"]])]
           for x in accts if x["id"] in by], ["<", ">", ">", ">"])
    spent = sum(p["amount"] for p in plan if p["row"]["kind"] == "expense")
    earned = sum(p["amount"] for p in plan if p["row"]["kind"] == "income")
    print(f"\n{len(plan)} records: expenses {money(spent)}, income {money(earned)}")
    if manual:
        print(f"{len(manual)} transfer(s) the server can't create — the user enters these in the app:")
        for r in manual:
            print(f"  - {r['date']} {r['amount']} {r['account']} {r['note']}")
    if not a.apply:
        print("\nDry run. Re-run with --apply after the user approves.")
        return 0
    before = {x["id"]: x["balance"] for x in accounts()}
    if any(abs(before[x["id"]] - x["balance"]) > EPS for x in accts):
        print("STOP: balances changed since the plan was made. Re-run the dry run.")
        return 1
    done, real_delta = set(), {}
    for p in plan:
        r = p["row"]
        rid = uuid.uuid5(NS, f"upload|{os.path.abspath(a.file)}|{r['num']}|{r['date']}|{p['amount']}|{p['acct']['id']}|{p['cat'][0]}|{r['note']}")
        res = tool("create_transaction", {"ledgerId": lg["id"], "categoryId": p["cat"][0], "subcategoryId": p["cat"][1],
                                          "accountId": p["acct"]["id"], "amount": p["amount"], "currency": p["acct"]["currency"],
                                          "date": p["when"].isoformat(), "note": r["note"] or None, "requestId": str(rid)})
        replayed = bool(res.get("replayed"))
        if not replayed:
            real_delta[p["acct"]["id"]] = real_delta.get(p["acct"]["id"], 0) + p["delta"]
        done.add(r["line"])
        print(f"  {'replayed' if replayed else 'created '} #{r['num']} {p['acct']['label']} {p['delta']:+,.2f} -> {res.get('transaction', {}).get('id', '?')}")
    after = {x["id"]: x["balance"] for x in accounts()}
    bad = [x for x in accts if abs(after[x["id"]] - before[x["id"]] - real_delta.get(x["id"], 0)) > EPS]
    for x in bad:
        print(f"  MISMATCH {x['label']}: before {before[x['id']]:,.2f}, after {after[x['id']]:,.2f}, expected change {real_delta.get(x['id'], 0):+,.2f}")
    stamp = dt.datetime.now(PH).strftime("%Y-%m-%d")
    si = head.get("status")
    for r in rows:
        if r["line"] in done and si is not None:
            cells = list(r["cells"]) + [""] * (si + 1 - len(r["cells"]))
            cells[si] = f"synced {stamp}"
            lines[r["line"]] = "| " + " | ".join(cells) + " |"
    open(a.file, "w", encoding="utf-8").write("\n".join(lines))
    print(f"\nUploaded {len(done)} rows; marked them 'synced {stamp}' in {a.file}. Balance check: {'OK' if not bad else 'MISMATCH'}")
    return 1 if bad else 0


# ---- balance corrections
def cmd_set_balances(a):
    targets = json.load(open(a.file))
    lg = ledger()
    accts = accounts()
    aidx = account_lookup(accts)
    cats = categories()
    reset = {c["kind"]: c["id"] for c in cats if c["name"] == RESET}
    today = dt.datetime.now(PH).replace(hour=0, minute=0, second=0, microsecond=0)
    todays = [t for t in paged("list_transactions", "transactions", {"from": today.isoformat()})
              if t.get("categoryId") in reset.values() and t.get("editable")]
    plan, problems = [], []
    for name, val in targets.items():
        acct = aidx.get(norm(name))
        if not acct:
            problems.append(f"unknown account '{name}'")
            continue
        if isinstance(val, dict):
            target = float(val["balance"]) if "balance" in val else -float(val["owed"])
        else:
            target = -float(val) if acct["type"] == "credit" else float(val)
        delta = round(target - acct["balance"], 2)
        if abs(delta) < EPS:
            continue
        mine = sorted([t for t in todays if t.get("accountId") == acct["id"]], key=lambda t: t["date"], reverse=True)
        step = None
        for t in mine:  # fold into today's reset record when that leaves a non-zero amount
            new = round(float(t["amount"]) + delta, 2)
            if abs(new) >= EPS:
                step = {"op": "edit", "tx": t, "amount": abs(new), "kind": "expense" if new < 0 else "income"}
                break
        if not step:
            step = {"op": "new", "amount": abs(delta), "kind": "expense" if delta < 0 else "income"}
        plan.append({"acct": acct, "target": target, "delta": delta, **step})
    if problems:
        print("Problems:", *problems, sep="\n  - ")
        return 1
    if not plan:
        print("Every listed account already has its target balance.")
        return 0
    table(["Account", "Now", "Target", "Change", "Action"],
          [[p["acct"]["label"], money(p["acct"]["balance"]), money(p["target"]), f"{p['delta']:+,.2f}",
            (f"edit today's reset record {float(p['tx']['amount']):+,.2f} -> " if p["op"] == "edit" else "new ")
            + f"{p['kind']} {p['amount']:,.2f}"] for p in plan], ["<", ">", ">", ">", "<"])
    missing = [k for k in ("expense", "income") if k not in reset]
    if missing:
        print(f"Will first create '{RESET}' categor{'ies' if len(missing) > 1 else 'y'}: {', '.join(missing)}")
    print("Records land in the 'Balance reset' categories and count as spending/income in reports unless excluded in the app.")
    if not a.apply:
        print("\nDry run. Re-run with --apply after the user approves.")
        return 0
    now = {x["id"]: x["balance"] for x in accounts()}
    if any(abs(now[p["acct"]["id"]] - p["acct"]["balance"]) > EPS for p in plan):
        print("STOP: a balance changed since the plan was made. Re-run the dry run.")
        return 1
    for k in missing:
        res = tool("create_category", {"ledgerId": lg["id"], "name": RESET, "kind": k,
                                       "requestId": str(uuid.uuid5(NS, f"cat|{lg['id']}|{RESET}|{k}"))})
        reset[k] = res["category"]["id"]
    stamp = dt.datetime.now(PH).replace(microsecond=0)
    ok = True
    for p in plan:
        key = f"set|{p['acct']['id']}|{p['acct']['balance']:.2f}|{p['target']:.2f}|{today.date()}"
        if p["op"] == "edit":
            res = tool("update_transaction", {"ledgerId": lg["id"], "transactionId": p["tx"]["id"],
                                              "expectedVersion": p["tx"]["version"], "amount": p["amount"],
                                              "categoryId": reset[p["kind"]], "requestId": str(uuid.uuid5(NS, key))})
        else:
            res = tool("create_transaction", {"ledgerId": lg["id"], "categoryId": reset[p["kind"]], "accountId": p["acct"]["id"],
                                              "amount": p["amount"], "currency": p["acct"]["currency"], "date": stamp.isoformat(),
                                              "note": "Balance correction", "requestId": str(uuid.uuid5(NS, key))})
        got = {x["id"]: x["balance"] for x in accounts()}[p["acct"]["id"]]
        good = abs(got - p["target"]) < EPS
        ok &= good
        print(f"  {'OK ' if good else 'XX '} {p['acct']['label']}: {got:,.2f} (target {p['target']:,.2f})")
        if not good:
            print("STOP: balance didn't land on target; check before continuing.")
            return 1
    print("All balances on target." if ok else "")
    return 0


# ---- analysis helpers
def cmd_whatif(a):
    prices = {}
    for kv in a.prices:
        k, v = kv.split("=")
        prices[k.upper()] = float(v)
    rates = fx_rates()
    accts, invs = accounts(), investments(rates)
    base = totals(accts, invs)
    rows = []
    for i in invs:
        if i["code"].upper() in prices or i["name"].upper() in prices:
            p = prices.get(i["code"].upper(), prices.get(i["name"].upper()))
            new = i["qty"] * p
            rows.append([i["name"], f"{i['price']:,.2f} -> {p:,.2f}", f"{i['value']:,.2f} -> {new:,.2f} {i['currency']}",
                         f"{(new - i['value']) * i['fx']:+,.2f}"])
            i["value_base"] = new * i["fx"]
    table(["Holding", "Price", "Value", f"Change {BASE}"], rows, ["<", ">", ">", ">"])
    t = totals(accts, invs)
    print(f"\nAssets {money(base['assets'])} -> {money(t['assets'])}   Net worth {money(base['net_worth'])} -> {money(t['net_worth'])}"
          f"   ({t['net_worth'] - base['net_worth']:+,.2f})")


def cmd_cost_basis(a):
    total = 0.0
    for f in a.fill:
        q, p = f.split("@")
        total += float(q) * float(p)
    print(f"Total paid {total:,.6f}  Held {a.held}  Avg cost {total / a.held:,.2f}  (fees taken in the coin are inside the avg)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    p = sub.add_parser("call"); p.add_argument("tool"); p.add_argument("json", nargs="?"); p.set_defaults(fn=cmd_call)
    p = sub.add_parser("snapshot"); p.add_argument("--md", action="store_true"); p.set_defaults(fn=cmd_snapshot)
    p = sub.add_parser("history"); p.add_argument("--from", dest="frm"); p.add_argument("--to"); p.set_defaults(fn=cmd_history)
    p = sub.add_parser("upload"); p.add_argument("file"); p.add_argument("--apply", action="store_true"); p.set_defaults(fn=cmd_upload)
    p = sub.add_parser("set-balances"); p.add_argument("file"); p.add_argument("--apply", action="store_true"); p.set_defaults(fn=cmd_set_balances)
    p = sub.add_parser("whatif"); p.add_argument("prices", nargs="+"); p.set_defaults(fn=cmd_whatif)
    p = sub.add_parser("cost-basis"); p.add_argument("--held", type=float, required=True)
    p.add_argument("--fill", action="append", required=True, help="QTY@PRICE, repeat per fill"); p.set_defaults(fn=cmd_cost_basis)
    a = ap.parse_args()
    try:
        sys.exit(a.fn(a) or 0)
    except Offline as e:
        print("OFFLINE:", e)
        sys.exit(2)
    except ToolError as e:
        print("SERVER ERROR:", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
