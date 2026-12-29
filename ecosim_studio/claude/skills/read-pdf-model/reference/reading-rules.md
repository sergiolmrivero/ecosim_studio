# Reading rules for equations in page images

## What text extraction loses

| Printed | Extracted, seen in real papers | Danger |
|---|---|---|
| `z_{t-1}` | `zt 1` | Lag disappears |
| `1 - τ` | `1 τ` | Tax becomes a factor without subtraction |
| `=` and `+` | `¼` and `þ` | Characters of another font |
| `x^e_{ht}` | `xe`, and `ht` on the next line | Expected and actual value are mixed |
| Two cases with conditions | Conditions on other lines than their values | Conditions are exchanged |
| `(a+b)/(c+d)` | `a+b c+d` | Fraction disappears |

## Pairs to check twice

`-` and `+`; `<` and `≤`; `t` and `t-1`; `k` and `κ`; `v`, `ν` and `υ`; `u` and `μ`; `w`, `W` and `ω`; `p` and `ρ`; `l`, `1` and `I`; `D` as deposits and `D` as "demand" in an exponent; a bar or hat over a symbol; a superscript that is a label, such as `e`, and one that is a power.

## Tables

- Read column headings first, then row by row. Note units and footnotes.
- An empty cell is not zero. Write it as empty.
- In matrices, brackets around a number usually mean a negative value. Check with a row or column that sums to zero.
- In a parameter table, copy the symbol exactly, then the description and value. A class such as "free" is part of the entry.

## Self-test with numbers

If the document gives numerical values for the terms of an equation, insert them. A failed test is a doubt to record. It is **not** a reason to change the reading: the error may be in the document.
