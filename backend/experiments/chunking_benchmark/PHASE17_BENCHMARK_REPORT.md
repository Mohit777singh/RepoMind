# RepoMind Phase 1.9 – Post-Fix Nine-Strategy Benchmark Report

## 1. Executive Summary & Strategy Recommendation

This Phase 1.9 benchmark evaluated **9 chunking strategies** following the Phase 1.7 targeted fixes across the verified 16-file repository corpus (120,387 bytes, 3,110 lines) using **42 manually verified positive queries** (spanning 7 distinct technical categories) and **20 negative-control queries** targeting genuinely absent technologies.

### Key Findings:
- **Best Retrieval Quality**: **Markdown-Aware** achieved Recall@5 of 97.6%, and **Markdown-Aware** achieved MRR of 0.8194.
- **Phase 1.7 Defect Fix Impacts**:
  * **Python AST Class Context**: Propagating `# class {cls_context}` into method chunk content enables vector and subword matching for class-qualified queries.
  * **Hybrid Pre-Definition Comments**: Binding doc/header comments to upcoming `def`/`class`/decorators preserves explanatory context within the function chunk without treating `#` as markdown headings.
- **Known Limitation**: In `PythonASTChunker`, class-level assignments between methods in oversized classes are omitted when classes are decomposed into methods.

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
| **Python AST Feasibility** | 92.9% | 19.1% | 0.7798 | 0.6278 | 0.2548 |

---

## 4. Multi-Run Performance Distributions (10 Measured Repetitions)

| Strategy | Chunks | Avg Size | Overlap | Indexing Time (Median ± Stdev) | Embedding Time (Median ± Stdev) | Total Cost (Median ± Stdev) | Latency (Median ± Stdev) | Estimated Storage |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Baseline (Production)** | 186 | 654.0 c | 25.6 c | 16.8 ± 4.2 ms | 632.3 ± 100.3 ms | 653.1 ± 102.3 ms | 30.0 ± 6.6 ms | 550.7 KB |
| **Fixed-Size** | 186 | 771.8 c | 146.1 c | 15.4 ± 3.1 ms | 923.0 ± 57.0 ms | 945.0 ± 56.5 ms | 38.6 ± 1.4 ms | 599.4 KB |
| **Recursive Character** | 215 | 541.8 c | 0.0 c | 22.3 ± 3.6 ms | 762.8 ± 70.8 ms | 782.2 ± 70.7 ms | 39.6 ± 1.4 ms | 596.9 KB |
| **Code-Aware (No AST)** | 195 | 603.7 c | 0.0 c | 18.6 ± 6.6 ms | 726.9 ± 54.3 ms | 758.9 ± 56.0 ms | 36.4 ± 2.2 ms | 538.3 KB |
| **Markdown-Aware** | 154 | 761.0 c | 0.0 c | 20.6 ± 3.2 ms | 781.3 ± 70.4 ms | 802.5 ± 72.8 ms | 34.6 ± 3.1 ms | 471.9 KB |
| **Semantic (Similarity-Based)** | 230 | 507.2 c | 0.3 c | 680.4 ± 83.6 ms | 604.3 ± 63.3 ms | 1295.2 ± 117.7 ms | 32.9 ± 1.3 ms | 607.8 KB |
| **Legacy Production (Line-Based)** | 69 | 1983.5 c | 208.9 c | 11.6 ± 2.5 ms | 698.4 ± 46.0 ms | 709.1 ± 46.4 ms | 19.6 ± 0.7 ms | 316.4 KB |
| **Hybrid Language-Routed** | 198 | 594.7 c | 0.0 c | 16.1 ± 2.8 ms | 620.4 ± 49.9 ms | 638.9 ± 50.8 ms | 29.7 ± 1.1 ms | 539.2 KB |
| **Python AST Feasibility** | 172 | 687.7 c | 0.0 c | 45.8 ± 15.9 ms | 620.1 ± 24.3 ms | 676.2 ± 28.9 ms | 27.3 ± 1.1 ms | 501.5 KB |

---

## 5. Domain Category Breakdown (Recall@5 / MRR)

| Category | Baseline | Fixed | RecurChar | CodeAware | Markdown | Semantic | LegacyLine | Hybrid | PyAST |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Function Lookup** | 100% / 0.917 | 100% / 0.917 | 100% / 0.833 | 100% / 0.917 | 100% / 1.000 | 100% / 0.917 | 100% / 1.000 | 100% / 0.917 | 100% / 0.917 |
| **Class Lookup** | 83% / 0.589 | 83% / 0.611 | 83% / 0.667 | 67% / 0.556 | 100% / 0.750 | 100% / 0.631 | 67% / 0.500 | 83% / 0.617 | 67% / 0.556 |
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
- **Key Insight**: Deterministic 128-dimensional subword hashing produces non-zero background similarity (~0.20–0.26) on unrelated English terms, with occasional subword collisions reaching ~0.60–0.66. Hard thresholding should not be established until evaluated against larger validation sets.

---

## 7. Limitations & Uncertainty

- **Code-Aware Heuristics**: Relies on regex patterns and indentation depth. Deeply nested closures and JSX callbacks can be split with imperfect enclosing context.
- **Similarity-Based Semantic Chunking**: Evaluates local cosine distance between adjacent units using subword feature hashes, not deep bidirectional transformer attention. Indexing is ~30x–40x slower with little MRR advantage over syntax-aware splitting.
- **Python AST Class-Level Assignments**: In `PythonASTChunker`, class attributes declared between methods in oversized classes are omitted when decomposing into methods.
- **Legacy Line-Based Window**: Uses a 60-line sliding window with 10-line overlap (step=50 lines). Does not respect syntactic function boundaries or statement blocks.
- **Storage Estimation**: Storage reflects serialized JSON vectors + UTF-8 content bytes. Database indexing overhead in SQLite/PostgreSQL B-trees is not measured.
