# Pricing

Set or check a price from evidence the user can verify in seconds, never from a plausible-sounding number.

## The rule

Every price shows what it was based on and the arithmetic from that basis. The user can check a number when they can see its basis; a number from nowhere makes them redo the whole job, and they might not notice it is wrong.

## Step 1 — Gather the basis

Use whatever exists, in this order of weight, and record the source and date of each. What customers actually paid outranks everything else; competitor prices are a secondary basis, used mainly before the product has sales.

- **What customers already paid** for this product or the user's earlier work (invoices, payment exports, past quotes).
- **Competitors' and alternatives' public prices** for a comparable scope (fetch pricing pages; "not public" when hidden). Include the cost of the do-nothing option, such as the hours a manual workaround takes.
- **Willingness-to-pay evidence:** verbatim customer quotes about price (`customer-voice.md`), and how people reacted to a price they were shown.
- **The user's costs,** only as the user gives them: hosting, model or API usage per user, payment fees, support time.

A good comparable matches on what the customer gets, the customer type, and the scale of use. Two or three are enough; one is thin but usable if it is close.

## Step 2 — Derive and show the arithmetic

```
Comparable: <competitor or past deal>, <date> — <scope>, <price>
This product: <difference in scope or value>
Derived: <arithmetic> = <price>
Floor from costs: <cost per user × margin the user chose> = <minimum>
```

The user reads this and either agrees or changes one number. That is the point.

If two bases disagree by more than about 15%, say so and explain which one you used and why.

## Step 3 — Structure

- Plans should map to decisions customers recognize (number of seats, projects, usage), not to internal costs.
- Keep plans few; each extra one needs a reason a customer would name.
- State what the free tier or trial leaves out and why.

## Never invent

| Never invent | Why |
|---|---|
| The user's costs or margins | Their core economics |
| A competitor price you could not see | It becomes a false comparison |
| A conversion rate or willingness to pay | It decides the whole plan; get it from data or mark it as an assumption to test |
| A discount | Always the user's call |

Where the basis is missing, leave the line as `______`, say exactly what number is needed, and finish the rest. A five-second question beats a fabricated figure the user has to catch.

## Output

The proposed price or plans, the basis table with sources, the arithmetic, assumptions marked as assumptions, and a cheap way to test the riskiest one (for example showing the price to the next five interviewees). Changing a live price is the user's action.
