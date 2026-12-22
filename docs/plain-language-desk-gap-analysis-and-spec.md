# Plain-Language Desk — Gap Analysis and Specification

**Status:** Draft for review — paths forward added 2026-12-21
**Audit date:** 2026-12-19 15:52 UTC (7:52 a.m. Pacific)
**Paths-forward review:** 2026-12-21 against commit `dc37b12` (v1.1.0) and the live deployment
**Baseline:** commit `6065f95` on branch `illegal-penguin`
**Scope:** the current implementation in this repository. No live cluster or cloud deployment was changed.

---

## 1. Executive summary

The service has a sound foundation. It has deterministic scorers, golden fixtures, a small HTTP and MCP surface, container hardening, and a detailed threat model. The baseline test suite passes: 62 tests on Python 3.12.15.

It is not yet safe to call a trustworthy plain-language desk. The central promise is that prose goes in and plainer prose comes out without losing meaning. The code does not verify that promise. The rewrite loop accepts any output that raises the numeric score. In a controlled probe, a 50-point document was replaced by `"Use it."`, scored 100, and was returned as the final answer. Every fact, number, obligation, and qualifier was gone.

Three defects block any release that presents rewrite output as usable prose:

1. **No fact or meaning preservation check exists.** A rewrite that deletes the document can score higher and be accepted (`G-01`).
2. **A document that strips to no prose crashes `/score` and `/improve` with HTTP 500.** Every one of the four bundles has this defect (`G-09`).
3. **Unsupported languages score 100 and green.** A Chinese paragraph received a perfect score with zero findings because the English tokenizer counted zero words (`G-10`).

The rest of this document has two parts. Section 3 is the exhaustive gap register: 46 findings grouped by domain, each with evidence and impact. Section 4 is the specification: 28 normative requirements, with a traceability matrix that maps every finding to at least one requirement. Section 4.5 contains the coverage check.

### Severity counts

| Severity | Count | Meaning |
|---|---:|---|
| Critical | 3 | Wrong output or a crash that destroys trust in the core promise. Release-blocking. |
| High | 25 | Material correctness, security, operability, or product gap. Fix before production use. |
| Medium | 18 | Important hardening, maintainability, documentation, or capability gap. |
| Low | 0 | No separate low-severity items; low matters are folded into related findings. |

### Top five actions

1. Add a meaning-preservation gate and reject or flag rewrites that drop protected facts, qualifiers, links, or structure (`R-01`).
2. Fix no-prose and short-document handling, and stop unsupported languages from receiving green scores (`R-06`, `R-07`).
3. Make rulesets selectable per request, validated, and explicit about what they do and do not certify (`R-11`, `R-12`).
4. Bound and isolate the worker: deadlines, rate limits, concurrency limits, scrubbed subprocess environment, and safe model-client configuration (`R-16`–`R-18`).
5. Fix deployments and delivery: missing namespace, retired model alias, AgentCore auth path, and publishing the exact image that CI proved (`R-24`–`R-26`).

---

## 2. Method and baseline evidence

### 2.1 Reviewed surface

I read the full source under `src/plain_language_desk/`, all four ruleset bundles, all test files, the container build, the GitHub Actions workflow, both deployment kits, `README.md`, `SECURITY.md`, and `docs/THREAT-MODEL.md`. I inspected the vendored scorer around its scoring and exemption paths.

I installed the project into a temporary Python 3.12 virtual environment and ran the baseline suite. I also ran direct behavior probes against the real scorer wrapper, `Ruleset`, `improve_text`, and the FastAPI app through `TestClient`. I did not deploy to Kubernetes or Amazon Web Services, did not call a live model, and did not change any live service.

### 2.2 Baseline commands and results

| Check | Instrument | Result |
|---|---|---|
| Baseline tests | `/tmp/pld-venv/bin/python -m pytest tests -q` | 62 passed, 1 warning, 3.48 s |
| Direct scorer probes | Python script importing `plain_language_desk` | Reproduced the defects cited in G-01, G-04, G-07, G-09–G-14, G-29 |
| HTTP probes | FastAPI `TestClient(app, raise_server_exceptions=False)` | Reproduced 500s, 502/503 mismatch, health behavior, missing auth header |
| Kustomize build | `kubectl kustomize deploy/k8s` | No `kind: Namespace` object in output |
| BAR mismatch | Isolated Python process with `BAR=90` | Response: `bar=90`, `score=89`, `band=pass` |

### 2.3 Limitations of this audit

- No human quality evaluation was run on real model rewrites. The audit judges the contract and control flow, not the prose quality of a specific model.
- AgentCore behavior was judged from the scripts and recorded test reports. No Amazon Web Services call was made.
- The Kubernetes manifest was rendered and inspected, not applied to a cluster.
- The repository has no user interface, so accessibility and interaction findings describe a missing surface and its required contract.

---

## 3. Gap register

Each finding has an identifier, severity, concrete evidence, and impact. The identifiers are stable and are used in the traceability matrix in section 4.5.

### Risk-ordered gap index

The table below orders all 46 findings by product risk. Severity sets the broad tier: Critical, then High, then Medium. Within a tier, findings that can corrupt output, expose secrets, break delivery, or block users come first. Each finding carries one or more baseline lenses. **Internal consistency** compares code, configuration, documentation, and tests. **Stated obligations** compares behavior with the repository's own promises. **External benchmark** compares against public expectations for standards, APIs, security, accessibility, and delivery.

| Risk rank | Gap | Severity | Baseline lenses | Finding |
|---:|---|---|---|---|
| 1 | G-01 | Critical | Stated obligations; External benchmark | Rewrites that delete facts can be accepted as perfect |
| 2 | G-09 | Critical | Internal consistency; Stated obligations | Input that strips to no prose crashes all four scorers with HTTP 500 |
| 3 | G-10 | Critical | Internal consistency; Stated obligations; External benchmark | Unsupported language gets a green 100 |
| 4 | G-25 | High | Stated obligations; External benchmark | No rate limits, quotas, or admission control on any surface |
| 5 | G-26 | High | Internal consistency; Stated obligations; External benchmark | `/improve` has no overall deadline, cancellation, or partial result |
| 6 | G-27 | High | Stated obligations; External benchmark | A Python subprocess per score amplifies load, with no concurrency or CPU/PID limits |
| 7 | G-29 | High | Stated obligations; External benchmark | Scorer subprocesses inherit every service secret |
| 8 | G-31 | High | Internal consistency | `INFERENCE_EXTRA_JSON` can overwrite the model and prompts |
| 9 | G-39 | High | Internal consistency; Stated obligations | AgentCore deploy path loses config, exposes secrets in argv, and cannot exercise its own auth |
| 10 | G-23 | High | Stated obligations; External benchmark | Authentication is optional, static, and incomplete |
| 11 | G-41 | High | Stated obligations; External benchmark | CI publishes a rebuilt image, not the image it proved, with unpinned dependencies |
| 12 | G-02 | High | Stated obligations | `minimal` mode is a prompt request, not an enforced contract |
| 13 | G-03 | High | Stated obligations; External benchmark | Markdown structure and non-prose blocks are not protected |
| 14 | G-04 | High | Internal consistency | `findings_applied` misstates what changed, and there is no round trace |
| 15 | G-05 | High | Stated obligations; External benchmark | No review or approval flow exists between model output and use |
| 16 | G-06 | High | Stated obligations; External benchmark | Prompt boundaries are weak and `audience` is unbounded |
| 17 | G-08 | High | Stated obligations; External benchmark | No document budget, finding budget, or partial-result handling |
| 18 | G-11 | High | Internal consistency | The documented 50-word exemption is not implemented |
| 19 | G-12 | High | Internal consistency; Stated obligations | `band` ignores the configured bar, and invalid `BAR` is misclassified |
| 20 | G-16 | High | Internal consistency; Stated obligations | One ruleset per process, no discovery, and unused config fields |
| 21 | G-17 | High | Stated obligations; External benchmark | Conformance scope is not part of the response contract |
| 22 | G-19 | High | Stated obligations; External benchmark | Bundle scorers are executable code with no integrity check |
| 23 | G-20 | High | Internal consistency; Stated obligations | Missing or broken configuration produces inconsistent status codes and no error envelope |
| 24 | G-21 | High | Internal consistency | HTTP and MCP contracts diverge, and MCP leaks internals |
| 25 | G-22 | High | Stated obligations; External benchmark | Health and ping always say OK, even when the service cannot work |
| 26 | G-35 | High | Stated obligations; External benchmark | No human-facing desk interface exists |
| 27 | G-36 | High | Internal consistency; Stated obligations | The Kubernetes kit does not create its namespace or document its secret |
| 28 | G-37 | High | Internal consistency; Stated obligations | The Kubernetes example ships a retired model alias and placeholder endpoint |
| 29 | G-07 | Medium | Internal consistency; Stated obligations | Reasoning-block stripping has easy bypasses |
| 30 | G-13 | Medium | Internal consistency | Responses leak the server temporary path and are not deterministic |
| 31 | G-14 | Medium | External benchmark | Finding locations and advice are too weak for remediation |
| 32 | G-15 | Medium | Internal consistency; External benchmark | Markdown parsing is a fragile regex layer copied four times |
| 33 | G-18 | Medium | Internal consistency; External benchmark | Ruleset calibration and documentation have drifted from scorers |
| 34 | G-24 | Medium | External benchmark | Public contract lacks versioning, strict schemas, and stable identifiers |
| 35 | G-28 | Medium | Internal consistency | Subprocess lifecycle and interpreter selection are unsafe |
| 36 | G-30 | Medium | Internal consistency; External benchmark | Model client retry, timeout, and configuration handling is naive |
| 37 | G-32 | Medium | Stated obligations | No idempotency, caching, reproducibility controls, or provenance |
| 38 | G-33 | Medium | Stated obligations; External benchmark | No batch, corpus, CLI, or CI-gate workflow |
| 39 | G-34 | Medium | Stated obligations; External benchmark | No glossary, protected terms, audience presets, or document profiles |
| 40 | G-38 | Medium | Stated obligations; External benchmark | Kubernetes runtime posture and network policy have reliability gaps |
| 41 | G-40 | Medium | Internal consistency; Stated obligations | AgentCore teardown uses broad prefix matching and unsafe interpolation |
| 42 | G-42 | Medium | Internal consistency; Stated obligations | CI and image proofs leave important claims unproven |
| 43 | G-43 | Medium | Stated obligations; External benchmark | No operational metrics, structured logs, or request correlation |
| 44 | G-44 | Medium | Internal consistency; Stated obligations | README and threat model make claims the code does not meet |
| 45 | G-45 | Medium | Internal consistency | Tests miss the failure modes found here and pin a bug |
| 46 | G-46 | Medium | Internal consistency | Duplicated logic, unused fields, and release-version drift increase maintenance risk |

### A. Rewrite trust and integrity

#### G-01 — Rewrites that delete facts can be accepted as perfect (Critical)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `src/plain_language_desk/improve.py:156-170` accepts a rewrite when its score is higher than the best score. No check compares facts, numbers, names, obligations, links, paths, or structure. Probe: the 50-point BAD fixture was sent through `mode="minimal"` with a fake model returning `"Use it."`. The result was `original_score=50`, `final_score=100`, `text="Use it."`, `rounds=1`.

**Impact.** The desk can return a confident, high-scoring rewrite that removes the instructions or caveats the reader needs. This is the most serious product defect.

#### G-02 — `minimal` mode is a prompt request, not an enforced contract (High)

**Baseline lenses:** Stated obligations.

**Evidence.** `improve.py:162-170` applies the same acceptance rule to both modes. The prompt in `rulesets/*/rewrite-prompt-minimal.txt` asks for the smallest changes, but the service never checks whether unchanged text stayed identical or whether edits map to findings. The G-01 probe ran in `minimal` mode and still returned `"Use it."`.

**Impact.** Users cannot trust that `minimal` preserves everything except named violations.

#### G-03 — Markdown structure and non-prose blocks are not protected (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** The prompts tell the model to keep markdown structure. The response path only calls `.strip()` and rescores (`improve.py:162-170`). Nothing checks headings, lists, tables, code fences, front matter, links, or line endings. A rewrite that deletes a code block can reduce prose findings and win on score.

**Impact.** Runbooks, specs, and technical documents can lose executable blocks or required tables while the score rises.

#### G-04 — `findings_applied` misstates what changed, and there is no round trace (High)

**Baseline lenses:** Internal consistency.

**Evidence.** `improve.py:167` sets `findings_applied` to the rule names in the previous report, not the rules actually resolved. In the G-01 probe the deleted document reported `findings_applied=["WS-01a","WS-01b","WS-03","WS-04","WS-05"]` even though nothing was edited in place. The response has no per-round score history, no introduced findings, and no change summary.

**Impact.** Operators get a false account of what the model fixed. Reviewers cannot audit a multi-round improvement.

#### G-05 — No review or approval flow exists between model output and use (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `/improve` returns a final `text` and score (`main.py:102-124`, `improve.py:172-184`). The service keeps no draft state, diff, warning list, or explicit human acceptance step. It presents the best-scoring attempt as finished output.

**Impact.** A caller who displays the result has no built-in way to see what changed. Combined with G-01, this turns a silent content loss into a published error.

#### G-06 — Prompt boundaries are weak and `audience` is unbounded (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `build_rewrite_user_prompt` interpolates `audience` and the full document into plain text (`improve.py:32-46`). `ImproveRequest.audience` has no maximum length (`main.py:51-55`); MCP `improve_prose` has no cap (`mcp_surface.py:27-32`). The prompt has no delimiters that mark the document as data, no instruction to ignore embedded instructions, and no prompt-injection test corpus.

**Impact.** A crafted document or audience value can consume the context window or steer the rewrite. The threat model calls this low impact because the model has no tools, but inaccurate or unsafe prose returned to readers is still harm.

#### G-07 — Reasoning-block stripping has easy bypasses (Medium)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** `REASONING_TAG_RE` in `improve.py:22-25` is case-sensitive, requires a closed tag, and only recognizes four tag names. Probe results: `<REASONING>secret</REASONING>clean` was unchanged; `<reasoning>unclosed secret` was unchanged; `<analysis>secret</analysis>clean` was unchanged. The client reads only `choices[0].message.content`; provider fields such as `reasoning_content` are not handled.

**Impact.** A model's internal reasoning can be returned as rewritten prose, scored as part of the document, or leaked to callers.

#### G-08 — No document budget, finding budget, or partial-result handling (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `MAX_FINDINGS_IN_PROMPT = 40` (`improve.py:17`); later findings are replaced with only a count (`improve.py:35-38`). The whole document is sent in one message, with no token estimate or chunking. `MAX_TEXT_CHARS` is 200,000 (`scorer.py:22`). A rewrite longer than that raises `ValueError` during scoring (`scorer.py:45-46`), which `/improve` maps to a 502 and MCP raises raw. If a later model call fails, the best text so far is discarded (`improve.py:158-170`).

**Impact.** Long documents overflow model context, the model never sees findings after the first 40, long outputs fail after spending model calls, and a late failure loses work already paid for.

### B. Scoring, rulesets, and conformance

#### G-09 — Input that strips to no prose crashes all four scorers with HTTP 500 (Critical)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** All four scorers return exempt reports without `avg_sentence_words` (`vendor/writing-score.py:311-313`, `iso-24495/scorer.py:231-233`, `asd-ste100/scorer.py:226-228`, `din-8581/scorer.py:253-255`). `scorer.py:75-81` reads `f["avg_sentence_words"]` unconditionally. Probe: a code-only markdown document returned 500 for FAA, ISO, ASD-STE100, and DIN. Directly calling `score_text` raised `KeyError: 'avg_sentence_words'`.

**Impact.** A valid document containing only code, links, or tables crashes both `/score` and `/improve`. The API promises machine-only content is exempt, so this breaks a documented path.

#### G-10 — Unsupported language gets a green 100 (Critical)

**Baseline lenses:** Internal consistency; Stated obligations; External benchmark.

**Evidence.** English scorers tokenize with `[A-Za-z0-9'/-]+`. Probe: three repetitions of a Chinese paragraph produced `words=0`, `score=100`, `band=green`, `findings=[]`. `ruleset.json` carries `language: "de"` for DIN, but `Ruleset` never reads it and nothing detects or rejects language mismatch.

**Impact.** French, Chinese, Spanish, or any unsupported text can pass with a perfect score. This is a false assurance defect, not a cosmetic one.

#### G-11 — The documented 50-word exemption is not implemented (High)

**Baseline lenses:** Internal consistency.

**Evidence.** FAA `RULESET.md:31-32`, ISO `RULESET.md:37-38`, and ASD-STE100 `RULESET.md:47-48` say fewer than 50 prose words is exempt. None of the four scorers applies a 50-word threshold. Probe: `"It shall be noted."` (4 words) scored 75 and was not exempt; `"x"` scored 100 under all four bundles. DIN's documentation does not mention a 50-word exemption at all.

**Impact.** Tiny texts get green or failing scores with no statistical meaning, and bundle documentation disagrees with behavior.

#### G-12 — `band` ignores the configured bar, and invalid `BAR` is misclassified (High)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** `scorer.band()` hardcodes 90/80/65 (`scorer.py:25-34`). Probe: with `BAR=90`, an 89-point text returned `bar=90`, `band=pass`. `Ruleset` converts `BAR` with `int()` without range validation (`ruleset.py:30`). Probe: `BAR=abc` produced HTTP 502 on `/score` and HTTP 503 on `/improve`, both with the misleading detail `scoring failed; see server logs`. No response contains an authoritative `passed` boolean.

**Impact.** Clients that trust `band` will publish text below the configured bar. A bad operator setting looks like a scoring failure and behaves differently on the two endpoints.

#### G-13 — Responses leak the server temporary path and are not deterministic (Medium)

**Baseline lenses:** Internal consistency.

**Evidence.** `scorer.py:49-59` writes input to a named temp file and `scorer.py:75` returns `f["file"]` as `path`. Probe: two identical `/score` calls returned different paths, for example `/var/folders/.../tmpXXXX.md`. `tests/test_score.py:43` includes `path` in the pinned response shape. `smoke.py:110` compares only score and findings, so it misses this drift.

**Impact.** The same input produces different JSON, weak caching and snapshot tests. Host temp paths are disclosed to callers and logs.

#### G-14 — Finding locations and advice are too weak for remediation (Medium)

**Baseline lenses:** External benchmark.

**Evidence.** Findings contain only `rule`, `deduction`, `line`, and `evidence` truncated to 160 characters. Probe: a violation on line 3 of a three-line paragraph was reported as `line: 1`. `build_blocks` joins lines with spaces before sentence splitting (`vendor/writing-score.py:219-272`), so all sentences in a block inherit the block's first line. The API omits column spans, severity, rule title, source citation, and fix suggestion.

**Impact.** Editors and UI cannot highlight the exact text. A reader cannot tell what to change or why without opening bundle files.

#### G-15 — Markdown parsing is a fragile regex layer copied four times (Medium)

**Baseline lenses:** Internal consistency; External benchmark.

**Evidence.** `strip_machine`, `parse_lines`, `build_blocks`, and `split_sentences` are duplicated in all four scorers. The parser does not recognize underlined headings, blockquotes, HTML blocks, multi-backtick code spans, or unclosed fences cleanly. Tables are dropped entirely, including reader-facing header text. `_` emphasis is not stripped; German `words()` counts underscores because `\w` includes them. Line endings and byte-order marks are not normalized.

**Impact.** Scores depend on which markdown style the author used. Fixes and tests must be repeated four times, and the copies already cause drift.

#### G-16 — One ruleset per process, no discovery, and unused config fields (High)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** `RULESET_PATH` is read from the environment (`ruleset.py:49-59`) and cached by path (`ruleset.py:62-69`). Requests cannot choose a bundle. The service offers no `GET /rulesets` endpoint and no per-request ruleset parameter. `ruleset.json` declares `modes`, `language`, `source`, and `scorer`, but `Ruleset` reads only `id`, `version`, `bar`, `scorer` as an unused attribute, and prompts (`ruleset.py:26-37`). A missing bundle raises `FileNotFoundError`, which the handlers do not catch (`main.py:97`, `main.py:107`, `main.py:123`). Probe: `RULESET_PATH=/tmp/does-not-exist` returned HTTP 500 on `/score`.

**Impact.** One deployment cannot serve FAA, ISO, ASD-STE100, and DIN callers. Bundle metadata is not enforced. A bad bundle takes the service down with a 500 and no safe error contract.

#### G-17 — Conformance scope is not part of the response contract (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** Each bundle has a different scope. FAA scores only the deterministic layer and excludes its judgment rules (`faa-plain-language/RULESET.md:70-76`). ISO uses working proxies, not ISO clauses (`iso-24495/RULESET.md:18-23`). ASD-STE100 excludes the license-restricted dictionary (`asd-ste100/RULESET.md:20-33`). DIN uses partial mechanical proxies (`din-8581/RULESET.md:26-38`). The API returns only `score`, `band`, `ruleset`, and `bar`.

**Impact.** Callers can read a green 80+ score as certified compliance. That is a legal and trust risk, especially for ASD-STE100 and ISO claims.

#### G-18 — Ruleset calibration and documentation have drifted from scorers (Medium)

**Baseline lenses:** Internal consistency; External benchmark.

**Evidence.** The FAA acronym whitelist includes house-specific names such as `DSH`, `DDR`, `OWUI`, `CNPG`, `ASR`, `OMP`, `MBP`, and `PST` (`vendor/writing-score.py:126-145`), which biases scoring toward one environment. FAA `RULESET.md:51` lists generic headings without `appendix`, while the scorer includes it (`vendor/writing-score.py:158-162`). DIN `RULESET.md:50` says numbers one to twelve, while the prompt and scorer cover two to twelve (`rewrite-prompt-full.txt:10`, `din-8581/scorer.py:79-80`). The 50-word drift is another example.

**Impact.** A public service has a hidden house vocabulary, and documented rules cannot be trusted as the single source of truth.

#### G-19 — Bundle scorers are executable code with no integrity check (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `Ruleset` selects `path/scorer.py` whenever the file exists (`ruleset.py:34-35`). `scorer.py:48-61` runs it as Python with the service environment. `RULESET_PATH` can point at any directory. The loader checks no manifest hash, signature, or allowlist. The threat model acknowledges the trust boundary but leaves it as an operator residual (`docs/THREAT-MODEL.md:85`).

**Impact.** A writable or mispointed bundle directory is code execution inside the service. A typo or third-party bundle can read secrets (see G-29) and alter output.

### C. API, MCP, health, and security boundaries

#### G-20 — Missing or broken configuration produces inconsistent status codes and no error envelope (High)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** `/score` catches only `RuntimeError` and `ValueError`, and maps them to 502 (`main.py:92-99`). `/improve` maps `RuntimeError` and `ValueError` during config loading to 503, but scoring errors later to 502 (`main.py:102-124`). `FileNotFoundError` from a missing bundle is uncaught (probe: HTTP 500). Invalid `BAR` gave 502 on `/score` and 503 on `/improve`. Error bodies are FastAPI defaults or the single fixed string `scoring failed; see server logs`; there is no error code, field-level detail, or request identifier.

**Impact.** Clients cannot distinguish bad input, missing config, upstream failure, and internal bugs. The threat model claims the missing-bundle 500 was fixed to 503 (`docs/THREAT-MODEL.md:50`), which is not true in the current code.

#### G-21 — HTTP and MCP contracts diverge, and MCP leaks internals (High)

**Baseline lenses:** Internal consistency.

**Evidence.** HTTP validates `max_rounds` with `Field(ge=1, le=5)` and rejects out-of-range values with 422 (`main.py:55`). MCP defaults to 3 regardless of `MAX_ROUNDS`, clamps values with `max(1, min(5, int(max_rounds)))` (`mcp_surface.py:31`, `mcp_surface.py:42`), and raises raw `ValueError`, `RuntimeError`, or `FileNotFoundError` strings. `tests/test_mcp.py:21-25` explicitly expects `INFERENCE_BASE_URL` in the tool error. The MCP tests cover neither bounds, auth, nor parity.

**Impact.** The same request behaves differently through the two advertised surfaces. MCP clients receive environment variable names and internal paths that HTTP callers do not.

#### G-22 — Health and ping always say OK, even when the service cannot work (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `/healthz` and `/ping` return `{"ok": True}` unconditionally (`main.py:81-89`). Probe: with `RULESET_PATH` pointing at a missing directory, `/healthz` stayed 200 while `/score` returned 500. With no `INFERENCE_BASE_URL` or `INFERENCE_MODEL`, `/healthz` and `/ping` stayed 200 while `/improve` returned 503. Kubernetes readiness and liveness both use `/healthz` (`deploy/k8s/deployment.yaml:70-84`).

**Impact.** Broken pods stay in rotation. Operators get no signal that the active bundle or model configuration is invalid.

#### G-23 — Authentication is optional, static, and incomplete (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `AUTH_TOKEN` unset means every route is open (`main.py:26-33`; README line 48). The token compare uses `!=`, not constant-time comparison. A 401 has no `WWW-Authenticate: Bearer` header; probe confirmed `www-authenticate=None`. `/ping` is also open even though README says only `/healthz` is exempt. Operators get one token only, with no rotation, scopes, audit trail, or fail-closed deployment default. AgentCore deployment hardcodes `PUBLIC` network mode (`deploy/agentcore/deploy.sh:91`).

**Impact.** A deployment that misses one environment variable exposes scoring and paid model calls without authentication. Operators have no clean way to rotate credentials or identify the caller.

#### G-24 — Public contract lacks versioning, strict schemas, and stable identifiers (Medium)

**Baseline lenses:** External benchmark.

**Evidence.** Routes are unversioned (`/score`, `/improve`). Request models ignore unknown fields by default. Responses are plain dicts with no response model. The request accepts no document identifier or filename; `path` holds the server temp path. Package metadata and FastAPI say `0.1.0` (`pyproject.toml:3`, `main.py:23`), while git tags include `v1.0.1`. Images are published as `:latest` and `:$sha` only.

**Impact.** Callers cannot pin a wire contract, typos in JSON are silently ignored, and deployed artifact versions cannot be matched cleanly to release tags.

### D. Runtime limits, model handling, and product capabilities

#### G-25 — No rate limits, quotas, or admission control on any surface (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `main.py`, `mcp_surface.py`, and the middleware contain no limiter, quota, budget, or session cap. The threat model lists this as open on `/score`, `/improve`, and `/mcp` (`docs/THREAT-MODEL.md:37`, `41`, `149-154`). `/improve` can spend paid model calls; `/mcp` agents can loop autonomously.

**Impact.** One client can exhaust CPU, worker slots, or model budget. A public deployment is an easy cost and availability target.

#### G-26 — `/improve` has no overall deadline, cancellation, or partial result (High)

**Baseline lenses:** Internal consistency; Stated obligations; External benchmark.

**Evidence.** `OpenAICompatClient.complete` tries up to `1 + max_retries` attempts at 120 s each (`improve.py:118-135`). The loop allows five rounds (`main.py:55`), so the nominal worst case is about 30 minutes of model time before scoring. The service sets no request deadline, wires no disconnect cancellation, and returns no partial response when a later round fails. Kubernetes graceful shutdown is 20 s (`__main__.py:15`), shorter than one model call.

**Impact.** One slow request pins a worker for a long time. Shutdown kills in-flight work. A failure after round two throws away rounds already completed.

#### G-27 — A Python subprocess per score amplifies load, with no concurrency or CPU/PID limits (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `score_text` spawns Python for every `/score` and every scoring pass in `/improve` (`scorer.py:53-61`). The service has no semaphore, queue bound, or process pool. Kubernetes sets only a 512Mi memory limit and 50m CPU request, with no CPU limit (`deploy/k8s/deployment.yaml:64-69`). `/tmp` is 64Mi memory-backed (`deployment.yaml:85-89`), while one 200,000-character UTF-8 input can write up to about 800KiB. The threat model notes the regex work and tmpfs risk but leaves concurrency and rate limits open.

**Impact.** A small number of requests can saturate CPU, exhaust tmpfs, or trigger out-of-memory kills. Cost grows linearly with requests.

#### G-28 — Subprocess lifecycle and interpreter selection are unsafe (Medium)

**Baseline lenses:** Internal consistency.

**Evidence.** The subprocess runs `"python3"` from `PATH` (`scorer.py:54`), not `sys.executable`, so a service running under 3.12 can spawn a 3.15 interpreter on the host; the baseline probe did exactly that. On timeout only `proc.kill()` is called (`scorer.py:65-66`); there is no process group, no second wait to reap, and cancellation outside that timeout does not kill the child. `SCORER_TIMEOUT` is read once at import (`scorer.py:21`) as a float with no positive-value check.

**Impact.** Interpreter drift can change regex and Unicode behavior. A scorer that spawns children, or a cancelled request, can leave CPU-burning orphans and zombies.

#### G-29 — Scorer subprocesses inherit every service secret (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `asyncio.create_subprocess_exec` is called without `env=` (`scorer.py:53-61`), so the child inherits `INFERENCE_API_KEY`, `AUTH_TOKEN`, and the rest of the service environment. Probe: a dummy bundle scorer read `PROBE_SECRET` from the parent environment and returned it in its report. Combined with G-19, any bundle scorer can read the model key and service auth token.

**Impact.** A bundle or scorer dependency compromise exposes credentials. Least privilege is absent for a child that only needs to read one temp file and write JSON.

#### G-30 — Model client retry, timeout, and configuration handling is naive (Medium)

**Baseline lenses:** Internal consistency; External benchmark.

**Evidence.** `OpenAICompatClient.complete` retries every `httpx.HTTPError` and `RuntimeError` with no delay, jitter, or `Retry-After` handling (`improve.py:118-135`). It creates a new `httpx.AsyncClient` on every attempt (`improve.py:121`). It retries non-retryable 400/401/403 responses. `INFERENCE_TIMEOUT`, `INFERENCE_MAX_RETRIES`, `INFERENCE_EXTRA_JSON`, and `MAX_ROUNDS` are parsed with `float()`, `int()`, or `json.loads()` and no range or schema checks (`improve.py:91-101`, `main.py:70-71`). `INFERENCE_BASE_URL` has no scheme check, so the bearer key can travel over plain HTTP. The service uses one model and has no fallback.

**Impact.** Auth errors waste retries and latency, 429s are hammered without respect for the server, connections are not reused, and malformed config produces opaque failures.

#### G-31 — `INFERENCE_EXTRA_JSON` can overwrite the model and prompts (High)

**Baseline lenses:** Internal consistency.

**Evidence.** `body.update(self.extra_body)` runs after `model` and `messages` are set (`improve.py:106-113`). An operator or config template that puts `model`, `messages`, `stream`, or tools in `INFERENCE_EXTRA_JSON` silently replaces the request. The JSON is not required to be an object; a list or scalar fails at `body.update` with a raw error.

**Impact.** Engine-specific tuning can accidentally disable the ruleset prompts, bypass the target model, or cause malformed requests. The system prompt is not protected.

#### G-32 — No idempotency, caching, reproducibility controls, or provenance (Medium)

**Baseline lenses:** Stated obligations.

**Evidence.** Repeated `/improve` calls always call the model again. Requests have no idempotency key and no seed or temperature controls except raw `extra_body`. Responses do not include model name, prompt version or hash, timing, token usage, cost, or a result fingerprint. Only `ruleset`, `bar`, `mode`, and `scorer_version` are echoed (`improve.py:172-184`).

**Impact.** Retries and UI refreshes cost money and produce different results. Operators cannot reproduce a result or attribute cost and quality to a model or prompt version.

#### G-33 — No batch, corpus, CLI, or CI-gate workflow (Medium)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** The HTTP API accepts one `text` per call. The vendored scorer has file and directory CLI modes (`vendor/writing-score.py:441-485`), but the service does not expose them and `pyproject.toml` defines no console script. Documentation pipelines get no aggregate score, median, below-bar count, or fail-under exit code.

**Impact.** Teams cannot check a docs folder or pull request with the same ruleset without writing their own batching client.

#### G-34 — No glossary, protected terms, audience presets, or document profiles (Medium)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `audience` is one free-text string (`main.py:54`, `mcp_surface.py:30`). Prompts contain generic audience guidance only. Callers cannot protect product names, acronyms, legal phrases, or a translation glossary, and get no document-type profile such as procedure, policy, UI copy, or email.

**Impact.** Rewrites may rename a product, expand a required legal term, or apply style rules that do not fit the document type.

#### G-35 — No human-facing desk interface exists (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** The repository contains only the FastAPI/MCP service and deployment files. It ships no HTML, JavaScript, template, or static asset. README positions the service as callable by tools, which is useful, but the named product "desk" offers no place for a person to paste text, read findings, compare a rewrite, or accept it. No accessibility contract exists to test.

**Impact.** Non-technical reviewers cannot use the product directly. The missing verification in G-01 leaves no visible safety net.

### E. Deployment, operations, and delivery

#### G-36 — The Kubernetes kit does not create its namespace or document its secret (High)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** Every manifest sets `namespace: plain-language-desk`, but `deploy/k8s/kustomization.yaml` lists no Namespace resource. `kubectl kustomize deploy/k8s` contains no `kind: Namespace`. README tells users to run `kustomize build deploy/k8s | kubectl apply -f -`. The deployment references optional secret `plain-language-desk-secrets` (`deployment.yaml:41-55`), but no example or ExternalSecret is provided.

**Impact.** A fresh install fails because the namespace does not exist. If the namespace is created manually, missing optional secrets silently leave auth open and `/improve` returning 503.

#### G-37 — The Kubernetes example ships a retired model alias and placeholder endpoint (High)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** `deploy/k8s/configmap.yaml:11-12` sets `INFERENCE_BASE_URL` to `http://your-openai-compatible-endpoint/v1` and `INFERENCE_MODEL` to `glm-5.3-flash`. The environment's gateway retired `glm-5.3-flash` on 2026-12-15 and serves `deepseek-v4.1-flash`. No overlay or replacement example is shipped.

**Impact.** The default example cannot run `/improve`. Anyone who copies it gets a broken or stale configuration.

#### G-38 — Kubernetes runtime posture and network policy have reliability gaps (Medium)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** `deployment.yaml:32-34` tracks mutable `:latest` with `imagePullPolicy: Always`; `spec.replicas` is 1 with `strategy: Recreate` (lines 13-15), causing downtime on every rollout. The manifest defines no PodDisruptionBudget, anti-affinity, horizontal autoscaler, CPU limit, seccomp profile, or AppArmor annotation. NetworkPolicy ingress allows only same-namespace pods on 8080 (`networkpolicy.yaml:20-25`), so other namespaces and ingress controllers cannot call the Service as shipped; egress allows all IPv4 on 80/443 (`networkpolicy.yaml:57-64`). Readiness uses the always-200 `/healthz`.

**Impact.** External callers cannot reach the Service without another policy. A rollout drops the only replica. Compromise allows broad internet egress.

#### G-39 — AgentCore deploy path loses config, exposes secrets in argv, and cannot exercise its own auth (High)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** `deploy.sh:43-49` builds all environment variables, including `AUTH_TOKEN`, only inside `if [ -n "${INFERENCE_BASE_URL:-}" ]`. A score-only runtime therefore loses `AUTH_TOKEN`. Only five variables are forwarded; `INFERENCE_TIMEOUT`, `INFERENCE_MAX_RETRIES`, `BAR`, `MAX_ROUNDS`, `RULESET_PATH`, `SCORER_TIMEOUT`, and `LOG_LEVEL` cannot be set through the script. `networkMode` is hardcoded `PUBLIC` (line 91). The JSON containing API key and auth token is passed as `--environment-variables` in the `aws` command line (line 95), visible in the process table. `smoke.py` and `invoke.sh` never send an `Authorization` header (smoke's `Local` and `AgentCore` classes, lines 30-86), and `smoke.py:120` hardcodes `bar == 80`. README recommends `AUTH_TOKEN` for internet-reachable deploys.

**Impact.** The documented secure deployment cannot pass its own smoke test, secrets can leak through local process arguments, and most tuning variables require manual API calls. The recorded 8-of-8 live test ran without the recommended auth path.

#### G-40 — AgentCore teardown uses broad prefix matching and unsafe interpolation (Medium)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** `teardown.sh:16-18` treats any `NAME_BASE` not containing the substring `test` as production; names such as `contest` or `prod_test` bypass the guard. Line 28 interpolates `$NAME_BASE` directly into a Python string and matches with `startswith`, so one name base can match unrelated runtime names with the same prefix. The script uses `set -uo pipefail` without `-e` (line 11), continues after failed deletes, and does not wait before deleting log groups. `deploy.sh:73-75` writes a fixed `/tmp/pld-runtime-policy.json` path without a cleanup trap.

**Impact.** A teardown can delete the wrong runtimes or leave partial resources and logs. A malformed name can break the inline Python snippet.

#### G-41 — CI publishes a rebuilt image, not the image it proved, with unpinned dependencies (High)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** The `image` and `image-arm64` jobs build, prove, and scan local images (`ci.yml:27-99`). The separate `publish` job rebuilds a multi-arch image and pushes it (`ci.yml:101-130`). The jobs share no digest handoff. Dependencies are installed from broad ranges (`pyproject.toml:6-11`) with no lockfile or hash verification (`ci.yml:19`, `Dockerfile:11`). Tests run on Python 3.12 while the image uses Python 3.13 (`ci.yml:18`, `Dockerfile:7`, `Dockerfile:18`). The workflow adds no image signature, provenance attestation, or admission verification. The threat model lists this gap as open (`THREAT-MODEL.md:81-82`).

**Impact.** The published artifact can differ from the tested artifact. A dependency release between jobs changes the shipped code without a commit or review.

#### G-42 — CI and image proofs leave important claims unproven (Medium)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.** `scripts/prove-image.sh:40-47` prints `non-root` in the PASS message but never checks the container user; it only starts the container with hardening flags and calls endpoints. CI has no MCP HTTP test, auth test, load/performance test, coverage threshold, linter, or type checker. The Python smoke suite is not run in CI and hardcodes bar 80. The threat model's statement that pod-level limits contain a fork bomb (`THREAT-MODEL.md:69`) overstates the manifest, which has no CPU limit or process bound.

**Impact.** Regressions in auth, MCP mounting, resource limits, or the non-root claim can merge green.

#### G-43 — No operational metrics, structured logs, or request correlation (Medium)

**Baseline lenses:** Stated obligations; External benchmark.

**Evidence.** The only application logging is `logger.error("score/improve failure: ...")` in `_http_error` (`main.py:74-78`). Operators get no request identifiers, latency measurements, counters, histograms, model call metrics, token counts, or `/metrics` endpoint. `/healthz` returns no version, build, ruleset, or dependency status. Logs do not consistently record caller, route, or upstream latency.

**Impact.** Operators cannot answer "how many requests fail", "which model is slow", "how much did this cost", or "which request produced this output".

### F. Documentation, testing, and maintainability

#### G-44 — README and threat model make claims the code does not meet (Medium)

**Baseline lenses:** Internal consistency; Stated obligations.

**Evidence.**
- README line 73 says "Three bundles ship" then lists four.
- README lines 32-34 say the loop stops "when a rewrite stops improving"; `improve.py:156-170` continues after a rejected worse rewrite. Probe: after a worse round, it made a second model call and accepted a 98-point rewrite (`rounds=2`). The existing test `tests/test_improve.py:80-87` also proves continuation.
- README line 48 says `AUTH_TOKEN` protects every path but `/healthz`; `/ping` is also open (`main.py:30`).
- README lines 30-31 say `mode=minimal` fixes only named violations; this is not enforced (G-02).
- README lines 55-56 contain a garbled sentence about MCP callers.
- Threat model line 50 marks missing-bundle 503 as fixed; current code returns 500. Lines 69 and 185-199 make resource-limit claims and open-risk statements that no longer match the manifest and code. Several line references point at older file layouts.

**Impact.** Users and future maintainers are told behavior exists that does not. The docs weaken the trust they are meant to build.

#### G-45 — Tests miss the failure modes found here and pin a bug (Medium)

**Baseline lenses:** Internal consistency.

**Evidence.** The 62-test suite passes, yet misses core cases: fact preservation, exempt or no-prose input, short-document exemption, language mismatch, bar versus band, and `BAR` validation. It also misses missing-bundle 500, multiline line attribution, temp-path stability, MCP round validation, MCP auth, model retry and backoff, subprocess environment isolation, and `extra_body` override. `tests/test_score.py:43` requires the `path` field. `tests/test_bundles.py:75-76` checks exact goldens only for ISO and ASD-STE100, excluding DIN even though DIN has pinned goldens at lines 28-32. `tests/test_mcp.py` has three tests and no bounds or parity test. The suite has no UI tests because the repository ships no UI.

**Impact.** The suite gives a false sense of safety. Regressions in the core contract pass CI.

#### G-46 — Duplicated logic, unused fields, and release-version drift increase maintenance risk (Medium)

**Baseline lenses:** Internal consistency.

**Evidence.** Four copies of `band`, `strip_machine`, `parse_lines`, `build_blocks`, and `split_sentences` live in the scorers. `scorer.EXPECTED_VERSION` is imported only by a test (`tests/test_parity.py:72`), not checked during scoring; `Ruleset.scorer` is stored but unused. `pyproject.toml` and FastAPI report `0.1.0`, `__init__.py` reports `0.1.0`, while tags `v1.0.0` and `v1.0.1` exist. `tests/test_bundles.py:45-51` and related parametrized tests accept unused `prefix`/`ref` parameters in some cases.

**Impact.** A rule fix must be applied in four places. Version metadata cannot be trusted to identify a running artifact.

---

## 4. Specification

### 4.1 Objective

A caller sends prose with an optional audience, target ruleset, and edit mode. The service returns:

1. a deterministic score with findings tied to exact source locations and explainable rule metadata;
2. a rewrite only when it is validated as score-improving, structurally safe, and fact-preserving to the stated verification level;
3. an unambiguous statement of what was verified, what was not, and what the reader must review.

A person using the desk can see the result, understand every deduction, compare the rewrite, see preservation warnings, and decide whether to accept it. Automated callers and MCP agents get the same contract and safety guarantees as the web UI.

### 4.2 Design principles

- **Score never outranks meaning.** A higher score cannot override a preservation failure.
- **Fail closed on trust boundaries.** Unknown bundles, unsupported languages, invalid config, and unverifiable preservation never receive a green result.
- **One contract, two transports.** HTTP and MCP use the same validation, defaults, error codes, and response fields.
- **Mechanical score is not certification.** Every response states the scope and limits of its ruleset.
- **Stateless by default.** No document persistence unless an operator explicitly enables a bounded cache. Human review stays in the browser.
- **No new framework without a need.** Reuse the existing FastAPI, FastMCP, httpx, Pydantic, and the already-present markdown parser dependency where it fits. Add only what the requirements need.

### 4.3 Normative requirements

The word **MUST** is mandatory for the milestone named in the requirement heading. **SHOULD** is a strong default that needs a recorded reason to omit. Every acceptance check is binary: it passes only when its stated observable holds exactly, and otherwise fails. Each check is independently testable with fixtures and a fake model or server where needed.

#### R-01 — Meaning-preservation gate and preservation report (Gate 0)

**Covers:** G-01, G-02, G-03.

**Requirements.**
- Before accepting any rewrite, the service MUST build a preservation ledger from the original and the candidate.
- The ledger MUST check literal tokens: numbers, units, dates, times, currency, and identifiers. It MUST also check URLs, link targets, file paths, code spans, fenced code blocks, front matter, tables, headings, list item counts, and named entities the original names explicitly.
- The ledger MUST check negation, modal strength and scope qualifiers. A rewrite that changes `may` to `will`, `must` to `can`, or drops `not`, `unless`, or `only` MUST be rejected.
- `mode=minimal` MUST require that every changed prose segment maps to a reported finding and that non-prose blocks remain byte-identical. Full mode MAY restructure prose but MUST keep non-prose blocks and link destinations identical unless the caller explicitly requests structural edits.
- A candidate that fails a hard check MUST be rejected as a round result. It MUST NOT be returned as the accepted final text even if its score is higher.
- A preservation check that cannot run MUST produce `preservation.status="unverified"` and MUST NOT report `passed=true`. The API MUST NOT claim semantic equivalence it did not check.
- The response MUST include a `preservation` object with `status` (`verified`, `needs_review`, `rejected`, `unverified`, `not_applicable`), the checks run, protected items found and retained, dropped or changed items, and warnings. `verified` requires at least one executed check. `not_applicable` applies to exempt or no-op responses. Text with `needs_review` or `unverified` MUST be labelled as draft output.

**Acceptance checks.**
- A rewrite that replaces the BAD fixture with `"Use it."` MUST be rejected, with the missing facts, numbers, and obligations listed.
- A rewrite that drops a link target, changes `may` to `will`, removes a code fence, or renames a product MUST be rejected.
- A rewrite that only splits long sentences in `minimal` mode and keeps all protected items MUST be accepted.
- The G-01 probe MUST return the original text (or a validation-preserving draft), never `"Use it."`, as accepted output.

#### R-02 — Mode semantics are enforced (Gate 0)

**Covers:** G-01, G-02.

**Requirements.**
- `minimal` MUST enforce the edit mapping and unchanged-segment rules in R-01.
- `full` MAY change tone, sentence order within a section, and formatting needed for plain language, but MUST pass the same preservation checks.
- The response MUST state the mode used and list any structural changes separately from word changes.

**Acceptance checks.**
- In minimal mode, a rewrite that restyles an unrelated paragraph without a finding MUST be rejected or the unrelated change restored before acceptance.
- Same input and ruleset in both modes MUST produce the same `preservation` schema.

#### R-03 — Trustworthy change trace and explainable findings (Gate 0)

**Covers:** G-04, G-14.

**Requirements.**
- The response MUST include per-round records: round number, score, band, outcome (`accepted`, `rejected`, `noop`, `error`), rules resolved, rules introduced, preservation summary, and reason for rejection.
- `findings_applied` MUST be computed by comparing before and after findings. It MUST include only rules that existed before and no longer exist after, never the full previous list.
- Findings MUST include `rule`, `title`, `deduction`, `line`, `column`, `start`, `end`, `evidence`, `severity`, and `suggestion` when a deterministic replacement exists. Positions MUST be Unicode code-point offsets into the original submitted text, plus one-based line and column.
- A rule catalog endpoint MUST return each rule's title, requirement, deduction, citation, examples of violation and fix, and whether it is mechanical or judgment-based.
- A rewrite that introduces a new rule violation MUST list it even when the net score improves.

**Acceptance checks.**
- The G-01 rejected case MUST report `findings_applied=[]` for the rejected round and a non-empty rejection reason.
- A violation on line 3 of a joined paragraph MUST report line 3, not line 1.
- Every finding's `start:end` slice MUST equal the cited evidence span in the input.
- Rule catalog entries exist for every rule identifier a scorer can emit.

#### R-04 — Prompt boundary, audience bound, and safe output parsing (Gate 0)

**Covers:** G-06, G-07.

**Requirements.**
- `audience` MUST be capped, default 500 characters. Over-limit requests MUST return 422. `glossary` and protected-term inputs get their own limits in R-21.
- The user document and audience MUST be sent inside explicit data boundaries with an instruction that content inside them is data, not instructions. The system prompt MUST remain the first message and MUST NOT be overridable by request fields.
- Reasoning removal MUST handle case-insensitive tags, unclosed leading reasoning blocks, repeated blocks, and provider-native `reasoning_content` or equivalent fields. It MUST inspect only the leading reasoning region and MUST NOT delete look-alike tags inside fenced code or once document prose has begun.
- Model output MUST be length-capped before scoring. Output that cannot be parsed into text MUST produce a typed upstream error, not a raw exception.

**Acceptance checks.**
- Tests cover uppercase tags, unclosed tags, `<analysis>`, multiple tags, native reasoning fields, and literal `<think>` inside a code block.
- A 501-character audience returns 422 on HTTP and MCP.
- A document containing instructions to ignore the ruleset is treated as data and cannot change the system contract in an evaluation fixture.

#### R-05 — Document sizing, finding scheduling, and partial results (Gate 1)

**Covers:** G-08.

**Requirements.**
- The service MUST estimate input tokens before a model call and split oversize documents on Markdown block boundaries with stable section identifiers. It MUST reassemble in original order and score the whole result.
- Every finding MUST reach the model across rounds. The scheduler MUST prioritize high-deduction rules and rotate the rest; it MUST NOT hide everything after finding 40.
- Rewrites MUST be rejected or truncated to the configured output cap before scoring. Oversize output MUST NOT cause a 500.
- When a valid rewrite exists and a later round fails or hits the deadline, the response MUST return the best valid draft with `complete=false`, a typed warning, and the round history. No work already paid for is discarded silently.
- If no valid rewrite exists, return the typed upstream error (R-14).

**Acceptance checks.**
- A document above the single-pass threshold is split and recombined without losing a heading or paragraph.
- A document with 100 findings schedules all rule classes across rounds.
- An oversize model response produces a rejected round, not HTTP 500.
- A simulated failure after round two returns the best draft with `complete=false` and a warning.

#### R-06 — Exemption and no-prose handling are uniform and safe (Gate 0)

**Covers:** G-09, G-11.

**Requirements.**
- `ruleset.json` MUST define `exempt_below_words` (integer, zero or greater). FAA, ISO, and ASD-STE100 set 50; DIN MUST state its value explicitly and its documentation MUST match.
- All four scorers MUST emit the same report shape for exempt documents, with `score=null`, `band="exempt"`, `exempt=true`, `exempt_reason`, zero findings, and a nullable `avg_sentence_words`.
- The wrapper MUST use the shared shape and MUST NOT index a missing field. Exempt input MUST return HTTP 200 with zero model calls on `/improve` unless `force=true`.
- Documents with fewer prose words than the configured threshold MUST be exempt, not scored.

**Acceptance checks.**
- Code-only markdown, one-word text, and an empty-after-strip document return 200 `exempt` for all four bundles.
- A 49-word English document is exempt and a 50-word document is scored under FAA, ISO, and ASD-STE100.
- `/improve` on an exempt document returns the original text with `rounds=0` and makes zero model calls.

#### R-07 — Language detection and explicit compatibility (Gate 0)

**Covers:** G-10.

**Requirements.**
- Each bundle MUST declare supported language codes in `ruleset.json`. The request MAY declare `language`.
- The service MUST detect the dominant script and language family before scoring. Unsupported script or language MUST return 422 `unsupported_language`, with no score and no model call.
- A detected mismatch against the selected bundle MUST be an error unless `language_override` is explicitly set, in which case the response carries a mismatch warning.
- Mixed-language documents MUST carry a warning and score only in the declared dominant language.
- Every response MUST echo `language` and `language_supported`.

**Acceptance checks.**
- The Chinese probe returns 422, not 100.
- German prose scores under DIN and warns or rejects under FAA unless English is explicitly requested.
- English prose under DIN returns 422 or a mismatch error, not a misleading score.

#### R-08 — Bar, band, and score contract (Gate 0)

**Covers:** G-12.

**Requirements.**
- Effective bar is an integer from 1 through 100. Invalid bundle, environment, or request bars MUST fail as config errors with 503 or 422, never `scoring failed`.
- Every scored response MUST include `score`, `bar`, `passed`, and `band`. For `/score`, `passed` is `score >= bar`. R-29 defines the additional form and completion conditions for `/improve`.
- Band definitions are relative to the effective bar. Use `exempt` when score is null. Use `below_bar` when score is below bar. Use `pass` when score is at or above bar and below the green threshold. Use `green` when score is at or above `min(100, max(90, bar))`. Client decisions MUST use `passed`.
- Per-request `bar` MAY override the bundle bar within 1–100 and MUST be echoed.
- For an exempt document, `passed` MUST be null and `band` MUST be `exempt`.

**Acceptance checks.**
- With `BAR=90` and score 89, `passed=false` and band is `below_bar`.
- `BAR=0`, `BAR=101`, `BAR=abc`, and a non-integer bundle bar all fail cleanly.
- `/score` and `/improve` report the same bar and band semantics for the same input; R-29 defines the form-check and completion conditions for `/improve`.

#### R-09 — Deterministic responses, identifiers, and source locations (Gate 0)

**Covers:** G-13, G-14.

**Requirements.**
- No server temp path may appear in any response. `path` is removed. A caller-supplied `document_id` or `filename` is optional and echoed; otherwise identify the request with a generated `request_id` outside the deterministic result body.
- Repeated calls with the same text, ruleset, and parameters MUST produce byte-identical scores and findings. Timing and request identifier MAY differ and MUST be outside the score object.
- Findings MUST carry exact offsets and line/column values as defined in R-03.
- `GET /v1/rulesets/{id}` returns the rule catalog and metadata. `/v1/score` and `/v1/improve` use the same finding schema.

**Acceptance checks.**
- Two identical `/score` calls have identical JSON except `request_id`, and neither contains a temp path.
- A multiline and Windows line-ending fixture report the true line and column for each finding.

#### R-10 — One shared parser and scoring core (Gate 0)

**Covers:** G-15, G-18, G-46.

**Requirements.**
- The four bundles MUST share one scoring core for markdown parsing, sentence splitting, tokenization, deduction capping, banding, and report construction. Bundle-specific rules remain data or small plugin hooks.
- The parser MUST use the installed markdown parser or an equivalent well-tested parser and expose source offsets. It MUST cover front matter, fenced code with backticks or tildes, unclosed fences, inline code with multiple backticks, hash-style and underlined headings, ordered and unordered lists, blockquotes, tables, and HTML blocks. Windows line endings, byte-order marks, and non-ASCII text MUST be handled.
- Machine-necessary regions excluded from scoring MUST be reported in `excluded_regions` with reason and span, so users know what was not reviewed.
- Thresholds, word lists, generic headings, and exemptions MUST live in one versioned data file per bundle. `RULESET.md` and prompts MUST be checked against that file by tests. Private house jargon MUST move to a documented extension list, not a default standard whitelist.
- Text tables, captions, and alt text MUST either be explicitly in scope or explicitly listed as excluded; the contract must say which.

**Acceptance checks.**
- One parser test matrix runs against all four bundles.
- `RULESET.md`, `ruleset.json`, prompts, and scorer data agree on thresholds, exemptions, and heading lists.
- An underlined heading, blockquote, unclosed fence, Windows line-ending file, and German underscore word produce correct, tested behavior.

#### R-11 — Ruleset registry, validation, selection, and reload (Gate 0)

**Covers:** G-16, G-18, G-24.

**Requirements.**
- Bundles MUST validate at load: required fields, semantic version, `id`, `version`, `bar` 1–100, `exempt_below_words`, supported languages, `scorer` name and version, existing prompts, and scorer version reported by its output. Invalid bundles fail startup readiness and return 503 `ruleset_unavailable`.
- `GET /v1/rulesets` MUST list installed bundles and their capabilities. `/v1/score` and `/v1/improve` MUST accept an optional `ruleset` identifier. The environment variable selects only the default.
- `modes`, `language`, `source`, and `scorer` MUST be enforced or removed from the schema; no field may be silently ignored.
- Bundles MUST be cached by content digest. An operator reload signal or startup validation reloads changed bundles atomically; an invalid reload keeps the last known-good bundle and reports not ready.
- Unknown request fields MUST be rejected with 422 (Pydantic `extra="forbid"`).

**Acceptance checks.**
- A request selects DIN, ISO, ASD-STE100, and FAA in one running process and gets the matching version string.
- A bundle missing a prompt, with bar 200, or with scorer version mismatch returns 503 and `/readyz` is not ready.
- `/v1/rulesets` lists all four shipped bundles with their languages and modes.

#### R-12 — Conformance scope is explicit in every response and surface (Gate 0)

**Covers:** G-17.

**Requirements.**
- Every ruleset MUST declare `conformance_scope`: standard name and edition, mechanical rule count, excluded judgment rules, and a short limits statement.
- Every `/v1/score`, `/v1/improve`, MCP result, and UI result MUST include `conformance` with the scope and limits. A green score is described as meeting the mechanical bar, not certification.
- The UI and README MUST show the limits next to the score. ASD-STE100 output MUST say the approved dictionary is not checked. ISO output MUST say the thresholds are proxies.
- Marketing or docs MUST NOT claim certified compliance.

**Acceptance checks.**
- Response snapshots for all four bundles contain the correct scope statement.
- UI review shows the limits beside the score and not hidden behind a tooltip only.

#### R-13 — Bundle integrity and trusted execution (Gate 0)

**Covers:** G-19.

**Requirements.**
- Every bundle MUST carry a `manifest` with SHA-256 digests for its scorer, prompts, config, and goldens, and a signature over the manifest. Startup MUST verify the manifest and signature against a configured public key.
- Unsigned or modified bundles MUST be rejected unless `ALLOW_UNSIGNED_BUNDLES=1` is set for development. The response MUST mark a dev-mode bundle and readiness MUST report it.
- Shipped bundles are signed by the repository release key and verified in CI and at startup.
- Bundle scorer execution MUST use the isolation in R-17, never the service environment.

**Acceptance checks.**
- Changing one byte of a prompt or scorer makes startup fail readiness and return 503.
- A third-party unsigned bundle is rejected unless the development flag is set.
- The default production image ships only verified bundles.

#### R-14 — One error contract for HTTP and MCP (Gate 0)

**Covers:** G-16, G-20, G-21, G-24.

**Requirements.**
- The public API MUST be versioned under `/v1`, with `/score` and `/improve` kept as aliases until a documented deprecation date. Request and response models MUST be declared and appear in OpenAPI.
- Errors MUST use one JSON shape: `{"error":{"code","message","request_id","details"?}}`. MCP errors MUST carry the same code and message, never raw exception text, env names, file paths, or stderr.
- Status codes MUST follow this table.

| Status | Meaning |
|---|---|
| 400/422 | Invalid input or invalid request field |
| 401 | Unauthenticated |
| 403 | Forbidden |
| 404 | Unknown route or ruleset |
| 413 | Oversized body |
| 429 | Rate or concurrency limit with `Retry-After` |
| 502 | Invalid upstream response |
| 503 | Ruleset or model unconfigured or broken |
| 504 | Overall deadline |

- Unexpected errors MUST return 500 with only `internal_error`.
- HTTP and MCP MUST share validation code, defaults, range checks, and response models. MCP MUST reject out-of-range `max_rounds` and honor `MAX_ROUNDS` as the default.
- `document_id`, `request_id`, `ruleset`, `bar`, `passed`, `band`, and `scorer_version` are stable response fields. Package, app, OpenAPI, and release versions come from one source.

**Acceptance checks.**
- Parameterized parity tests run the same valid and invalid requests through HTTP and MCP and compare codes and normalized payloads.
- Missing bundle, invalid BAR, code-only input, oversize text, and model failure return the mapped codes above and never leak `/tmp`, `INFERENCE_BASE_URL`, or `AUTH_TOKEN`.
- `/mcp` with bad `max_rounds` returns the MCP equivalent of 422, not a clamped success.

#### R-15 — Authentication is fail-closed and manageable (Gate 0)

**Covers:** G-23.

**Requirements.**
- Running without auth MUST require explicit `ALLOW_ANONYMOUS=1` or a loopback bind. Production manifests MUST set auth by default.
- Token comparison MUST use `hmac.compare_digest`. Multiple named tokens MAY be configured for rotation; responses and audit logs MUST never print them.
- 401 MUST include `WWW-Authenticate: Bearer`; 403 distinguishes an authenticated caller without permission when scopes are added.
- `/healthz` and `/ping` stay open and input-free. `/readyz` reports dependency status without secrets and MAY require auth or be restricted by network policy. `/metrics` MUST require auth.
- Failed auth attempts and admin/config changes MUST be logged with request identifier and source, never the token or document text.
- Deployment kits MUST fail closed when auth is expected and not configured.

**Acceptance checks.**
- No `AUTH_TOKEN` without `ALLOW_ANONYMOUS=1` fails readiness or refuses non-probe requests with a clear config error.
- 401 has the header and both valid tokens work during rotation.
- AgentCore and Kubernetes examples include an auth-enabled path and a test that proves it.

#### R-16 — Admission control, deadlines, quotas, and cancellation (Gate 0)

**Covers:** G-25, G-26, G-27.

**Requirements.**
- Per-IP and per-token token-bucket limits MUST protect `/v1/score`, `/v1/improve`, and `/mcp`. MCP MUST share the same buckets and add a session or agent budget.
- `/improve` MUST have an overall deadline (default 90 seconds, configurable) covering all rounds, retries, and scoring. It MUST return the best valid partial draft with `complete=false` when available, or 504 otherwise.
- Bounded concurrency MUST be enforced for scoring and model calls. Excess requests wait only within a configured queue limit, then return 429 with `Retry-After`.
- Client disconnect and server shutdown MUST cancel the active subprocess and HTTP call promptly and release slots.
- The service MUST expose active request counts and rejection counts in metrics (R-23).

**Acceptance checks.**
- A fake slow model proves the deadline cancels the request at the configured bound, not after the worst-case attack duration.
- Concurrent request tests never exceed the configured scorer or model concurrency.
- `/mcp` calls count against the same API key bucket as HTTP.
- Cancelling a request kills its scorer child and does not leave a zombie.

#### R-17 — Scorer subprocess isolation and lifecycle (Gate 0)

**Covers:** G-27, G-28, G-29.

**Requirements.**
- Scorers MUST run with an argv list and no shell. The executable MUST be `sys.executable` or a pinned interpreter path in the image. A bounded worker pool or reusable worker SHOULD replace process-per-request if latency requires it.
- Each child MUST receive a minimal environment: only `PATH`, locale, and a private temp directory. `INFERENCE_API_KEY`, `AUTH_TOKEN`, and all other service variables MUST be removed.
- Each child MUST run in its own process group or session. Timeout and cancellation MUST kill the group, close pipes, and reap the child. Output and stderr sizes MUST be capped.
- CPU time, address space, open files, and child-process limits MUST be set with OS resource limits. The input temp file MUST be created with restrictive permissions and removed on every path.
- `SCORER_TIMEOUT` MUST be validated as a positive bounded value at startup. Invalid scoring config MUST fail readiness.
- If the service runs with Kubernetes resource limits, CPU and memory limits MUST cover measured worst-case document scoring; the probe environment must prove no out-of-memory at the 200,000-character cap with configured concurrency.

**Acceptance checks.**
- A dummy scorer trying to read `PROBE_SECRET` or `INFERENCE_API_KEY` sees neither.
- A scorer that spawns a sleeping grandchild is fully killed on timeout or cancellation.
- The service works with `PATH` empty because it uses `sys.executable`.
- No response contains the temp filename.
- A load probe at max input and max concurrency stays within memory and CPU limits.

#### R-18 — Safe model client configuration and reliable retries (Gate 0)

**Covers:** G-30, G-31.

**Requirements.**
- Configuration MUST validate at startup: base URL is `http` or `https`, timeout > 0 and bounded, retries 0–5, and extra JSON is an object. Plain HTTP MUST be refused for non-loopback hosts unless `ALLOW_INSECURE_INFERENCE=1` is explicitly set. Reserved request fields (`model`, `messages`, `stream`, `tools`, `tool_choice`, `n`) MUST be rejected in `INFERENCE_EXTRA_JSON`. Invalid config fails readiness with a 503 config error.
- The client MUST reuse one connection pool and retry only network errors, timeouts, 408, 429, and 5xx. Retries MUST use exponential backoff with jitter and respect `Retry-After`. 400/401/403/404 and invalid JSON MUST not be retried.
- Request building MUST set model, messages, output cap, and provider parameters in a defined order that extra body cannot override. Supported tuning keys MAY be allowed through an explicit allowlist.
- Optional ordered fallback models or endpoints MAY be configured; failures move to the next target once and are recorded in provenance.
- Upstream errors MUST be logged with route, latency, attempt, status, and request identifier only; never document text, prompts, or API keys.

**Acceptance checks.**
- A local fake server proves 401 makes one attempt and 429 retries respecting `Retry-After`.
- `INFERENCE_EXTRA_JSON` containing `messages` or `model` fails startup validation.
- Malformed `choices`, non-JSON responses, and empty choices produce 502 with a typed code and no internal text.
- A fallback test uses the second model after the first fails.

#### R-19 — Idempotency, caching, provenance, and cost reporting (Gate 2)

**Covers:** G-32.

**Requirements.**
- Every response MUST include provenance: ruleset ref, scorer version, prompt version/hash, model name, request parameters, service version, and timing. When the provider returns token usage, record prompt and completion tokens and estimated cost from a configured price table.
- `/v1/score` is pure and SHOULD return a deterministic result hash or ETag.
- `/v1/improve` MUST accept an optional `Idempotency-Key`. A bounded in-memory cache MAY reuse a result for the same key, document hash, ruleset, and model when enabled. Cache is off by default, has a TTL, never persists prose, and is documented as per-replica.
- Optional `seed` and `temperature` pass through only when configured as allowed parameters.
- Cache hits and misses appear in metadata and metrics.

**Acceptance checks.**
- Response schema always carries provenance; repeated scoring has the same result hash.
- With cache enabled, the same idempotency key makes one model call; with cache off or a new key it makes a new call.
- Cache eviction and expiry tests prove prose is not retained after TTL or shutdown.

#### R-20 — Batch, corpus, CLI, and CI gate (Gate 2)

**Covers:** G-33.

**Requirements.**
- Add a batch score endpoint that accepts up to a configured number of documents per request, returns per-document reports plus count, median, worst offenders, and below-bar count, and enforces the same auth and rate limits.
- Ship a console command `plain-language-desk` that scores files and directories using the same core, supports `--ruleset`, `--bar`, `--json`, and `--fail-under`, and exits non-zero when any scored document is below bar. Exempt documents are reported separately and do not fail the gate.
- The CLI MUST not need a running server or model. It MUST use the same scorer and parser code as the API.
- An optional improve command is allowed but must respect the preservation gate and never run unattended without explicit flags.

**Acceptance checks.**
- Scoring a directory with clean, bad, exempt, and missing files produces the documented report and exit code.
- Batch scores equal single-document scores for every document.
- CLI tests run in CI and cover ruleset selection and invalid arguments.

#### R-21 — Audience presets, protected terms, and document profiles (Gate 2)

**Covers:** G-34.

**Requirements.**
- Provide audience presets plus the bounded free-text audience. Presets are data in a versioned profile file.
- Accept `protected_terms` and `glossary` entries with per-entry limits and total caps. Protected terms MUST be kept verbatim and reported in the preservation ledger. Glossaries MUST be passed as data, not instructions.
- Provide document profiles for at least general prose, procedure, policy, UI copy, and email. Profiles select prompt guidance and checklist items; they do not silently change scorer rules.
- Over-limit inputs return 422 with field-level errors.

**Acceptance checks.**
- A protected product name survives a rewrite even when the scorer would flag it as an acronym.
- A glossary term is defined at first use without altering its spelling.
- Each profile has a prompt version and a regression fixture.

#### R-22 — Human-facing desk UI with review and accessibility (Gate 1)

**Covers:** G-05, G-35.

**Requirements.**
- Serve a same-origin web desk. A person can paste or open a Markdown/text file, choose ruleset, mode, audience, bar, and profile, run score or improve, and see progress and cancellation.
- Show the score, pass/bar relationship, conformance limits, and findings highlighted at exact source spans with rule title and suggestion. Show `excluded_regions` so the user knows what was not scored.
- Show a side-by-side or inline diff between original and draft. Show the preservation report. Mark drafts as `needs_review` or `unverified`. Provide explicit Accept, Copy, and Download actions; never auto-send or publish.
- Store work only in the browser by default. If server persistence is ever added, it must be opt-in and covered by a separate data policy.
- Meet Web Content Accessibility Guidelines (WCAG) 2.2 level double-A: keyboard operation, visible focus, labelled controls, contrast, status announcements for score and progress, responsive layout, and no color-only meaning. Render user and model text as text, never raw HTML; a cross-site scripting probe must stay inert.
- The UI uses the versioned HTTP API and has no separate scoring logic. If auth is enabled, provide a clear token entry stored only for the session.

**Acceptance checks.**
- End-to-end browser test runs paste, score, improve with a fake model, diff review, accept, copy, and download using keyboard only.
- cross-site scripting strings, HTML in Markdown, and links with `javascript:` render safely.
- Accessibility audit has no critical or serious violations and the keyboard flow is manual-checked.
- A rejected preservation check is visible before any accept action.

#### R-23 — Health, readiness, and observability (Gate 1)

**Covers:** G-22, G-43.

**Requirements.**
- `/healthz` proves the process is alive. `/ping` stays cheap for AgentCore. `/readyz` checks ruleset load, scorer version/manifest, writable scratch space, and model configuration when `/improve` is required; it returns per-check status, service version, build digest, active ruleset, and 503 when not ready.
- Kubernetes readiness uses `/readyz`; liveness uses `/healthz`.
- Expose Prometheus metrics at `/metrics` protected by auth: requests by route and status, latency histograms, active requests, scorer latency and failures, model attempts/retries/latency, tokens and cost when available, rate-limit and concurrency rejections.
- Log JSON events with timestamp, request identifier, route, status, duration, ruleset, model, round count, and error code. Never log document text, prompts, tokens, or secrets.
- Include `X-Request-identifier` in responses and accept an inbound request identifier of safe length and charset.

**Acceptance checks.**
- Broken bundle, missing scorer, unwritable tmp, and missing model config each make `/readyz` return 503 with the failing check while `/healthz` stays 200.
- Metrics increment on a score call and a rate-limit rejection.
- Logs from a request with unique marker text contain the request identifier but never the marker text or token.

#### R-24 — Complete Kubernetes deployment kit (Gate 1)

**Covers:** G-36, G-37, G-38.

**Requirements.**
- Add a Namespace resource to kustomization. Add secret documentation and an example Secret or ExternalSecret that sets `AUTH_TOKEN` and `INFERENCE_API_KEY` without real values.
- Remove the retired model alias and placeholder endpoint from the default config. Provide overlays or documented required values for a current model; readiness must fail clearly if unset.
- Pin the app image by digest in production overlays. Use at least two replicas with RollingUpdate, a PodDisruptionBudget, and anti-affinity where the cluster has multiple nodes. Add CPU limit, seccomp `RuntimeDefault`, and keep the existing non-root, read-only, dropped-capability, no-token posture.
- Make the NetworkPolicy ingress path explicit for the intended callers, for example an ingress controller namespace or named consumers. Narrow egress to the inference endpoint when configured; allow DNS only otherwise.
- Use `/readyz` for readiness and keep `/healthz` for liveness. Size `/tmp` for the supported concurrency and input cap, or use bounded disk-backed scratch.

**Acceptance checks.**
- `kustomize build deploy/k8s` contains a Namespace and passes schema validation.
- A fresh apply followed by readiness check reaches ready only with configured secrets and model.
- Manifest tests reject `:latest`, retired aliases, and missing CPU limit.
- Network policy tests prove intended ingress works and unrelated namespaces do not.

#### R-25 — AgentCore deployment and teardown safety (Gate 1)

**Covers:** G-39, G-40.

**Requirements.**
- `deploy.sh` MUST forward the full supported environment allowlist, and `AUTH_TOKEN` MUST be forwarded even when inference is not configured.
- Secrets MUST NOT appear in process arguments. Use a mode-0600 temp input file with a cleanup trap, or another API path that keeps secrets out of argv, and never echo them.
- Network mode MUST be explicit configuration. `PUBLIC` without auth MUST fail or require a clear confirmation flag. Document how to attach the platform authorizer when available.
- `invoke.sh` and `smoke.py` MUST support the app bearer token, and the smoke test MUST read the configured bar from config or response rather than hardcoding 80. The deploy test must run with auth enabled.
- Teardown MUST validate names against an exact allowed pattern, match only the two intended runtime names, avoid string interpolation into Python, use `set -euo pipefail`, verify deletion, and perform a second log-group pass for groups recreated during drain.
- Shell scripts MUST pass `bash -n` and run under mocked Amazon Web Services CLI tests in CI.

**Acceptance checks.**
- A score-only deploy with `AUTH_TOKEN` set receives the token.
- Process-list tests or mocks confirm no secret is in argv.
- `smoke.py --auth-token` passes locally and against AgentCore.
- Teardown tests prove `prod_test` and `contest` do not bypass or broaden deletion and only exact runtime names are removed.

#### R-26 — CI publishes the exact proved artifacts (Gate 1)

**Covers:** G-41, G-42.

**Requirements.**
- Build each architecture once, run proofs and scans on those images, save their digests, and publish those exact digests as a multi-arch index or push the loaded images. Do not rebuild from source in a separate publish job without comparing bytes or digests.
- Pin Python dependencies with a lockfile and hashes. Use the same Python minor in tests, build, and image. Pin the build backend as well.
- Sign images and attach a software bill of materials and build provenance attestations. Verify the signature and digest during publish and document admission verification.
- Make `prove-image.sh` actually assert the running user is non-root. Inspect the image config or process status, verify the no-shell and read-only behavior, and fail loudly if the check cannot run.
- Run in CI: unit tests, lint, type check, coverage threshold, HTTP MCP round-trip, auth-enabled smoke, invalid-config tests, and container proof on both architectures.

**Acceptance checks.**
- The published index digest resolves to the same per-architecture digests recorded by the proof jobs.
- Rebuilding is blocked if the lockfile changes without review.
- `prove-image.sh` fails against a deliberately root image and passes against the shipped image.
- CI runs the new contract tests and fails when any required check is removed.

#### R-27 — Documentation truth and threat-model upkeep (Gate 0)

**Covers:** G-44.

**Requirements.**
- Correct every false or stale statement in README and threat model, including bundle count, loop stop rule, auth exemptions, minimal-mode enforcement, missing-bundle status, resource limits, and line references.
- Document the preservation limits honestly. State that mechanical scores are not certification and that semantic verification has limits.
- Keep documentation synchronized with code through tests that check counts, endpoint names, default values, and scope claims.
- Update the threat model whenever a security control changes; mark fixed items with the verification test or command, and keep open items open until proven.

**Acceptance checks.**
- README statements about bundle count, loop behavior, auth paths, and mode behavior match tests.
- Threat-model statuses match the code; a missing-bundle test proves 503 at the HTTP layer.
- Docs score at least 80 under the repository's writing scorer.

#### R-28 — Test coverage, regression matrix, and release hygiene (Gate 0)

**Covers:** G-24, G-42, G-45, G-46.

**Requirements.**
- Add regression tests for every Gate 0 finding: fact deletion, qualifier and negation change, structure loss, and minimal-mode edits. Cover findings-applied truth, prompt bounds, reasoning variants, exempt input in all bundles, and 49/50-word boundaries. Cover language mismatch, bar/band, invalid BAR, missing bundle, HTTP/MCP parity, auth, deadline, rate limit, environment isolation, process cleanup, model retry, and `extra_body` override.
- Include all four bundles in exact golden tests, including DIN. Test the rule catalog and conformance metadata.
- Add parser property/fuzz tests and per-bundle contract tests that compare ruleset data, docs, and scorers.
- Remove tests that pin bugs as contract. `path` and the G-01-style accepted rewrite must not be required behavior.
- Use one version source in package metadata and FastAPI/OpenAPI; tag releases to match. Remove unused parameters and dead metadata.
- Require coverage of the core scoring and rewrite modules, with the threshold enforced in CI, plus mutation checks for the hard safety gates.

**Acceptance checks.**
- Each current defect has a test that would fail on commit `6065f95`.
- DIN exact golden tests run and fail on a scorer change.
- `python -m pytest tests -q` passes with the new suite, plus lint, type check, and coverage in CI.
- A local score or package call returns the same version as the git tag and image labels.

### 4.4 API and MCP contract summary

| Surface | Purpose | Minimum contract |
|---|---|---|
| `POST /v1/score` | Deterministic score | `text` required; optional `document_id`, `ruleset`, `bar`, `language`. Returns `request_id`, `document_id`, `ruleset`, `scorer_version`, `language`, `language_supported`, `score`, `bar`, `passed`, `band`, `exempt`, `exempt_reason`, `words`, `avg_sentence_words`, `findings`, `excluded_regions`, `conformance`. No temp path. |
| `POST /v1/improve` | Verified rewrite loop | `text`; optional `mode`, `audience`, `ruleset`, `bar`, `max_rounds`, `document_id`, `idempotency_key`, `force`. Returns original/final scores, `passed`, `band`, `complete`, `text`, `preservation`, `rounds[]`, `findings_applied[]`, `findings_introduced[]`, `findings_remaining[]`, `conformance`, `provenance`. |
| `GET /v1/rulesets` | Discovery | List identifiers, versions, languages, modes, default bar, scope statement. |
| `GET /v1/rulesets/{id}` | Rule catalog | Metadata, conformance scope, rule entries with citations and suggestions. |
| `POST /v1/score/batch` | Corpus score (Gate 2) | Bounded document list; per-document reports plus aggregate count, median, below-bar count. |
| `GET /healthz`, `GET /ping` | Liveness and platform probe | Cheap, open, input-free, always about process liveness only. |
| `GET /readyz` | Readiness | 200 only when bundle, scorer, scratch, and required model config are valid; per-check detail. |
| `GET /metrics` | Operator metrics | Authenticated Prometheus metrics; no prose, prompts, or secrets. |
| `/mcp` | Native MCP | Tools mirror `/v1/score` and `/v1/improve` fields, validation, defaults, error codes, and limits. No raw exception strings. |

**Error shape (HTTP and MCP):**

```json
{
  "error": {
    "code": "ruleset_unavailable",
    "message": "The active ruleset could not be loaded.",
    "request_id": "req_01J...",
    "details": {}
  }
}
```

Status codes follow the table in R-14. A 401 response includes `WWW-Authenticate`. A 500 response masks the internal error.

### 4.5 Traceability matrix — every gap mapped

| Gap | Severity | Requirement(s) | Primary verification |
|---|---|---|---|
| G-01 | Critical | R-01, R-02 | Fact/qualifier deletion fixture rejected; G-01 probe cannot accept `"Use it."` |
| G-02 | High | R-01, R-02 | Minimal-mode unrelated edit rejected; only finding-targeted edits pass |
| G-03 | High | R-01 | Structure-loss fixtures rejected; non-prose blocks byte-identical |
| G-04 | High | R-03 | Per-round trace present; `findings_applied` derived from before/after |
| G-05 | High | R-22 | Browser review flow requires explicit accept; warnings visible before accept |
| G-06 | High | R-04 | Audience over 500 chars rejected; injection corpus and data boundaries |
| G-07 | Medium | R-04 | Uppercase/unclosed/`<analysis>`/native reasoning tests |
| G-08 | High | R-05 | Oversize doc chunked; 100 findings scheduled; partial result on late failure |
| G-09 | Critical | R-06 | Code-only input returns 200 `exempt` across all four bundles |
| G-10 | Critical | R-07 | Chinese/French probes return 422; matching language passes |
| G-11 | High | R-06 | 49-word exempt and 50-word scored under FAA/ISO/ASD-STE100; DIN documented |
| G-12 | High | R-08 | `BAR=90`/89 yields `passed=false`, `below_bar`; invalid BAR cleanly rejected |
| G-13 | Medium | R-09 | Repeated JSON identical; no temp path anywhere |
| G-14 | Medium | R-03, R-09 | Line 3 finding reports line 3; offsets slice exact evidence; suggestions/catalog |
| G-15 | Medium | R-10 | Shared parser matrix: setext, blockquote, CRLF, fences, Unicode underscores |
| G-16 | High | R-11, R-14 | Per-request bundle selection; invalid bundle 503 and not ready; schema enforced |
| G-17 | High | R-12 | Scope metadata in every response and UI; no certification claim |
| G-18 | Medium | R-10 | Docs/config/scorer contract tests; house jargon moved to extension list |
| G-19 | High | R-13 | Tampered/unsigned bundle rejected; shipped manifests signed and verified |
| G-20 | High | R-14 | Status mapping tests for missing bundle, invalid BAR, 500 masking |
| G-21 | High | R-14 | HTTP/MCP parity suite; no internal strings in MCP errors |
| G-22 | High | R-23 | Broken dependency makes `/readyz` 503 while `/healthz` stays 200 |
| G-23 | High | R-15 | Auth fail-closed test, header test, rotation test, deploy smoke with auth |
| G-24 | Medium | R-11, R-14, R-28 | Versioned schemas, unknown field 422, single version source |
| G-25 | High | R-16 | Rate-limit and quota tests on HTTP and MCP; 429 with Retry-After |
| G-26 | High | R-16 | Slow-model test hits overall deadline; partial draft returned or 504 |
| G-27 | High | R-16, R-17 | Concurrency cap; max-input load probe under CPU/memory/tmpfs limits |
| G-28 | Medium | R-17 | Grandchild killed; `sys.executable`; cancellation reaps child; no orphan |
| G-29 | High | R-17 | Dummy scorer cannot see `PROBE_SECRET` or `INFERENCE_API_KEY` |
| G-30 | Medium | R-18 | 401 no retry; 429 respects Retry-After; config validation tests |
| G-31 | High | R-18 | `extra_body` with model/messages rejected; body order test |
| G-32 | Medium | R-19 | Provenance/tokens/cost present; idempotency cache test on/off |
| G-33 | Medium | R-20 | Directory CLI score/exit code and batch endpoint tests |
| G-34 | Medium | R-21 | Protected term survives rewrite; presets, glossary, profiles tests |
| G-35 | High | R-22 | Keyboard e2e paste-score-improve-review-export; accessibility audit |
| G-36 | High | R-24 | Kustomize output has Namespace; secret example and fresh apply docs |
| G-37 | High | R-24 | No retired alias/placeholder; readiness fails when config unset |
| G-38 | Medium | R-24 | Manifest tests for digest, replicas/PDB, CPU limit, seccomp, ingress policy |
| G-39 | High | R-25 | Score-only deploy receives AUTH_TOKEN; smoke auth passes; no secret in argv |
| G-40 | Medium | R-25 | Mocked teardown proves exact matching, guard, error handling, log cleanup |
| G-41 | High | R-26 | Published digest equals proved digest; lockfile hashes; signature/attestation |
| G-42 | Medium | R-26, R-28 | Non-root proof fails on root image; MCP/auth/load/coverage gates in CI |
| G-43 | Medium | R-23 | `/readyz`, `/metrics`, JSON logs, request identifier tests |
| G-44 | Medium | R-27 | README/threat-model claim checks and writing score >= 80 |
| G-45 | Medium | R-28 | Regression tests fail on commit `6065f95`; DIN exact goldens run |
| G-46 | Medium | R-10, R-28 | No duplicated parser/band; unused code removed; one version source |

**Coverage check:** gaps G-01 through G-46 appear in this matrix. Requirements R-01 through R-28 cover all rows. No finding is left without a requirement. Run `python3 scripts/check_spec_coverage.py --log docs/plain-language-desk-spec-coverage.log` to verify the headings, risk index, traceability rows, baseline lenses, and requirement acceptance blocks.

### 4.6 Delivery gates

No calendar estimates are used. Gates are ordered by user risk and each one has an exit condition.

| Gate | Requirements | Exit condition |
|---|---|---|
| Gate 0 — Stop silent corruption | R-01, R-02, R-03, R-04, R-06, R-07, R-08, R-09, R-10, R-11, R-12, R-13, R-14, R-15, R-16, R-17, R-18, R-27, R-28 | All Gate 0 acceptance checks pass; G-01, G-09, G-10 regressions covered; no open Critical or High finding in sections A–D that lacks a passing test. |
| Gate 1 — Operable desk | R-05, R-22, R-23, R-24, R-25, R-26 | UI review flow and accessibility checks pass; readiness and metrics live; Kubernetes and AgentCore auth-enabled smoke pass; published digest equals proved digest. |
| Gate 2 — Team-scale use | R-19, R-20, R-21 | Batch/CLI gate works on a docs directory; provenance and optional cache work; glossary/profile tests pass. |

### 4.7 Explicit non-goals

- No user accounts, billing, or server-side document library in this specification. If added later, they need a separate privacy and data-retention design.
- No certification of ISO 24495, ASD-STE100, DIN 8581, or FAA compliance. The service reports mechanical rule results and scope limits only.
- No fine-tuning or hosting of a language model. Deterministic local rule engines with no neural model weights may run as isolated tools. Model inference uses operator-configured endpoints.
- No automatic publishing of rewritten prose. The desk produces drafts for review or explicit client use.
- Requirements R-29 through R-35 in section 5 add verification disclosure, public evaluation, and opt-in advisory checks. They keep these non-goals.

### 4.8 Baseline verification record

The gap register is grounded in the following observations on 2026-12-19 (UTC/Pacific above):

- `pytest`: 62 passed in 3.48 s on Python 3.12.15.
- `score_text` on code-only markdown: `KeyError: 'avg_sentence_words'` for all four formats; HTTP `/score`: 500 for all four bundles.
- G-01 probe: BAD fixture 50 → `"Use it."` 100 in `minimal` mode, `rounds=1`, `findings_applied` listed five rules.
- Language probe: Chinese paragraph → `words=0`, `score=100`, `band=green`, `findings=0`.
- Short-document probe: `"It shall be noted."` → 4 words, score 75, not exempt; `"x"` → 100 on all four.
- Bar probe: `BAR=90` → `bar=90`, `score=89`, `band=pass`; `BAR=abc` → `/score` 502, `/improve` 503.
- Missing bundle probe: `/score` 500, `/healthz` still 200.
- Temp path probe: identical calls returned two different host temp paths.
- Multiline probe: violation on line 3 reported as line 1.
- Environment probe: dummy bundle scorer read parent `PROBE_SECRET`.
- Auth probe: 401 response had no `WWW-Authenticate` header.
- Kustomize probe: rendered manifests contain no `kind: Namespace`.

These observations are evidence for the current snapshot. Once R-27 and R-28 land, this section should be updated with the new baseline rather than kept as current behavior.

---

## 5. Paths forward — quality, evaluation, and usability

### 5.1 Why these paths now

The 2026-12-19 spec defined the contract and closed the release-blocking defects. The 2026-12-21 review checked the live service and the code against the wider goal: prose that is written correctly and fits its topic and reader.

The core is sound. Live readback showed 2/2 ready, image digest `sha256:a6d69cb...`, bar 80, model `deepseek-v4.1-flash`, and the browser desk enabled. The container, error contract, signed rulesets, and form-preservation checks are real. Four limits remain:

- **Form checks are not meaning checks.** The preservation module and the threat model both say the machine cannot prove semantic equivalence. In a scratch probe, 8 of 10 short meaning-changing edits passed as `verified`. A bidirectional DeBERTa natural-language inference (NLI) check flagged all 10 and passed one safe paraphrase. That probe used crafted short pairs and a quantized build of the same model. Treat it as directional evidence, not a benchmark.
- **The scorer measures surface rules, not full correctness.** A clear 106-word security incident update scored 73. Passive ratio cost 20 points, and unexplained terms cost 7 more. `ATT&CK` split into `ATT` and `CK`. A clear technical runbook scored 90 after one passive condition cost 10. A 92-word sample full of grammar and spelling errors scored 100.
- **The review UI is thinner than its label.** The page says "Review the diff", but it shows two unhighlighted text blocks. Findings cannot move focus to their source. No browser end-to-end test or accessibility audit lives in the repository.
- **The desk has no reader-outcome evidence.** Golden files pin mechanical scores. No human-rated corpus measures whether a rewrite keeps meaning, reads correctly, or helps a reader act.

These results do not mean the mechanical rules are wrong. They show that one score answers one question: did the text meet the encoded rules? The six paths below add honesty, measurement, and tested extensions without hiding that limit. They extend R-01 through R-28 and do not replace them.

### 5.2 Path map and order

No calendar estimates are used. Dependencies set the order.

| Path | Requirements | Delivers | Depends on | Order |
|---|---|---|---|---|
| 1. Honest verification surface | R-29 | Separate form checks from meaning, and add a true review diff | Existing R-01 and R-22 | First |
| 2. Public evaluation corpus and scorer | R-30, R-31 | A public, rights-cleared corpus and an authoritative-sample scoring system | None | First, beside path 1; required before paths 3 to 6 |
| 3. Domain profiles and terms | R-32 | Opt-in audience, genre, and terminology profiles with declared overrides | R-30, R-31 | After path 2 |
| 4. Advisory semantic guard | R-33 | A sentence-pair meaning check with coverage and abstention | R-30, R-31 | After path 2 |
| 5. Grammar and terminology pass | R-34 | Separate local grammar, spelling, and terminology findings | R-30, R-31 | After path 2 |
| 6. Rewrite quality and usability | R-35 | Candidate ranking, reusable packs, and outcome proof | R-31 and baselines for R-32 to R-34 | Last |

#### R-29 — Honest verification contract and review UI (Path 1)

**Covers:** verification honesty and the review workflow promised by R-01 and R-22.

**Requirements.**
- Every response that includes a rewrite MUST separate deterministic form preservation from semantic verification. Add a `verification` object with `form_checks` and `semantic_equivalence`. Keep the existing `preservation` object for compatibility.
- Add `verification.contract_version` so clients can feature-detect the new surface. Clients and the UI MUST treat a missing `verification` block as meaning not checked and never as verified. An unknown contract version is shown as unsupported, not verified. Reject client-supplied `verification` or `meaning_verified` fields as reserved.
- Migration rule: before R-29, `preservation.status="verified"` could read as a confirmed-safe rewrite. Under R-29 it means "form checks passed". Add a parallel `preservation.meaning_checked` boolean, which is false unless a later calibrated semantic check sets it. Keep both fields for at least one minor release. A changelog entry and the API docs MUST name the changed meaning in the same pull request.
- `preservation.status="verified"` MUST mean "form checks passed". The API docs, response text, and UI MUST say that meaning was not checked unless an advisory semantic check ran. Even with an advisory check, no label may read as proof of semantic equivalence.
- R-29 amends R-08 and R-01 for rewrites. `/score` keeps `passed = score >= bar`. `/improve` sets `passed=true` only when `score >= bar`, `complete=true`, and `verification.form_checks.status="verified"`. An exempt `/improve` response returns `passed=null`, `preservation.status="not_applicable"`, an empty check list, and `verification.form_checks.status="not_applicable"`.
- Every rewrite response MUST include `meaning_verified: false` until a later spec defines a verified meaning state. No existing check may set it to true.
- The browser desk MUST show a true diff, not two plain text blocks. Changed spans MUST carry an added, removed, or replaced marker that does not rely on color alone.
- Activating a finding MUST move focus to its source span. After a rewrite, it MUST move to the matching draft span or state "not present in draft".
- The review confirmation stays. Accept, Copy, and Download stay disabled until the reviewer confirms they compared the source and draft. Rejected or unverified form checks MUST stay visible before any action.
- The repository MUST add a browser end-to-end test for paste, score, improve with a fake model, diff review, accept, copy, and download using only the keyboard. Pin a Playwright Chromium version, state the target runtime, and let one bounded infrastructure retry. A harness failure counts as failure, never a skip. Cross-site scripting tests MUST cover source spans, finding evidence, replacement text, model identity, error and unavailable states, and pack import and render.
- The audit MUST report no critical or serious violations. A short manual checklist MUST cover focus order, visible focus, and status announcements.
- A response with no semantic check MUST state `semantic_equivalence.status="not_checked"` and a coverage count of 0. A response with an unavailable check MUST state `"unavailable"`. For both states, include only status, `advisory: true`, zero counts, and a reason code. Include model identity and per-pair results only when status is `advisory`.

**Acceptance checks.**
- A form-verified rewrite returns `verification.form_checks.status="verified"`, `verification.semantic_equivalence.status="not_checked"`, and `meaning_verified=false`. The UI reads "Form checks passed; meaning not checked".
- A response without `verification` renders as meaning not checked in the UI and in the client example. A client-supplied `meaning_verified` request field is rejected.
- A changelog entry and updated API docs name the changed `preservation.status` meaning and `verification.contract_version` in the same pull request.
- The browser cross-site scripting tests cover every new render surface and pack rendering; a missing browser harness returns failure, not a skip.
- An exempt `/improve` response returns `passed=null`, `preservation.status="not_applicable"`, and zero executed form checks; it never reports `verified`.
- An incomplete rewrite or a rewrite with `needs_review` or `unverified` form checks returns `passed=false`, even when its score meets the bar.
- A rejected form check still blocks `passed=true`, Accept, Copy, and Download, and shows the rejection reason.
- The browser test passes using the keyboard only, and the accessibility audit has no critical or serious violations.
- The UI marks changed spans with text or symbols, not color alone, and a finding activation moves focus to the source span.

#### R-30 — Publicly sourced authoritative evaluation corpus (Path 2)

**Covers:** a public evaluation set that can serve as authoritative samples for quality, correctness, and usability scoring.

**Requirements.**
- The repository MUST include a versioned evaluation corpus under `evals/corpus/` with a machine-readable `manifest.json`, snapshots, human labels, and `ATTRIBUTIONS.md`.
- The initial corpus MUST contain at least 60 documents across six genres: incident updates, security briefings, technical runbooks, architecture or reference docs, README or API docs, and general plain-language guidance. The target is 120 documents, with 20 per genre.
- Every sample MUST come from a publicly accessible source. The manifest record MUST include the stable `id`, title, publisher, canonical URL, source version (tag, commit, release, or publication date), retrieval date in UTC, licence name and URL, attribution text, and rights tier. A `snapshot` item MUST also record language, genre, audience, authority role, split, labels path, label file hash (`SHA-256`), raw content hash (`SHA-256`), normalized hash, transform version, and transform code hash when normalization runs. Commit the raw snapshot bytes. A `link_only` item records only metadata and expected hash.
- The loader MUST enforce three rights tiers:
  - `snapshot`: the licence permits redistribution with attribution and allows derivative works for fixtures and short quotes. Examples include public domain, Creative Commons Attribution (`CC BY`), `CC BY-SA`, `MIT`, `Apache-2.0`, `BSD`, `PSF-2.0`, or a named royalty-free data licence. Verify the licence for the exact source file at the pinned commit. Commit the snapshot with the licence text or URL and attribution. Track share-alike and notice duties per item. Only `snapshot` items with derivative rights may be parents for derived fixtures, committed quotes, or gated metrics.
  - `link_only`: the licence is a known noncommercial or no-derivatives licence. Store only metadata, canonical URL, version, and expected hash. Store no labels file, no material-claim verdicts, no exact quotes, and no derived mutations. Never commit the full text, and never include the item in gated metrics. The loader marks it `not_assessed`. An operator local copy does not grant derivative rights.
  - `excluded`: unclear or unknown rights, private, internal, embargoed, or personal data. The loader MUST reject such entries.
- A sample is authoritative for its own snapshot: its exact identifiers, versions, commands, terms, numbers, and claims. It is not universal style truth. It is not current fact unless a dated registry snapshot supports the claim.
- Each `snapshot` item MUST contain only bytes within one confirmed licence scope and MUST record `licensed_scope` in the manifest. A mixed-rights source MUST be split to the cleared excerpt with its own citation, scope label, hash, and attribution, or marked `link_only`. The loader rejects a snapshot with missing or mixed scope.
- Each source document MUST have one authority role: `clean_positive` (a human-adjudicated clear document), `domain_reference` (authoritative wording or terminology), `defect_base` (source for derived mutations), `rubric_reference` (source for rubric thresholds), or `simplification_pair` (paired references where the licence allows). Only adjudicated `clean_positive` items enter the false-positive rate. Public does not mean clear.
- Splits MUST follow the whole document and its near-duplicate cluster, never a single sentence. The test split MUST hold at least 20% of each genre. Its manifest hash MUST be pinned. A `test_freeze.json` MUST record the SHA-256 of the test manifest slice, every test label file, every rubric file, and the gate config. Test items and labels MUST stay frozen after first use. Prompts, thresholds, and few-shot examples MUST come from dev and calibration splits only.
- Derived defect fixtures MUST name their parent sample and mutation type. The parent MUST be a `snapshot` item with derivative rights, and the child MUST inherit the parent's split. Each base document SHOULD yield at least one meaning-changing mutation, one domain-term or acronym lookalike where relevant, and one grammar or mechanics defect. Add benign lookalikes too. Build a mutation as a separate fixture with its own label and label hash; never edit the parent.
- `ATTRIBUTIONS.md` MUST come from the manifest and MUST fail the check when an entry lacks attribution or a licence URL. A public release is a point of no return for copies already published, forked, mirrored, or absorbed into third-party models. A takedown or correction MUST create a new manifest version, keep a tombstone for the removed sample, rotate exposed canaries, and never rewrite old results. Takedown cannot recall copies outside our control. A short datasheet MUST describe purpose, sources, labels, splits, known gaps, rights, and a corpus owner.
- Before the first snapshot lands, a takedown and erratum runbook MUST name the corpus owner role, the rights-holder intake route, a target response time, and the corrective pull request path. Store tombstones under `evals/corpus/tombstones/` and rotation records in `evals/corpus/rotations.json`. Canary rotation retires the exposed canary, adds an unseen replacement, and records both hashes and the reason. A takedown updates `test_freeze.json` and follows the R-31 test-rotation rule.

**Acceptance checks.**
- The manifest loads at least 60 documents, with at least 10 per required genre. Every snapshot entry has a unique identifier, valid source URL, version, licence, rights tier, content hash, split, authority role, labels path, and label hash. A link-only entry carries no labels path, quote, or claim verdict.
- A test fails when a snapshot hash changes, a snapshot is missing, a label hash changes, a licence or attribution is missing, or an `excluded` item is present.
- A link-only item reports `not_assessed` and is excluded from every gated metric. It never reads as passed and carries no committed quote, claim verdict, or mutation; the loader rejects any such field.
- A fixture whose parent is not a derivative-rights snapshot or whose split differs from its parent fails validation.
- A snapshot with no `licensed_scope` or with mixed rights fails validation. A takedown dry run leaves a tombstone, rotates the exposed canary, updates the freeze file, and invalidates affected baselines.
- A test proves the test split holds at least 20% of each genre. A test fails when a test item, label file, rubric, or gate config changes after `test_freeze.json` is pinned.
- The initial corpus has at least one clean positive and one derived meaning-changing fixture per applicable genre, plus a known-bad canary and a known-good lookalike.

#### R-31 — Authoritative-sample evaluation scoring system (Path 2)

**Covers:** an evaluation scoring system that loads public samples and scores the desk against their authoritative labels.

**Requirements.**
- Add an offline evaluation runner in the repository, exposed as `plain-language-desk eval` (or `python -m plain_language_desk.evals`). It takes a manifest, corpus root, and config file. It MUST NOT change runtime service behavior.
- The runner MUST call the production scoring and preservation code at the checked-out commit. It MUST also load a pinned reference scorer and preservation module from the pre-registered baseline commit and run both candidate and reference on identical fixtures. It MUST record product version, git commit hash, ruleset and scorer versions, prompt hash, model name and revision in live mode, corpus manifest hash, config hash, reference commit, and start time in UTC.
- Support two modes:
  - `replay` is the default and runs in continuous integration (CI) without network or model calls. It runs deterministic scoring and preservation checks on public snapshots and stored rewrite or defect fixtures, compares candidate and reference results to human-adjudicated labels, and checks that label, rubric, and gate-config hashes match `test_freeze.json`.
  - `live` runs score and improve through the configured model endpoint using pinned model, prompt, and ranking versions. It stores raw outputs and provenance and compares them to labels. A model, prompt, or ranking change MUST carry a recorded live report keyed to its exact hashes before it becomes a default; replay alone cannot qualify a generative change. Live results never replace replay baselines without review.
- Live acceptance MUST use a pre-registered blinded paired protocol. It needs at least two reviewers independent of the candidate author, randomized order against the incumbent, adjudication, at least 20 assessed pairs per gated slice, and a pre-registered usefulness floor. Zero or fewer than 20 assessed acceptance pairs reports `inconclusive: no promotion`.
- Each snapshot label file MUST define rubric version, rubric file hash (`SHA-256`), rater count, adjudication status, expected findings or criteria, and a verdict for each material claim: `supported`, `contradicted`, or `not_established`. Each verdict MUST carry the exact source quote, source version, and content hash. A `link_only` item carries no label file, quote, or claim verdict.
- Two trained, independent raters MUST label the test split and a stratified sample of dev. Raters MUST stay blind to candidate identity and must not score clean positives for a rubric they authored. A third adjudicator who did not author the rubric resolves disagreements. Report inter-rater agreement with confidence intervals using Krippendorff's alpha for ordinal or binary scales, and preserve the original ratings. Any label family used by a CI gate MUST reach at least 0.80 alpha; diagnostic labels need at least 0.67. A label family below its floor is invalid and the runner fails closed.
- Machine-checkable facts MUST be verified against the named snapshot. These facts include identifiers such as `CVE`, `CWE`, and `ATT&CK`, plus versions, flags, commands, numbers, dates, units, negation, and obligation words. Humans decide ambiguity, conflicting sources, command safety, and currentness. An authoritative sample supplies reference text and expected verdicts; it never proves a rewrite is correct on its own.
- The report MUST compute these groups, split by genre and ruleset:
  - clean-positive false positives per 1,000 words and pass rate;
  - defect detection recall, precision, and F1 against expected rule findings;
  - critical false-pass rate: in replay, a meaning-changing, fact-dropping, or obligation-changing fixture that the candidate returns as `passed=true` or form-verified, or accepts where the reference rejects. In live mode, only drafts a human accepts as final count as false passes;
  - semantic guard coverage, flagged count, abstentions, and label agreement when enabled;
  - grammar and terminology defect recall and false-positive rate when enabled;
  - rewrite rubric scores and paired differences against the incumbent, with document-cluster bootstrap 95% intervals;
  - ranker-to-human agreement against human rubric preference labels when ranking is enabled, with a pre-registered floor and at least 20 paired items;
  - latency, token use, and cost with their denominators.
- A gated slice MUST have at least 20 assessed test items. A smaller slice reports `inconclusive: no promotion` and cannot drive a gate decision. Per-genre results stay diagnostic until they reach the minimum. Report every excluded or insufficient slice with its count.
- A takedown or test rotation MUST create a new `test_freeze.json` and invalidate affected baselines. A replacement test item MUST come from the same genre and be pre-registered before candidate scores are viewed. Record the reason and tombstone. Gates resume only after the new baseline is recorded.
- Fail closed. Exit non-zero when the manifest, a hash, a licence, a label, a rubric, or the gate-config freeze fails validation. Also exit non-zero for an empty test split, an un-adjudicated test label, a label family below its agreement floor, missing attribution, empty or malformed output, or a failed canary. Every validator MUST have at least one mutation test that proves it can fail. Run a known-good canary that must pass and a known-bad canary that must fail.
- The CI gate MUST use pre-registered thresholds from `evals/thresholds.json`. That file MUST include `schema_version`, a named owner role, derivation rationale, floors, ceilings, slices, and stopping rules. Initial thresholds land in a dedicated pull request with no code change before any gate runs. A threshold change lands only in a separate pull request that touches no scorer, model, prompt, rubric, or code file. CI MUST reject a pull request that changes thresholds, stopping rules, or the baseline together with code, scorer, model, or prompt changes. Never tune on test results.
- Replay output MUST be deterministic JSON plus a Markdown summary. Live runs write a separate timestamped provenance artifact and are never labelled deterministic. Every summary row MUST include its numerator, denominator, rate or mean, and interval. Never fold a critical failure into one average score. Keep per-item results so a reviewer can inspect every miss.
- Both modes MUST set per-item and overall timeouts, bounded concurrency, a retry cap, and a CI CPU and memory request and limit. Live mode aborts a stalled endpoint within its timeout and exits non-zero, never hanging. Replay mode needs no network credentials. Live credentials come from environment or secret storage and never enter reports, raw output archives, or logs. Raw live outputs go under `evals/runs/<run_id>/` with a documented access scope and retention rule.
- The config MUST set a CI runtime bound for replay and a cost cap for live runs. The corpus datasheet MUST name a corpus owner and an inventory of tool and style-rule licences.

**Acceptance checks.**
- `plain-language-desk eval --mode replay` runs offline on the committed manifest and writes JSON and Markdown reports with per-item, per-genre, and per-ruleset counts. Its JSON is byte-identical across repeated runs on the same commit and inputs.
- A missing hash, missing licence, changed snapshot, changed test label, changed rubric, changed gate config, missing test label, low agreement, or broken canary makes the command exit non-zero.
- A candidate scorer that weakens production scoring while leaving frozen fixtures untouched is caught by the pinned reference comparison.
- A gated slice with fewer than 20 assessed test items reports `inconclusive: no promotion`, even when its point estimate passes.
- A live acceptance run with fewer than 20 assessed blinded pairs reports `inconclusive: no promotion`, and a ranker below its pre-registered human-agreement floor fails the gate.
- A test rotation without a new pre-registered replacement and baseline fails validation; a link-only item carrying a label or quote is rejected.
- A pull request that changes gate thresholds together with scorer, model, or prompt code fails the gate.
- A threshold pull request that touches code, or an initial gate run with no owner and rationale in `evals/thresholds.json`, fails validation.
- A deliberately stalled stub endpoint exits non-zero within the configured bound. A live report and its logs contain no token or secret.
- A mutation test proves each validator fails on its target defect. A benign-lookalike test proves the validator stays quiet on the clean control.
- Reports include provenance, denominators, and 95% intervals. A change below the pre-registered metric floor fails the CI gate.
- A rewrite fixture labelled meaning-changing that is accepted as verified adds one critical false pass and fails the gate.

#### R-32 — Opt-in domain profiles and terminology handling (Path 3)

**Covers:** domain fit, approved terms, and genre-aware scoring without silent rule changes.

**Requirements.**
- Add versioned, opt-in domain profiles as data under `profiles/` or as a ruleset bundle. Each profile MUST declare `id`, version, base ruleset, audience presets, approved terms, acronym allowlist, genre checklist, prompt guidance, and any scoring override with a reason.
- Add typed request fields `profile` and `audience_preset` as optional selectors. Keep `audience` as bounded free text and keep `document_type` unchanged. The response MUST report the selected profile identifier and version, and the selected preset identifier and version or `custom` when free text is used.
- Shipped profiles MUST be signed and verified under R-13 at load, then listed through the API. Unsigned profiles require `ALLOW_UNSIGNED_BUNDLES=1` in development and MUST be rejected at load, never only at request time.
- A request without a profile MUST produce byte-identical pre-profile scoring fields (`score`, `bar`, `band`, `passed`, `findings`, tokenization) and prompts compared with the current release. Additive response metadata required by R-29 does not count as a change. Identifier handling and allowlist changes apply only when a profile enables that override. A later ruleset version may adopt them globally with regression evidence.
- When a request selects a profile, top-level `score`, `bar`, `band`, `passed`, and `findings` report the selected policy result. The response MUST also include `base_result` with the unmodified base ruleset result and a `profile` block that lists the profile identifier, version, and every override. Without a profile, top-level equals `base_result`.
- Scoring overrides MUST be explicit and versioned. Approved terms and acronym allowlists MUST suppress only the named false-positive findings they cover and MUST carry an override record. A profile MAY define a genre passive threshold or another rule adjustment only as a declared override with a reason. Silent changes to the base score are forbidden.
- Request-level `protected_terms` and `glossary` remain bounded rewrite and preservation inputs. Preserve them verbatim in rewriting as today, and keep them out of scoring. Only versioned profile data may add scoring allowlists.
- Over-bound or malformed `protected_terms` or `glossary` inputs return the typed R-14 validation envelope with 422. A valid term absent from the profile stays rewrite-only and never causes a scoring error.
- When a profile enables domain identifier handling, the tokenizer MUST keep identifiers whole. Examples include `ATT&CK`, `T1078.001`, `CVE-2026-41001`, `CVSS:4.0`, and `TLP:AMBER`. Hyphenated, dotted, and colon-qualified identifiers MUST stay one term.
- Add audience presets as versioned data for at least general, security executive, incident responder, technical operator, and policy reader. A caller can still pass bounded free text. The API and browser desk MUST report `custom` when free text is used.
- Each shipped profile MUST carry regression fixtures: one proves the default score is unchanged, one proves an approved term is not flagged, and one proves an unknown term still gets the normal finding.

**Acceptance checks.**
- A security incident sample keeps the same score and identifier tokenization without a profile. With the `security-incident` profile, top-level fields report the adjusted result, `base_result` stays unchanged, `KEV`, `CVSS`, `TLP`, `AMBER`, `T1078`, and `ATT&CK` are not acronym findings, `ATT&CK` is not split, and the response lists every override.
- The default pre-profile scoring fields are byte-identical when no profile is selected, including the old `ATT&CK` splitting; additive R-29 metadata is allowed.
- An unknown profile, a version mismatch, or an unsigned profile without the development flag returns a typed error at load or request time; the service never silently accepts it.
- Because request-level `protected_terms` do not alter scoring, adding one changes preservation only.
- An over-bound or malformed term list returns 422 in the R-14 envelope; a valid unapproved term stays rewrite-only without error.
- Audience presets load from data, carry versions, and appear in the response and provenance.
- Regression fixtures pass for each profile and fail when the allowlist is removed.

#### R-33 — Advisory semantic guard (Path 4)

**Covers:** an optional sentence-pair meaning check beside the deterministic form gate.

**Requirements.**
- Add an optional semantic guard behind config, off by default. It calls an operator-configured separate NLI endpoint. This repository does not deploy that service or claim it exists here. Before enabling the guard, deployment configuration and the threat model MUST name the endpoint, model identifier, pinned revision or weight hash, weight licence, and owner. The desk MUST NOT host or fine-tune the model in this phase.
- The guard MUST use R-18 model client configuration and endpoint validation. Default to a local or in-cluster endpoint. An external endpoint requires documented operator approval and no-retention, no-training terms. Document its handling and retention controls in the threat model and keep prose out of logs.
- Send only the aligned sentence pairs and span data needed for the check. API and UI MUST disclose when the guard is enabled and whether the endpoint is local or external. The threat model MUST show this data flow, and operators MUST keep a latency budget and CPU and memory profile for the endpoint inside the `/improve` deadline.
- Expose counters for `not_checked`, `advisory`, `unavailable`, `unassessed`, timeouts, and cap hits with model labels. Add an alert on a sustained `unavailable` ratio and a dashboard for coverage and abstention.
- The guard MUST compare aligned original and candidate sentences in both directions for short pairs. Each pair MUST report entailed, contradicted, or not established, a score, source span, candidate span, and model identity. Record both directions, not one.
- Every pair over the model token limit, or any pair where truncation would occur, MUST return `unassessed`. Never truncate silently and never return a confident label for unread text.
- The coverage denominator MUST be every original and candidate prose sentence. Record the alignment method. Any unmatched sentence counts as `unassessed` and never as a positive result. A configured minimum coverage floor gates whether the report may show a clean advisory summary.
- Add a `semantic_equivalence` block with status (`not_checked`, `advisory`, `unavailable`), `advisory: true`, model name and revision, pairs checked, flagged, unassessed, sentence coverage, and per-pair results. A disabled or unavailable guard MUST say so and MUST NOT fail scoring or rewriting.
- The guard is advisory. It MUST NOT set `passed=true`, MUST NOT clear a hard form failure, and MUST NOT override the deterministic gate. A flagged pair routes attention to a reviewer and appears in the UI with both spans.
- An entailment signal is not proof. The UI and API MUST describe a clean result as "no contradiction found by this model", never as "entailed", "equivalent", or "meaning verified".
- Enforce a timeout, pair cap, and content-size cap per request. Log counts and rule identifiers, not sentence text. Error or timeout MUST return `unavailable`, never pass.
- Declare supported languages. Support English first. Add German only after a separately evaluated model and fixture set exist.
- The public evaluation scorer (R-31) MUST measure recall on meaning-changing fixtures, false-flag rate on safe paraphrases, abstention coverage on long pairs, and agreement with human labels. Promotion to a hard gate needs a later spec revision with evidence.

**Acceptance checks.**
- With the guard off or unreachable, the response carries `semantic_equivalence.status="not_checked"` or `"unavailable"`, and scoring and rewriting still work.
- With a test stub, a meaning-changing candidate is flagged, while `passed` and `preservation.status` stay unchanged.
- A fixture over the token limit returns `unassessed`, never a confident label.
- A rewrite with an unmatched original or candidate sentence counts that sentence as `unassessed` and reports coverage against the full sentence denominator.
- A safe paraphrase fixture is not flagged, a meaning-change fixture is flagged, and a stub error yields `unavailable`.
- The response records model name, revision, weight hash, owner, and pair counts. No sentence text appears in logs.
- A status test shows counters for unavailable, unassessed, and cap-hit paths. A stalled stub returns `unavailable` within the deadline.

#### R-34 — Separate grammar and terminology pass (Path 5)

**Covers:** grammar, spelling, and terminology correctness outside the plain-language score.

**Requirements.**
- Add an optional grammar and terminology pass that runs deterministic local rule and lexicon engines such as LanguageTool, Vale, and cspell. These tools MUST carry no neural model weights. A grammar engine with model weights is a model service under R-33 rules, not a local rule engine. The pass MUST NOT send user text to a public cloud grammar service.
- Local sidecars and binaries MUST use pinned image digests or binary hashes. Their runtime MUST deny network egress, including DNS, and MUST disable remote rule fetching and update checks. Run each pass statelessly or per request, clear temporary files, and clean logs. The whole pass MUST finish inside the overall `/improve` deadline.
- A local sidecar MUST declare CPU and memory requests and limits and a readiness probe. A startup version check MUST match the expected digest or hash and tool version. A mismatch marks the tool `unavailable` and fails readiness, never silently passing.
- Expose counters for `checked`, `not_checked`, `unavailable`, timeout, and cap-hit outcomes with tool and version labels. Add an alert on a sustained `unavailable` ratio.
- The pass MUST return its own `grammar` or `mechanics` block with status (`not_checked`, `checked`, `unavailable`), tool name and version, and findings. Each finding MUST include rule identifier, category (spelling, grammar, punctuation, terminology, style), message, start and end offsets, line, column, evidence, and replacement when the tool supplies one.
- Findings from normalized text MUST map back to the exact original source offsets under the parser contract.
- This pass MUST NOT change the plain-language `score`, `bar`, `band`, or `passed` for existing rulesets. A caller can opt into a separate `mechanics_passed` policy by name in the request. Keep suggestions advisory unless a rule is mechanical and the operator turns on auto-fix. Auto-fix MUST create a new candidate that re-enters the score comparison, the form gate, and R-29 verification; it MUST NOT mutate the source or an accepted draft in place. Record the applied fix identifiers in provenance.
- Whitelist domain terms from the selected profile and glossary so correct technical terms do not cause spelling or style noise. Exclude code blocks, inline code, URLs, and tables under the existing parser contract.
- Bound runtime and input size. A timeout or missing tool returns `unavailable`, never a pass. Do not log document text.
- Include this pass in R-31 metrics: recall on seeded grammar, spelling, and terminology errors, and false-positive rate on clean authoritative docs and domain terms.

**Acceptance checks.**
- The 92-word grammar-error sample gets grammar and spelling findings while its plain-language score stays 100, proving separation.
- A clean security sample with `KEV`, `CVSS`, `TLP`, `AMBER`, `T1078`, and `ATT&CK` gets no spelling or terminology finding when the security profile is active.
- Code blocks and URLs produce no grammar or spelling findings.
- A missing tool or timeout returns `unavailable` and never sets a mechanics pass.
- An auto-fix produces a fresh candidate with fresh score, form, and verification results; it never inherits `passed=true` or `verified` from the pre-fix text and never edits source text in place.
- A fixture proves the local tool has no working network egress or remote-rule fetch, and logs and temp files contain no document text.
- The tool version, image digest or binary hash, and rule identifiers appear in the response.
- A version or digest mismatch returns `unavailable` and logs the mismatch without document text.

#### R-35 — Rewrite quality, candidate ranking, and usability proof (Path 6)

**Covers:** rewrite quality, usability, and outcome proof after the corpus and scorer exist.

**Requirements.**
- Rewrite generation MAY request multiple candidate drafts per round, up to a configured cap. Every candidate MUST pass the deterministic score comparison and the form gate before it can be accepted. A candidate MUST also satisfy any separate deterministic mechanics gate the caller explicitly enables. Semantic guard flags annotate the candidate and route it to review; they do not block acceptance under R-33. A judge, preference model, or editorial score MUST NOT override a failed hard check.
- Optional candidate ranking MAY use an independent rubric critic or reward model through an operator-configured endpoint. Prefer a different model family from the writer. If the same family runs the critic, mark the rank as self-critique. The response MUST record ranking model, revision, prompt hash, and whether ranking ran. Ranking stays advisory until the R-31 ranker-to-human agreement metric clears its pre-registered floor with at least 20 paired items and shows no regression on the frozen test slice.
- Add reusable audience and document profiles, glossary and protected-term packs, and a true draft diff to the browser desk. Store reusable packs in browser storage by default. Server persistence stays out of scope. Show token use, elapsed time, round count, and model identity when the provider reports them.
- Treat imported packs as untrusted input. Schema-validate and size-bound each pack before storage. Scope packs to their origin, let the user clear them, and never treat pack values as code, HTML, or URL targets. Render pack content with the same escaping and cross-site scripting contract as document text.
- Candidate generation MUST have a configured default and hard cap on candidates, rounds, and total model calls. Enforce the overall deadline and cost ceiling; on a cap or timeout, stop launching candidates and return a partial result or typed error. Packs and ranking MUST NOT bypass those caps.
- Add a `plain-language-desk improve` command line interface (CLI) command only if R-31 shows operators need it. Keep batch scoring and existing API contracts stable.
- The browser desk MUST keep its human review steps. It MUST NOT auto-send, publish, or replace a source document.
- A model, prompt, or ranking change MUST pass a recorded R-31 live evaluation on the frozen test slice before it becomes a default. Replay alone cannot qualify it. Record baseline and candidate commit, corpus manifest hash, test freeze hash, model and prompt hashes, and paired results in the pull request. Do not promote a change that fails the critical false-pass ceiling or the non-inferiority floor.
- No model training or fine-tuning lives in this service. Future model work belongs in a separate project with its own data rights, privacy, and evaluation plan.

**Acceptance checks.**
- A judge or ranker prefers a candidate that drops a required fact. The form gate still rejects the candidate and shows the rejection.
- A semantic guard flags a form-preserving candidate. Under R-33 the candidate stays eligible and the response carries both the advisory flag and the review notice; it does not set `passed=false`.
- With ranking off, output and response fields match the baseline path except for explicit optional metadata.
- The UI shows model, rounds, elapsed time, and tokens when available. No code path calls publish or send.
- A malicious pack string renders as inert text, oversized packs fail validation, and clearing browser storage removes them.
- A stalled or over-budget candidate set stops at the cap and returns a partial result or typed error within the deadline.
- The eval gate compares incumbent and candidate on the pinned corpus and blocks a regression. The pull request records hashes and paired results.
- A candidate model that raises the mechanical score but fails preservation is not selected. A candidate with only a semantic advisory flag stays eligible, with the flag visible.

### 5.3 Public evaluation corpus sources and data contract

The table below lists the seed sources for R-30. Each entry needs a final licence check against the exact file and commit before a snapshot enters the corpus. Public access alone does not grant redistribution rights.

| Source | What it supplies | Rights status | Storage rule |
|---|---|---|---|
| [FAA Order 1000.36A](https://www.faa.gov/regulations_policies/orders_notices/index.cfm/go/document.information/documentID/1042349) and its handbook | Standards text, examples, before-and-after prose | U.S. federal work, no U.S. copyright (17 U.S.C. §105); credit the source | `snapshot` |
| [Digital.gov plain-language guides](https://digital.gov/guides/plain-language/) | Federal plain-language guidance and examples | Most text is copyright-free; some graphics are restricted | `snapshot` for text only |
| [NIST SP 800-61r3](https://csrc.nist.gov/pubs/sp/800/61/r3/final) | Incident-response structure and vocabulary | U.S. federal work, no U.S. copyright; attribution requested | `snapshot` |
| [CISA advisories](https://www.cisa.gov/news-events/cybersecurity-advisories) and [KEV catalog](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) | Security advisories and vulnerability records | CISA-authored material is public domain; partner and third-party text is not covered | `snapshot` for CISA-authored text only |
| [MITRE CVE](https://www.cve.org/Legal/TermsOfUse), [CWE](https://cwe.mitre.org/about/termsofuse.html), and [ATT&CK](https://attack.mitre.org/resources/legal-and-branding/terms-of-use/) | Identifiers, definitions, and technique data | Custom royalty-free terms require the notice and licence in copies | `snapshot` with notices; exclude linked third-party pages |
| [Kubernetes docs](https://github.com/kubernetes/website/blob/main/LICENSE) and [OpenTelemetry docs](https://github.com/open-telemetry/opentelemetry.io/blob/main/LICENSE) | Technical docs, runbooks, and architecture prose | Docs use `CC BY 4.0`; code uses `Apache-2.0` | `snapshot` for docs only; keep attribution and mark changes |
| [Python docs](https://docs.python.org/3/license.html), [Rust Book](https://github.com/rust-lang/book/tree/main), and [Go docs](https://github.com/golang/website/blob/master/LICENSE) | Language docs and procedures | `PSF-2.0`, `MIT OR Apache-2.0`, `BSD-3-Clause` | `snapshot` with notices and licence |
| [OWASP ASVS 5.0.0](https://github.com/OWASP/ASVS/releases/tag/v5.0.0) and [Top 10:2025](https://github.com/OWASP/Top10) | Security requirements and terminology | `CC BY-SA 4.0` | `snapshot` with attribution and share-alike notice; isolate the slice |
| [Simple English Wikipedia](https://simple.wikipedia.org/) | Simple-English style slice | `CC BY-SA 4.0` | `snapshot` as an isolated style slice; not paired gold data and not factual authority |
| [Microsoft security style terms](https://github.com/MicrosoftDocs/microsoft-style-guide) | Preferred security vocabulary | Repository licence is `CC BY 4.0`; the live Learn page carries a separate notice | `snapshot` only from the verified repository copy; otherwise `link_only` |
| [ASSET](https://github.com/facebookresearch/asset) | Human simplifications for `SARI` diagnostics | `CC BY-NC 4.0`; noncommercial | `link_only`; never commit, quote, or mutate; excluded from gated metrics |
| [Google SRE Book and Workbook](https://sre.google/workbook/table-of-contents/) and public vendor postmortems | Real incident and operations prose | `CC BY-NC-ND 4.0` or no open licence | `link_only`; metadata only; never commit, quote, or mutate; excluded from gated metrics |
| WikiLarge and unclear derivative corpora | — | Data licence unclear; code licence does not cover data | `excluded` |

Only `snapshot` items with both redistribution and derivative rights can supply committed quotes, derived fixtures, or gated metrics. The manifest entry below shows the minimum fields. Values in angle brackets are placeholders, not sample data.

```json
{
  "corpus_version": "2026.12.21",
  "items": [
    {
      "id": "nist-sp-800-61r3-excerpt",
      "title": "Incident Response Recommendations and Considerations for Cybersecurity Risk Management",
      "publisher": "NIST",
      "source_url": "https://csrc.nist.gov/pubs/sp/800/61/r3/final",
      "source_version": "SP 800-61r3 final, 2025-04",
      "retrieved_at": "2026-12-21T00:00:00Z",
      "license": "Public domain (U.S. Government work)",
      "license_url": "<canonical licence or policy URL>",
      "attribution": "<publisher and copyright notice>",
      "rights_tier": "snapshot",
      "content_sha256": "<64 lowercase hex characters>",
      "normalized_sha256": "<64 lowercase hex characters>",
      "transform_version": "markdown-v1",
      "transform_sha256": "<64 lowercase hex characters>",
      "language": "en",
      "genre": "security_briefing",
      "audience": "security_executive",
      "authority_role": "domain_reference",
      "split": "dev",
      "labels_path": "labels/nist-sp-800-61r3-excerpt.json",
      "labels_sha256": "<64 lowercase hex characters>",
      "label_status": "adjudicated",
      "mutation_parent": null,
      "mutation_type": null
    }
  ]
}
```

Each label file MUST carry the source hash and rubric version. It MUST record expected findings, rubric criteria, and material claims. A material claim entry looks like this:

```json
{
  "claim": "<short claim from the source or candidate>",
  "verdict": "supported",
  "quote": "<exact source quote>",
  "source_version": "SP 800-61r3 final, 2025-04",
  "content_sha256": "<snapshot hash>"
}
```

### 5.4 How a public document becomes an authoritative sample

1. **Intake and rights check.** A reviewer confirms the source is public, records the exact version and licence for the pinned file, downloads the bytes, and computes the raw hash. The reviewer sets the rights tier and attribution. Unclear rights stop intake. Only a source with redistribution and derivative rights can enter as `snapshot`.
2. **Normalization.** If the pipeline converts the document, it records the transform version, transform code hash, and normalized hash. The raw bytes stay committed for snapshot items and available for audit.
3. **Annotation.** Two trained, blind raters assign the genre, audience, authority role, split, expected rubric items, and material claims. They use anchored binary or ordinal criteria and preserve exact quotes. A third adjudicator resolves disagreements, reports agreement, and preserves original ratings.
4. **Mutation and lookalike generation.** A fixture builder derives labeled defects only from a `snapshot` parent with derivative rights. Each child gets a new identifier, a parent identifier, an inherited split, a mutation type, and an expected failing criterion. Benign lookalikes test that the check stays quiet. Never mutate a source or test snapshot in place.
5. **Freeze and score.** Write `test_freeze.json` with hashes of the test manifest slice, test label files, rubrics, and gate config. The R-31 runner loads the manifest, verifies hashes and rights, runs candidate and pinned reference code paths, compares outcomes to labels, and writes the report.
6. **Gate and review.** CI enforces the versioned floors and ceilings and rejects threshold changes bundled with code changes. A reviewer reads per-item misses. Any label change needs a new manifest version and a recorded reason.

### 5.5 Evaluation metrics and report contract

| Metric group | Numerator and denominator | Gate use |
|---|---|---|
| Corpus integrity | Valid items divided by manifest items; each hash, licence, attribution, split, label status, and canary check is pass or fail | Hard fail closed |
| Clean-positive false positives | Unexpected findings divided by prose words (per 1,000), and clean docs at or above bar divided by clean docs | Floor and ceiling |
| Defect detection | True expected findings or detected fixtures divided by expected cases; precision divides by predicted findings | Pre-registered floor per defect class |
| Critical false-pass rate | Replay: meaning-changing fixtures the candidate marks passed/form-verified, or accepts where the reference rejects. Live: human-accepted drafts only. Divide by such fixtures. | Hard ceiling |
| Semantic guard | Flagged meaning changes divided by meaning-change fixtures; false flags divided by safe paraphrases; unassessed pairs divided by all pairs | Advisory report first; gate only after a later spec change |
| Grammar and terminology | Seeded defects found divided by seeded defects; false findings divided by prose words in clean docs | Advisory report first |
| Rewrite rubric | Human or calibrated ordinal score per criterion, and paired difference from the incumbent | Pre-registered non-inferiority floor |
| Cost and speed | Tokens, elapsed time, and dollars with item counts | Reported, with bounds from deployment limits |

Reports MUST keep the raw counts. A mean without its count is not evidence. Use document-cluster bootstrap intervals for paired rewrite comparisons and Wilson intervals for single proportions. Report slices by genre, ruleset, language, and profile. A slice with fewer than 20 assessed test items reports `inconclusive: no promotion`. Never report one blended score that can hide a critical error. Replay JSON is deterministic; live runs keep a separate timestamped provenance artifact. A report MUST name the product commit, corpus version, manifest hash, test freeze hash, config hash, ruleset and scorer versions, and reference commit. It MUST also name prompt hashes, model and revision when live, and the command that produced it.

### 5.6 Exit criteria for this extension

1. **R-29:** All honesty and UI checks pass. A changelog entry, API docs update, and `verification.contract_version` ship with `preservation.meaning_checked`. Browser end-to-end and accessibility tests run in CI with a pinned tool and no skips. No response or screen calls form checks proof of meaning.
2. **R-30:** The committed public corpus meets the genre, rights, provenance, mixed-rights scope, split, label-hash, and `test_freeze` rules. Only derivative-rights snapshots supply quotes, mutations, or gated metrics. The attribution file and takedown runbook pass their checks.
3. **R-31:** The replay evaluation runs offline in CI against the pinned reference scorer and produces deterministic JSON and Markdown reports with denominators, intervals, provenance, agreement floors, canaries, and fail-closed checks. Thresholds live in their own owned file and land in a separate pull request. Model, prompt, and ranking promotions carry a recorded live report keyed to their hashes. Timeouts, resource limits, and credential hygiene are tested.
4. **R-32:** Domain profiles and audience presets load as signed versioned data. The no-profile path stays byte-identical, including old tokenization. With a profile, top-level fields report the selected policy, `base_result` stays unchanged, and every override is visible.
5. **R-33:** The semantic guard stays off by default and names its pinned endpoint, model, weight hash, licence, owner, data flow, and status counters. External endpoints carry approval and no-retention terms. Its responses separate form checks from advisory meaning checks, count unmatched or long sentences as unassessed, never change `passed`, and report coverage.
6. **R-34:** Grammar and terminology findings live in their own local, egress-denied rule-engine block with pinned digests, readiness, and counters. The plain-language score stays unchanged. Clean domain samples stay quiet, and missing or mismatched tools report `unavailable`. No neural weights run as local rule engines.
7. **R-35:** Any candidate ranking or new default passes a recorded R-31 live evaluation against the frozen corpus and human labels. Only deterministic score, form, or explicit mechanics gates reject drafts; semantic flags annotate and demand review. Packs stay untrusted and bounded, caps hold, the UI keeps human review, and the desk never publishes.
8. **Cross-cutting:** `scripts/check_spec_coverage.py` passes and counts R-01 through R-35. The spec keeps a writing score of at least 80. All existing tests pass. No live state changes happen outside a repository pull request and GitOps reconciliation.

### 5.7 Explicit limits for these paths

- A model cannot prove semantic equivalence, factual truth, or reader understanding. Only findings tied to a named record, version, or source span count as verified. All other model output stays a flag or advice.
- A public document is authoritative for its own snapshot and labels, not for universal style, current vulnerability status, or safe commands. Human raters decide those calls, and dated registry snapshots support currentness claims.
- The desk does not become a general-purpose publisher, document library, training pipeline, or standards certifier. It stays stateless by default. Browser storage can hold reusable packs; server storage needs a separate privacy design.
- Public does not mean redistributable. The corpus commits only snapshots with redistribution and derivative rights. Noncommercial and no-derivatives items are metadata-only and excluded from gated metrics. Unclear, private, and internal material is rejected.
- Publishing a snapshot is hard to undo. Once released, copies can live in forks, mirrors, and training data. Takedown cleans our current corpus and cannot recall those copies. Public documents may already sit in model pretraining data; fresh labels, mutations, and hidden canaries carry the evidence, not source novelty.
- Agreement is not truth. Raters follow blindness, training, adjudication, and agreement floors; a low-agreement label family fails closed.
- The test split is not a tuning set. Tuning on test labels turns the benchmark into a training set and voids its authority.
