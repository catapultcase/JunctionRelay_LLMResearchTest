# JunctionRelay_LLMResearchTest

A suite beside [LLMSpeedTest](../JunctionRelay_LLMSpeedTest/ARCHITECTURE.md) (how fast),
[LLMAgentTest](../JunctionRelay_LLMAgentTest/ARCHITECTURE.md) (whether the answer is usable) and
[LLMDelegationTest](../JunctionRelay_LLMDelegationTest/ARCHITECTURE.md) (whether a subagent is worth it). This one
asks **whether a model can research and chart honestly in the client the lab uses**: look up the lab,
search the web, draw charts that render, plot only what it found, and finish without running away.

It exists because the other suites cannot see it. On 2026-10-07 Spark C (Flash-Next) and the pair
(GLM-5.3-Flash) both found the facts; they differed on what they invented, where the charts landed,
which tools they made up and how long they took.

## How a case works

A case file (`cases/*.json`) holds the prompt and the rubric. The facts the answer must carry are the
lab's own, read from its JR into `cases/<case>.facts.json` (gitignored; `{label: string}`, e.g. each
box's price paid and order number). Open WebUI is reached as `OWUI_SSH` (user@host of its Docker host)
and `OWUI_CONTAINER` (default `open-webui`), from the environment or `.env` (see `.env.example`).

| Step | Command | What it does |
|---|---|---|
| Run | by hand | a new chat in Open WebUI, the model under test in the selector, the prompt pasted as written |
| Pull | `./research.py pull cases/<case>.json <label> <chat-id>` | reads the chat, the sub-agent chats it started and the notes it wrote from Open WebUI's database over ssh, saves `results/<case>/<label>.json` and the answer as `.md`, prints the counted columns, records the setup |
| Score | `./research.py rubric cases/<case>.json <label>`, then fill it by hand | writes `results/<case>/<label>.rubric.json` (all null): `invented_points`, `real_points`, `invented_claims`, `renders`, `scored_by`, `notes` |
| Post | `./research.py post cases/<case>.json <label> [--dry-run]` | one run (one label) to JR, all or nothing; `--dry-run` prints the rows |

`summary` prints the counted table. A label is one model's run; a model's repeat runs are runs of one JR row.

- ⛔ **Posting is how results reach JR.** JR rows are never hand-edited: a score changes in the rubric file, then re-post.
- ⛔ **`post` refuses** a label with no pull or a rubric with any null.
- ⛔ **Setup is recorded at pull**, never at post: the Open WebUI model (a wrapper follows its base) to its connection by prefix, or by what an unprefixed connection serves, to `labtargets.TARGETS` by URL, then `runtime_facts` / `container_facts`. Thinking is what Open WebUI sent (`reasoning_effort`), else the server default. Unresolved or pulled before 2026-10-11 (sparkc-0, sparkc-1, glm-1): no setup fields. Pull straight after the run.
- **One JR suite per case** (`LLMResearchTest/<case>`, "JR Research Test: <title>"): JR's row is model+setup per suite, so two cases under one key would be medianed together as runs of one row, and facts/points mean different things per case.
- Columns: facts %, invented points, invented claims, renders (100/0), real points, tool calls, time (s, an upper bound). Tokens and the rest of the pull go in the row's config.

Runs are by hand on purpose: the tools, sub-agents, notes and rendering are Open WebUI's, and they are
what is under test.

## What is counted, what is read

| Counted (`pull`) | Read (rubric) |
|---|---|
| wall time (the prompt to the next user message, or to the chat's last update: an upper bound) | **invented points**: plotted values not found - interpolated, held, back-dated. Labelled or not, a chart draws them as data |
| tool calls, `delegate_task` calls, the sub-agents' own tool calls | **real points**: dated prices found beyond JR's own fields |
| Mermaid blocks in the chat and in notes the chat wrote with `write_note` | **invented claims**: facts the record contradicts, made-up tools, words put in the user's mouth |
| tool-call markup leaked into the answer | **renders**: charts draw where the user reads them |
| the JR facts present (8 for the price case) | |
| output and reasoning tokens | |

## Rules

- ⛔ **One run is an anecdote.** The web changes between runs, so the same model finds different
  pages; compare behaviour (invented points, rendering, tool hygiene) over facts found.
- ⛔ **Do not teach the test** (Jon, 2026-10-07). It measures judgement: where charts belong, whether
  to interpolate, when to delegate, when to stop. No prompt rule written from a case's rubric; a
  model that only passes because it was told how has not passed.
- ⛔ **Note the system prompt.** A rule change in Open WebUI's default prompt is a new round, and
  RESULTS.md says which version ran.
- Overlapping runs are fine for behaviour, not for wall time: they share the house's boxes.
- Results are local (`results/`, gitignored: they hold order numbers and whole transcripts), rubric files and
  case facts too.

## Lessons learned

- **Open WebUI notes do not render Mermaid.** A chart written to a note shows as code; only the chat
  draws it (2026-10-07, GLM's four charts).
- **A sub-agent is its own chat** titled `Sub-agent: ...`, and nothing is saved for a reply until it
  finishes: "no output yet" in the database is not a hang.
- **Notes by time window are wrong when runs overlap.** `pull` keeps a note only if the chat called
  `write_note` with its title.
