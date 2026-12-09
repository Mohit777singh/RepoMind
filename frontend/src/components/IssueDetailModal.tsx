import React, { useEffect, useState } from "react";
import { apiDiagnoseIssue, apiGetIssueAnalysis } from "../api";
import { Issue, IssueAnalysis } from "../types";
import {
  formatProviderSummary,
  getArtifactProviderBadges,
  getFallbackBadgeInfo,
} from "../utils/providerProvenance";
import {
  AlertCircle,
  Calendar,
  Check,
  CheckCircle2,
  Code2,
  Copy,
  Cpu,
  ExternalLink,
  FileCode,
  Lightbulb,
  Loader2,
  MessageSquare,
  RefreshCw,
  Sparkles,
  Tag,
  Terminal,
  User,
  Wrench,
  X,
} from "lucide-react";

const DIAGNOSIS_STAGES = [
  { id: 1, label: "Understanding Issue Context & Failure Signals", desc: "Extracting problem summary, error types, and stack trace frames" },
  { id: 2, label: "Retrieving Grounded Code Evidence", desc: "Hybrid semantic & FTS5 search across indexed repository files" },
  { id: 3, label: "Investigating Root Cause & Verifying Citations", desc: "Pinpointing failure mechanism and validating repository citations" },
  { id: 4, label: "Synthesizing Solution Plan, Patch & Tests", desc: "Formulating minimal fix, unified diff patch, and verification tests" },
];

interface IssueDetailModalProps {
  issue: Issue | null;
  onClose: () => void;
}

export const IssueDetailModal: React.FC<IssueDetailModalProps> = ({
  issue,
  onClose,
}) => {
  const [activeTab, setActiveTab] = useState<"details" | "diagnosis" | "solution">("details");
  const [analysis, setAnalysis] = useState<IssueAnalysis | null>(null);
  const [loadingAnalysis, setLoadingAnalysis] = useState(false);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [copiedPatch, setCopiedPatch] = useState(false);
  const [copiedTest, setCopiedTest] = useState(false);
  const [diagnosisStep, setDiagnosisStep] = useState<number>(0);

  useEffect(() => {
    if (!issue) {
      setAnalysis(null);
      setActiveTab("details");
      setAnalysisError(null);
      return;
    }

    // Auto-fetch existing analysis when issue opens
    let isCancelled = false;
    setLoadingAnalysis(true);
    setAnalysisError(null);

    apiGetIssueAnalysis(issue.id)
      .then((data) => {
        if (!isCancelled) setAnalysis(data);
      })
      .catch((err) => {
        if (!isCancelled) setAnalysisError(err.message);
      })
      .finally(() => {
        if (!isCancelled) setLoadingAnalysis(false);
      });

    return () => {
      isCancelled = true;
    };
  }, [issue]);

  if (!issue) return null;

  const handleRunDiagnosis = async () => {
    if (loadingAnalysis || !issue) return;
    setLoadingAnalysis(true);
    setAnalysisError(null);
    setDiagnosisStep(0);

    const stepTimer = setInterval(() => {
      setDiagnosisStep((prev) => (prev < 3 ? prev + 1 : prev));
    }, 14000);

    try {
      const result = await apiDiagnoseIssue(issue.id);
      setAnalysis(result);
    } catch (err: any) {
      setAnalysisError(err.message || "Failed to run diagnosis.");
    } finally {
      clearInterval(stepTimer);
      setLoadingAnalysis(false);
      setDiagnosisStep(0);
    }
  };

  const renderDiagnosisProgressCard = (title: string, subtitle: string) => (
    <div
      className="card"
      style={{
        padding: "2rem 1.5rem",
        backgroundColor: "rgba(15, 23, 42, 0.45)",
        border: "1px solid rgba(99, 102, 241, 0.25)",
        borderRadius: "var(--radius-md)",
        textAlign: "center",
        margin: "1rem 0",
      }}
    >
      <div style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", width: "48px", height: "48px", borderRadius: "50%", backgroundColor: "rgba(99, 102, 241, 0.15)", marginBottom: "1rem" }}>
        <Loader2 size={24} style={{ color: "#818cf8", animation: "spin 1.2s linear infinite" }} />
      </div>
      <h4 style={{ fontSize: "1rem", fontWeight: 700, color: "var(--text-primary)", marginBottom: "0.35rem" }}>
        {title}
      </h4>
      <p style={{ fontSize: "0.825rem", color: "var(--text-secondary)", maxWidth: "520px", margin: "0 auto 1.5rem auto" }}>
        {subtitle}
      </p>

      <div style={{ maxWidth: "540px", margin: "0 auto", textAlign: "left", display: "flex", flexDirection: "column", gap: "0.6rem" }}>
        {DIAGNOSIS_STAGES.map((stg, idx) => {
          const isDone = diagnosisStep > idx;
          const isCurrent = diagnosisStep === idx;
          return (
            <div
              key={stg.id}
              style={{
                display: "flex",
                alignItems: "center",
                gap: "0.75rem",
                padding: "0.55rem 0.85rem",
                borderRadius: "var(--radius-sm)",
                backgroundColor: isCurrent ? "rgba(99, 102, 241, 0.12)" : isDone ? "rgba(16, 185, 129, 0.06)" : "rgba(255, 255, 255, 0.02)",
                border: `1px solid ${isCurrent ? "rgba(99, 102, 241, 0.35)" : isDone ? "rgba(16, 185, 129, 0.25)" : "var(--border-color)"}`,
                transition: "all 0.3s ease",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "center", width: "20px", height: "20px", flexShrink: 0 }}>
                {isDone ? (
                  <CheckCircle2 size={16} color="#34d399" />
                ) : isCurrent ? (
                  <Loader2 size={14} style={{ color: "#a5b4fc", animation: "spin 1s linear infinite" }} />
                ) : (
                  <div style={{ width: "8px", height: "8px", borderRadius: "50%", backgroundColor: "var(--text-muted)", opacity: 0.4 }} />
                )}
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: "0.8rem", fontWeight: isCurrent ? 700 : 500, color: isCurrent ? "#a5b4fc" : isDone ? "var(--text-primary)" : "var(--text-muted)" }}>
                  {stg.label}
                </div>
                <div style={{ fontSize: "0.7rem", color: "var(--text-muted)", marginTop: "1px" }}>
                  {stg.desc}
                </div>
              </div>
            </div>
          );
        })}
      </div>

      <div style={{ marginTop: "1.25rem", fontSize: "0.75rem", color: "var(--text-muted)", display: "flex", alignItems: "center", justifyContent: "center", gap: "0.4rem" }}>
        <Sparkles size={13} color="#a5b4fc" />
        <span>Running LangGraph issue solver with local LLM grounded in indexed repository evidence</span>
      </div>
    </div>
  );

  const handleCopy = (text: string, type: "patch" | "test") => {
    navigator.clipboard.writeText(text);
    if (type === "patch") {
      setCopiedPatch(true);
      setTimeout(() => setCopiedPatch(false), 2000);
    } else {
      setCopiedTest(true);
      setTimeout(() => setCopiedTest(false), 2000);
    }
  };

  const getPriorityStyle = (priority?: string) => {
    switch (priority) {
      case "P0_CRITICAL":
        return { backgroundColor: "rgba(239, 68, 68, 0.15)", color: "#f87171", borderColor: "rgba(239, 68, 68, 0.4)" };
      case "P1_HIGH":
        return { backgroundColor: "rgba(245, 158, 11, 0.15)", color: "#fbbf24", borderColor: "rgba(245, 158, 11, 0.4)" };
      case "P2_MEDIUM":
        return { backgroundColor: "rgba(99, 102, 241, 0.15)", color: "#a5b4fc", borderColor: "rgba(99, 102, 241, 0.4)" };
      default:
        return { backgroundColor: "rgba(107, 114, 128, 0.15)", color: "#9ca3af", borderColor: "rgba(107, 114, 128, 0.4)" };
    }
  };

  const renderFieldProvenanceBadge = (source?: string, label?: string) => {
    if (source === "ai_validated") {
      return (
        <span
          className="badge"
          style={{
            backgroundColor: "rgba(16, 185, 129, 0.12)",
            color: "#34d399",
            border: "1px solid rgba(16, 185, 129, 0.35)",
            fontSize: "0.68rem",
            fontWeight: 600,
            padding: "0.15rem 0.45rem",
            display: "inline-flex",
            alignItems: "center",
            gap: "0.25rem",
          }}
          title={label ? `${label}: Inferred through AI semantic reasoning` : "Inferred through AI semantic reasoning"}
        >
          <Sparkles size={10} color="#34d399" />
          AI Inferred
        </span>
      );
    }
    if (source === "deterministic_fallback") {
      return (
        <span
          className="badge"
          style={{
            backgroundColor: "rgba(100, 116, 139, 0.12)",
            color: "#94a3b8",
            border: "1px solid rgba(100, 116, 139, 0.35)",
            fontSize: "0.68rem",
            fontWeight: 600,
            padding: "0.15rem 0.45rem",
          }}
          title={label ? `${label}: Derived from deterministic rule/regex fallback` : "Derived from deterministic rule/regex fallback"}
        >
          Rule-Based
        </span>
      );
    }
    if (source === "unavailable") {
      return (
        <span
          className="badge"
          style={{
            backgroundColor: "rgba(100, 116, 139, 0.08)",
            color: "var(--text-muted)",
            border: "1px solid rgba(100, 116, 139, 0.25)",
            fontSize: "0.68rem",
            fontWeight: 500,
            padding: "0.15rem 0.45rem",
          }}
          title={label ? `${label}: Unavailable` : "Unavailable"}
        >
          Unavailable
        </span>
      );
    }
    return null;
  };

  const renderTriageSourceBadge = (source?: string) => {
    if (!source) return null;
    if (source === "ai_langgraph") {
      return (
        <span
          className="badge"
          style={{
            backgroundColor: "rgba(16, 185, 129, 0.12)",
            color: "#34d399",
            border: "1px solid rgba(16, 185, 129, 0.35)",
            fontSize: "0.7rem",
            fontWeight: 600,
            display: "inline-flex",
            alignItems: "center",
            gap: "0.25rem",
          }}
          title="Triage generated via multi-node AI LangGraph workflow"
        >
          <Sparkles size={10} color="#34d399" />
          AI-Generated (LangGraph)
        </span>
      );
    }
    if (source === "partial_fallback") {
      return (
        <span
          className="badge"
          style={{
            backgroundColor: "rgba(245, 158, 11, 0.12)",
            color: "#fbbf24",
            border: "1px solid rgba(245, 158, 11, 0.35)",
            fontSize: "0.7rem",
            fontWeight: 600,
          }}
          title="Hybrid result combining partial AI reasoning and deterministic fallback"
        >
          Partial Fallback
        </span>
      );
    }
    if (source === "deterministic_fallback") {
      return (
        <span
          className="badge"
          style={{
            backgroundColor: "rgba(100, 116, 139, 0.12)",
            color: "#94a3b8",
            border: "1px solid rgba(100, 116, 139, 0.35)",
            fontSize: "0.7rem",
            fontWeight: 600,
          }}
          title="Result generated via deterministic heuristics and rule-based fallback"
        >
          Rule-Based Fallback
        </span>
      );
    }
    return (
      <span
        className="badge"
        style={{
          backgroundColor: "rgba(100, 116, 139, 0.12)",
          color: "#94a3b8",
          border: "1px solid rgba(100, 116, 139, 0.35)",
          fontSize: "0.7rem",
          fontWeight: 600,
        }}
      >
        {source}
      </span>
    );
  };

  const renderDiffLine = (line: string, idx: number) => {
    let color = "#cbd5e1";
    let bg = "transparent";

    if (line.startsWith("+") && !line.startsWith("+++")) {
      color = "#6ee7b7";
      bg = "rgba(16, 185, 129, 0.14)";
    } else if (line.startsWith("-") && !line.startsWith("---")) {
      color = "#fca5a5";
      bg = "rgba(239, 68, 68, 0.14)";
    } else if (line.startsWith("@@")) {
      color = "#93c5fd";
      bg = "rgba(59, 130, 246, 0.12)";
    } else if (line.startsWith("---") || line.startsWith("+++")) {
      color = "#c084fc";
      bg = "rgba(168, 85, 247, 0.12)";
    }

    return (
      <div
        key={idx}
        style={{
          padding: "2px 10px",
          backgroundColor: bg,
          color: color,
          fontFamily: "var(--font-mono)",
          fontSize: "0.8125rem",
          whiteSpace: "pre-wrap",
          wordBreak: "break-all",
          lineHeight: 1.5,
        }}
      >
        {line}
      </div>
    );
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        className="modal-content"
        onClick={(e) => e.stopPropagation()}
        style={{
          maxWidth: "880px",
          width: "95%",
          maxHeight: "90vh",
          display: "flex",
          flexDirection: "column",
          padding: "1.75rem",
        }}
      >
        {/* Modal Header */}
        <div className="modal-header" style={{ alignItems: "flex-start", gap: "1rem", flexShrink: 0 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginBottom: "0.45rem", flexWrap: "wrap" }}>
              <span
                className={`badge ${
                  issue.state.toLowerCase() === "open" ? "badge-open" : "badge-closed"
                }`}
              >
                {issue.state.toUpperCase()}
              </span>

              <span
                style={{
                  fontFamily: "var(--font-mono)",
                  color: "var(--text-muted)",
                  fontSize: "0.85rem",
                  fontWeight: 600,
                }}
              >
                #{issue.issue_number}
              </span>

              {/* Triage Badges if analyzed */}
              {analysis && (
                <>
                  <span
                    className="badge"
                    style={{
                      backgroundColor: "rgba(99, 102, 241, 0.14)",
                      color: "#a5b4fc",
                      border: "1px solid rgba(99, 102, 241, 0.35)",
                      textTransform: "capitalize",
                    }}
                  >
                    {(analysis.field_provenance?.category === "ai_validated" || (!analysis.field_provenance?.category && analysis.triage_source === "ai_langgraph")) && (
                      <Sparkles size={11} color="#818cf8" />
                    )}
                    {analysis.category.replace("_", " ")}
                  </span>
                  <span
                    className="badge"
                    style={getPriorityStyle(analysis.priority)}
                  >
                    {analysis.priority}
                  </span>
                  {renderTriageSourceBadge(analysis.triage_source)}
                  {analysis.llm_provider && (
                    <span
                      className="badge"
                      style={{
                        backgroundColor: "rgba(255, 255, 255, 0.05)",
                        color: "var(--text-secondary)",
                        border: "1px solid var(--border-subtle)",
                        fontSize: "0.7rem",
                      }}
                      title={`LLM Provider: ${formatProviderSummary(analysis) || analysis.llm_provider}`}
                    >
                      Provider: {formatProviderSummary(analysis)}
                    </span>
                  )}
                  {(() => {
                    const fallbackBadge = getFallbackBadgeInfo(analysis);
                    if (!fallbackBadge) return null;
                    return (
                      <span
                        className="badge"
                        style={{
                          backgroundColor: "rgba(245, 158, 11, 0.12)",
                          color: "#fbbf24",
                          border: "1px solid rgba(245, 158, 11, 0.35)",
                          fontSize: "0.7rem",
                          fontWeight: 600,
                        }}
                        title={fallbackBadge.title}
                      >
                        {fallbackBadge.label}
                      </span>
                    );
                  })()}
                </>
              )}
            </div>

            <h2 className="modal-title" style={{ fontSize: "1.25rem", lineHeight: 1.4, wordBreak: "break-word" }}>
              {issue.title}
            </h2>
          </div>

          <button className="close-btn" onClick={onClose} aria-label="Close dialog">
            <X size={18} />
          </button>
        </div>

        {/* Tab Navigation */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.5rem",
            borderBottom: "1px solid var(--border-subtle)",
            paddingBottom: "0.5rem",
            marginBottom: "1.25rem",
            flexShrink: 0,
            flexWrap: "wrap",
          }}
        >
          {/* Tab 1: Details */}
          <button
            onClick={() => setActiveTab("details")}
            style={{
              padding: "0.45rem 0.9rem",
              background: activeTab === "details" ? "var(--bg-elevated)" : "transparent",
              color: activeTab === "details" ? "var(--text-primary)" : "var(--text-secondary)",
              border: activeTab === "details" ? "1px solid var(--border-color)" : "1px solid transparent",
              borderRadius: "var(--radius-sm)",
              cursor: "pointer",
              fontWeight: 500,
              fontSize: "0.825rem",
              display: "flex",
              alignItems: "center",
              gap: "0.4rem",
              transition: "all var(--transition-fast)",
            }}
          >
            <span>Issue Details</span>
          </button>

          {/* Tab 2: Diagnosis */}
          <button
            onClick={() => setActiveTab("diagnosis")}
            style={{
              padding: "0.45rem 0.9rem",
              background:
                activeTab === "diagnosis"
                  ? "linear-gradient(135deg, rgba(99, 102, 241, 0.2), rgba(139, 92, 246, 0.2))"
                  : "transparent",
              color: activeTab === "diagnosis" ? "var(--accent-primary)" : "var(--text-secondary)",
              border:
                activeTab === "diagnosis"
                  ? "1px solid rgba(99, 102, 241, 0.5)"
                  : "1px solid transparent",
              borderRadius: "var(--radius-sm)",
              cursor: "pointer",
              fontWeight: 600,
              fontSize: "0.825rem",
              display: "flex",
              alignItems: "center",
              gap: "0.4rem",
              transition: "all var(--transition-fast)",
            }}
          >
            <Cpu size={14} color="#818cf8" />
            <span>AI Diagnostic Inspector</span>
            {analysis && (
              <span
                style={{
                  fontSize: "0.675rem",
                  padding: "1px 6px",
                  borderRadius: "var(--radius-full)",
                  backgroundColor: "#6366f1",
                  color: "#ffffff",
                  fontWeight: 700,
                }}
              >
                Ready
              </span>
            )}
          </button>

          {/* Tab 3: Proposed Solution */}
          <button
            onClick={() => setActiveTab("solution")}
            style={{
              padding: "0.45rem 0.9rem",
              background:
                activeTab === "solution"
                  ? "linear-gradient(135deg, rgba(16, 185, 129, 0.2), rgba(99, 102, 241, 0.2))"
                  : "transparent",
              color: activeTab === "solution" ? "var(--success-text)" : "var(--text-secondary)",
              border:
                activeTab === "solution"
                  ? "1px solid rgba(16, 185, 129, 0.5)"
                  : "1px solid transparent",
              borderRadius: "var(--radius-sm)",
              cursor: "pointer",
              fontWeight: 600,
              fontSize: "0.825rem",
              display: "flex",
              alignItems: "center",
              gap: "0.4rem",
              transition: "all var(--transition-fast)",
            }}
          >
            <Wrench size={14} color="#34d399" />
            <span>Proposed Solution</span>
            {(analysis?.proposed_code_patch || (analysis?.implementation_steps && analysis.implementation_steps.length > 0) || analysis?.fix_target_file || analysis?.solution_summary || analysis?.patch_explanation) && (
              <span
                style={{
                  fontSize: "0.675rem",
                  padding: "1px 6px",
                  borderRadius: "var(--radius-full)",
                  backgroundColor: "#10b981",
                  color: "#ffffff",
                  fontWeight: 700,
                }}
              >
                Ready
              </span>
            )}
          </button>
        </div>

        {/* Modal Scrollable Body */}
        <div style={{ flex: 1, overflowY: "auto", paddingRight: "0.25rem" }}>
          {activeTab === "details" ? (
            <>
              {/* Metadata Bar */}
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "1.25rem",
                  flexWrap: "wrap",
                  padding: "0.75rem 1rem",
                  backgroundColor: "rgba(255, 255, 255, 0.03)",
                  borderRadius: "var(--radius-sm)",
                  border: "1px solid var(--border-subtle)",
                  marginBottom: "1.25rem",
                  fontSize: "0.8125rem",
                  color: "var(--text-secondary)",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                  <User size={14} color="#818cf8" />
                  <span>
                    Author: <strong style={{ color: "var(--text-primary)" }}>{issue.author || "Unknown"}</strong>
                  </span>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                  <Calendar size={14} color="var(--text-muted)" />
                  <span>{new Date(issue.created_at).toLocaleString()}</span>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                  <MessageSquare size={14} color="var(--text-muted)" />
                  <span>{issue.comments_count} Comments</span>
                </div>

                <a
                  href={issue.html_url}
                  target="_blank"
                  rel="noreferrer"
                  style={{
                    marginLeft: "auto",
                    display: "flex",
                    alignItems: "center",
                    gap: "0.35rem",
                    color: "var(--accent-primary)",
                    textDecoration: "none",
                    fontWeight: 500,
                  }}
                >
                  <span>View on GitHub</span>
                  <ExternalLink size={13} />
                </a>
              </div>

              {/* Labels Section */}
              {issue.labels && issue.labels.length > 0 && (
                <div style={{ marginBottom: "1.25rem" }}>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "0.35rem",
                      marginBottom: "0.5rem",
                      fontSize: "0.75rem",
                      fontWeight: 600,
                      color: "var(--text-muted)",
                      letterSpacing: "0.04em",
                      textTransform: "uppercase",
                    }}
                  >
                    <Tag size={12} />
                    <span>Labels</span>
                  </div>
                  <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                    {issue.labels.map((lbl, idx) => {
                      const name = typeof lbl === "string" ? lbl : lbl.name;
                      const color = typeof lbl === "string" ? "4b5563" : lbl.color || "4b5563";
                      return (
                        <span
                          key={idx}
                          className="badge badge-label"
                          style={{
                            backgroundColor: `#${color}18`,
                            color: `#${color}`,
                            borderColor: `#${color}40`,
                          }}
                        >
                          {name}
                        </span>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Issue Description Body */}
              <div>
                <div
                  style={{
                    fontSize: "0.75rem",
                    color: "var(--text-muted)",
                    marginBottom: "0.5rem",
                    fontWeight: 600,
                    letterSpacing: "0.04em",
                    textTransform: "uppercase",
                  }}
                >
                  Description
                </div>

                <div
                  style={{
                    backgroundColor: "rgba(255, 255, 255, 0.02)",
                    border: "1px solid var(--border-subtle)",
                    borderRadius: "var(--radius-sm)",
                    padding: "1rem",
                    fontSize: "0.875rem",
                    color: "var(--text-primary)",
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-word",
                    lineHeight: 1.6,
                    maxHeight: "360px",
                    overflowY: "auto",
                  }}
                >
                  {issue.body || "No description provided."}
                </div>
              </div>
            </>
          ) : activeTab === "diagnosis" ? (
            <div>
              {/* Diagnosis Header Controls */}
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  marginBottom: "1.25rem",
                  flexWrap: "wrap",
                  gap: "0.75rem",
                }}
              >
                <div>
                  <h3 style={{ fontSize: "1.05rem", fontWeight: 700 }}>Issue Triage & Evidence Analysis</h3>
                  <p style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>
                    Type-aware issue analysis, evidence-based priority triage, and 4-way source separation
                  </p>
                </div>

                <button
                  className="btn btn-primary btn-sm"
                  onClick={handleRunDiagnosis}
                  disabled={loadingAnalysis}
                >
                  {loadingAnalysis ? (
                    <>
                      <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} />
                      <span>Diagnosing...</span>
                    </>
                  ) : (
                    <>
                      <RefreshCw size={13} />
                      <span>{analysis ? "Re-run Triage" : "Run Triage"}</span>
                    </>
                  )}
                </button>
              </div>

              {analysisError && (
                <div className="alert alert-danger">
                  <AlertCircle size={16} style={{ flexShrink: 0, marginTop: "2px" }} />
                  <div>{analysisError}</div>
                </div>
              )}

              {loadingAnalysis && !analysis && (
                renderDiagnosisProgressCard(
                  "Diagnosing Issue & Investigating Root Cause...",
                  "Extracting failure mechanisms, performing hybrid retrieval, and validating repository citations."
                )
              )}

              {!loadingAnalysis && !analysis && (
                <div className="empty-state" style={{ padding: "3rem 1.5rem" }}>
                  <Cpu size={36} className="empty-state-icon" />
                  <h4 className="empty-state-title">No Triage Report Available</h4>
                  <p className="empty-state-desc">
                    Run triage to classify the issue and inspect available evidence. Repository files are shown only when matching indexed source is found.
                  </p>
                  <button className="btn btn-primary btn-sm" onClick={handleRunDiagnosis} disabled={loadingAnalysis}>
                    <Sparkles size={14} />
                    <span>Run Triage</span>
                  </button>
                </div>
              )}

              {analysis && (
                <div style={{ display: "flex", flexDirection: "column", gap: "1.25rem" }}>
                  {/* Field-Level Provenance Summary Bar */}
                  {analysis.field_provenance && Object.keys(analysis.field_provenance).length > 0 && (
                    <div
                      className="card"
                      style={{
                        padding: "0.65rem 0.9rem",
                        backgroundColor: "rgba(15, 23, 42, 0.4)",
                        border: "1px solid var(--border-color)",
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        flexWrap: "wrap",
                        gap: "0.5rem",
                      }}
                    >
                      <span style={{ fontSize: "0.725rem", color: "var(--text-muted)", fontWeight: 600 }}>
                        Field Provenance:
                      </span>
                      <div style={{ display: "flex", gap: "0.6rem", flexWrap: "wrap", alignItems: "center" }}>
                        {analysis.field_provenance.category && (
                          <span style={{ fontSize: "0.72rem", color: "var(--text-secondary)" }}>
                            Category: {renderFieldProvenanceBadge(analysis.field_provenance.category)}
                          </span>
                        )}
                        {analysis.field_provenance.priority && (
                          <span style={{ fontSize: "0.72rem", color: "var(--text-secondary)" }}>
                            Priority: {renderFieldProvenanceBadge(analysis.field_provenance.priority)}
                          </span>
                        )}
                        {analysis.field_provenance.priority_rationale && (
                          <span style={{ fontSize: "0.72rem", color: "var(--text-secondary)" }}>
                            Rationale: {renderFieldProvenanceBadge(analysis.field_provenance.priority_rationale)}
                          </span>
                        )}
                        {analysis.field_provenance.root_cause && (
                          <span style={{ fontSize: "0.72rem", color: "var(--text-secondary)" }}>
                            Root Cause: {renderFieldProvenanceBadge(analysis.field_provenance.root_cause)}
                          </span>
                        )}
                        {analysis.field_provenance.recommended_solution && (
                          <span style={{ fontSize: "0.72rem", color: "var(--text-secondary)" }}>
                            Solution: {renderFieldProvenanceBadge(analysis.field_provenance.recommended_solution)}
                          </span>
                        )}
                      </div>
                    </div>
                  )}

                  {/* Overview Cards Grid */}
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
                      gap: "0.75rem",
                    }}
                  >
                    <div className="card" style={{ padding: "0.85rem 1rem" }}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                        <span style={{ fontSize: "0.725rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em" }}>
                          Classification
                        </span>
                        {renderFieldProvenanceBadge(analysis.field_provenance?.category, "Category")}
                      </div>
                      <div style={{ fontSize: "0.95rem", fontWeight: 700, marginTop: "0.25rem", textTransform: "capitalize" }}>
                        {analysis.category.replace("_", " ")}
                      </div>
                      <span style={{ fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                        {analysis.triage_source === "ai_langgraph"
                          ? "AI semantic reasoning via LangGraph"
                          : analysis.triage_source === "partial_fallback"
                          ? "Partial AI reasoning with deterministic fallback"
                          : analysis.triage_source === "deterministic_fallback"
                          ? "Rule-based classification; score is not a probability"
                          : "Issue classification from repository analysis"}
                      </span>
                    </div>

                    <div className="card" style={{ padding: "0.85rem 1rem" }}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                        <span style={{ fontSize: "0.725rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em" }}>
                          Priority Triage
                        </span>
                        {renderFieldProvenanceBadge(analysis.field_provenance?.priority, "Priority")}
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", marginTop: "0.25rem", flexWrap: "wrap" }}>
                        <span className="badge" style={getPriorityStyle(analysis.priority)}>
                          {analysis.priority}
                        </span>
                        {renderTriageSourceBadge(analysis.triage_source)}
                      </div>
                      <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                        Model: {analysis.model_version}
                      </span>
                      {analysis.llm_provider && (
                        <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", display: "block", marginTop: "0.2rem" }}>
                          Provider: {formatProviderSummary(analysis)}
                        </span>
                      )}
                      {(() => {
                        const fallbackBadge = getFallbackBadgeInfo(analysis);
                        const artifactBadges = getArtifactProviderBadges(analysis);
                        return (
                          <>
                            {fallbackBadge && (
                              <div style={{ marginTop: "0.25rem" }}>
                                <span
                                  className="badge"
                                  style={{
                                    backgroundColor: "rgba(245, 158, 11, 0.12)",
                                    color: "#fbbf24",
                                    border: "1px solid rgba(245, 158, 11, 0.35)",
                                    fontSize: "0.68rem",
                                    fontWeight: 600,
                                  }}
                                  title={fallbackBadge.title}
                                >
                                  {fallbackBadge.label}
                                </span>
                              </div>
                            )}
                            {artifactBadges.length > 0 && (
                              <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", marginTop: "0.35rem" }}>
                                {artifactBadges.map((item) => (
                                  <span
                                    key={item.key}
                                    style={{
                                      fontSize: "0.68rem",
                                      color: "var(--text-secondary)",
                                      padding: "0.1rem 0.4rem",
                                      borderRadius: "4px",
                                      border: "1px solid var(--border-subtle)",
                                      backgroundColor: "rgba(255, 255, 255, 0.03)",
                                    }}
                                    title={`${item.label} generated by ${item.provider}${item.model ? ` (${item.model})` : ""}`}
                                  >
                                    {item.label}: {item.provider}{item.isFallback ? " (fallback)" : ""}
                                  </span>
                                ))}
                              </div>
                            )}
                          </>
                        );
                      })()}
                      {analysis.priority_rationale && (
                        <div style={{ marginTop: "0.35rem" }}>
                          <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", marginBottom: "0.2rem" }}>
                            <span style={{ fontSize: "0.7rem", color: "var(--text-muted)", fontWeight: 600 }}>
                              Rationale:
                            </span>
                            {renderFieldProvenanceBadge(analysis.field_provenance?.priority_rationale, "Rationale")}
                          </div>
                          <span style={{ display: "block", fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                            {analysis.priority_rationale}
                          </span>
                        </div>
                      )}
                    </div>

                    <div className="card" style={{ padding: "0.85rem 1rem" }}>
                      <span style={{ fontSize: "0.725rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em" }}>
                        Signals Detected
                      </span>
                      <div style={{ display: "flex", gap: "0.4rem", marginTop: "0.35rem", flexWrap: "wrap" }}>
                        <span
                          className={`badge ${
                            analysis.stack_trace_detected ? "badge-open" : "badge-label"
                          }`}
                          style={{ fontSize: "0.7rem" }}
                        >
                          Stack Trace: {analysis.stack_trace_detected ? "Yes" : "No"}
                        </span>
                        <span
                          className={`badge ${
                            analysis.reproduction_steps_detected ? "badge-open" : "badge-label"
                          }`}
                          style={{ fontSize: "0.7rem" }}
                        >
                          Repro Steps: {analysis.reproduction_steps_detected ? "Yes" : "No"}
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Issue Analysis & Evidence (Type-Aware) */}
                  {analysis.root_cause_hypothesis && (
                    <div
                      className="card"
                      style={{
                        padding: "1.1rem 1.25rem",
                        backgroundColor: "rgba(99, 102, 241, 0.08)",
                        border: "1px solid rgba(99, 102, 241, 0.25)",
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "0.5rem", flexWrap: "wrap", gap: "0.5rem" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                          <Lightbulb size={16} color="#818cf8" />
                          <span style={{ fontSize: "0.875rem", fontWeight: 700, color: "#a5b4fc" }}>
                            Issue Analysis & Evidence
                          </span>
                          {renderFieldProvenanceBadge(analysis.field_provenance?.root_cause, "Root Cause")}
                        </div>
                        <span
                          className="badge"
                          style={{
                            fontSize: "0.7rem",
                            backgroundColor: "rgba(99, 102, 241, 0.18)",
                            color: "#c7d2fe",
                            border: "1px solid rgba(99, 102, 241, 0.4)",
                            textTransform: "capitalize",
                          }}
                        >
                          {analysis.category === "bug"
                            ? "Suspected Root Cause & Mechanism"
                            : analysis.category === "documentation"
                            ? "Documentation Clarification"
                            : analysis.category === "feature_request"
                            ? "Requirements & Architecture"
                            : analysis.category === "question"
                            ? "Evidence-Backed Answer"
                            : "Optimization Analysis"}
                        </span>
                      </div>
                      <p style={{ fontSize: "0.85rem", color: "var(--text-primary)", lineHeight: 1.6, whiteSpace: "pre-wrap" }}>
                        {analysis.root_cause_hypothesis}
                      </p>
                    </div>
                  )}

                  {/* 4-Way Evidence Breakdown Section */}
                  <div>
                    <div style={{ marginBottom: "0.6rem" }}>
                      <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em", fontWeight: 700 }}>
                        Four-Way Evidence Breakdown
                      </span>
                      <p style={{ fontSize: "0.75rem", color: "var(--text-secondary)", margin: "0.15rem 0 0" }}>
                        Separating reporter claims, repository-verified facts with citations, AI hypotheses, and unknowns
                      </p>
                    </div>

                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: "0.75rem" }}>
                      {/* 1. Reporter-Provided Claims */}
                      <div className="card" style={{ padding: "0.85rem 1rem", borderLeft: "3px solid #38bdf8" }}>
                        <strong style={{ color: "#38bdf8", fontSize: "0.82rem", display: "block", marginBottom: "0.4rem" }}>
                          1. Reporter-Provided Claims
                        </strong>
                        {(analysis.reporter_claims && analysis.reporter_claims.length > 0) ? (
                          <ul style={{ margin: 0, paddingLeft: "1.1rem", color: "var(--text-secondary)", fontSize: "0.78rem" }}>
                            {analysis.reporter_claims.slice(0, 6).map((claim, idx) => (
                              <li key={idx} style={{ marginBottom: "0.25rem" }}>
                                <strong>{claim.label}:</strong> {claim.url ? <a href={claim.url} target="_blank" rel="noreferrer">{claim.value}</a> : claim.value}
                              </li>
                            ))}
                          </ul>
                        ) : analysis.issue_facts?.length > 0 ? (
                          <ul style={{ margin: 0, paddingLeft: "1.1rem", color: "var(--text-secondary)", fontSize: "0.78rem" }}>
                            {analysis.issue_facts.slice(0, 6).map((fact, index) => (
                              <li key={`${fact.kind}-${index}`} style={{ marginBottom: "0.25rem" }}>
                                <strong>{fact.label}:</strong> {fact.url ? <a href={fact.url} target="_blank" rel="noreferrer">{fact.value}</a> : fact.value}
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>No specific claims parsed.</span>
                        )}
                      </div>

                      {/* 2. Repository-Verified Facts (Corroborated) */}
                      <div className="card" style={{ padding: "0.85rem 1rem", borderLeft: "3px solid #34d399" }}>
                        <strong style={{ color: "#34d399", fontSize: "0.82rem", display: "block", marginBottom: "0.4rem" }}>
                          2. Repository-Verified Facts (Citations)
                        </strong>
                        {analysis.repository_evidence?.length > 0 ? (
                          <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem" }}>
                            {analysis.repository_evidence.slice(0, 3).map((ev, index) => (
                              <div key={`${ev.file_path}-${ev.start_line}-${index}`} style={{ fontSize: "0.76rem" }}>
                                <code style={{ color: "#6ee7b7", fontSize: "0.76rem", fontWeight: 600 }}>
                                  {ev.file_path}:L{ev.start_line}-L{ev.end_line}
                                </code>
                                {ev.matched_terms?.length > 0 && (
                                  <span style={{ color: "var(--text-muted)", fontSize: "0.7rem", marginLeft: "0.3rem" }}>
                                    (terms: {ev.matched_terms.join(", ")})
                                  </span>
                                )}
                                <pre className="code-container" style={{ margin: "0.25rem 0 0", padding: "0.35rem 0.5rem", fontSize: "0.725rem", maxHeight: "110px", overflow: "auto" }}>
                                  {ev.snippet}
                                </pre>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                            No matching source evidence indexed in repository yet.
                          </span>
                        )}
                      </div>

                      {/* 3. AI Hypotheses (Unverified) */}
                      <div className="card" style={{ padding: "0.85rem 1rem", borderLeft: "3px solid #a78bfa" }}>
                        <strong style={{ color: "#a78bfa", fontSize: "0.82rem", display: "block", marginBottom: "0.4rem" }}>
                          3. AI Hypotheses (Unverified)
                        </strong>
                        {analysis.ai_hypotheses && analysis.ai_hypotheses.length > 0 ? (
                          <ul style={{ margin: 0, paddingLeft: "1.1rem", color: "var(--text-secondary)", fontSize: "0.78rem" }}>
                            {analysis.ai_hypotheses.map((hyp, i) => (
                              <li key={i} style={{ marginBottom: "0.25rem" }}>{hyp}</li>
                            ))}
                          </ul>
                        ) : (
                          <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--text-secondary)", lineHeight: 1.4 }}>
                            {analysis.root_cause_hypothesis?.slice(0, 220) || "Hypothesis requires repository verification."}
                          </p>
                        )}
                      </div>

                      {/* 4. Unknowns & Missing Context */}
                      <div className="card" style={{ padding: "0.85rem 1rem", borderLeft: "3px solid #f59e0b" }}>
                        <strong style={{ color: "#fbbf24", fontSize: "0.82rem", display: "block", marginBottom: "0.4rem" }}>
                          4. Unknowns & Missing Context
                        </strong>
                        {(analysis.unknowns && analysis.unknowns.length > 0) ? (
                          <ul style={{ margin: 0, paddingLeft: "1.1rem", color: "var(--text-secondary)", fontSize: "0.78rem" }}>
                            {analysis.unknowns.map((unk, i) => (
                              <li key={i} style={{ marginBottom: "0.25rem" }}>{unk}</li>
                            ))}
                          </ul>
                        ) : analysis.assumptions?.length > 0 ? (
                          <ul style={{ margin: 0, paddingLeft: "1.1rem", color: "var(--text-secondary)", fontSize: "0.78rem" }}>
                            {analysis.assumptions.map((assumption, index) => (
                              <li key={index} style={{ marginBottom: "0.25rem" }}>{assumption}</li>
                            ))}
                          </ul>
                        ) : (
                          <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>None identified.</span>
                        )}
                      </div>
                    </div>
                  </div>

                  <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                    Repository source index: <strong>{analysis.repository_index_status || "unknown"}</strong>
                    {analysis.repository_indexed_at && ` (updated ${new Date(analysis.repository_indexed_at).toLocaleString()})`}
                  </div>

                  {/* Affected Subsystems */}
                  {analysis.affected_components && analysis.affected_components.length > 0 && (
                    <div>
                      <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em", display: "block", marginBottom: "0.4rem" }}>
                        Affected Components & Modules
                      </span>
                      <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                        {analysis.affected_components.map((c, i) => (
                          <span
                            key={i}
                            className="badge badge-label"
                            style={{
                              fontFamily: "var(--font-mono)",
                              fontSize: "0.75rem",
                              backgroundColor: "rgba(255, 255, 255, 0.04)",
                            }}
                          >
                            {c}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Extracted Stack Trace */}
                  {analysis.extracted_stack_trace && (
                    <div>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", marginBottom: "0.4rem" }}>
                        <Terminal size={14} color="#f59e0b" />
                        <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em", fontWeight: 600 }}>
                          Extracted Stack Trace
                        </span>
                      </div>
                      <div className="code-container" style={{ padding: "0.75rem 1rem", maxHeight: "200px" }}>
                        <pre style={{ margin: 0, color: "#fca5a5" }}>{analysis.extracted_stack_trace}</pre>
                      </div>
                    </div>
                  )}

                  {/* Actionable Recommendations */}
                  {analysis.recommendations && analysis.recommendations.length > 0 && (
                    <div>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "0.5rem", flexWrap: "wrap", gap: "0.5rem" }}>
                        <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em", fontWeight: 600 }}>
                          Actionable Recommendations
                        </span>
                        {renderFieldProvenanceBadge(analysis.field_provenance?.recommended_solution, "Recommendations")}
                      </div>
                      <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem" }}>
                        {analysis.recommendations.map((rec, i) => (
                          <div
                            key={i}
                            className="card"
                            style={{
                              padding: "0.75rem 1rem",
                              display: "flex",
                              alignItems: "flex-start",
                              gap: "0.75rem",
                            }}
                          >
                            <div
                              style={{
                                width: "6px",
                                height: "6px",
                                borderRadius: "50%",
                                backgroundColor:
                                  rec.severity === "critical"
                                    ? "#ef4444"
                                    : rec.severity === "warning"
                                    ? "#f59e0b"
                                    : "#38bdf8",
                                marginTop: "6px",
                                flexShrink: 0,
                              }}
                            />
                            <div>
                              <strong style={{ fontSize: "0.85rem", color: "var(--text-primary)" }}>
                                {rec.action_title}
                              </strong>
                              <p style={{ fontSize: "0.8rem", color: "var(--text-secondary)", marginTop: "0.2rem" }}>
                                {rec.rationale}
                              </p>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          ) : (
            /* Solution Tab */
            <div>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  marginBottom: "1rem",
                  flexWrap: "wrap",
                  gap: "0.75rem",
                }}
              >
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                    <h3 style={{ fontSize: "1.05rem", fontWeight: 700, margin: 0 }}>Proposed Solution</h3>
                    {renderFieldProvenanceBadge(analysis?.field_provenance?.recommended_solution, "Solution")}
                  </div>
                  <p style={{ fontSize: "0.8rem", color: "var(--text-secondary)", marginTop: "0.25rem" }}>
                    Issue-specific fix, concrete implementation steps, diff patch, and validation tests
                  </p>
                </div>

                <button
                  className="btn btn-primary btn-sm"
                  onClick={handleRunDiagnosis}
                  disabled={loadingAnalysis}
                  style={{
                    background: "linear-gradient(135deg, #10b981, #6366f1)",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "0.35rem",
                  }}
                >
                  {loadingAnalysis ? (
                    <>
                      <Loader2 size={14} className="spinner" />
                      <span>Generating Patch...</span>
                    </>
                  ) : (
                    <>
                      <Wrench size={14} />
                      <span>{analysis?.proposed_code_patch ? "Re-generate Patch Solution" : "Generate Patch Solution"}</span>
                    </>
                  )}
                </button>
              </div>

              {/* Read-Only Safety Advisory Banner */}
              <div
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  gap: "0.6rem",
                  padding: "0.65rem 0.9rem",
                  backgroundColor: "rgba(59, 130, 246, 0.08)",
                  border: "1px solid rgba(59, 130, 246, 0.25)",
                  borderRadius: "var(--radius-sm)",
                  fontSize: "0.775rem",
                  color: "#93c5fd",
                  marginBottom: "1.25rem",
                  lineHeight: 1.45,
                }}
              >
                <AlertCircle size={15} style={{ flexShrink: 0, marginTop: "2px" }} />
                <div>
                  <strong>Read-Only Advisory:</strong> RepoMind is an analysis tool and does not automatically modify GitHub repositories or issues. Verify all suggested code changes and execute validation tests before applying.
                </div>
              </div>

              {loadingAnalysis ? (
                renderDiagnosisProgressCard(
                  "Generating AI Proposed Solution & Patch...",
                  "Formulating architectural fix, synthesizing unified diff patch, and writing verification tests."
                )
              ) : analysisError ? (
                <div className="empty-state" style={{ padding: "3rem 1.5rem" }}>
                  <AlertCircle size={36} style={{ color: "#f87171", marginBottom: "0.75rem" }} />
                  <h4 className="empty-state-title" style={{ color: "#f87171" }}>Failed to Generate Proposed Solution</h4>
                  <p className="empty-state-desc" style={{ color: "var(--text-secondary)", maxWidth: "540px" }}>
                    {analysisError}
                  </p>
                  <button className="btn btn-primary btn-sm" onClick={handleRunDiagnosis} disabled={loadingAnalysis} style={{ marginTop: "1rem" }}>
                    <Sparkles size={14} />
                    <span>Retry Diagnosis</span>
                  </button>
                </div>
              ) : !analysis?.proposed_code_patch && (!analysis?.implementation_steps || analysis.implementation_steps.length === 0) && !analysis?.fix_target_file && !analysis?.patch_explanation && !analysis?.solution_summary ? (
                <div className="empty-state" style={{ padding: "3rem 1.5rem" }}>
                  <Wrench size={36} className="empty-state-icon" />
                  <h4 className="empty-state-title">{analysis ? "No Verified Patch Available" : "No Code Patch Generated"}</h4>
                  <p className="empty-state-desc">
                    {analysis?.patch_explanation || "Run diagnosis to inspect the issue and generate a grounded proposal."}
                  </p>
                  <button
                    className="btn btn-primary btn-sm"
                    onClick={handleRunDiagnosis}
                    disabled={loadingAnalysis}
                    style={{
                      marginTop: "0.75rem",
                      background: "linear-gradient(135deg, #10b981, #6366f1)",
                    }}
                  >
                    <Wrench size={14} />
                    <span>Generate Patch Solution</span>
                  </button>
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: "1.25rem" }}>
                  {/* Target File */}
                  {analysis?.fix_target_file && (
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: "0.5rem",
                        padding: "0.6rem 0.85rem",
                        backgroundColor: "rgba(255, 255, 255, 0.03)",
                        border: "1px solid var(--border-subtle)",
                        borderRadius: "var(--radius-sm)",
                        fontSize: "0.825rem",
                        flexWrap: "wrap",
                      }}
                    >
                      <FileCode size={15} color="#818cf8" />
                      <span style={{ color: "var(--text-muted)" }}>
                        {analysis.fix_target_file.includes(",") ? "Target Files:" : "Target File:"}
                      </span>
                      {analysis.fix_target_file.split(",").map((f) => (
                        <code key={f.trim()} style={{ color: "#ffffff", fontWeight: 600 }}>
                          {f.trim()}
                        </code>
                      ))}
                    </div>
                  )}

                  {/* Implementation Steps */}
                  {analysis?.implementation_steps && analysis.implementation_steps.length > 0 && (
                    <div className="card" style={{ padding: "0.85rem 1rem", backgroundColor: "rgba(255, 255, 255, 0.02)" }}>
                      <span style={{ fontSize: "0.75rem", fontWeight: 700, color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em", display: "block", marginBottom: "0.5rem" }}>
                        Concrete Implementation Steps
                      </span>
                      <div style={{ display: "flex", flexDirection: "column", gap: "0.4rem" }}>
                        {analysis.implementation_steps.map((step, idx) => (
                          <div
                            key={idx}
                            style={{
                              display: "flex",
                              alignItems: "flex-start",
                              gap: "0.6rem",
                              fontSize: "0.8125rem",
                              color: "var(--text-primary)",
                              lineHeight: 1.45,
                            }}
                          >
                            <span
                              style={{
                                display: "inline-flex",
                                alignItems: "center",
                                justifyContent: "center",
                                width: "20px",
                                height: "20px",
                                borderRadius: "50%",
                                backgroundColor: "rgba(99, 102, 241, 0.2)",
                                color: "#a5b4fc",
                                fontSize: "0.7rem",
                                fontWeight: 700,
                                flexShrink: 0,
                                marginTop: "1px",
                              }}
                            >
                              {idx + 1}
                            </span>
                            <span>{step}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Patch Rationale & Design */}
                  {analysis?.patch_explanation && (
                    <div
                      className="card"
                      style={{
                        padding: "0.85rem 1rem",
                        backgroundColor: "rgba(16, 185, 129, 0.07)",
                        border: "1px solid rgba(16, 185, 129, 0.25)",
                      }}
                    >
                      <span style={{ fontSize: "0.8rem", fontWeight: 700, color: "#34d399", display: "block", marginBottom: "0.25rem" }}>
                        Solution Rationale & Design
                      </span>
                      <p style={{ fontSize: "0.825rem", color: "var(--text-primary)", lineHeight: 1.5, whiteSpace: "pre-wrap" }}>
                        {analysis.patch_explanation}
                      </p>
                    </div>
                  )}

                  {/* Unified Diff Patch Viewer */}
                  {analysis?.proposed_code_patch && (
                    <div>
                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          marginBottom: "0.4rem",
                        }}
                      >
                        <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                          <Code2 size={14} color="#818cf8" />
                          <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em", fontWeight: 600 }}>
                            Unified Code Diff Patch
                          </span>
                        </div>

                        <button
                          className="btn btn-secondary btn-sm"
                          onClick={() => handleCopy(analysis.proposed_code_patch!, "patch")}
                          style={{ padding: "0.25rem 0.5rem", fontSize: "0.75rem" }}
                        >
                          {copiedPatch ? <Check size={12} color="#34d399" /> : <Copy size={12} />}
                          <span>{copiedPatch ? "Copied Patch!" : "Copy Patch"}</span>
                        </button>
                      </div>

                      <div className="code-container" style={{ maxHeight: "300px" }}>
                        {analysis.proposed_code_patch.split("\n").map((line, idx) =>
                          renderDiffLine(line, idx)
                        )}
                      </div>
                    </div>
                  )}

                  {/* Regression Test Code Block */}
                  {analysis?.verification_test_code && (
                    <div>
                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "space-between",
                          marginBottom: "0.4rem",
                        }}
                      >
                        <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                          <CheckCircle2 size={14} color="#34d399" />
                          <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "0.04em", fontWeight: 600 }}>
                            Automated Verification & Regression Test
                          </span>
                        </div>

                        <button
                          className="btn btn-secondary btn-sm"
                          onClick={() => handleCopy(analysis.verification_test_code!, "test")}
                          style={{ padding: "0.25rem 0.5rem", fontSize: "0.75rem" }}
                        >
                          {copiedTest ? <Check size={12} color="#34d399" /> : <Copy size={12} />}
                          <span>{copiedTest ? "Copied Test!" : "Copy Test"}</span>
                        </button>
                      </div>

                      <div className="code-container" style={{ padding: "0.75rem 1rem", maxHeight: "250px" }}>
                        <pre style={{ margin: 0, color: "#93c5fd" }}>
                          {analysis.verification_test_code}
                        </pre>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
