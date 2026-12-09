import React, { useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Code2,
  Copy,
  FileCode,
  FolderGit2,
  Loader2,
  MessageSquare,
  Network,
  Search,
  Sparkles,
} from "lucide-react";
import { apiExplainCode, apiSearchCode } from "../api";
import {
  AIExplanationResponse,
  Repository,
  SearchResultCodeChunk,
  User,
} from "../types";
import { ChatExplorer } from "./ChatExplorer";
import { ArchitectureWorkspace } from "./architecture/ArchitectureWorkspace";

interface AIIntelligenceHubProps {
  user: User | null;
  repositories: Repository[];
  selectedRepo: Repository | null;
  initialSubTab?: "chat" | "architecture" | "search";
  onSelectRepo: (repo: Repository | null) => void;
  onOpenAuth: (mode: "login" | "register") => void;
}

export const AIIntelligenceHub: React.FC<AIIntelligenceHubProps> = ({
  user,
  repositories,
  selectedRepo,
  initialSubTab = "chat",
  onSelectRepo,
  onOpenAuth,
}) => {
  const [subTab, setSubTab] = useState<"chat" | "architecture" | "search">(initialSubTab);

  // Codebase Search & Explain workspace state
  const [codeQuery, setCodeQuery] = useState("");
  const [searchingCode, setSearchingCode] = useState(false);
  const [explainingCode, setExplainingCode] = useState(false);
  const [codeChunks, setCodeChunks] = useState<SearchResultCodeChunk[]>([]);
  const [explanation, setExplanation] = useState<AIExplanationResponse | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [copiedIdx, setCopiedIdx] = useState<string | null>(null);

  React.useEffect(() => {
    setSubTab(initialSubTab);
  }, [initialSubTab]);

  const handleRunSearch = async (e?: React.FormEvent, overrideQuery?: string) => {
    e?.preventDefault();
    const q = (overrideQuery ?? codeQuery).trim();
    if (!q) return;

    if (!user) {
      onOpenAuth("login");
      return;
    }

    setSearchingCode(true);
    setSearchError(null);
    try {
      const results = await apiSearchCode(q, 8, selectedRepo?.id);
      setCodeChunks(results);
    } catch (err: any) {
      setSearchError(err.message || "Failed to search indexed codebase.");
    } finally {
      setSearchingCode(false);
    }
  };

  const handleRunExplain = async (overrideQuery?: string) => {
    const q = (overrideQuery ?? codeQuery).trim();
    if (!q) return;

    if (!user) {
      onOpenAuth("login");
      return;
    }

    setExplainingCode(true);
    setSearchError(null);
    try {
      const res = await apiExplainCode(q, selectedRepo?.id);
      setExplanation(res);
    } catch (err: any) {
      setSearchError(err.message || "Failed to generate grounded code explanation.");
    } finally {
      setExplainingCode(false);
    }
  };

  const handleCopy = (text: string, id: string) => {
    navigator.clipboard.writeText(text);
    setCopiedIdx(id);
    setTimeout(() => setCopiedIdx(null), 1800);
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "1.25rem" }}>
      {/* Unified AI Workspace Header */}
      <div className="lisso-card" style={{ padding: "1.25rem 1.5rem" }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "1rem",
            flexWrap: "wrap",
          }}
        >
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", marginBottom: "0.25rem" }}>
              <Sparkles size={17} color="var(--accent-primary-hover)" />
              <h1 style={{ fontFamily: "var(--font-display)", fontSize: "1.4rem", fontWeight: 800, letterSpacing: "-0.025em" }}>
                AI Intelligence Workspace
              </h1>
            </div>
            <p style={{ fontSize: "0.85rem", color: "var(--text-secondary)" }}>
              Repository-grounded Q&amp;A, interactive architecture diagrams, and semantic codebase search.
            </p>
          </div>

          {/* Repository Selector & Mode Switcher */}
          <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
              <FolderGit2 size={14} color="var(--text-muted)" />
              <select
                className="form-select"
                style={{ width: "auto", minWidth: "200px", borderRadius: "var(--radius-full)", padding: "0.42rem 0.9rem" }}
                value={selectedRepo?.id ?? ""}
                onChange={(e) => {
                  const id = e.target.value ? Number(e.target.value) : null;
                  onSelectRepo(repositories.find((r) => r.id === id) || null);
                }}
                aria-label="Select repository for AI Intelligence"
              >
                <option value="">All Connected Repositories</option>
                {repositories.map((repo) => (
                  <option key={repo.id} value={repo.id}>
                    {repo.full_name}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>

        {/* Sub-Tabs for Every AI Option */}
        <div className="tabs-nav" style={{ marginTop: "1.1rem", marginBottom: 0, borderBottom: "none", paddingBottom: 0 }}>
          <button
            type="button"
            className={`tab-btn ${subTab === "chat" ? "active" : ""}`}
            onClick={() => setSubTab("chat")}
          >
            <MessageSquare size={15} />
            <span>AI Assistant Chat</span>
          </button>
          <button
            type="button"
            className={`tab-btn ${subTab === "architecture" ? "active" : ""}`}
            onClick={() => setSubTab("architecture")}
          >
            <Network size={15} />
            <span>Architecture &amp; Mermaid</span>
          </button>
          <button
            type="button"
            className={`tab-btn ${subTab === "search" ? "active" : ""}`}
            onClick={() => setSubTab("search")}
          >
            <Search size={15} />
            <span>Codebase Search &amp; Explain</span>
          </button>
        </div>
      </div>

      {/* Active Sub-View */}
      {subTab === "chat" && (
        <ChatExplorer
          user={user}
          repositories={repositories}
          selectedRepo={selectedRepo}
          onSelectRepo={onSelectRepo}
          onOpenAuth={onOpenAuth}
        />
      )}

      {subTab === "architecture" && (
        <ArchitectureWorkspace
          repositories={repositories}
          selectedRepo={selectedRepo}
          onSelectRepo={(repo) => onSelectRepo(repo)}
        />
      )}

      {subTab === "search" && (
        <div className="lisso-card" style={{ padding: "1.65rem" }}>
          <form onSubmit={handleRunSearch} style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap", marginBottom: "1rem" }}>
            <div style={{ position: "relative", flex: 1, minWidth: "260px" }}>
              <Search
                size={16}
                style={{
                  position: "absolute",
                  left: "1rem",
                  top: "50%",
                  transform: "translateY(-50%)",
                  color: "var(--text-muted)",
                }}
              />
              <input
                type="text"
                className="form-input"
                style={{ paddingLeft: "2.6rem", height: "44px", borderRadius: "var(--radius-full)" }}
                placeholder="Ask a question or search code concepts (e.g. JWT authentication, issue triage flow)..."
                value={codeQuery}
                onChange={(e) => setCodeQuery(e.target.value)}
              />
            </div>

            <button type="submit" className="btn btn-secondary" disabled={searchingCode || !codeQuery.trim()}>
              {searchingCode ? <Loader2 size={15} className="spin" /> : <Search size={15} />}
              <span>Search Code</span>
            </button>

            <button
              type="button"
              className="btn btn-primary"
              disabled={explainingCode || !codeQuery.trim()}
              onClick={() => handleRunExplain()}
            >
              {explainingCode ? <Loader2 size={15} className="spin" /> : <Sparkles size={15} />}
              <span>Explain with Citations</span>
            </button>
          </form>

          {/* Suggested Queries */}
          {!explanation && codeChunks.length === 0 && !searchingCode && !explainingCode && (
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginBottom: "1rem" }}>
              {[
                "authentication and JWT validation",
                "repository synchronization workflow",
                "database models and relationships",
                "error handling across API routes",
              ].map((q) => (
                <button
                  key={q}
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => {
                    setCodeQuery(q);
                    handleRunSearch(undefined, q);
                  }}
                >
                  {q}
                </button>
              ))}
            </div>
          )}

          {searchError && (
            <div className="alert alert-danger">
              <AlertCircle size={16} />
              <span>{searchError}</span>
            </div>
          )}

          {/* Grounded AI Explanation Result */}
          {explanation && (
            <div
              style={{
                padding: "1.25rem",
                borderRadius: "var(--radius-md)",
                background: "#FAF6F4",
                border: "1px solid var(--border-subtle)",
                marginBottom: "1.25rem",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "0.75rem", flexWrap: "wrap", gap: "0.5rem" }}>
                <span className="badge badge-amber">
                  <Sparkles size={12} />
                  Evidence-Grounded Explanation
                </span>
                <span className={`badge ${explanation.evidence_sufficient ? "badge-open" : "badge-warning"}`}>
                  <CheckCircle2 size={12} />
                  {explanation.evidence_sufficient
                    ? `${explanation.citations.length} Verified Citations`
                    : "Limited Evidence"}
                </span>
              </div>

              <div style={{ whiteSpace: "pre-line", fontSize: "0.9rem", color: "var(--text-primary)", lineHeight: 1.65 }}>
                {explanation.answer}
              </div>

              {explanation.citations.length > 0 && (
                <div style={{ marginTop: "1rem", display: "flex", flexDirection: "column", gap: "0.65rem" }}>
                  <span style={{ fontSize: "0.72rem", fontWeight: 700, color: "var(--text-muted)", letterSpacing: "0.06em" }}>
                    FILE &amp; LINE CITATIONS
                  </span>
                  {explanation.citations.map((cite, idx) => (
                    <div key={`${cite.file_path}-${idx}`} className="ai-citation-card">
                      <div className="ai-citation-meta">
                        <span className="citation-path">
                          <FileCode size={13} color="var(--accent-primary-hover)" />
                          <strong>{cite.file_path}</strong>
                          <span className="citation-lines">L{cite.start_line}-L{cite.end_line}</span>
                        </span>
                        <button
                          type="button"
                          className="citation-copy-btn"
                          onClick={() => handleCopy(cite.snippet, `exp-${idx}`)}
                        >
                          {copiedIdx === `exp-${idx}` ? <Check size={12} color="var(--success)" /> : <Copy size={12} />}
                        </button>
                      </div>
                      <pre className="citation-snippet">
                        <code>{cite.snippet}</code>
                      </pre>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Code Search Chunks */}
          {codeChunks.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
              <span style={{ fontSize: "0.73rem", fontWeight: 700, color: "var(--text-muted)", letterSpacing: "0.06em" }}>
                MATCHING SOURCE CODE CHUNKS ({codeChunks.length})
              </span>
              {codeChunks.map((chunk) => (
                <div
                  key={chunk.id}
                  style={{
                    border: "1px solid var(--border-subtle)",
                    borderRadius: "var(--radius-md)",
                    overflow: "hidden",
                    background: "#FFFFFF",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      padding: "0.65rem 1rem",
                      background: "#FAF6F4",
                      borderBottom: "1px solid var(--border-subtle)",
                      gap: "0.5rem",
                      flexWrap: "wrap",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                      <Code2 size={14} color="var(--accent-primary-hover)" />
                      <strong style={{ fontFamily: "var(--font-mono)", fontSize: "0.8rem" }}>{chunk.file_path}</strong>
                      <span className="badge badge-label" style={{ fontFamily: "var(--font-mono)" }}>
                        L{chunk.start_line}-L{chunk.end_line}
                      </span>
                      <span className="badge badge-label">{chunk.repository_name}</span>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                      <span className="badge badge-open">
                        {Math.min(100, Math.round(chunk.relevance_score * 100))}% match
                      </span>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => handleCopy(chunk.content, `chunk-${chunk.id}`)}
                      >
                        {copiedIdx === `chunk-${chunk.id}` ? <Check size={12} /> : <Copy size={12} />}
                        <span>{copiedIdx === `chunk-${chunk.id}` ? "Copied" : "Copy"}</span>
                      </button>
                    </div>
                  </div>
                  <pre className="code-container" style={{ margin: 0, padding: "0.85rem 1rem", border: "none", borderRadius: 0, maxHeight: "220px" }}>
                    <code>{chunk.content}</code>
                  </pre>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
