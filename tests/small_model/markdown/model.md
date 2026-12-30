---
author:
- Your name
date: Version 1
title: A Small Monetary Economy
---

# Introduction

The model shows how sales expectations, employment and spending interact when the quantity of money is fixed. **One period is a quarter.** The model has no credit, no government and no capital goods. It is not taken from a paper; the expectation rule is the usual adaptive one.

# Agents

| Agent | Symbol | Number | Role |
|:---|:---|---:|:---|
| Household | $h$ | 100 | Offers one unit of labor, consumes, owns the firms in equal shares |
| Firm | $f$ | 10 | Hires workers, produces and sells the consumption good |
| Issuer | $m$ | 1 | Passive; its only liability is the fixed stock of money |

# Symbols

## Household

| Symbol | Meaning | Unit | Kind | Decided by |
|:---|:---|:---|:---|:---|
| $e_{ht}$ | 1 if employed, 0 if not | workers | state | Labor market |
| $y_{ht}$ | Income | money | flow | Eq. (8) |
| $p^e_{ht}$ | Expected price | money/good | price | Eq. (9) |
| $p_{ht}$ | Average price paid | money/good | price | Goods market |
| $c^D_{ht}$ | Planned consumption | goods | flow | Eq. (10) |
| $M_{ht}$ | Money held | money | stock | Payments |

## Firm

| Symbol | Meaning | Unit | Kind | Decided by |
|:---|:---|:---|:---|:---|
| $s^e_{ft}$ | Expected sales | goods | flow | Eq. (1) |
| $y^D_{ft}$ | Planned output | goods | flow | Eq. (2) |
| $N^D_{ft}$ | Workers wanted | workers | count | Eq. (3) |
| $N_{ft}$ | Workers employed | workers | count | Labor market |
| $q_{ft}$ | Output | goods | flow | Eq. (5) |
| $p_{ft}$ | Price | money/good | price | Eq. (4) |
| $s_{ft}$ | Sales | goods | flow | Goods market |
| $inv_{ft}$ | Inventories | goods | stock | Eq. (6) |
| $Div_{ft}$ | Dividends | money | flow | Eq. (7) |
| $M_{ft}$ | Money held | money | stock | Payments |

# Behavior

## Firms

Firms correct their sales expectation by a part of the last error:

$$
s^e_{ft}=s^e_{ft-1}+\lambda\,(s_{ft-1}-s^e_{ft-1}).
\tag{1}
$$

They plan enough output for expected sales and a reserve of inventories:

$$
y^D_{ft}=\max\bigl(0,\;s^e_{ft}(1+\nu)-inv_{ft-1}\bigr).
\tag{2}
$$

Workers wanted follow from labor productivity. Fractions are rounded up:

$$
N^D_{ft}=\bigl\lceil y^D_{ft}/\mu\bigr\rceil .
\tag{3}
$$

The price is a markup over unit labor cost:

$$
p_{ft}=(1+\theta)\,\frac{w}{\mu}.
\tag{4}
$$

All employed workers produce:

$$
q_{ft}=\mu N_{ft}.
\tag{5}
$$

Inventories change by output less sales:

$$
inv_{ft}=inv_{ft-1}+q_{ft}-s_{ft}.
\tag{6}
$$

Firms distribute sales revenue less wages, if it is positive:

$$
Div_{ft}=\max\bigl(0,\;p_{ft}s_{ft}-wN_{ft}\bigr).
\tag{7}
$$

## Households

Income is the wage of this period and the dividends paid at the end of the last one:

$$
y_{ht}=w\,e_{ht}+\frac{1}{H}\sum_{f}Div_{ft-1}.
\tag{8}
$$

The expected price adapts like expected sales:

$$
p^e_{ht}=p^e_{ht-1}+\lambda\,(p_{ht-1}-p^e_{ht-1}).
\tag{9}
$$

If a household bought nothing, $p_{ht}=p_{ht-1}$. Planned consumption depends on income and on money held at the end of the last period:

$$
c^D_{ht}=\frac{\alpha_1y_{ht}+\alpha_2M_{ht-1}}{p^e_{ht}}.
\tag{10}
$$

# Markets

| | Labor market | Goods market |
|:---|:---|:---|
| Demand | Firms, $N^D_{ft}$ | Households, $c^D_{ht}$ |
| Supply | All households, one unit each; contracts last one period | Firms, $inv_{ft-1}+q_{ft}$ |
| Matching | Random: firms in random order meet unemployed households in random order | Random: households in random order visit firms in random order |
| Partners seen | All | All, until demand is met |
| Price | Fixed wage $w$ | Posted by the firm, $p_{ft}$ |
| Limits | A firm hires at most $\lfloor M_{ft-1}/w\rfloor$ workers | A household spends at most the money it holds |
| Unmet demand | Position stays empty | Lost |
| Unsold supply | Household is unemployed | Becomes inventory |

# Payments

| Payment | Payer | Receiver | Amount | Too little money |
|:---|:---|:---|:---|:---|
| Wage | Firm | Household | $w$ per worker | Cannot occur (hiring limit) |
| Purchase | Household | Firm | Price $\times$ quantity | Buys less |
| Dividend | Firm | Households, equal shares | Eq. (7) | Cannot occur |

# Order of events

1.  Firms: expected sales (1), planned output (2), workers wanted (3), price (4).

2.  Labor market.

3.  Firms produce (5).

4.  Firms pay wages.

5.  Households: income (8), expected price (9), planned consumption (10).

6.  Goods market, with payment of each purchase.

7.  Firms: inventories (6) and dividends (7); dividends are paid.

# Parameters

| Symbol | Meaning | Value | Unit | Class | Source |
|:---|:---|---:|:---|:---|:---|
| $H$ | Households | 100 | 1 | given | Assumption |
| $F$ | Firms | 10 | 1 | given | Assumption |
| $\lambda$ | Weight of last error | 0.25 | 1 | free | Assumption |
| $\nu$ | Inventories to expected sales | 0.10 | 1 | given | Assumption |
| $\mu$ | Output per worker | 2 | goods/worker | given | Assumption |
| $w$ | Wage | 1 | money/worker | given | Unit of account |
| $\theta$ | Markup | 0.25 | 1 | given | Assumption |
| $\alpha_1$ | Consumption out of income | 0.80 | 1 | given | Assumption |
| $\alpha_2$ | Consumption out of money | 0.20 | 1 | derived | Steady state, see "Initial situation" |

# Initial situation and steady state

The economy starts in a stationary state with 90 employed households. Each firm has 9 workers, produces and sells 18 goods at the price $1.25\times 1/2=0.625$, and holds inventories of $0.1\times18=1.8$ goods. Total sales are $180\times0.625=112.5$, wages 90 and dividends 22.5. Constant money holdings require consumption to equal income:

$$
\alpha_1 Y+\alpha_2 M_H=Y
\quad\Rightarrow\quad
\alpha_2=\frac{(1-\alpha_1)\,Y}{M_H}=\frac{0.2\times112.5}{112.5}=0.20 .
\tag{11}
$$

This holds for the averages. Because partners are random and workers are whole numbers, simulated employment is expected to settle slightly lower, at about 86.

| Variable | Initial value |
|:---|:---|
| $M_{h}$ | 1.125 for each household |
| $M_{f}$ | 9 for each firm, the wages of one period |
| $inv_{f}$ | 1.8 for each firm |
| $s_{f}$, $s^e_{f}$ | 18 |
| $p_{h}$, $p^e_{h}$ | 0.625 |
| $Div_{f}$ | 2.25 |

# Accounts

**Balance sheet, initial situation**

| | Households | Firms | Issuer | Sum |
|:---|---:|---:|---:|---:|
| Money | 112.5 | 90.0 | $-202.5$ | 0 |
| Inventories (at unit labor cost, 0.5) | 0 | 9.0 | 0 | 9.0 |
| Net worth | 112.5 | 99.0 | $-202.5$ | 9.0 |

**Transaction flows, one period in the steady state**

| | Households | Firms | Issuer | Sum |
|:---|---:|---:|---:|---:|
| Consumption | $-112.5$ | 112.5 | 0 | 0 |
| Wages | 90.0 | $-90.0$ | 0 | 0 |
| Dividends | 22.5 | $-22.5$ | 0 | 0 |
| Change in money | 0 | 0 | 0 | 0 |
| Sum | 0 | 0 | 0 | 0 |

# Special situations

- **Payment not possible:** cannot occur, because hiring and purchases are limited by the money held.

- **Firm with $y^D_{ft}=0$:** hires nobody, sells from inventories, and pays dividends on the revenue.

- **Negative net worth:** cannot occur, since firms have no debt.

- **Entry and exit:** the number of agents is constant.

# Scenarios

| Scenario | Change | Periods | Runs |
|:---|:---|---:|---:|
| Baseline | None | 100 | 20 |
| Higher markup | $\theta=0.30$ from period 20 | 100 | 20 |

Results of interest: employment, output, inventories, money held by firms.

# References

None in this example.
