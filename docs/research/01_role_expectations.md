# R1: What Hiring Managers Expect from AI Engineer, ML Engineer and Data Scientist Candidates (Late 2026)

**Research date:** 2026-12-07
**Focus:** Junior, early-career and intern candidates. Which portfolio projects stand out and which are commodity. Which skills are in demand.
**Purpose:** Input for choosing an ambitious but feasible AI/ML SaaS portfolio project.

---

## 0. Method, confidence labels and limits

- **Sources used:** labour-market datasets (LinkedIn, Lightcast/Stanford AI Index, SignalFire, Handshake, Live Data Technologies via The Pragmatic Engineer, Stanford Digital Economy Lab), practitioner surveys (LangChain, Amplify Partners, Theory/Tom Tunguz, Datadog, dbt Labs, Stack Overflow), primary job postings (Google, Sierra, Chalk, LinkedIn) and hiring-manager writing (Louis-François Bouchard, The Pragmatic Engineer interviews with 50+ hiring managers, Hamel Husain and Shreya Shankar).
- **Confidence labels used below:**
  - **[Primary]** means I fetched and read the original source (report, survey page, job posting, or author's own post).
  - **[Secondary]** means a blog, aggregator or job-board analysis I read, but whose underlying data I could not check. Treat its numbers as directional.
  - **UNVERIFIED** means it came from a search-result snippet only, conflicts with other data, or no source was found.
- **Limits:**
  1. Most "what stands out in a portfolio" content online is career-blog or vendor marketing. I weighted named hiring managers, primary postings and surveys more heavily.
  2. Several pages blocked fetching (Netflix postings, Interview Query, Amplify's full 2026 report, Datadog's full report). Where I relied on summaries, the entry says so.
  3. **The shared web-search budget ran out partway through.** As a result, I found **no primary posting-frequency data for forecasting, uncertainty quantification or recommender/ranking skills.** Those sections are marked UNVERIFIED or low-evidence. A follow-up search pass could fill them in.
  4. Very few sources split skills by seniority. Junior-specific claims are the weakest part of the evidence.

---

## 1. Executive summary

1. **Demand is strong at the top and thin at the bottom.** AI Engineer is LinkedIn's #1 fastest-growing U.S. role for the second year running. AI engineering openings at top companies rose 60% year over year, compared with 7% for software engineering. New-grad hiring at large tech companies is down about 65% versus 2019, and only 4.7% of ML Engineer postings on one large job board are entry-level. For a junior, a portfolio is the main lever. SignalFire's advice to new grads is "demonstrating proof of work before anyone gives you permission."
2. **The bar has moved from "built it" to "measured it, shipped it, defended it."** Bouchard's hiring rubric is "Ship, Measure, Defend". Dataquest's practitioners say "In 2024, a working chatbot was enough." The 2026 differentiator is evaluation, error analysis, deployment and cost awareness.
3. **Commodity projects:** Titanic, Iris, house prices and MNIST; generic GPT/API wrappers with no user and no evaluation; "chat with your PDF" RAG demos that only show the happy path; "agents" that are an LLM in a loop with tools but no state, stop conditions or cost limits; fine-tunes with no baseline; notebook-only work; vibe-coded clones the candidate cannot explain.
4. **Evals are a real gap in industry.** 89% of agent teams have observability, but only 52% run offline evals and 37% run online evals (LangChain, n=1,340). Evaluation was the most-named AI engineering stack challenge in Amplify's 2025 and 2026 surveys, although its lead narrowed in 2026. "Vibe review" is still the most common method. A candidate who can show a rigorous eval loop is showing the skill teams lack.
5. **Production concerns now dominate:** about 5% of AI requests fail in production, nearly 60% of them from capacity limits. 69% of companies use three or more models, and token use per request has more than doubled (Datadog). Security and governance became the #1 pain point in Theory's 2026 survey (43%), with evals second (22%).
6. **ML Engineer postings add LLM skills on top of classical ML.** Machine learning appears in 70%, Python 67%, PyTorch 44%, LLMs 37%, monitoring 31%, MLOps 25% and A/B testing 28%. Pure "GenAI with no ML" postings are rare (3.6% in one snapshot, Secondary).
7. **Data Scientist postings are shifting toward experimentation, causal inference, pipelines and communication.** In a small sample of 101 postings, A/B testing rose 14 percentage points (pp), causal inference rose 17pp, ETL/pipelines rose 18pp, LLM engineering went from 3% to 12% and MLOps from 4% to 11%. Data quality and trust are top concerns for data teams (trust as a priority went from 66% to 83%; dbt Labs).
8. **Hiring managers value taste, judgment and authenticity.** With AI-keyword stuffing and fake candidates on the rise, hiring managers prize "taste + trust". A candidate must be able to explain every design decision; "The agent chose it" is not an answer.

---

## 2. Market context for early-career candidates (late 2026)

### 2.1 Demand for AI roles is high

| Signal | Figure | Source |
|---|---|---|
| LinkedIn Jobs on the Rise 2026 | "AI Engineer remains the #1 U.S. role for the second year running." 1.3M new "AI-enabled" jobs globally in two years (AI Engineers, Forward-Deployed Engineers, Data Annotators). U.S. jobs requiring AI literacy up 70% YoY. | LinkedIn press release, Jan 2026 [Primary] |
| AI engineer for young workers | Fastest-growing title for young workers, second year in a row. 639,000 AI-related U.S. postings added 2023–2025, 75,000 of them AI engineer roles. | CBS News, Apr 16, 2026 [Primary reporting of LinkedIn data] |
| AI engineering openings | +60% YoY at top companies vs +7% for software engineering (TrueUp data). Apple, Google and TikTok have the most AI engineering openings. Observability companies are hiring fastest. | The Pragmatic Engineer, parts 1 and 2, May–Jun 2026 [Primary, partially paywalled] |
| Role-mix shift | Share of AI/ML Engineers +39% since ChatGPT launched; Research Engineers +28%; Forward-Deployed Engineers +30%; front-end −25%. | SignalFire State of Talent 2026, Jun 22, 2026 [Primary] |
| Time to fill | AI Engineer median 74 days open, the longest of the tracked titles; ML Engineer 50 days; Software Engineer 44. | Stack Overflow Blog / Lemon.io, Oct 22, 2026 [Secondary: vendor data, 23k posts from 116 companies] |
| Agentic AI postings | Share of U.S. postings 0.06% (2024) → 0.23% (2025); ~86–90k postings. Median salary $153k vs $141k for AI postings overall. Postings mentioning "ChatGPT" and "Chatbot" fell YoY. | Lightcast, 2026 [Primary] |
| AI skills overall | 2.5% of U.S. postings mention AI skills (+55% YoY). Python is the top specialized skill (258,674 postings). The largest long-term growth is in **deployment-oriented skills** (AWS, scalability, workflow management). | Lightcast on Stanford AI Index 2026, Apr 13, 2026 [Primary] |

### 2.2 The entry-level squeeze

| Signal | Figure | Source |
|---|---|---|
| New-grad hiring | Down ~65% at Tech Majors and ~76% at early-stage startups vs 2019. Top-20 CS grads are 45% less likely to take an engineering role at a Tech Major. New grads are twice as likely to be founders as the 2022 class. | SignalFire 2026 [Primary] |
| New grads as share of engineering hires | ~1 in 10 at larger companies in 2025, down from nearly 3 in 10 in 2023. Large tech companies take about half as many interns as before. | Live Data Technologies via The Pragmatic Engineer pt 2, Jun 9, 2026 [Primary, partially paywalled] |
| Young workers in AI-exposed jobs | Employment of 22–25-year-olds in AI-exposed occupations is 19% below trend. The gap comes from reduced hiring, not layoffs. | Brynjolfsson, Chandar, Chen, "Canaries in the Coal Mine?", revised Aug 12, 2026 [Primary] |
| Entry share of ML Engineer postings | 4.7% (232 of 4,960). "Fewer than 1 in 20." | InterviewStack.io, Jun 12, 2026 [Secondary: job-board data] |
| Junior postings | −64% (2022 vs 2025/26); junior share of hires 15% → 7%. | Stack Overflow Blog / Lemon.io citing Stanford, NBER, Indeed [Secondary] |
| AI in early-career postings | 10.3% of Handshake internships and 4.2% of full-time early-career jobs mention AI (nearly double YoY); 32% of tech jobs mention AI. Employers want early talent to "help them build out the processes and the workflows" for AI adoption. | Handshake via CNBC, Apr 29, 2026 [Primary reporting] |

**Implication:** Fewer junior seats, more applicants per seat, and growing demand for AI skills. SignalFire's explicit advice for new grads: build "a visible portfolio of shipped apps, open-source contributions, agent workflows, and customer research." For internships, prioritize teams doing "agentic AI, LLM fine-tuning, or data pipeline scaling" over brand names.

---

## 3. Role-by-role expectations

### 3.1 AI Engineer (also Applied AI, Agent Engineer, Forward-Deployed Engineer)

**What postings ask for**
- **Google, Forward Deployed Engineer I, Applied AI** (entry tier; posting now closed) [Primary]:
  - Minimum: 1+ year of Python, Terraform, full-stack apps that touch enterprise IT, and AI systems on cloud.
  - Responsibilities: "Build evaluation (Eval) pipelines and observability frameworks for agentic workloads, focusing on reasoning loops, tool selection, latency." Move "from prototypes to production-grade agentic workflows, such as multi-agent systems and MCP servers, that deliver measurable ROI."
  - Preferred: debugging agent logic by "tracing conversation IDs across microservices", and optimizing RAG chunking "to prevent hallucinations."
- **Sierra, Software Engineer, Agent (New Grad 2027)** [Primary, via job-board mirror]:
  - Required: "building and scaling end-to-end production systems", high agency, comfort working directly with customers, and communication.
  - Nice-to-have: "eval frameworks, agent tooling, RAG pipelines, and prompt engineering", plus founder or founding-engineer experience. Owns the "Agent Development Life Cycle."
- **Chalk, Forward Deployed Engineer, New Grad** [Primary]:
  - Required: Python and SQL, backend engineering, and "writing software or building ML models."
  - Bonus: ML or data products, MLOps or ML infrastructure.
- **Netflix, Software Engineer L5, AI Observability & Agent Evaluation** (senior, but shows where the field is heading) [UNVERIFIED: read via aggregator snippets, not netflix.com]: hands-on with Arize, Braintrust and Langfuse; LLM-as-judge; human-in-the-loop review.
- **Posting-frequency analyses** [Secondary]:
  - 72% of 3,449 AI engineer postings require hands-on LLM API or orchestration-framework experience, up from about 35% in early 2024.
  - Junior postings emphasize "API integration, basic RAG, prompt iteration."
  - In 43,480 U.S. AI engineering postings (Axial Search): Python 62%, cloud platforms 55%, foundation models 51%.
  - JobsByCulture says evaluation is "almost never mentioned in junior ones," and only 3 of 1,886 AI/ML roles are titled "Prompt Engineer."
  - Treat all of these as directional.

**What hiring managers say**
- **Louis-François Bouchard** (Mar 2026, updated Aug 2026; six months of hiring AI engineers) [Primary]. His rubric is **"Ship, Measure, Defend"**:
  - *Ship:* "It does not need to be huge. It needs to be complete." It must run for someone other than the author.
  - *Measure:* "Evals are the unit tests of AI engineering." Create ground truth, compare at least two approaches, report quantitative results, do error analysis, and include cost.
  - *Defend:* justify the choice of model, framework, retrieval method and database, including the alternatives. "The agent chose it" is not an answer.
  - Red flags: no baseline, incorrect technical claims ("Prompt engineering is not fine-tuning."), and dead repos. He clones projects into a fresh environment and follows the README.
  - Strong portfolio: "one to three polished projects across the AI lifecycle."
- **The Pragmatic Engineer**, interviews with 50+ hiring managers and job seekers (Jul 7, 2026) [Primary, partially paywalled]:
  - The hardest thing to hire for is "taste + trust."
  - One tech lead would prefer someone "'behind' on AI, but has great taste/judgment" over a candidate with complex agent setups.
  - Resumes are full of AI-keyword stuffing, and cover letters are "as good as dead." Fake or proxy candidates are rising in remote hiring.
  - Referrals are "a lifeline."
  - For AI engineering, ML and FDE roles the market is described as excellent. An ML engineer said the technical bar is "about the same as late 2022."

### 3.2 ML Engineer

- **Skill frequency, 4,960 ML Engineer postings, June 2026** [Secondary, job-board data]:
  - Table stakes: Machine Learning 70.4%, Python 66.6%.
  - Common: PyTorch 44.3%, LLMs 37.1%, **Monitoring 31.3%**, **MLOps 25.2%**, A/B testing 27.5%.
  - Differentiator: Kubernetes 19.1%.
  - The "production and systems layer" (CI/CD, RAG, APIs, MLflow and more) appears in 74.8%.
  - Seniority: Entry 4.7%, Mid 54.4%, Senior 23.1%, Staff+ 17.8%.
- **AI is added to traditional ML, not substituted for it** [Secondary, UNVERIFIED snapshot]: 91% of 3,849 ML Engineer postings ask for some AI expertise, but only 3.6% want generative AI without a traditional ML background.
- **Candidate CVs** [Secondary]: MLflow mentions roughly tripled between Q1 2025 and Q1 2026, which the analysis ties to MLOps and production model tracking. LangGraph and LangChain mentions "skyrocketed."
- **Intern postings:**
  - LinkedIn's AI/ML Engineer Intern, Generative AI (PhD, Summer 2027) [Primary] lists "evaluation frameworks for AI models," including metrics, datasets and automated benchmarking pipelines, as a core responsibility. It also lists human-in-the-loop annotation and preference-modeling tools.
  - Other 2027 intern postings ask for Python plus PyTorch or TensorFlow, RAG pipelines and LLM inference optimization [Secondary, search snippets].
- **New-grad tracks at consumer platforms** (ByteDance/TikTok "Machine Learning Engineer Graduate 2026 Start") cover search, recommendation and large-scale data (Spark, Flink, Hive). [UNVERIFIED: postings blocked fetch; snippet only.]

### 3.3 Data Scientist

- **101 data science postings, 2026 vs 2025** (Dawn Choo, Mar 25, 2026) [Primary post; small, hand-sampled]:
  - Top skills: Statistics & ML 92%, Communication 86%, Python 82%, SQL 79%, Stakeholder management 56%.
  - Rising: **causal inference +17pp**, **A/B testing +14pp**, **SQL +18pp**, **ETL/pipelines +18pp**, Snowflake +10pp, dbt +9pp, LLM engineering 3% → 12%, agentic AI 0% → 8%, **MLOps 4% → 11%**, RAG 0% → 4%, stakeholder management +13pp, communication +11pp.
  - Falling: SAS 15% → 2%, R 50% → 41%.
  - Caveat: the author says some shifts "could be noise."
- **Data quality and trust** (dbt Labs State of Analytics Engineering 2026, n=363, Apr 14, 2026) [Primary]:
  - Trust in data as a priority rose from 66% to 83%, the steepest increase of any objective measured.
  - 71% are concerned about "incorrect or hallucinated outputs" reaching stakeholders.
  - 72% prioritize AI-assisted coding, but only 24% prioritize AI-assisted pipeline management (testing and observability). That is a visible gap.
- **Evals are becoming a data-science skill.** Husain and Shankar call error discovery "the eval equivalent of product discovery." They note that nearly half of 25 PM job openings Lenny shared asked for experience writing evals (Lenny's Newsletter, Sep 22, 2026) [Primary]. An Arize post titled "AI evals are a data science problem" makes the same argument [UNVERIFIED: title and snippet only].

---

## 4. Skills in demand: an evidence-weighted ranking

| Skill area | Evidence of demand | Strength | Junior relevance |
|---|---|---|---|
| **LLM application building** (APIs, structured output, RAG, tool use) | 72% of AI engineer postings [Secondary]; RAG named by Google FDE, Sierra and intern postings [Primary] | Strong | Core. This is what junior postings mostly ask for. Necessary but no longer enough on its own. |
| **Evaluation** (golden sets, offline/online evals, LLM-as-judge validated against human labels, error analysis) | Top-named stack challenge (Amplify 2025 and 2026); only 52% of teams run offline evals and 37% online (LangChain); Google FDE I builds "Eval pipelines"; LinkedIn intern builds "evaluation frameworks"; Bouchard: "unit tests of AI engineering" | Strong in practice; moderate in junior postings | **The highest-leverage differentiator.** Rarely required of juniors, so a junior who shows it stands out. |
| **Observability and tracing** (LangSmith, Langfuse, Arize Phoenix, Braintrust, OpenTelemetry) | 89% of agent teams have observability, 94% of those in production (LangChain); Netflix observability and eval role [UNVERIFIED]; "Observability companies appear to be hiring fastest" (Pragmatic Engineer) | Strong | High. Cheap to show, because open-source tools exist. |
| **Deployment and production reliability** (cloud, APIs, infrastructure-as-code, rate limits, fallbacks, capacity) | Deployment-oriented skills show the largest long-term growth (Lightcast); ~5% of AI requests fail, ~60% from capacity (Datadog); Sierra requires "end-to-end production systems"; only 20% of developers use AI for deploying or operating production (Stack Overflow 2026) | Strong | High. Bouchard and others treat notebook-only work as weak. |
| **MLOps and monitoring** (MLflow, CI/CD for models, drift) | Monitoring 31% and MLOps 25% of ML Engineer postings [Secondary]; data science MLOps 4% → 11% [small sample]; MLflow CV mentions tripled [Secondary] | Moderate–strong | High for ML Engineer, moderate for Data Scientist. |
| **Cost and latency engineering** (token budgets, model routing, caching) | Cost shapes ambitions "regularly" for 40% and "sometimes" for 36% (Amplify 2026); 45% route queries across models (Theory); 69% use 3+ models and tokens per request more than doubled (Datadog); Bouchard puts cost inside the eval | Moderate–strong | Medium. Reporting "$ per 1k requests" and p95 latency is an easy signal. |
| **Agent reliability and safety** (state, stop conditions, permissions, human approval, guardrails) | Security and governance is the #1 pain point at 43% (Theory 2026); agents with write access went from 52% to 89% (Amplify 2026); quality is the top blocker for ~1/3 of teams (LangChain) | Strong and rising | Medium. Show guardrails and approval gates, not autonomy theatre. |
| **Experimentation, A/B testing and causal inference** | Data science: A/B +14pp, causal +17pp [small sample]; A/B testing in 27.5% of ML Engineer postings [Secondary]; Hamel's eval "Level 3" is A/B testing | Moderate–strong (Data Scientist) | High for Data Scientist. It sets an ML or DS profile apart from LLM-only portfolios. |
| **Data quality, pipelines and "AI-ready data"** (dbt, ETL, contracts, tests) | Data science ETL/pipelines +18pp and dbt +9pp [small sample]; trust in data 66% → 83% and 71% worry about hallucinated outputs (dbt Labs); Dataquest lists a "Mini Data Pipeline for AI-Ready Data" as portfolio-ready | Moderate | Medium–high. Underrated and cheap to show. |
| **Recommender and ranking systems** | New-grad ML Engineer tracks at ByteDance/TikTok cover search and recommendation [UNVERIFIED snippet]; recsys ML Engineer postings exist (e.g., Constructor) [UNVERIFIED: fetch failed] | **Low evidence found. UNVERIFIED trend.** | Niche but valuable at consumer platforms. No growth data found. |
| **Forecasting / time series** | **No primary posting-frequency data found** in this pass | **UNVERIFIED** | Probably valued in operations and fintech data-science roles; not confirmed here. |
| **Uncertainty quantification and calibration** (conformal prediction, calibrated scores) | **No posting-frequency data found.** Indirect link: LLM-as-judge must be checked against human labels (Hamel) and LangChain shows 53% use LLM-as-judge | **UNVERIFIED as a demanded skill** | A plausible *differentiator* inside an eval story, such as calibrated judges or confidence-gated automation. Not a stand-alone hiring requirement. |
| **Communication, stakeholder and customer skills** | Data science communication +11pp and stakeholder management +13pp; FDE roles centre on customers (Sierra, Chalk, Google); FDE +30% (SignalFire) | Strong | High. The README and write-up are how this gets judged. |

---

## 5. Portfolio projects: commodity vs standout

### 5.1 Commodity or low-signal (evidence)

| Pattern | Why it reads as commodity | Source |
|---|---|---|
| Titanic, Iris, house prices, MNIST | Reviewers "have seen these datasets hundreds of times" and infer the candidate "stopped at the curriculum." "Titanic and house prices aren't the problem. A portfolio that stops there is." | Statology, Jun 16, 2026; Zen van Riel, Jun 25, 2026 |
| Generic GPT or API wrapper | "a generic GPT wrapper with no user or evaluation" is listed as weak | Bouchard, 2026 |
| Basic RAG chatbot or "chat with your docs" | "In 2024, a working chatbot was enough." Postings mentioning "ChatGPT" and "Chatbot" fell YoY while agentic AI rose. | Dataquest, Jul 4, 2026; Lightcast, 2026 |
| Toy agent | An agent that is "really just an LLM in a loop with a few tools attached", without state, stop conditions or cost limits, "do[es] not read as advanced in 2026 anymore." "The mistake is making the word 'agent' carry the whole project." | Dataquest (quoting practitioners Mike Levy and Anna Pershyna) |
| Fine-tune with no baseline | Listed as weak | Bouchard |
| Notebook-only project | "A static notebook proves you can train a model. A deployed API or web app proves you can ship one." | Zen van Riel; Bouchard |
| Accuracy-only reporting | "one of the most common AI portfolio errors that signals inexperience to senior reviewers" | Zen van Riel |
| Public LLM demo with no guardrails | "will burn through your API budget in hours" without rate limits and cost caps | Zen van Riel |
| Vibe-coded clones and keyword stuffing | "The agent chose it" is not an answer. Hiring managers report rampant AI-keyword stuffing and prize "taste + trust." | Bouchard; Pragmatic Engineer pt 3 |
| Many shallow repos | "One project, built honestly, with real failure analysis, beats a portfolio of five polished demos that only show the happy path." | Dataquest (quoting Mike Levy) |

Unsourced claims to avoid repeating: "70% of AI candidates have a ChatGPT wrapper" and "recruiters have seen the basic RAG chatbot thousands of times." Both are **UNVERIFIED** blog claims.

### 5.2 Standout signals (cross-source consensus)

1. **A real problem and a real user.** Self-sourced or domain data and a decision the output supports. End with what someone should *do* with the result (Statology).
2. **A ground-truth eval set and at least two compared approaches**, with quality *and* cost numbers. Bouchard's example: "Approach A got 44 out of 60 correct, Approach B got 51 out of 60" (search-snippet quote). Dataquest suggests 20–30 queries for a RAG eval and about 50 labeled examples for a classifier.
3. **Error analysis or "error discovery".** Trace logging, annotating about 100 traces, clustering failure modes, then writing targeted evals. Validate LLM-as-judge against human labels (Husain and Shankar).
4. **Honest failure reporting.** "The market is not short of AI projects. It's short of candidates who built one carefully enough to know where it breaks." (Dataquest)
5. **Deployed and production-minded.** Running for other people, with tracing, rate limits, cost caps, fallbacks, input and output checks, tests and a reproducible setup (Bouchard, Zen van Riel).
6. **Cost and latency reported.** Token counts, latency per query and approximate $ per 1,000 requests (Dataquest).
7. **A defensible README.** Tradeoffs, alternatives considered and what you'd change. Bouchard clones the repo into a fresh environment and follows the README, and Dataquest says reviewers spend about 90 seconds per project.
8. **Depth over breadth.** One to three polished projects across the lifecycle (Bouchard; Zen van Riel).

### 5.3 Take-home archetypes as templates (Bouchard)

These show what "realistic work" looks like to a hiring manager, and each is a good seed for a portfolio project:
- A document pipeline that extracts structured fields and **reports field-level accuracy**.
- A RAG assistant over a documentation corpus with **citations and a concurrency target**.
- A multi-hop document QA system **tested on a small ground-truth set**.
- Expected contents: narrow scope, running baseline, verified test set, at least two approaches, quality and cost numbers, error analysis, tests, reproducible setup, and a tradeoff README.

---

## 6. Implications for choosing an ambitious but feasible AI/ML SaaS portfolio project

*This section is analysis built on the evidence above, not a direct finding from any one source.*

### 6.1 Selection criteria (score each candidate idea 0–2)

1. **Real user and data.** Does it serve an identifiable user with non-toy, ideally self-sourced, data?
2. **Measurable quality.** Can you build a ground-truth set of 50–300 items and compare at least two approaches?
3. **Production slice.** Can one person deploy it with tracing, auth, rate limits and cost caps in 6–10 weeks?
4. **Eval and observability depth.** Does the product *need* error discovery, an LLM-judge checked against humans, regression tests and online monitoring?
5. **Beyond-LLM ML signal.** Does it include a classical-ML or statistics component (ranking, forecasting, experimentation, calibration) to reach ML Engineer and Data Scientist audiences, not just AI Engineer ones?
6. **Defensibility in interview.** Are there real design tradeoffs to defend (retrieval strategy, model routing, chunking, thresholds)?
7. **Not a feature-for-feature clone** of a well-funded vendor (LangSmith, Langfuse, Braintrust, Arize). Narrow, vertical or opinionated beats generic.

### 6.2 Project shapes that match the evidence

- **A. Vertical workflow product with built-in evals and observability.** Examples: domain document extraction, support triage, or compliance Q&A with citations. The core product is narrow. The ambition is in the **eval harness, human-review UI, LLM-judge calibration, cost and latency dashboard, and regression CI**. This matches Bouchard's take-homes, the Google FDE responsibilities, the LangChain observability-vs-evals gap, and the top production use cases (customer service 26.5%, research and data analysis 24.4%, internal workflow automation 18%; LangChain).
- **B. An "eval and reliability layer" for a narrow class of LLM apps.** For example, a regression-testing and error-discovery service for RAG or extraction pipelines in one domain. This is strong evidence of skill, but it competes with crowded tooling, so keep it opinionated and narrow, and dogfood it on your own app from option A.
- **C. Hybrid classical ML + LLM SaaS.** For example, ranking or recommendation, or demand forecasting, with an LLM explanation or interface layer, **calibrated uncertainty**, and an **A/B or causal evaluation module**. This targets ML Engineer and Data Scientist hiring, where postings add AI to traditional ML and experimentation and causal skills are rising. Caveat: demand evidence for forecasting, recsys and uncertainty was **not verified** in this pass.
- **D. Data-quality or "AI-ready data" monitor.** For example, a pipeline with data contracts, tests and drift alerts feeding an LLM or ML feature. It targets the dbt-documented trust gap (72% prioritize AI coding vs 24% AI pipeline management). A good secondary component inside A or C, though thinner as a stand-alone flagship.

### 6.3 Minimum credible "production slice" (from the standout signals)

- A labeled eval set (versioned), a baseline plus at least two variants, and a results table with quality, cost per 1,000 requests and p50/p95 latency.
- Tracing via OpenTelemetry, Langfuse or Phoenix; an annotation or review UI; a failure-mode taxonomy with counts.
- LLM-as-judge with measured agreement against human labels.
- CI that runs the evals on every change, plus an online signal (user feedback or sampled review).
- Guardrails: auth, rate limits, cost caps, input and output validation, and fallbacks when a provider fails or hits capacity (Datadog).
- A README with the problem, users, architecture, tradeoffs, honest failure rates, what you'd do next, and which AI tools you used and how you checked their output.

---

## 7. Evidence gaps and UNVERIFIED items

- **Forecasting, uncertainty quantification and recommender/ranking demand:** no primary posting-frequency data found. The search budget ran out before targeted searches. UNVERIFIED.
- **Junior-specific frequency of eval and observability requirements:** only from secondary aggregators (JobsByCulture: evaluation "almost never mentioned in junior ones"; LogicStack "390 postings": evals in 56% of postings, about 1% junior, from a search snippet; the page body failed to load). UNVERIFIED.
- **Netflix L5 AI Observability & Agent Evaluation** posting details came from aggregator snippets (the fetch failed). UNVERIFIED.
- **Amplify 2026 full report** (fetch failed). Figures come from the AI Engineer World's Fair talk page summary.
- **Amplify 2025 "evals #1 pain point"** comes from talk-coverage snippets (n≈500, run with Latent Space, with acknowledged bias).
- **Datadog 2026** figures come via iTWire's report of the press release (the primary page timed out).
- **Lemon.io / Stack Overflow Blog** data comes from a hiring-marketplace vendor, with limited methodology detail.
- **Interview Query** data scientist postings analysis (rate-limited, not read).
- **"72% require LLM APIs" (3,449 postings)** and **"91% of ML Engineer postings ask for AI expertise / 3.6% GenAI-only"** come from secondary write-ups of InterviewStack and Dev.to data. Directional only.
- **The Lightcast agentic-AI blog date** is shown as "07.08.2026" (ambiguous between July 8 and August 7).

---

## Sources

**Labour market and hiring data**
- LinkedIn, Davos 2026 press release: https://news.linkedin.com/2026/2026-Davos-Press-Release
- CBS News, "This is the fastest-growing job for young workers, LinkedIn says" (Apr 2026): https://www.cbsnews.com/news/artificial-intelligence-entry-level-role-linkedin-study/
- Dice, LinkedIn fastest-growing roles 2026: https://www.dice.com/career-advice/ai-related-jobs-top-linkedins-fastest-growing-roles-list-for-2026
- SignalFire, State of Talent Report 2026: https://www.signalfire.com/blog/signalfire-state-of-talent-report-2026
- The Pragmatic Engineer, State of the job market 2026, part 1: https://newsletter.pragmaticengineer.com/p/state-of-the-job-market-2026
- The Pragmatic Engineer, part 2: https://newsletter.pragmaticengineer.com/p/the-job-market-in-2026-part-2
- The Pragmatic Engineer, part 2 section on AI/FDE: https://newsletter.pragmaticengineer.com/i/201325168/3-mobile-and-frontend-demand-drops-ai-and-fde-surges
- The Pragmatic Engineer, part 3, hiring managers and job seekers: https://newsletter.pragmaticengineer.com/p/tech-jobs-market-in-2026-part-3-hiring
- Stack Overflow Blog / Lemon.io, "Is AI really reshaping the developer market?" (Oct 22, 2026): https://stackoverflow.blog/2026/10/22/is-ai-really-reshaping-the-developer-market/
- Stack Overflow, 2026 Developer Survey results: https://stackoverflow.blog/2026/10/06/the-results-of-the-2026-developer-survey-are-here/
- Brynjolfsson, Chandar, Chen, "Canaries in the Coal Mine?": https://digitaleconomy.stanford.edu/publications/canaries-in-the-coal-mine/
- CNBC on Handshake Class of 2026 report (Apr 29, 2026): https://www.cnbc.com/2026/04/29/entry-level-jobs-calling-for-ai-skills-nearly-doubled-from-a-year-ago-report.html
- Lightcast, Four takeaways from the 2026 Stanford AI Index: https://lightcast.io/resources/blog/stanford-ai-2026
- Lightcast, Tracking the Agentic AI Explosion in Jobs: https://lightcast.io/blog/tracking-the-agentic-ai-explosion-in-jobs
- Stanford AI Index 2026, Chapter 4 Economy (PDF, not read in full): https://hai.stanford.edu/assets/files/ai_index_report_2026_chapter_4_economy.pdf

**Practitioner surveys**
- LangChain, State of Agent Engineering: https://langchain.com/state-of-agent-engineering
- Amplify Partners, 2026 State of AI Engineering (talk page): https://ai.engineer/talks/the-2026-state-of-ai-engineering-barr-yaron-amplify-partners
- Amplify Partners, 2026 AI Engineering Report (blog, fetch failed): https://www.amplifypartners.com/blog-posts/the-2026-ai-engineering-report
- Amplify Partners, 2025 AI Engineering Report: https://amplifypartners.com/blog-posts/the-2025-ai-engineering-report
- Theory / Tom Tunguz, AI in Practice Survey 2026: https://tomtunguz.com/ai-in-practice-survey-2026/
- Datadog, State of AI Engineering 2026 press release: https://www.datadoghq.com/newsroom/press-releases/datadog-state-of-ai-engineering-report-2026/
- iTWire coverage of the Datadog report: https://itwire.com/business-it-news/data/in-the-rush-to-scale-ai,-operational-limits-are-emerging,-datadog-report-finds.html
- dbt Labs, 2026 State of Analytics Engineering press release: https://www.getdbt.com/blog/new-dbt-labs-report-finds-ai-driven-acceleration-is-outpacing-trust-and-governance

**Job postings (primary or mirrors)**
- Google, Forward Deployed Engineer I, Applied AI, Google Cloud: https://jobs.anitab.org/companies/google-24698/jobs/80348707-forward-deployed-engineer-i-applied-ai-google-cloud
- Sierra, Software Engineer, Agent (New Grad 2027): https://4dayweek.io/job/software-engineer-agent-new-grad-2027-at-sierra-b54d0d7d
- Chalk, Forward Deployed Engineer, New Grad: https://jobs.generalcatalyst.com/companies/chalk-2/jobs/99614136-forward-deployed-engineer-new-grad
- LinkedIn, AI/ML Engineer Intern, Generative AI, PhD, Summer 2027: https://jobs.anitab.org/companies/linkedin-3-496a6401-d340-42f0-8d7a-d62312522866/jobs/100507591-ai-ml-engineer-intern-generative-ai-phd-summer-2027-mountain-view-ca
- Netflix, Software Engineer L5, AI Observability & Agent Evaluation (aggregator, UNVERIFIED details): https://www.showbizjobs.com/jobs/netflix-software-engineer-l5-ai-observability-agent-evaluation-remote/jid-d8qw0kd
- ByteDance/TikTok, ML Engineer Graduate 2026 Start (not fetched): https://www.themuse.com/jobs/tiktok/machine-learning-engineer-graduate-bric-2026-start-bsms

**Hiring-manager and practitioner writing**
- Louis-François Bouchard, "What I Look For When Hiring AI Engineers": https://www.louisbouchard.ai/what-i-look-for-when-hiring-ai-engineers/
- Hamel Husain, "Your AI Product Needs Evals" (2024): https://hamel.dev/blog/posts/evals/
- Hamel Husain and Shreya Shankar, advanced evals and error discovery (Lenny's Newsletter, Sep 2026): https://lennysnewsletter.com/p/advanced-evals-how-to-find-and-fix
- Hamel Husain, Automating Error Analysis: https://hamel.dev/notes/llm/ai-product-engineering/evals-error-analysis.html
- Arize, "AI evals are a data science problem" (title and snippet only): https://arize.com/blog/ai-evals-are-a-data-science-problem-what-most-teams-get-wrong/
- Dataquest, Best AI Projects to Build in 2026 (Jul 4, 2026): https://www.dataquest.io/blog/ai-projects/
- Statology, "What Titanic, Iris, and House Prices Say About Your Portfolio" (Jun 16, 2026): https://www.statology.org/what-titanic-iris-and-house-prices-say-about-your-portfolio/
- Zen van Riel, Top AI Portfolio Mistakes (Jun 25, 2026): https://zenvanriel.com/ai-engineer-blog/top-ai-portfolio-mistakes-engineers-make/
- Dawn Choo, 2026 vs 2025 Data Science job market (Mar 25, 2026): https://askdatadawn.substack.com/p/how-has-the-data-science-job-market

**Secondary posting analyses (directional only)**
- InterviewStack.io, Machine Learning Engineer Skills 2026: https://interviewstack.io/blog/machine-learning-engineer-skills-companies-want-2026
- CareerML, AI Agent Engineer Job Postings 2026 (aggregates Axial Search, JobsByCulture, Presenc): https://careerml.com/blog/2026-11-12-ai-agent-engineer-job-postings-skills-employers-list-in-2026/
- GenAI.online summary of the 3,449-posting analysis: https://genai.online/blog/ai-engineer-skills-companies-want-in-2026-3449-posting-analysis-source-summary-t
- Dev.to (InterviewStack author), 3,449-posting analysis: https://dev.to/gnana_6392e836fd500a957dc/ai-engineer-skills-companies-want-in-2026-3449-posting-analysis-5f9l
- Dev.to (InterviewStack author), "AI is rewriting the ML engineer job in 2026": https://dev.to/gnana_6392e836fd500a957dc/ai-is-rewriting-the-machine-learning-engineer-job-in-2026-50pi
- LogicStack, AI Engineer Roadmap 2026, 390 postings (body not retrievable): https://logicstack.org/blog/ai-engineer-roadmap-2026
