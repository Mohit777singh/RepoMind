import React, { useEffect, useRef, useState } from "react";
import {
  apiCreateConversation,
  apiDeleteConversation,
  apiGetConversation,
  apiListConversations,
  apiRenameConversation,
  apiSendMessage,
} from "../api";
import {
  ChatCodeCitation,
  ChatMessage,
  ConversationDetail,
  ConversationSummary,
  Repository,
  User,
} from "../types";
import {
  AlertCircle,
  Bot,
  Check,
  CheckCircle2,
  Code2,
  Copy,
  Edit2,
  FileCode,
  FolderGit2,
  Loader2,
  MessageSquare,
  MessageSquarePlus,
  Plus,
  Send,
  Sparkles,
  Trash2,
  User as UserIcon,
} from "lucide-react";

interface ChatExplorerProps {
  user: User | null;
  repositories: Repository[];
  selectedRepo: Repository | null;
  onSelectRepo?: (repo: Repository | null) => void;
  onOpenAuth?: (mode: "login" | "register") => void;
}

export const ChatExplorer: React.FC<ChatExplorerProps> = ({
  user,
  repositories,
  selectedRepo,
  onSelectRepo,
  onOpenAuth,
}) => {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [loadingList, setLoadingList] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [activeConversationId, setActiveConversationId] = useState<number | null>(null);
  const [activeConversation, setActiveConversation] = useState<ConversationDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [inputQuery, setInputQuery] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);

  const [filterRepoId, setFilterRepoId] = useState<number | null>(selectedRepo?.id || null);
  const [renamingId, setRenamingId] = useState<number | null>(null);
  const [renameText, setRenameText] = useState("");
  const [copiedSnippetIdx, setCopiedSnippetIdx] = useState<string | null>(null);

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Sync filter with active repo selection
  useEffect(() => {
    if (selectedRepo) {
      setFilterRepoId(selectedRepo.id);
    }
  }, [selectedRepo]);

  // Load conversations list
  const loadConversations = async (preferredIdToSelect?: number) => {
    if (!user) return;
    setLoadingList(true);
    setListError(null);
    try {
      const res = await apiListConversations(filterRepoId || undefined, 50, 0);
      setConversations(res.items);

      const targetId = preferredIdToSelect || activeConversationId;
      if (targetId && res.items.some((c) => c.id === targetId)) {
        openConversation(targetId);
      } else if (res.items.length > 0 && !activeConversationId) {
        openConversation(res.items[0].id);
      } else if (res.items.length === 0) {
        setActiveConversation(null);
        setActiveConversationId(null);
      }
    } catch (err: any) {
      console.warn("Failed to load conversations:", err);
      setListError(err.message || "Failed to load conversations.");
    } finally {
      setLoadingList(false);
    }
  };

  useEffect(() => {
    loadConversations();
  }, [user, filterRepoId]);

  // Scroll to bottom on new message
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeConversation?.messages, sending]);

  const openConversation = async (convId: number) => {
    setActiveConversationId(convId);
    setLoadingDetail(true);
    setDetailError(null);
    try {
      const detail = await apiGetConversation(convId);
      setActiveConversation(detail);
      setTimeout(() => {
        textareaRef.current?.focus();
      }, 50);
    } catch (err: any) {
      console.warn("Failed to load conversation:", err);
      setDetailError(err.message || "Failed to load conversation.");
    } finally {
      setLoadingDetail(false);
    }
  };

  const handleCreateNew = async (initialQuestion?: string) => {
    if (!user) {
      onOpenAuth?.("login");
      return;
    }
    try {
      const newConv = await apiCreateConversation(undefined, filterRepoId || undefined);
      await loadConversations(newConv.id);
      if (initialQuestion) {
        handleSendMessageToConv(newConv.id, initialQuestion);
      }
    } catch (err: any) {
      setDetailError(err.message || "Failed to create conversation.");
    }
  };

  const handleDelete = async (e: React.MouseEvent, convId: number) => {
    e.stopPropagation();
    if (!window.confirm("Are you sure you want to delete this conversation?")) return;
    try {
      await apiDeleteConversation(convId);
      if (activeConversationId === convId) {
        setActiveConversation(null);
        setActiveConversationId(null);
      }
      loadConversations();
    } catch (err: any) {
      alert(err.message || "Failed to delete conversation.");
    }
  };

  const handleStartRename = (e: React.MouseEvent, conv: ConversationSummary) => {
    e.stopPropagation();
    setRenamingId(conv.id);
    setRenameText(conv.title);
  };

  const handleSaveRename = async (convId: number) => {
    if (!renameText.trim()) {
      setRenamingId(null);
      return;
    }
    try {
      await apiRenameConversation(convId, renameText.trim());
      setRenamingId(null);
      loadConversations();
      if (activeConversation && activeConversation.id === convId) {
        setActiveConversation({ ...activeConversation, title: renameText.trim() });
      }
    } catch (err: any) {
      alert(err.message || "Failed to rename conversation.");
    }
  };

  const handleSendMessageToConv = async (convId: number, textToSend: string) => {
    const q = textToSend.trim();
    if (!q || sending) return;

    setSending(true);
    setSendError(null);

    // Optimistic user message insertion
    const optimisticUserMsg: ChatMessage = {
      id: -Date.now(),
      conversation_id: convId,
      role: "user",
      content: q,
      created_at: new Date().toISOString(),
    };

    if (activeConversation) {
      setActiveConversation({
        ...activeConversation,
        messages: [...activeConversation.messages, optimisticUserMsg],
      });
    }

    setInputQuery("");

    try {
      await apiSendMessage(convId, q);
      // Reload full conversation to ensure accurate timestamps and IDs
      const freshDetail = await apiGetConversation(convId);
      setActiveConversation(freshDetail);
      // Refresh list to update message count and preview
      apiListConversations(filterRepoId || undefined, 50, 0).then((res) => setConversations(res.items));
    } catch (err: any) {
      console.warn("Failed to send message:", err);
      setSendError(err.message || "Failed to send message.");
      // Rollback or reload
      openConversation(convId);
    } finally {
      setSending(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeConversationId) {
      handleCreateNew(inputQuery);
    } else {
      handleSendMessageToConv(activeConversationId, inputQuery);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit(e);
    }
  };

  const copyCitation = (snippet: string, uniqueKey: string) => {
    navigator.clipboard.writeText(snippet);
    setCopiedSnippetIdx(uniqueKey);
    setTimeout(() => setCopiedSnippetIdx(null), 2000);
  };

  if (!user) {
    return (
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", minHeight: "60vh", textAlign: "center", padding: "2rem" }}>
        <Bot size={48} color="var(--accent-primary)" style={{ marginBottom: "1rem", opacity: 0.8 }} />
        <h2 style={{ fontSize: "1.25rem", fontWeight: 600, color: "var(--text-primary)", marginBottom: "0.5rem" }}>
          Sign In to Access Persistent AI Chat
        </h2>
        <p style={{ color: "var(--text-muted)", fontSize: "0.9rem", maxWidth: "420px", marginBottom: "1.5rem", lineHeight: 1.5 }}>
          RepoMind remembers your conversations across sessions, grounded in your repository code with verified citations.
        </p>
        <button className="btn btn-primary" onClick={() => onOpenAuth?.("login")}>
          Sign In / Create Account
        </button>
      </div>
    );
  }

  const starterPrompts = [
    "How is user authentication and session management implemented?",
    "Where are the core database models and migrations defined?",
    "How does error handling and validation work across API endpoints?",
    "Explain the architecture and main components of this repository.",
  ];

  return (
    <div
      className="chat-layout-container"
      style={{
        display: "flex",
        height: "calc(100vh - 15rem)",
        minHeight: "560px",
        gap: "1.15rem",
        overflow: "hidden",
      }}
    >
      {/* Sidebar: Conversation History List */}
      <div
        className="chat-history-sidebar lisso-card"
        style={{
          width: "310px",
          minWidth: "260px",
          padding: 0,
          display: "flex",
          flexDirection: "column",
          overflow: "hidden",
        }}
      >
        {/* Sidebar Header */}
        <div style={{ padding: "1rem", borderBottom: "1px solid var(--border-color)", display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
              <MessageSquare size={16} color="var(--accent-primary)" />
              <span style={{ fontSize: "0.85rem", fontWeight: 700, letterSpacing: "0.05em", color: "var(--text-primary)" }}>
                CONVERSATIONS
              </span>
            </div>
            <button
              type="button"
              className="btn btn-primary btn-xs"
              onClick={() => handleCreateNew()}
              title="Start New Conversation"
              style={{ display: "flex", alignItems: "center", gap: "0.3rem", padding: "4px 8px" }}
            >
              <Plus size={13} />
              <span>New</span>
            </button>
          </div>

          {/* Repository Scope Selector */}
          <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
            <FolderGit2 size={13} color="var(--text-muted)" style={{ flexShrink: 0 }} />
            <select
              value={filterRepoId || ""}
              onChange={(e) => {
                const val = e.target.value ? parseInt(e.target.value, 10) : null;
                setFilterRepoId(val);
                const matched = repositories.find((r) => r.id === val) || null;
                onSelectRepo?.(matched);
                if (activeConversation && activeConversation.messages.length === 0 && val) {
                  apiCreateConversation(undefined, val).then((newConv) => {
                    loadConversations(newConv.id);
                  });
                }
              }}
              className="form-control"
              style={{
                fontSize: "0.75rem",
                padding: "4px 8px",
                height: "28px",
                backgroundColor: "var(--bg-primary)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-color)",
                borderRadius: "var(--radius-sm)",
                width: "100%",
              }}
            >
              <option value="">All Repositories</option>
              {repositories.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.full_name}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Conversations Scrollable List */}
        <div style={{ flex: 1, overflowY: "auto", padding: "0.5rem" }}>
          {loadingList && conversations.length === 0 ? (
            <div style={{ display: "flex", justifyContent: "center", padding: "2rem", color: "var(--text-muted)" }}>
              <Loader2 size={18} className="spin" />
            </div>
          ) : listError ? (
            <div style={{ padding: "1rem", color: "var(--error-color)", fontSize: "0.8rem", textAlign: "center" }}>
              {listError}
            </div>
          ) : conversations.length === 0 ? (
            <div style={{ padding: "2rem 1rem", textAlign: "center", color: "var(--text-muted)", fontSize: "0.8rem" }}>
              <MessageSquarePlus size={24} style={{ opacity: 0.4, margin: "0 auto 0.5rem" }} />
              <div>No conversations yet.</div>
              <div style={{ fontSize: "0.725rem", marginTop: "0.25rem" }}>Start a new chat to begin.</div>
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
              {conversations.map((conv) => {
                const isActive = conv.id === activeConversationId;
                const isRenaming = renamingId === conv.id;

                return (
                  <div
                    key={conv.id}
                    onClick={() => openConversation(conv.id)}
                    style={{
                      padding: "0.6rem 0.75rem",
                      borderRadius: "var(--radius-sm)",
                      cursor: "pointer",
                      backgroundColor: isActive ? "var(--bg-card-hover)" : "transparent",
                      border: isActive ? "1px solid var(--accent-primary)" : "1px solid transparent",
                      display: "flex",
                      flexDirection: "column",
                      gap: "0.3rem",
                      transition: "all 0.15s ease",
                    }}
                    className="conversation-card"
                  >
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
                      {isRenaming ? (
                        <input
                          type="text"
                          value={renameText}
                          onChange={(e) => setRenameText(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") handleSaveRename(conv.id);
                            if (e.key === "Escape") setRenamingId(null);
                          }}
                          onBlur={() => handleSaveRename(conv.id)}
                          autoFocus
                          onClick={(e) => e.stopPropagation()}
                          style={{
                            fontSize: "0.8rem",
                            padding: "2px 4px",
                            backgroundColor: "var(--bg-primary)",
                            color: "var(--text-primary)",
                            border: "1px solid var(--accent-primary)",
                            borderRadius: "3px",
                            width: "100%",
                          }}
                        />
                      ) : (
                        <span
                          style={{
                            fontSize: "0.825rem",
                            fontWeight: isActive ? 600 : 500,
                            color: isActive ? "var(--text-primary)" : "var(--text-secondary)",
                            whiteSpace: "nowrap",
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            flex: 1,
                          }}
                        >
                          {conv.title}
                        </span>
                      )}

                      <div style={{ display: "flex", alignItems: "center", gap: "2px", opacity: isActive ? 1 : 0.6 }}>
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={(e) => handleStartRename(e, conv)}
                          title="Rename conversation"
                          style={{ padding: "2px 4px", color: "var(--text-muted)" }}
                        >
                          <Edit2 size={11} />
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={(e) => handleDelete(e, conv.id)}
                          title="Delete conversation"
                          style={{ padding: "2px 4px", color: "var(--text-muted)" }}
                        >
                          <Trash2 size={11} />
                        </button>
                      </div>
                    </div>

                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: "0.7rem", color: "var(--text-muted)" }}>
                      {conv.repository_name ? (
                        <span style={{ display: "inline-flex", alignItems: "center", gap: "3px", maxWidth: "160px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          <FolderGit2 size={10} />
                          {conv.repository_name.split("/").pop()}
                        </span>
                      ) : (
                        <span>General Chat</span>
                      )}
                      <span>{new Date(conv.updated_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}</span>
                    </div>

                    {conv.last_message_preview && (
                      <div style={{ fontSize: "0.725rem", color: "var(--text-muted)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", opacity: 0.8 }}>
                        {conv.last_message_preview}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Main Chat Interface */}
      <div
        className="chat-main-area lisso-card"
        style={{
          flex: 1,
          padding: 0,
          display: "flex",
          flexDirection: "column",
          overflow: "hidden",
        }}
      >
        {/* Main Chat Header */}
        <div
          style={{
            padding: "0.9rem 1.35rem",
            borderBottom: "1px solid var(--border-subtle)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            backgroundColor: "#FAF6F4",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", minWidth: 0 }}>
            <div style={{ width: "32px", height: "32px", borderRadius: "10px", backgroundColor: "var(--accent-soft)", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--accent-primary-hover)", flexShrink: 0 }}>
              <Bot size={16} />
            </div>
            <div style={{ minWidth: 0 }}>
              <h2 style={{ fontSize: "0.95rem", fontWeight: 700, color: "var(--text-primary)", margin: 0, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                {activeConversation?.title || "AI Code Assistant"}
              </h2>
              <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", fontSize: "0.725rem", color: "var(--text-muted)", marginTop: "2px" }}>
                {activeConversation?.repository_name ? (
                  <span style={{ display: "inline-flex", alignItems: "center", gap: "3px", color: "var(--accent-primary-hover)", fontWeight: 600 }}>
                    <FolderGit2 size={11} /> {activeConversation.repository_name}
                  </span>
                ) : (
                  <span>Cross-repository knowledge</span>
                )}
                <span>•</span>
                <span>Repository-Grounded AI Assistant</span>
              </div>
            </div>
          </div>

          <button
            type="button"
            className="btn btn-secondary btn-xs"
            onClick={() => handleCreateNew()}
            style={{ display: "flex", alignItems: "center", gap: "0.3rem" }}
          >
            <Plus size={13} />
            <span>New Chat</span>
          </button>
        </div>

        {/* Messages Scroll Area */}
        <div style={{ flex: 1, overflowY: "auto", padding: "1.25rem", display: "flex", flexDirection: "column", gap: "1rem" }}>
          {loadingDetail ? (
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", height: "100%", color: "var(--text-muted)", gap: "0.5rem" }}>
              <Loader2 size={24} className="spin" />
              <span style={{ fontSize: "0.85rem" }}>Loading conversation context...</span>
            </div>
          ) : detailError ? (
            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", padding: "1rem", backgroundColor: "rgba(239, 68, 68, 0.1)", border: "1px solid var(--error-color)", borderRadius: "var(--radius-sm)", color: "var(--error-color)", fontSize: "0.85rem" }}>
              <AlertCircle size={16} />
              <span>{detailError}</span>
            </div>
          ) : !activeConversation || activeConversation.messages.length === 0 ? (
            /* Empty State with Suggested Prompts */
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", height: "100%", maxWidth: "560px", margin: "0 auto", textAlign: "center", padding: "2rem 1rem" }}>
              <div style={{ width: "48px", height: "48px", borderRadius: "12px", backgroundColor: "rgba(99, 102, 241, 0.15)", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--accent-primary)", marginBottom: "1rem" }}>
                <Sparkles size={24} />
              </div>
              <h3 style={{ fontSize: "1.1rem", fontWeight: 600, color: "var(--text-primary)", marginBottom: "0.4rem" }}>
                RepoMind Code Intelligence Chat
              </h3>
              <p style={{ fontSize: "0.825rem", color: "var(--text-muted)", lineHeight: 1.5, marginBottom: "1.5rem" }}>
                Ask deep technical questions about your indexed codebase. Answers are grounded in real code chunks with verified citations, and your conversation history is preserved automatically.
              </p>

              <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem", width: "100%" }}>
                <span style={{ fontSize: "0.725rem", fontWeight: 600, letterSpacing: "0.05em", color: "var(--text-muted)", textAlign: "left", marginBottom: "2px" }}>
                  SUGGESTED QUESTIONS:
                </span>
                {starterPrompts.map((p, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => {
                      if (!activeConversationId) {
                        handleCreateNew(p);
                      } else {
                        handleSendMessageToConv(activeConversationId, p);
                      }
                    }}
                    style={{
                      textAlign: "left",
                      padding: "0.6rem 0.85rem",
                      backgroundColor: "var(--bg-secondary)",
                      border: "1px solid var(--border-color)",
                      borderRadius: "var(--radius-sm)",
                      color: "var(--text-primary)",
                      fontSize: "0.8rem",
                      cursor: "pointer",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      transition: "all 0.15s ease",
                    }}
                    className="starter-prompt-btn"
                  >
                    <span>{p}</span>
                    <Sparkles size={12} style={{ opacity: 0.6, flexShrink: 0, marginLeft: "0.5rem" }} />
                  </button>
                ))}
              </div>
            </div>
          ) : (
            /* Chronological Message Stream */
            <>
              {activeConversation.messages.map((msg) => {
                const isUser = msg.role === "user";
                const meta = msg.message_metadata;
                const citations: ChatCodeCitation[] = meta?.citations || [];
                const evidenceSufficient = meta?.evidence_sufficient;
                const isServiceError = Boolean(meta?.is_error);
                const responseMode =
                  meta?.response_mode ||
                  (isServiceError
                    ? citations.length > 0
                      ? "retrieval_only"
                      : "provider_unavailable"
                    : evidenceSufficient
                    ? "ai_answer"
                    : "insufficient_evidence");
                const missingAspects = meta?.missing_aspects || [];
                const contradictions = meta?.contradictions || [];

                const modeBadgeConfig: Record<
                  string,
                  { label: string; color: string; bg: string; border: string }
                > = {
                  ai_answer: {
                    label: "AI Grounded Answer",
                    color: "var(--success-text)",
                    bg: "var(--success-bg)",
                    border: "var(--success-border)",
                  },
                  partial_answer: {
                    label: "Partial Evidence Answer",
                    color: "var(--warning-text)",
                    bg: "var(--warning-bg)",
                    border: "var(--warning-border)",
                  },
                  contradictory_evidence: {
                    label: "Contradictory Evidence Detected",
                    color: "var(--warning-text)",
                    bg: "var(--warning-bg)",
                    border: "var(--warning-border)",
                  },
                  retrieval_only: {
                    label: "Code References Only (AI Unavailable)",
                    color: "var(--warning-text)",
                    bg: "var(--warning-bg)",
                    border: "var(--warning-border)",
                  },
                  insufficient_evidence: {
                    label: "Insufficient Code Evidence",
                    color: "var(--text-muted)",
                    bg: "#FAF6F4",
                    border: "var(--border-color)",
                  },
                  provider_unavailable: {
                    label: "AI Service Unavailable",
                    color: "var(--danger-text)",
                    bg: "var(--danger-bg)",
                    border: "var(--danger-border)",
                  },
                };
                const badge = !isUser ? modeBadgeConfig[responseMode] || modeBadgeConfig.ai_answer : null;

                return (
                  <div
                    key={msg.id}
                    style={{
                      display: "flex",
                      flexDirection: "column",
                      alignItems: isUser ? "flex-end" : "flex-start",
                      maxWidth: "100%",
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        gap: "0.6rem",
                        maxWidth: isUser ? "80%" : "90%",
                        flexDirection: isUser ? "row-reverse" : "row",
                      }}
                    >
                      {/* Avatar */}
                      <div
                        style={{
                          width: "28px",
                          height: "28px",
                          borderRadius: "50%",
                          backgroundColor: isUser ? "var(--accent-primary)" : "rgba(99, 102, 241, 0.15)",
                          color: isUser ? "#ffffff" : "var(--accent-primary)",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          flexShrink: 0,
                          fontSize: "0.75rem",
                          fontWeight: 600,
                        }}
                      >
                        {isUser ? <UserIcon size={14} /> : <Bot size={14} />}
                      </div>

                      {/* Content Bubble */}
                      <div
                        style={{
                          backgroundColor: isUser
                            ? "var(--accent-primary)"
                            : responseMode === "provider_unavailable"
                            ? "rgba(239, 68, 68, 0.08)"
                            : responseMode === "retrieval_only" || responseMode === "contradictory_evidence" || responseMode === "partial_answer"
                            ? "rgba(245, 158, 11, 0.05)"
                            : "var(--bg-secondary)",
                          color: isUser ? "#ffffff" : "var(--text-primary)",
                          padding: "0.75rem 1rem",
                          borderRadius: "var(--radius-sm)",
                          border: isUser
                            ? "none"
                            : badge && responseMode !== "ai_answer"
                            ? `1px solid ${badge.border}`
                            : "1px solid var(--border-color)",
                          boxShadow: "var(--shadow-sm)",
                          fontSize: "0.875rem",
                          lineHeight: 1.6,
                        }}
                      >
                        {!isUser && badge && responseMode !== "ai_answer" && (
                          <div
                            style={{
                              display: "inline-flex",
                              alignItems: "center",
                              gap: "5px",
                              color: badge.color,
                              backgroundColor: badge.bg,
                              border: `1px solid ${badge.border}`,
                              padding: "2px 8px",
                              borderRadius: "4px",
                              fontSize: "0.7rem",
                              fontWeight: 700,
                              marginBottom: "0.5rem",
                              textTransform: "uppercase",
                              letterSpacing: "0.04em",
                            }}
                          >
                            <AlertCircle size={12} />
                            <span>{badge.label}</span>
                          </div>
                        )}
                        <p style={{ margin: 0, whiteSpace: "pre-line" }}>{msg.content}</p>

                        {!isUser && missingAspects.length > 0 && responseMode !== "insufficient_evidence" && (
                          <div style={{ marginTop: "0.55rem", fontSize: "0.75rem", color: "#f59e0b" }}>
                            Missing / unverified aspects: {missingAspects.map((a) => a.replace(/_/g, " ")).join(", ")}
                          </div>
                        )}
                        {!isUser && contradictions.length > 0 && (
                          <div style={{ marginTop: "0.45rem", fontSize: "0.75rem", color: "#f59e0b" }}>
                            {contradictions.join(" ")}
                          </div>
                        )}

                        {/* Verified Code Citations (Assistant Only) */}
                        {!isUser && citations.length > 0 && (
                          <div style={{ marginTop: "0.75rem", paddingTop: "0.75rem", borderTop: "1px solid var(--border-color)" }}>
                            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "0.5rem" }}>
                              <span style={{ fontSize: "0.725rem", fontWeight: 700, letterSpacing: "0.05em", color: "var(--text-muted)", display: "flex", alignItems: "center", gap: "4px" }}>
                                <Code2 size={12} />
                                {responseMode === "retrieval_only"
                                  ? `RETRIEVED CODE REFERENCES (${citations.length})`
                                  : `VERIFIED CODE CITATIONS (${citations.length})`}
                              </span>
                              {responseMode === "ai_answer" && evidenceSufficient && (
                                <span style={{ fontSize: "0.7rem", color: "var(--success-color)", display: "inline-flex", alignItems: "center", gap: "3px" }}>
                                  <CheckCircle2 size={11} /> Grounded
                                </span>
                              )}
                              {responseMode === "partial_answer" && (
                                <span style={{ fontSize: "0.7rem", color: "#f59e0b", display: "inline-flex", alignItems: "center", gap: "3px" }}>
                                  <AlertCircle size={11} /> Partial Coverage
                                </span>
                              )}
                            </div>

                            <div style={{ display: "flex", flexDirection: "column", gap: "0.4rem" }}>
                              {citations.map((cite, idx) => {
                                const key = `${msg.id}_${idx}`;
                                const isCopied = copiedSnippetIdx === key;

                                return (
                                  <div
                                    key={idx}
                                    style={{
                                      backgroundColor: "var(--bg-primary)",
                                      border: "1px solid var(--border-color)",
                                      borderRadius: "4px",
                                      padding: "0.45rem 0.6rem",
                                      fontSize: "0.775rem",
                                    }}
                                  >
                                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem", marginBottom: "4px" }}>
                                      <span style={{ display: "inline-flex", alignItems: "center", gap: "4px", color: "var(--accent-primary)", fontWeight: 600 }}>
                                        <FileCode size={12} />
                                        <span>{cite.file_path}</span>
                                        <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                                          L{cite.start_line}-L{cite.end_line}
                                        </span>
                                      </span>

                                      <button
                                        type="button"
                                        className="btn btn-ghost btn-xs"
                                        onClick={() => copyCitation(cite.snippet, key)}
                                        title="Copy snippet"
                                        style={{ padding: "1px 4px", fontSize: "0.7rem", display: "inline-flex", alignItems: "center", gap: "2px" }}
                                      >
                                        {isCopied ? <Check size={11} color="var(--success-color)" /> : <Copy size={11} />}
                                        <span>{isCopied ? "Copied" : "Copy"}</span>
                                      </button>
                                    </div>

                                    {cite.snippet && (
                                      <pre style={{ margin: 0, padding: "0.55rem 0.7rem", backgroundColor: "#231916", borderRadius: "6px", fontSize: "0.725rem", fontFamily: "var(--font-mono)", color: "#F5ECE9", overflowX: "auto" }}>
                                        {cite.snippet}
                                      </pre>
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                          </div>
                        )}
                      </div>
                    </div>

                    <span style={{ fontSize: "0.675rem", color: "var(--text-muted)", marginTop: "3px", marginInline: "2.4rem" }}>
                      {new Date(msg.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                    </span>
                  </div>
                );
              })}

              {/* Streaming / Generation Spinner */}
              {sending && (
                <div style={{ display: "flex", gap: "0.6rem", alignItems: "center", color: "var(--text-muted)", fontSize: "0.825rem" }}>
                  <div style={{ width: "28px", height: "28px", borderRadius: "50%", backgroundColor: "rgba(99, 102, 241, 0.15)", color: "var(--accent-primary)", display: "flex", alignItems: "center", justifyContent: "center" }}>
                    <Bot size={14} />
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", backgroundColor: "var(--bg-secondary)", padding: "0.6rem 0.9rem", borderRadius: "var(--radius-sm)", border: "1px solid var(--border-color)" }}>
                    <Loader2 size={14} className="spin" color="var(--accent-primary)" />
                    <span>Analyzing repository code and grounding answer...</span>
                  </div>
                </div>
              )}

              {sendError && (
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.6rem", padding: "0.6rem 0.9rem", backgroundColor: "rgba(239, 68, 68, 0.1)", border: "1px solid var(--error-color)", borderRadius: "var(--radius-sm)", color: "var(--error-color)", fontSize: "0.8rem" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                    <AlertCircle size={14} />
                    <span>{sendError}</span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-secondary btn-xs"
                    onClick={() => {
                      if (activeConversationId) {
                        const lastUserMsg = [...(activeConversation?.messages || [])].reverse().find(m => m.role === "user");
                        if (lastUserMsg) {
                          handleSendMessageToConv(activeConversationId, lastUserMsg.content);
                        }
                      }
                    }}
                    style={{ padding: "2px 8px", fontSize: "0.75rem", color: "var(--text-primary)" }}
                  >
                    Retry
                  </button>
                </div>
              )}

              <div ref={messagesEndRef} />
            </>
          )}
        </div>

        {/* Input Bar */}
        <div style={{ padding: "0.85rem 1.25rem", borderTop: "1px solid var(--border-color)", backgroundColor: "var(--bg-secondary)" }}>
          <form onSubmit={handleSubmit} style={{ display: "flex", gap: "0.6rem", alignItems: "flex-end" }}>
            <textarea
              ref={textareaRef}
              rows={2}
              value={inputQuery}
              onChange={(e) => setInputQuery(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder={
                activeConversation?.repository_name
                  ? `Ask anything about ${activeConversation.repository_name}... (Enter to send, Shift+Enter for newline)`
                  : "Ask anything about the codebase... (Enter to send, Shift+Enter for newline)"
              }
              className="form-control"
              disabled={sending}
              style={{
                flex: 1,
                resize: "none",
                fontSize: "0.875rem",
                padding: "0.6rem 0.75rem",
                backgroundColor: "var(--bg-primary)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-color)",
                borderRadius: "var(--radius-sm)",
                lineHeight: 1.4,
              }}
            />

            <button
              type="submit"
              disabled={sending || !inputQuery.trim()}
              className="btn btn-primary"
              style={{
                padding: "0.6rem 1rem",
                height: "44px",
                display: "inline-flex",
                alignItems: "center",
                gap: "0.4rem",
              }}
            >
              {sending ? <Loader2 size={16} className="spin" /> : <Send size={16} />}
              <span className="desktop-only">Send</span>
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
