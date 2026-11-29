# Budget MCP server: tools, data and quirks

Server "Budget" v1.3, MCP over plain HTTP JSON-RPC (`POST /mcp`, protocol 2025-06-18), no auth. It runs only while the Budget app is open. The device's LAN address changes from time to time (.147 on 29 Nov 2026, .137 on 30 Nov); `budget.py check` rediscovers it.

## Tools (15)

| Tool | Writes? | Notes |
|---|---|---|
| `list_data_types` | no | All readable data types, fields and filters |
| `query_data` | no | `dataType` + `from`/`until` (on that type's date field), `ledgerId`, `accountId`, `parentId`, `includeArchived`, `limit` ≤ 100, `offset`. Returns `items` |
| `get_data` | no | One object by `dataType` + `id` |
| `list_attachments` / `read_attachment` | no | Receipt images on a record (preview ≤ 1600 px) |
| `get_balances` | no | `balances[]`: accountId, account, accountType (debit/credit), balance (signed), currency; plus `ledgers[]` |
| `list_transactions` | no | Newest first; `from` inclusive, `until` exclusive. Rows have `note`, `accountId`, `account`, `version`, `editable`, signed `amount` |
| `list_categories` | no | `categories[]` with `kind` (expense/income), `version`, `subcategories[]`. `limit` > 100 is rejected |
| `list_accounts` | no | IDs + currency, no balances |
| `create_category` | yes | `ledgerId`, `name`, `kind` or `parentCategoryId`, `requestId` (UUID) |
| `update_category` | yes | Rename only; needs `expectedVersion` |
| `create_transaction` | yes | Ordinary income/expense only. `ledgerId`, `categoryId` (its kind sets the direction), `amount` > 0, `currency`, `date` (ISO date-time), `accountId`, `subcategoryId`, `note`, `requestId` |
| `update_transaction` | yes | Ordinary records only. Omitted fields are kept. Needs `expectedVersion` (stale is rejected). Changing `categoryId` to the other kind flips the direction. `amount` must stay > 0 |
| `inspect_import_file` / `import_file` | yes | CSV/XLSX import of 1–1000 rows (base64, ≤ 4 MiB), atomic: one bad row rolls back the batch. Inspect first, pass its sha256 |

Every write takes a `requestId`. Re-sending the same id with the same arguments returns `"replayed": true` instead of writing again, and `budget.py` derives its ids deterministically for that reason. Every tool rejects unknown fields (`additionalProperties: false`).

**Can't be done through the server:** deleting anything, transfers, balance adjustments, refunds or splits, and any change to investments, budgets, savings, loans or subscriptions.

## Data types (`query_data`)

ledgers, categories, subcategories, transactions, accounts, account_groups, balance_changes, budgets, budget_history, recurring_plans, subscriptions, subscription_records, savings, saving_records, loans, loan_records, investments, investment_transactions, splits, split_people, labels, reminders, currencies, users, participants, import_batches, custom_icons.

**Field-name differences.** `query_data` transactions and `list_transactions` describe the same records with different field names:

| `query_data` transactions | `list_transactions` |
|---|---|
| `remark` | `note` |
| `accountReference` (bare numeric id) | `accountId` (with suffix) |
| also has `destinationAccountReference`, `transferType`, `ignoreFromBudget` | — |

**`transferType`:**

| Value | Meaning |
|---|---|
| 0 | ordinary |
| 1 | transfer (two rows, one per leg, each with `accountReference` = the account it hits) |
| 2 | balance adjustment (made in the app when he edits a balance) |
| 3 | fee |
| 4 | refund |
| 5 | reimbursement |

**Amounts are signed:** expense negative, income positive. Balance = opening amount + all signed rows.

**`balance_changes`** came back empty for Oct–Nov 2026. To get a balance at a past moment, take the current balance minus the signed amounts of later transactions. An account created after that moment didn't exist then: its opening amount isn't a transaction, so check the account's `createdAt`.

**Accounts:**
- `isDebit` is 1 for debit, 0 for credit, 2 for other.
- For debit accounts, `creditLimit` holds the opening amount.
- Two accounts are named "EastWest": the credit one has existed since Aug 2026; the debit one was created 10 Nov 2026 with ₱5,000 opening.

**Investments:**

| Field | Meaning |
|---|---|
| `quantity` | holding size, stored to **6 decimals** |
| `costPrice` | average cost |
| `cost` | total cost |
| `cachePrice` / `cacheDate` / `cacheTotalValue` | latest price, when it was updated, and value at that price |
| `currency` | the holding's currency |
| `disableAutoRefresh` | true for manually priced holdings like MP2 |

- PSE holdings (CREIT, AREIT) have had stale prices (last updated 1 Oct 2026).
- In `investment_transactions`, rows with `isSnapshot: true` reset the position to that row's qty/total. On 13 Nov 2026 MP2 was re-entered this way: buys of 1 × ₱20,000 and 1 × ₱5,000, then snapshots to 5 × ₱5,000. Bitcoin was snapshotted to 0.003387 @ $69,289.99 on 29 Nov 2026.

**Currencies:** `exchangeRate` is units of that currency per 1 PHP (the base), so PHP per USD = 1 / rate (≈ 63.756 on 29 Nov 2026). Net worth uses the app's own rate.

**Savings goal:** "Half a milly", target ₱500,000, saved ₱0. It doesn't affect net worth.

## Categories (PHP ledger)

- **Expense:** Food & Drink, Grocery, Diet, Transport, Home Bills, Shopping, Wants, Leisure, Travel, Health, Skincare, Gym and Sports, Digital and Subscriptions, Phone Installment, Business, Prop Firm, Withdrawals, Balance reset.
- **Income:** Salary, Freelance, Investment, Savings, Balance reset.

"Balance reset" exists in both kinds and was created by Claude on 29 Nov 2026 for corrections. Re-read the live list before mapping in case Josh added categories.
