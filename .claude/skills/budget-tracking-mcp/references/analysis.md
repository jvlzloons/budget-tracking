# Analysis recipes

## Why did net worth change since a screenshot?

Josh may send a screenshot of the app's Net Worth card (assets, liabilities, net worth) and ask how much of the change was investments vs spending.

### 1. Pin the moment

Ask for, or read off, the date and time on the screenshot. Rebuild the account balances at that moment:

- **Balances then:** current balance minus every signed transaction dated after the moment, using `query_data` transactions with `accountReference` for the account.
- **Accounts that didn't exist yet:** an account created after the moment had no balance then. Check `createdAt`; ids are also roughly time-ordered.
- **Check the match:** the rebuilt liabilities (sum of negative balances) should equal the screenshot's.
  - If they're off by a round amount, a record was probably edited after the screenshot. Report the gap rather than hiding it.
  - The status-bar clock often lines up with a burst of adjustments he made right before taking it.

### 2. Split the change

- **Investments then** = screenshot assets − rebuilt positive account balances. You can't price holdings at a past moment from the server, so this is inferred; say so.
- **Investments now** come from `snapshot`.
- **Purchases** = buys made after the moment, at cost (from `investment_transactions` or exchange screenshots), converted at the app's current rate.
- **Market change** = Δinvestments − purchases. This includes the exchange-rate effect.
- **Net cash flow** (income − spending) = Δnet worth − market change.

Purchases cancel out: money moved from a bank into an investment is neither spending nor a market loss. So the split holds whether or not the purchase was logged as a ledger record.

### 3. Report

Give:

- a small table: cause, amount, share
- the exact part (e.g. Bitcoin cost vs value now)
- the inferred part and why it's inferred

If an inferred investment drop looks too big for real price moves, say so and name the likely cause. For example, compare VTI/VXUS against their recent buy prices. On 10 Nov 2026 the likely cause was MP2 being valued differently before he re-entered it on 13 Nov. Don't present inferred numbers as exact.

Josh rarely logs individual expenses; he corrects balances instead. So "spending" can usually only be given as net of income, with no category breakdown. Say that, and point out that logging entries is what makes a breakdown possible.

Worked example: from the 10 Nov 2026 4:05 pm screenshot (₱256,961.17) to 29 Nov (₱188,144.17), the change was −₱68,817.00. It split into −₱48,000 net cash flow and −₱20,817 investments: −₱2,346 from Bitcoin (exact) and −₱18,471 from the rest (inferred). The rebuilt liabilities were ₱2,832 above the screenshot's.

## Cost basis from exchange fills

His exchange log shows, per buy: quantity (gross), filled price (USDT), fee (taken in the coin) and wallet balance.

- **Total paid** = Σ(gross qty × filled price).
- **Avg cost** = total paid ÷ coin actually held. Fees are therefore inside the average.
- Use `budget.py cost-basis --held <wallet balance> --fill QTY@PRICE ...`.
- The exchange's list view drops digits past 4 decimals without rounding. Open each trade for the full figures.

Example (BTC, 12–15 Nov 2026): fills 0.001083@72,454.3, 0.000439@70,939.1, 0.000678@69,257.3 and 0.00119@65,655.1 give $234.70 paid for 0.00338716 held, an avg of $69,289.99. The app stores 0.003387 because of its 6-decimal limit, which leaves the total about 1 cent lower.

## What-if prices

`budget.py whatif VTI=385.12 VXUS=88.62` re-prices the named holdings at the app's exchange rate and reports assets and net worth. For all-time highs, search the web and cite the sources. Confirm the high from more than one source when possible, and say when only one source had it. As of Nov 2026: VTI $385.12 on 13 Aug 2026 (three sources), VXUS $88.62 on 22 Jun 2026 (one source).
