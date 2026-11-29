---
name: budget-tracking-mcp
description: Track Josh's personal finances in his Budget app through its local MCP server (Budget v1.3, PHP ledger "Josh Villaluz", on his home network). Use whenever he sends an expense or income to log ("lunch 250 gotyme", "grab 180 maya black", "got paid 20k freelance"), asks to upload or sync the week's entries, asks about his account balances, net worth, credit card debt or investments (VTI, VXUS, Bitcoin, PAG-IBIG MP2, CREIT, AREIT), wants balances corrected to real values, wants an investment record checked against a broker or exchange screenshot, or asks how much his net worth changed and why — even if he doesn't mention the Budget app or MCP. Also for "/budget-tracking-mcp".
---

# Budget tracking through the Budget app's MCP server

Josh keeps his money in the Budget app: 12 accounts (6 debit, 6 credit) and 6 investments in one PHP ledger. The app exposes an MCP server on his home network, **but only while the app is open on his device**. So the routine is:

1. During the week he sends expenses in chat → log them in memory.
2. At week's end he opens the app → upload everything in one go, then refresh the stored snapshot.

Being offline is the normal state, not an error. Log, don't nag.

## Where things live

- **Memory (read these first):** in `~/.claude/projects/-Users-jvlz-josh-dda/memory/`:
  - `budget-account-snapshot.md`: the last verified balances, investments, net worth and category list. It's the baseline while offline.
  - `budget-pending-entries.md`: this week's entries table (the upload queue).
  - `budget-mcp-server.md`: server notes and history.
- **Script:** `scripts/budget.py` in this skill. It talks to the server directly over JSON-RPC, so it works whether or not the `mcp__budget__*` tools loaded in this session. Run `python3 scripts/budget.py --help`.
- **Details when needed:**
  - `references/data-model.md`: tools, fields, enums and quirks.
  - `references/analysis.md`: net-worth-change breakdowns and cost basis.

## Ground rules

- **Writes need Josh's OK on a plan he has seen.** This is his real financial record, and the server can't delete anything, so a wrong record can only be cleaned up by hand in the app. Every writing command is a dry run by default: show him its plan, then re-run with `--apply` after a yes.
- **Know the limits and say them plainly.** The server can only create or edit ordinary income and expense records, create or rename categories, and import files. It cannot:
  - delete anything
  - create transfers or balance adjustments
  - touch investments, budgets, savings or subscriptions

  For those, tell him what to do in the app.
- **Verify after writing.** The script re-reads balances after every write and stops on a mismatch. After any upload or correction, refresh the snapshot memory.
- **The two EastWest accounts:** there's a debit one and a credit one, so always say which.
- **Investments:** do the maths (what-if, cost basis) but give no buy/sell advice.

## 1. Logging an entry (the everyday case)

For each item Josh sends, work out these fields:

| Field | How |
|---|---|
| Date | the day he names, else today (PHT). Write it as `YYYY-MM-DD`, or `YYYY-MM-DD HH:MM` if he gives a time |
| Kind | `expense`, `income`, or `transfer` for card payments, cash withdrawals into the Cash account, or moving money between his own accounts |
| Amount | a plain number in PHP |
| Category | from the snapshot's category list: lunch/coffee → Food & Drink, Grab/fuel → Transport, groceries → Grocery, Netflix/iCloud → Digital and Subscriptions, and so on |
| Account | one of the 12 account names exactly as in the snapshot, e.g. `EastWest (credit)` |
| Note | a few words; no `\|` characters, since they break the table |

If the account is missing, ask: balances depend on it. If the category is a toss-up, ask; obvious ones you can pick. Then append the rows to the table in `budget-pending-entries.md` with the next `#` and Status `pending`. Reply with a short table of what you added and the week's total so far.

Keep logging to the file even when the server happens to be online. The weekly upload is his chosen routine, so upload immediately only if he asks.

## 2. Weekly upload

1. Run `python3 scripts/budget.py check`. The possible results:
   - **OFFLINE:** ask him to open the Budget app.
   - **MOVED:** the device got a new network address. The script has found and saved it. Tell him, and offer to point the `budget` MCP entry in Claude Code at the new address.
2. Run a dry run: `python3 scripts/budget.py upload <path to budget-pending-entries.md>`. It does one of two things:
   - **Rejects rows it can't resolve:** an unknown account or category, or a bad date. Fix those with him first; nothing is written until every row resolves.
   - **Shows the plan:** each record, the expected balance per account and the transfers it can't create. Show him that plan.
3. On his OK, re-run with `--apply`. It creates each record, checks every account moved by exactly the planned amount, and marks the rows `synced <date>` in the file.
   - It's safe to re-run after a dropped connection, because request IDs are deterministic and the server replays instead of duplicating.
4. List the `transfer` rows for him to enter in the app. Mark each one synced once he confirms.
5. Refresh memory:
   - Replace the tables and totals in `budget-account-snapshot.md` with the output of `snapshot --md`, and update its "Verified" line. Keep the frontmatter.
   - Reset the entries table for the new week, keeping only rows still pending.
   - Add a one-line summary of the finished week under the table, e.g. "30 Nov–6 Dec: 23 entries, ₱8,450 spent, uploaded 6 Dec".

## 3. Balances, net worth, history

- `snapshot` shows every account, every holding and assets / liabilities / net worth, worked out the way the app does it:
  - **Assets:** positive balances + investments at the app's prices and exchange rate.
  - **Liabilities:** negative balances.
- `history --from YYYY-MM-DD [--to …]` lists ledger records with account and category names.
- Offline, answer from the snapshot plus pending entries, and say that's what you did.
- CREIT/AREIT prices in the app can be weeks stale; mention it when their value matters.

## 4. Correcting balances to real values

Josh doesn't log everything, so the app drifts. When he gives real balances:

1. Write a targets JSON. Debit accounts take their balance; credit accounts take the **amount owed** as a positive number, e.g. `{"GoTyme Bank": 15000, "Atome": 549.54, "EastWest (credit)": 34860.75}`. Use `{"balance": x}` for a signed value.
2. Run `set-balances targets.json` as a dry run, show him the plan, then run it with `--apply`.
3. How it works:
   - Each correction is an ordinary record in the "Balance reset" expense or income category, created if missing, because the server can't make real balance adjustments.
   - A second correction on the same day is folded into that day's reset record.
   - Earlier days are never edited, so past months stay as they were.
4. Tell him these records count as spending or income in that month's reports unless he excludes the "Balance reset" categories in the app.

## 5. Investments (read-only)

- Compare the app with his broker or exchange screenshots on quantity and average cost:
  - Differences past the 6th decimal aren't errors: the app stores only 6 decimal places.
  - Different "equity" figures usually mean the prices were updated at different times.
- For crypto bought in several fills, use `cost-basis --held <qty in wallet> --fill QTY@PRICE …`:
  - Total paid = Σ(fill qty × fill price).
  - Avg cost = total ÷ quantity actually held, which folds in exchange fees taken in the coin.
- Give him the three values to type in the app: **quantity**, **avg cost** and **total cost**. If a whole buy is missing, suggest adding it as its own dated record rather than editing an old one.

## 6. Analysis

- **"How much did my net worth drop since this screenshot, and why?"** Follow `references/analysis.md`:
  - Pin the screenshot's exact moment by replaying history.
  - Split the change into investment market moves vs spending minus income. Investment purchases cancel out.
  - Flag any part you had to infer.
- **"What if VTI/VXUS hit their highs?"** Look up the prices with web search and cite the sources, then run `whatif VTI=385.12 VXUS=88.62`. Say which prices are well confirmed.

## Script commands

| Command | What it does |
|---|---|
| `check` | Is the server up? Finds and saves the new address if the device moved |
| `snapshot [--md]` | Accounts, investments, totals (`--md` for the memory file) |
| `history [--from D] [--to D]` | Ledger records with names |
| `upload FILE [--apply]` | Upload the `pending` rows of the weekly table |
| `set-balances FILE [--apply]` | Bring accounts to real balances |
| `whatif SYM=PRICE …` | Assets and net worth at other prices |
| `cost-basis --held Q --fill QTY@PRICE …` | Avg cost from fills |
| `call TOOL [JSON]` | Any raw server tool, e.g. `call list_categories '{"limit":100}'` |

Exit codes: 0 ok, 1 problem or mismatch (read the output), 2 offline.
