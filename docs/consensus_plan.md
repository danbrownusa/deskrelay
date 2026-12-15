# DeskRelay — Group Consensus Plan (v1.1, locked 12:05 PM PT Dec 15 2026)

> **Update after lock (2026-12-15).** This plan was written around a made-up issuer with invented figures. The build now uses a real one: Microsoft’s capital expenditure facts from SEC EDGAR (decision D8 in `docs/decisions.md`). The affected lines below were reworded to match and name figures in words; everything else is as locked.

**Council result:** Round A (Fable 5.2 max, Astra 6.3 max, Gemini 4 Carbon high) → v1 merged by Codex GPT-6.3 Astra (max) after the Fable merge run died → Vote round 1: **all three APPROVE** (no must-have changes). Non-blocking tweaks from the votes are folded in under "v1.1 tweaks" at the end. Verified models: claude-fable-5-2 (modelUsage), gpt-6.3-astra (codex log), Gemini 4 Carbon (High) (agy cli.log model override).

**Source:** group recording "New Recording 488" (12:38). Diarized transcript: transcript_diarized.txt (Gemini heard the raw audio); local whisper: transcript.txt. No names spoken; Speaker A (closest to mic, started recording) is likely Dan.

---

## 0. Disagreements between proposals and how v1 resolves each

- **Product scope.** Consensus Plan v1 adopts Track 5, Company Brain, demonstrated through equity research. One issuer, two competing firms, three analysts. The architecture remains applicable to other industries.
- **Demo scenario.** Combine Fable’s single-issuer scenario with Astra’s double-counting mistake and judge-selected review code. This makes newly acquired memory independently verifiable.
- **Model mistakes.** Keep C’s alerts and B’s scope discipline. Use analyst-confirmed corrections to the firm’s model draft. Skip backtesting and model evaluation.
- **Sharing.** The agent proposes a structured insight. The analyst chooses **Keep private**, **Share with firm**, or **Dismiss**. Raw conversations stay private.
- **Cognee SDK versus MCP.** Ship the Python SDK. Gemini’s hybrid approach introduces additional infrastructure and persistence risks. Reconsider MCP only after every core gate passes.
- **Frontend.** Adopt Astra’s static HTML/CSS/JavaScript approach with Fable and Gemini’s memory sidebar. Avoid framework setup unless someone already has a working template.
- **Entire decision.** Choose Astra’s selective-sharing experiment. It directly demonstrates the product’s central design decision without depending on a hypothetical tenant-isolation failure.
- **Priorities.** Cognee depth and technical execution together represent 50% of judging. Protect the working memory experience before pursuing additional bonuses. Bonus point allocations are unspecified.

## 1. Project name, track, one-line pitch

# DeskRelay

**Track 5 — Company Brain**

> One analyst catches an AI mistake. The next analyst’s agent remembers the correction, explains it, and acts on it. A competing firm reading the same filing never receives their proprietary knowledge.

**Demo cast**

| Organization | Analyst | Role |
|---|---|---|
| Northstar Research | Maya | Discovers and shares a correction |
| Northstar Research | Ben | Benefits from another desk’s research |
| Meridian Research | Omar | Competing analyst |
| Microsoft (MSFT) | Real issuer, facts from SEC EDGAR | Shared research subject |

Every financial figure is an XBRL fact from SEC EDGAR. The firms, analysts and tickets are demo scaffolding.

## 2. Architecture

```text
Browser — Chat + Company Brain sidebar
                  │
          FastAPI application
                  │
       Server-side identity policy
                  │
       ┌──────────┴──────────┐
 Research Agent        Review Agent
       └──────────┬──────────┘
                  │
           MemoryGateway
                  │
          Cognee Python SDK
          Graph + vector index
          Persistent local disk

Separate action store — SQLite mock Jira
```

**Stack**

- Python, FastAPI, Pydantic, Cognee Python SDK.
- One funded LLM provider for generation and graph extraction.
- Static frontend served by FastAPI.
- One presentation laptop, one Cognee-owning application process, persistent gitignored storage.
- No cloud deployment dependency.

**Two cooperating agents**

- **Research Agent** retrieves authorized evidence, answers questions, proposes insights and saves approved memories.
- **Review Agent** retrieves approved corrections and relevant tickets, recommends an action, updates a persistent mock Jira record and records the outcome in company memory.

Both operate through `MemoryGateway`. Only this module imports Cognee.

**Isolation enforcement**

The backend maps each simulated login to its authorized datasets. Neither browser requests nor model-generated tool arguments can select arbitrary datasets. Validate authorization before every read, write, feedback operation and ticket action.

The persona selector simulates authentication for the hackathon. Describe it accurately.

**Interface**

- Top bar with identity, issuer, recency filter and **New session**.
- Center chat with selective saving controls.
- Right sidebar showing **My last thought**, **Firm insights**, **Known model mistakes**, **Evidence** and **Ticket status**.

**Memory OFF**

Skip the stage toggle. Test an unavailable Cognee gateway and demonstrate that company guidance, review codes and ticket actions become unavailable. The before-and-after learning sequence provides stronger evidence during the pitch.

## 3. Cognee datasets, isolation, ontology and runtime memory

### Sample sources

| Dataset | Contents | Read access |
|---|---|---|
| `public_filings` | Microsoft capital expenditure facts from SEC EDGAR (Form 10-K and Form 10-Q) | Everyone |
| `northstar_brain` | Research draft, R-17 ticket, approved insights and corrections | Northstar |
| `meridian_brain` | Independent analyst note and M-8 ticket | Meridian |
| `northstar_maya_private` | Maya’s selected research notes | Maya |
| `northstar_ben_private` | Ben’s selected research notes | Ben |
| `meridian_omar_private` | Omar’s selected research notes | Omar |
| `build_decisions` | Reviewed Entire checkpoint excerpt | Separate development Q&A feature |

Keep each fixture under approximately 30 lines.

**The central mistake**

- Microsoft’s Form 10-K reports **total capital expenditure for fiscal year 2026, which includes the first quarter** reported in the Form 10-Q.
- The internal model draft incorrectly adds the first quarter again and reports **the double-counted sum**.
- Northstar ticket R-17 requests a briefing for the investment committee.
- Maya confirms the correction and establishes a firm-specific reconciliation requirement carrying a newly chosen review code.

The filings support the arithmetic. Only Northstar’s learned memory contains the review requirement and code.

### Isolation implementation

B verifies the installed Cognee version’s actual signatures, persistence configuration and scope controls immediately.

1. Prefer native user and dataset permissions combined with the server-controlled allow-list.
2. Require verified dataset-scoped retrieval before any content reaches the model.
3. If reliable scoping is unavailable, isolate memory domains in separately persisted Cognee stores and combine only authorized results.

Dataset naming alone is insufficient.

### Ontology

Supply a small domain ontology through the installed Cognee version’s supported mechanism.

```text
Analyst     ──AUTHORED──────► Insight
Insight     ──ABOUT─────────► Issuer
Insight     ──SUPPORTED_BY──► FilingSection
Correction  ──CORRECTS──────► ModelClaim
Correction  ──SUPERSEDES────► PreviousFinding
ReviewTask  ──TRIGGERED_BY──► Correction
```

Each promoted card includes a stable ID, type, issuer, summary, evidence reference, author, timestamp, scope and approval status.

Types include `Insight`, `ModelMistake` and optionally `SkillRule`.

### Runtime loop

1. Resolve identity and create a fresh conversation UUID.
2. Recall authorized public, company and personal evidence from Cognee on every research request.
3. Show a grounded answer and source cards labeled by scope.
4. Compare proposed findings with existing company memories to identify duplicates.
5. Let the analyst approve an edited summary and its evidence.
6. Call `remember` for the selected scope. Display **Remembered** only after successful retrieval confirms persistence.
7. Have the Review Agent recall the correction and ticket before offering a persistent, idempotent R-17 update.

**Recency filters** cover Last hour, Today (PT) and Seven days. Apply them to the insights feed. Active review requirements remain visible independently of the feed window.

**Improve** through analyst feedback that creates linked, superseding corrections. Use native `improve` when verified and demonstrate the resulting retrieval change.

**Forget** through scoped deletion of a selected private note, followed by verification that it no longer appears. Defer the control if deletion semantics remain uncertain.

**Session versus long-term memory** uses a unique `session_id` per conversation where supported. Keep transient chat separate from explicitly persisted private notes and approved company knowledge. Never automatically publish raw prompts.

## 4. Fresh-session / restart proof

**First engineering milestone**

```bash
python memory_app.py load
# Exit and open a new terminal.
python memory_app.py ask "What does Microsoft's FY2026 capex include, and what does R-17 request?"
```

The answer must retrieve details from both independently loaded sources without reloading them.

**Full acceptance test**

| Test | Required result |
|---|---|
| Ben asks before Maya shares | No Northstar correction or review code |
| Maya saves a private note | Maya retrieves it, Ben cannot |
| Maya approves a correction with a new code | Durable retrieval succeeds |
| Backend restarts without reseeding | Learned correction survives |
| Ben starts an empty conversation | Correct amount, warning, exact code and evidence |
| Omar asks the identical question | Public filing and Meridian evidence only |
| Review action runs twice | One persistent ticket update |
| Cognee becomes unavailable | No invented company guidance or action |

Use a fresh conversation during the timed presentation. Complete the stronger process-restart proof during rehearsal and retain evidence for judges.

## 5. Entire plan

### Immediate checkpoint — qualification gate

Verify whether the kickoff checkpoint already exists. If outstanding, involve an Entire mentor immediately.

The repository owner creates the public starter-based repository, installs the Entire GitHub App and runs:

```bash
entire login
entire repo mirror add
entire repo clone gh/<owner>/<repo>
```

Every teammate clones through Entire and verifies their own coding environment:

```bash
entire enable
entire status
```

Complete this **before the first coding-agent change**. If untracked agent work already occurred, disclose it to the organizers and obtain guidance.

Ask a tracked agent to make a tiny sample-data change, commit it, then run:

```bash
entire checkpoint list
entire checkpoint explain <id> --full
```

Inspect, push and have another teammate open the checkpoint remotely.

### Decision checkpoint to engineer

**What deserves to become company memory?**

Run a genuine experiment using a synthetic analyst conversation containing both a useful correction and an unrelated private reminder.

Compare three approaches:

| Approach | Evaluation question |
|---|---|
| Private bookmark | Can the next analyst benefit? |
| Whole-conversation sharing | Does unrelated personal content travel with the insight? |
| Approved structured summary | Can colleagues reuse the finding while personal context stays private? |

Record actual observations, implement the selected sharing boundary and commit its acceptance tests in a tracked session.

Capture the checkpoint ID, commit SHA and `entire checkpoint explain` output. Never invent a failure or predetermine experimental results.

### Self-explanation stretch goal

Save a sanitized decision excerpt in `data/checkpoint_<id>.md`, with the actual checkpoint ID on line one. Ingest it into `build_decisions`.

Ask in a fresh conversation:

> Why does DeskRelay require approval before sharing an insight, and which checkpoint records that decision?

Require a grounded answer citing the checkpoint ID.

### Trail and finding

Open an Entire Trail on the sharing-policy or memory-gateway change.

```bash
entire trail create
entire trail show
```

Configure relevant project review agents, address at least one genuine finding, commit the change and preserve its verification evidence. Ask the Entire mentor about configuration at lunch if needed.

### Multi-member tracking rules

- Separate enabled clones or verified worktrees, one coding-agent session per owner.
- Small tracked commits and frequent integration through `git merge --no-ff`.
- **No squash, rebase, amend, force-push or history rewriting.**
- Verify checkpoint visibility after integration.
- Inspect `entire checkpoint explain <id> --full` before every push.

**Cleaned build briefs only.** Each agent receives a short document containing its goal, owned files, API contract, constraints and acceptance tests. Exclude the recording, transcript, council exchanges, personal information, credentials and unsanitized material from public checkpoints.

## 6. Snyk step

C owns the official event security workflow.

- Register through [the hackathon signup](https://tinyurl.com/snykhackathon) and enable Snyk Code early.
- Complete the event’s SAST and open-source dependency review against the integrated repository.
- Address reported issues through tracked commits and repeat verification.
- Retain sanitized before-and-after results tied to the submitted revision.
- Report remaining findings honestly.

Schedule the first pass at **2:30 PM** and final verification after feature freeze.

## 7. 80-second demo script

| Time | Action and narration |
|---|---|
| **0–8s** | “Two competing research firms use the same AI platform and read the same filing. Their analysts keep repeating each other’s work and mistakes.” |
| **8–16s** | Ben asks, “Can I circulate the Microsoft capex briefing?” Show the public filing, R-17 and absence of a recorded firm warning. |
| **16–29s** | Switch to Maya. “The model draft adds the first quarter twice. The Form 10-K total already includes it.” Flag the mistake, enter a judge-selected review code and approve the company summary. Show the private reminder excluded. |
| **29–43s** | While Cognee processes the correction, open the actual Entire decision checkpoint. “We compared private bookmarks, whole conversations and approved summaries. Here’s what we learned and the change we shipped.” |
| **43–56s** | Confirm **Remembered**. Start a fresh conversation as Ben. Ask the identical question. Reveal the hold, the corrected Form 10-K total, exact review code and Last hour evidence cards. |
| **56–64s** | “The Review Agent can act on what it remembers.” Confirm the R-17 update and show its persisted **Needs review** status. |
| **64–74s** | Switch to Omar at Meridian. Same question, same filing, different company memory. No Northstar correction, review code or ticket. |
| **74–80s** | “One analyst caught the mistake once. Every authorized colleague can benefit. Their competitor cannot access that research.” |

Keep the self-explanation question ready for follow-up judging. Measure manual versus assisted handoff time during rehearsal and report actual results.

## 8. Timeline 12:00 PM–4:30 PM PT

### Proposed ownership

| Speaker | Owner role | Coding agent / worktree |
|---|---|---|
| **B** | Memory/Cognee lead and scope keeper | Codex · `feat/memory` |
| **D** | Backend/agents + connectors | Claude Code · `feat/agents` |
| **A** (likely Dan) | Frontend/demo and presenter | Codex · `feat/ui` |
| **C** | Entire + Snyk + submission + pitch, domain fixtures | Gemini CLI · `feat/evidence` |

Use whichever supported coding agent each member already has working with Entire. C coordinates integration. B has scope authority.

### Execution schedule

| PT | B — Memory | D — Backend | A — Frontend | C — Entire/submission |
|---|---|---|---|---|
| **12:00–12:15** | Provider, SDK and storage checks | Freeze API contract | Wireframe and demo flow | Verify Entire, first checkpoint, fixtures |
| **12:15–12:50** | Two-source restart proof | Identity policy, agent interfaces | Prepare chat and evidence layout | Verify all sessions, Snyk signup |
| **12:50–1:30** | Scoped recall and private memory | Sharing experiment and approval endpoint | Chat, identity switcher, cards | Decision checkpoint, Trail setup |
| **1:30–2:15** | Durable correction, isolation tests | Research Agent, promotion, Review Agent | Connect live API, new session, filters | Verify integration and checkpoint visibility |
| **2:15–2:55** | Ontology, correction feedback | Persistent Jira action | Evidence relationships, error states | Checkpoint ingestion, Trail and Snyk |
| **2:55–3:20** | Restart and latency verification | Action verification, failure handling | Timed full demo | Review fixes, impact measurement, summary |
| **3:20–3:55** | Backup persistent store | Fresh-clone verification | Three rehearsals, backup video | Final security review, checkpoint audit |
| **3:55–4:10** | Keep demo ready | Support final verification | Final presentation check | **Submit and verify receipt** |
| **4:10–4:30** | Preserve working build | Submission blockers only | Prepare table demo | Verify links, deadline buffer |

Stagger lunch around 1 PM. Use mentor office hours for unresolved Cognee and Entire issues.

### Hard gates

- **12:15 — G0:** First checkpoint remotely verified, every member tracked. Escalate immediately if blocked.
- **12:50 — G1:** Two-source load, quit and ask proof passes. Otherwise suspend feature expansion.
- **1:30 — G2:** Authorized recall and private-note separation work. Decision experiment recorded.
- **2:15 — G3:** Browser demonstration completes the fresh-session correction and rival isolation sequence.
- **3:20 — G4:** Feature freeze. Only reliability, verification and submission work.
- **4:10 — G5:** Submission completed, leaving 20 minutes of contingency.

## 9. Cut list and never-cut list

**Exclude from the outset:** backtesting, live market feeds, real Jira integration, shared-link ingestion, notebook UI, production authentication and ten-company expansion.

**Cut in this order if behind**

1. MCP migration and deployment work.
2. Animated graph visualization and additional skills documents.
3. Native `forget` controls and advanced feedback UI.
4. Additional ticket workflows and secondary agent embellishments.
5. Mock Jira write action, retaining tickets as memory sources.
6. Custom ontology integration if unsupported, retaining structured evidence.
7. Self-explanation and Trail extras if qualification is threatened.

**Never cut**

- All five mandatory requirements.
- Selective insight sharing and model-mistake correction.
- Shared base, private user memory and tenant isolation.
- At least one working recency filter.
- Visible source evidence and fresh-session proof.
- Real Entire decision checkpoint opened during the demo.
- Snyk review, public-repository hygiene and reproducible startup instructions.

## 10. Submission checklist

- [ ] Working local prototype ready for table and stage demonstrations.
- [ ] Public GitHub repository mirrored on Entire.
- [ ] Checkpoints pushed and independently verified.
- [ ] Actual decision checkpoint ID prominently documented.
- [ ] Two or more distinct sample sources loaded into Cognee.
- [ ] Runtime recall, restart, private-memory and rival-isolation tests passed.
- [ ] README includes installation, provider configuration, seed, start and demo instructions.
- [ ] `.env.example` supplied, credentials and local databases excluded.
- [ ] Summary covers problem, Track 5, datasets, runtime memory, Entire and completed bonuses.
- [ ] Trail finding and fix documented if completed.
- [ ] Snyk results retained.
- [ ] Actual handoff-time comparison recorded.
- [ ] Backup demonstration video saved.
- [ ] Submission receipt and links verified before 4:30 PM PT.

## 11. Top risks and mitigations

| Risk | Mitigation |
|---|---|
| Entire qualification failure | Verify immediately, involve mentors, preserve commit history and inspect public checkpoints. |
| Cognee indexing exceeds demo timing | Tiny fixtures, early latency measurement, process the correction during the Entire segment. Keep a previously verified learned graph and clearly identify any fallback demonstration. |
| Cross-tenant or private-memory exposure | Server-controlled scope, verified retrieval boundaries, separate storage fallback and identity-switch acceptance tests. |
| Provider or network problems | Verify credits and connectivity early. Preserve a working local store and backup recording. |
| Parallel coding agents conflict | Freeze contracts early, separate file ownership, integrate frequently and maintain one demoable main branch. |
| Generic chatbot perception | Lead with the newly learned review code, changed decision, visible evidence and rival-company comparison. |

## 12. Open questions the group must decide

1. Has the first Entire checkpoint already been pushed and independently verified?
2. Who owns the repository, final integration and submission account?
3. Does everyone accept the proposed four-role assignment, with A presenting?
4. Which laptop and funded LLM provider will run the demonstration?
5. Will the group commit to the single capex correction workflow and the 3:20 PM feature freeze?

---

## v1.1 tweaks (from the approving votes; non-blocking, apply)

1. **Latency gates early (Fable).** Measure approve→verified-recall latency at G1 and G2, not 2:55. Build MemoryGateway for speed: parallel recall across datasets, question chips, render evidence cards from recall before generation ends. If >12 s in any of 10 runs at G2, move Omar's segment between the Entire checkpoint and Ben's fresh session (~24 s to index). If >25 s, Ben's reveal uses a correction approved before the demo, stated plainly.
2. **Serialize Cognee calls (Gemini).** One asyncio.Lock inside MemoryGateway (embedded graph/vector/SQLite stores can lock-error if recall overlaps an in-flight remember). Use a fast extraction model for remember/cognify.
3. **Ontology at the first scoped seed (Fable; Astra agrees it's core to Track 5).** B's 12:50–1:30 block = "Scoped recall, private memory, ontology in seed and runtime writes; go/no-go at G2". B's 2:15–2:55 block = "Correction feedback". Move one working ontology relationship and the single persistent R-17 update ABOVE recency filters in the cut list (Astra).
4. **Make unique-insight flagging visible (all three).** Agent raises the flag itself: badge "New to Northstar: not in firm memory" / "Related firm insight found" from the duplicate check, then Maya approves; after sharing, show "Known model mistake — first-quarter capex double-counted". Keep Maya's excluded private reminder visible only in her "My last thought" card (empty for Ben).
5. **Say the time saved (Fable, Gemini).** 74–80 s line adds real rehearsal numbers: "Rechecking by hand took X minutes; Ben's agent surfaced it in Y seconds."
6. **Repeatable demo baseline (Astra).** Snapshot the Cognee + SQLite stores before Maya shares (R-17 open, no correction) and restore before every rehearsal/judge demo.
7. **Self-explanation via the persona dropdown (Gemini).** Add a "DeskRelay Builder" persona that reads build_decisions instead of a separate UI.
8. **Snyk-clean from commit one (Gemini).** textContent never innerHTML for LLM/judge strings; parameterized SQLite queries.
