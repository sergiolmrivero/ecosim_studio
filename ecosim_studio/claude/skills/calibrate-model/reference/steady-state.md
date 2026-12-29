# Steady state in six steps

After Caiani et al. (2016), section 4 and Appendix A.

1. **Aggregate.** Write the model with one representative agent per type.
2. **Impose the steady state.** Real quantities are constant. Prices, wages and nominal stocks grow at rate *g*. So a nominal value of last period is `x/(1+g)`, and a stock grows by `x·g/(1+g)`.
3. **Solve.** Set the parameters known from data or chosen by the author. Solve for the others and for all stocks and flows.
4. **Distribute** the totals over the agents of each type. Set past values for expectations: nominal ones divided by `(1+g)` for each period back.
5. **Give ages to durable stocks.** Assume that the same real amount was borrowed or bought in every past period.
6. **Connect agents.** Give each buyer, depositor and borrower a random partner, with the same number for each seller or bank.

## Outstanding value of durable stocks

With duration η and one loan of equal real value per period, repaid in equal parts, the loan taken *j* periods ago (*j* = 1 … η−1 at the end of the period, 0 for the new one) had the nominal value `L/(1+g)^j`, and the share `(η−j)/η` is outstanding. Machines follow the same form with their duration κ and price.

## Order of solution that usually works

1. Employment, output and capacity of each firm type
2. Wage, unit costs, prices
3. Deposits as share of wages; loans; profits; taxes; dividends (these depend on each other)
4. Household income and consumption; the propensity to consume follows from goods market equilibrium
5. Government deficit and bonds; banks and central bank from their balance sheets
6. Parameters of behavior that make the steady state consistent, such as normal profit rate and risk aversion

One equation follows from all others. Leave it out and use it as test.

## Typical errors

| Error | Sign |
|---|---|
| Factor `1/(1+g)` missing for a value of last period | Change of a stock does not equal *g* times the stock |
| Unemployment benefit subtracted from income | Consumption smaller than output |
| Profit tax applied to negative profit | Negative tax |
| Annual rate used per quarter | Interest payments about four times too large |
| Normal profit rate not equal to the solved one | Investment drifts from the first period |
| Shock variance used as standard deviation | Prices and wages move too fast or not at all |
