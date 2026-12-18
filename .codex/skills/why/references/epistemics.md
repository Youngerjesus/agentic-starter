# Evidence and Confidence

Use this guide when historical evidence is partial or contradictory. Code describes mechanics; it does not state why the code exists.

| Level | Standard | Phrasing |
| --- | --- | --- |
| Direct | An author or accepted artifact explicitly states the reason, constraint, or tradeoff. | “The requirement says this is needed because …” with an adjacent citation. |
| Supported | Several independent indirect records converge, while none explicitly states the reason. | “The evidence points to …” and cite each contributing record. |
| Inferred | A reasonable interpretation of context with an explicit inference step. | “Given A and B, this likely …”; identify what remains unproven. |
| Speculative | Multiple plausible explanations remain with thin evidence. | “One possibility is …”; give competing explanations and missing evidence. |
| Unknown | The relevant searched records do not answer the question. | State the unanswered question and the bounded searches performed. |

Before answering:

1. Check whether each causal or intent claim has evidence. A code path, diff, or test alone confirms behavior, not motivation.
2. Compare the current accepted requirement with earlier source versions. Direct evidence of an old decision does not prove that the same reason remains authoritative today.
3. Preserve contradictions, including a conflict between `User Intent.md` and `requirements.md`; identify both sources and their status.
4. Treat a user-supplied theory as a candidate to test, not a premise to confirm.
5. Use “because,” “the team decided,” or “was designed to” only for direct or well-supported causal claims. Hedge inferences. Do not turn an empty search into proof that a concern never existed.
6. Spot-check decisive citations before presenting them. State meaningful coverage gaps precisely; do not list hypothetical gaps mechanically.
