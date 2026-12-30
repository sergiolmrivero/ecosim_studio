---
name: model-consistency
description: Finds contradictions, missing definitions, undefined symbols, wrong signs, timing problems and accounting gaps in a model specification and turns each into a question in economic terms. Use at the check stage, before approval, and after any change of an equation, market, payment or event order.
---

# Check the consistency of a model

Economists' documents contain errors, and published papers do too. The aim is to find them **before** any code exists.

## Inputs

- `docs/model_spec.json` (draft) and `docs/extraction/inventory.json`
- Papers in `papers/` that the document names as references, if the user has supplied them

## Procedure

1. Call `validate_spec`. It performs the automatic checks and returns findings.
2. Do all checks of [checks.md](reference/checks.md) in their order. For those marked "reading", go through the specification part by part. Do not stop after the first findings.
   If the job lists changed items, do each check only for these and for the items connected with them: same variable, same payment, same market, neighboring phases.
3. For each finding, collect evidence: both places in the document, the reference, and a **numerical example** with plausible values.
4. Join findings with one cause into one issue.
5. Decide whether the issue is `blocking`: would the code depend on the answer?
6. Write the issue: question, evidence, items, two or three options with consequences, and one recommendation with its reason.
7. Look at the issues once more and remove those that concern only style.

## How to write a question

| Write | Do not write |
|---|---|
| "Do firms need more workers when they use more of their capacity? Your equation 4 says fewer." | "Expression in cg_firm.labor_demand is inverted." |
| "With 400 machines and 80% use: 78 workers by your equation, 50 by the paper's." | "See attached diff." |

## Outputs

New entries in `issues` of `docs/model_spec.json`. **Nothing else in the file may change.** The user decides; the document reader then works the decision into the specification.

A reference paper is evidence, not authority: it can be wrong, or the author may differ from it on purpose. State both versions neutrally.

## Checks

- Every check of the list is mentioned in the handover with "no finding" or its issues.
- Every blocking issue has a recommendation and a consequence for each option.
- `validate_spec` still accepts the file.

## Stop and ask the user when

- an earlier decision contradicts a new finding: show both and do not repeat the old question;
- there are more than 15 blocking issues: present the groups first, since one answer, such as the length of a period, may settle several.
