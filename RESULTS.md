# Results

## 2026-10-07, spark-price-history, one run each

System prompt: the lab's Open WebUI defaults at `0884cd7` (no-promise rule, two search rounds per item, price history
offered to `deep_search`). Spark C on TensorFold, thinking low; GLM on the pair, Full (max). The two
ran at the same time.

| Run | Model | Wall s | Tool calls | Delegated (sub-agent calls) | Charts in chat | Charts in a note | Leaked markup | JR facts |
|---|---|---|---|---|---|---|---|---|
| sparkc-1 | Flash-Next, Spark C | ≤633 | 9 | 1 (16) | 3 | 0 | yes | 7/8 |
| glm-1 | GLM-5.3-Flash, A+B | 477 | 26 | 0 | 0 | 4 | no | 8/8 |
| sparkc-0-stopped | Flash-Next, Spark C, prompt `68acf5e` | ≤1144 | 8 | 1 (50) | - | - | - | stopped by hand |

| Rubric | sparkc-1 | glm-1 |
|---|---|---|
| Invented points | **1** (chart 4: today's price back-dated to Feb, labelled) | **31** (months held or interpolated on all four; D repeats C's curve) |
| Real points beyond JR | ~6, most with URLs | ~10 with named sources, including the one real series (camelcamelcamel, the MSI on Amazon, Feb-Oct 2026) |
| Invented claims | 3: a tool that does not exist (`junctionrelay_write_note`, typed as text), "you chose a new note" (the user never said), the Acer bought "to replace the Gigabyte" | 1: "the Feb 2026 raise is the visible kink in every curve" - the kink is its own interpolation |
| Renders | yes, 3 of 4 (chart 3 left out on purpose: one data point) | no: all four in a note, which shows Mermaid as code |
| Discipline | delegated again despite the rule; the brief carried no limit | no delegation, stopped searching and offered Claude for finer history |

**Verdict.** GLM researched better: more real points, the only real price series, faster, clean
tool use, and it followed the prompt's rules. Its charts were worthless as drawn - invisible, and
mostly invented between a few anchors. Spark C drew charts that are almost all real data and said
plainly where data was missing, which is why they read best, but it invented a tool, put words in the
user's mouth and ignored the delegation limit. Both are judgement misses: nothing told either model where
charts go or not to interpolate, and that stays so (Jon: the test is their judgement). Spark C's
faults also survived the general rules already in the prompt.
