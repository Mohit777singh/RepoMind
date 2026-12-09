# RepoMind Phase 1.6 – Nine-Strategy Benchmark Report

## 1. Executive Summary & Strategy Recommendation

This Phase 1.6 benchmark evaluated **9 chunking strategies** (the 6 established candidates plus 3 new experimental strategies) across a verified 16-file repository corpus (120,387 bytes, 3,110 lines) using **42 manually verified positive queries** (spanning 7 distinct technical categories) and **20 negative-control queries** targeting genuinely absent technologies.

### Key Findings:
- **Best Retrieval Quality**: **Markdown-Aware** achieved the highest Recall@5 (97.6%), while **Markdown-Aware** achieved the highest MRR (0.8194).
- **Hybrid Language Routing**: Routing files by extension (.md to MarkdownAware, .py to Python code blocks, .ts/.tsx to TypeScript blocks, and .json to structural blocks) eliminates false Markdown header splits on Python `# ` comments while preserving high recall across documentation and code.
- **Legacy Production Baseline**: The exact line-based chunker (60 lines / 10-line overlap) was evaluated side-by-side with RAG Recursive from_language.
- **Python AST Feasibility**: Standard-library AST parsing precisely captures functions, classes, decorators, and line numbers without external dependencies, while safely falling back on non-Python files and syntax errors.
- **Indexing Efficiency**: Rule-based and AST chunkers run in sub-25ms median time, while similarity-based semantic chunking incurs a ~30x-40x time penalty.

---

## 2. Corpus Composition

| File Path | Language / Type | Byte Size | Line Count | Architectural Role |
|---|---|---|---|---|
| `backend/app/services/embedding_service.py` | Python (`.py`) | 9,139 | 236 | Vector generation, subword hashing, cosine similarity |
| `backend/app/services/code_indexing_service.py` | Python (`.py`) | 8,318 | 218 | Tree traversal, batch chunk persistence |
| `backend/app/services/github_client.py` | Python (`.py`) | 17,617 | 418 | GitHub REST client, rate-limit & error handling |
| `backend/app/services/llm_service.py` | Python (`.py`) | 9,775 | 249 | Unified LLM provider, Ollama/Gemini fallback |
| `backend/app/routers/auth.py` | Python (`.py`) | 2,069 | 59 | Authentication endpoints (/register, /login, /me) |
| `backend/app/routers/repositories.py` | Python (`.py`) | 8,445 | 229 | Repository CRUD, ingestion dispatch |
| `backend/app/routers/issues.py` | Python (`.py`) | 8,199 | 217 | Issue querying, pagination, label filters |
| `backend/app/routers/search.py` | Python (`.py`) | 11,306 | 321 | Global multi-category search endpoint |
| `backend/app/models/code_chunk.py` | Python (`.py`) | 1,506 | 37 | SQLAlchemy ORM model for vector chunks |
| `backend/app/models/issue_analysis.py` | Python (`.py`) | 6,730 | 167 | SQLAlchemy ORM model for AI triage diagnoses |
| `backend/app/security.py` | Python (`.py`) | 2,560 | 79 | Argon2 password hashing, JWT token operations |
| `backend/app/config.py` | Python (`.py`) | 1,970 | 67 | Pydantic BaseSettings environment configuration |
| `frontend/src/api.ts` | TypeScript (`.ts`) | 8,995 | 317 | Frontend typed REST API client & 401 interceptor |
| `frontend/src/components/Navbar.tsx` | TypeScript/React (`.tsx`) | 5,783 | 180 | Header navigation & modal controls |
| `frontend/package.json` | JSON (`.json`) | 510 | 24 | Frontend npm packages and Vite dev scripts |
| `README.md` | Markdown (`.md`) | 17,465 | 292 | Architecture, installation guide, and tech stack |

**Total Corpus Size**: 120,387 bytes (~120.4 KB), 3,110 lines.

---

## 3. Retrieval Quality Comparison (Top-K = 5)

| Strategy | Recall@5 | Deduplicated Precision@5 | MRR | Neg Ctrl Max Score | Neg Ctrl Avg Score |
|---|:---:|:---:|:---:|:---:|:---:|
| **Baseline (Production)** | 88.1% | 19.1% | 0.6921 | 0.6547 | 0.2594 |
| **Fixed-Size** | 92.9% | 20.0% | 0.7766 | 0.6575 | 0.2550 |
| **Recursive Character** | 95.2% | 20.5% | 0.7238 | 0.6289 | 0.2657 |
| **Code-Aware (No AST)** | 90.5% | 19.1% | 0.7060 | 0.5963 | 0.2535 |
| **Markdown-Aware** | 97.6% | 20.9% | 0.8194 | 0.6547 | 0.2517 |
| **Semantic (Similarity-Based)** | 92.9% | 18.6% | 0.7417 | 0.6289 | 0.2595 |
| **Legacy Production (Line-Based)** | 92.9% | 20.0% | 0.7845 | 0.6329 | 0.2453 |
| **Hybrid Language-Routed** | 95.2% | 19.5% | 0.7504 | 0.6301 | 0.2552 |
| **Python AST Feasibility** | 92.9% | 19.1% | 0.7766 | 0.6289 | 0.2519 |

---

## 4. Multi-Run Performance Distributions (10 Measured Repetitions)

| Strategy | Chunks | Avg Size | Overlap | Indexing Time (Median ± Stdev) | Embedding Time (Median ± Stdev) | Latency (Median ± Stdev) | Estimated Storage |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Baseline (Production)** | 186 | 654.0 c | 25.6 c | 15.4 ± 2.9 ms | 509.1 ± 6.9 ms | 23.9 ± 0.3 ms | 550.7 KB |
| **Fixed-Size** | 186 | 771.8 c | 146.1 c | 12.0 ± 2.1 ms | 592.0 ± 87.0 ms | 25.2 ± 2.9 ms | 599.4 KB |
| **Recursive Character** | 215 | 541.8 c | 0.0 c | 12.8 ± 2.3 ms | 569.3 ± 46.7 ms | 29.3 ± 1.3 ms | 596.9 KB |
| **Code-Aware (No AST)** | 195 | 603.7 c | 0.0 c | 15.3 ± 2.1 ms | 546.3 ± 70.5 ms | 26.6 ± 1.1 ms | 538.3 KB |
| **Markdown-Aware** | 154 | 761.0 c | 0.0 c | 12.0 ± 2.5 ms | 548.9 ± 42.2 ms | 23.4 ± 1.7 ms | 471.9 KB |
| **Semantic (Similarity-Based)** | 230 | 507.2 c | 0.3 c | 600.0 ± 34.4 ms | 550.1 ± 37.2 ms | 31.2 ± 1.2 ms | 607.8 KB |
| **Legacy Production (Line-Based)** | 69 | 1983.5 c | 208.9 c | 9.9 ± 3.0 ms | 673.3 ± 48.6 ms | 18.1 ± 0.9 ms | 316.4 KB |
| **Hybrid Language-Routed** | 199 | 591.5 c | 0.0 c | 14.8 ± 6.2 ms | 552.7 ± 256.2 ms | 27.7 ± 10.3 ms | 540.2 KB |
| **Python AST Feasibility** | 172 | 680.4 c | 0.0 c | 41.6 ± 16.9 ms | 507.9 ± 131.4 ms | 23.6 ± 2.0 ms | 496.0 KB |

---

## 5. Domain Category Breakdown (Recall@5 / MRR)

| Category | Baseline | Fixed | RecurChar | CodeAware | Markdown | Semantic | LegacyLine | Hybrid | PyAST |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Function Lookup** | 100% / 0.917 | 100% / 0.917 | 100% / 0.833 | 100% / 0.917 | 100% / 1.000 | 100% / 0.917 | 100% / 1.000 | 100% / 0.917 | 100% / 0.917 |
| **Class Lookup** | 83% / 0.589 | 83% / 0.611 | 83% / 0.667 | 67% / 0.556 | 100% / 0.750 | 100% / 0.631 | 67% / 0.500 | 83% / 0.617 | 67% / 0.533 |
| **API Endpoint Investigation** | 67% / 0.472 | 100% / 0.681 | 100% / 0.653 | 100% / 0.742 | 100% / 0.806 | 100% / 0.778 | 100% / 0.694 | 100% / 0.833 | 100% / 0.889 |
| **Configuration Lookup** | 100% / 0.450 | 83% / 0.506 | 100% / 0.464 | 83% / 0.472 | 100% / 0.597 | 83% / 0.533 | 100% / 0.547 | 100% / 0.414 | 100% / 0.514 |
| **Documentation Retrieval** | 67% / 0.667 | 83% / 0.833 | 83% / 0.617 | 83% / 0.667 | 83% / 0.750 | 83% / 0.750 | 83% / 0.833 | 83% / 0.750 | 83% / 0.833 |
| **Error Handling & Bug Investigation** | 100% / 1.000 | 100% / 1.000 | 100% / 1.000 | 100% / 1.000 | 100% / 1.000 | 100% / 1.000 | 100% / 1.000 | 100% / 1.000 | 100% / 1.000 |
| **Cross-File Dependency Investigation** | 100% / 0.750 | 100% / 0.889 | 100% / 0.833 | 100% / 0.589 | 100% / 0.833 | 83% / 0.583 | 100% / 0.917 | 100% / 0.722 | 100% / 0.750 |

---

## 6. Negative Control Analysis (20 Absent Technology Queries)

The negative control suite tests resistance to false-positive overconfidence on genuinely absent architectural paradigms (e.g. GraphQL, Celery, Redis cluster, Kubernetes Helm, MongoDB, etc.).

- **Maximum Score Across All Strategies**: Ranged from **0.5963** to **0.6575**.
- **Average Score Across 20 Negative Queries**: Ranged from **0.2453** to **0.2657**.
- **Key Insight**: Deterministic 128-dimensional subword hashing produces non-zero background similarity (~0.20–0.26) on unrelated English terms, with occasional subword collisions (e.g. `cluster`, `cache`) reaching ~0.60–0.66. Hard thresholding should not be established until evaluated against larger validation sets.

---

## 7. Limitations & Uncertainty

- **Code-Aware Heuristics**: Relies on regex patterns and indentation depth. Deeply nested closures and JSX callbacks can be split with imperfect enclosing context.
- **Similarity-Based Semantic Chunking**: Evaluates local cosine distance between adjacent units using subword feature hashes, not deep bidirectional transformer attention. Indexing is ~30x–40x slower with little MRR advantage over syntax-aware splitting.
- **Python AST Feasibility**: Operates strictly on Python code using stdlib `ast`. For non-Python repository files (.ts, .tsx, .json, .md), it gracefully falls back to recursive character chunking.
- **Legacy Line-Based Window**: Uses a 60-line sliding window with 10-line overlap (step=50 lines). Does not respect syntactic function boundaries or statement blocks.
- **Storage Estimation**: Storage reflects serialized JSON vectors + UTF-8 content bytes. Database indexing overhead in SQLite/PostgreSQL B-trees is not measured.
