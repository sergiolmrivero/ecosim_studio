---
name: sfc-accounting
description: Stock-flow consistent accounting - effects of each payment on all balance sheets, the ledger, the balance sheet and the transaction flow matrix, and how to find the cause of an imbalance. Use when checking transactions of a specification, or when an accounting check (AC) fails.
---

# Stock-flow consistent accounting

Principle: every payment has a payer and a receiver, and changes an asset and a liability in every bank it passes through. This is called quadruple entry.

## Inputs

- For checking: `instruments` and `transactions` of `docs/model_spec.json`
- For an imbalance: the verification report

## Procedure A: check a specification

1. Compare each transaction with its pattern in [transactions.md](reference/transactions.md).
2. For each financial instrument, the change of assets must equal the change of liabilities.
3. Build the flow matrix with symbols: one row per flow, one column per sector and account. Each row must sum to zero.
4. A loan, its repayment and the loss of a claim are not payments: `kind` is `credit` or `write_off`, and they have no row among the payments. Interest is a payment.
5. Add each column: income minus expenses minus change of stocks must be zero. Compare it with the budget equation of the sector.
6. Each gap becomes an issue: "Who receives ...?", "What finances ...?".

## Procedure B: understand the accounting of the model

The program writes the accounting from the specification: `spaces/ledger.py`, `spaces/national_accounts.py` and the table of payments in `utils/model_data.py`. Nobody edits them. Therefore an error in the accounts comes from one of three places:

1. the `effects` of a payment in the specification are incomplete: report it to the user;
2. an agent changes money, or a real asset, without a payment or an equation;
3. an agent pays with the wrong payment, payer, receiver or amount, or ignores that only a part was paid.

Only the ledger may change a financial stock. Real assets are valued as the specification says (`balance_sheet`), for example inventories at unit cost.

## Procedure C: find the cause of an imbalance

1. Take the **first** period with a gap. Later gaps are consequences.
2. Find the row or column. One row: a payment lacks a side. One column: a stock change lacks its flow, or a payment does not pass through the ledger. A row and a column with the same amount: this payment.
3. Look for a payment, or the sum of one type, with exactly the missing amount.
4. Compare the first difference between the ledger's record and the stock. Go back to the line that caused it.
5. Prove the cause with numbers before reporting: amount, period, transaction, agents.

Never add a balancing entry to hide a gap, and never raise the tolerance.

## Outputs

Issues (A), or a finding or corrected agent code with the cause (B, C).

## Checks

UN-06 and AC-01 to AC-05.

## Stop and ask the user when

- a flow has no receiver in the model;
- the model is not meant to be closed, for example without a foreign sector although it has imports.
