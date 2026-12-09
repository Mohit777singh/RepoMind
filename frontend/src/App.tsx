import React, { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, X } from "lucide-react";
import {
  apiDeleteRepository,
  apiGetIssueDetails,
  apiGetJobStatus,
  apiGetMe,
  apiGetRepository,
  apiListRepositories,
  apiSyncRepository,
  clearAuthToken,
  getAuthToken,
  getStoredUser,
} from "./api";
import { AIIntelligenceHub } from "./components/AIIntelligenceHub";
import { AddRepositoryModal } from "./components/AddRepositoryModal";
import { AuthModal } from "./components/AuthModal";
import { CommandPalette } from "./components/CommandPalette";
import { OverviewDashboard } from "./components/dashboard/OverviewDashboard";
import { IssueDetailModal } from "./components/IssueDetailModal";
import { IssueExplorer } from "./components/IssueExplorer";
import { AppView, Navbar, NotificationEntry } from "./components/Navbar";
import { RepositoryList } from "./components/RepositoryList";
import {
  IngestionJob,
  Issue,
  Repository,
  SearchResultInvestigation,
  SearchResultIssue,
  SearchResultPullRequest,
  SearchResultRepository,
  User,
} from "./types";

export const App: React.FC = () => {
  const [user, setUser] = useState<User | null>(getStoredUser());
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [addRepoModalOpen, setAddRepoModalOpen] = useState(false);
  const [prefillRepoInput, setPrefillRepoInput] = useState<string>("");

  const [currentView, setCurrentView] = useState<AppView>("overview");
  const [aiSubTab, setAiSubTab] = useState<"chat" | "architecture" | "search">("chat");
  const [searchPaletteOpen, setSearchPaletteOpen] = useState(false);

  const [repositories, setRepositories] = useState<Repository[]>([]);
  const [reposLoading, setReposLoading] = useState(false);
  const [selectedRepo, setSelectedRepo] = useState<Repository | null>(null);
  const [selectedIssue, setSelectedIssue] = useState<Issue | null>(null);

  const [syncingRepoId, setSyncingRepoId] = useState<number | null>(null);
  const [activeSyncJob, setActiveSyncJob] = useState<IngestionJob | null>(null);

  const [notification, setNotification] = useState<{
    type: "success" | "error";
    message: string;
  } | null>(null);
  const [notificationHistory, setNotificationHistory] = useState<NotificationEntry[]>([]);

  const showNotification = (type: "success" | "error", message: string) => {
    setNotification({ type, message });
    setNotificationHistory((prev) => [
      {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        type,
        message,
        timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      },
      ...prev.slice(0, 14),
    ]);
    setTimeout(() => {
      setNotification((curr) => (curr?.message === message ? null : curr));
    }, 4500);
  };

  // Check auth and load repositories
  useEffect(() => {
    const token = getAuthToken();
    if (token) {
      apiGetMe()
        .then((fetchedUser) => {
          setUser(fetchedUser);
          setAuthModalOpen(false);
          loadRepositories();
        })
        .catch(() => {
          clearAuthToken();
          setUser(null);
        });
    } else {
      setAuthModalOpen(true);
    }

    const handleUnauthorized = () => {
      setUser(null);
      setAuthModalOpen(true);
      showNotification("error", "Session expired. Please log in.");
    };

    const handleFocus = () => {
      if (getAuthToken()) {
        loadRepositories();
      }
    };

    window.addEventListener("focus", handleFocus);
    window.addEventListener("repomind_unauthorized", handleUnauthorized);
    return () => {
      window.removeEventListener("focus", handleFocus);
      window.removeEventListener("repomind_unauthorized", handleUnauthorized);
    };
  }, []);

  // Global Keyboard shortcut handler (⌘K or Ctrl+K for Global Search)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        if (authModalOpen || addRepoModalOpen) {
          return;
        }
        e.preventDefault();
        if (!user) {
          setAuthMode("login");
          setAuthModalOpen(true);
        } else {
          setSearchPaletteOpen((prev) => !prev);
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [user, authModalOpen, addRepoModalOpen]);

  const loadRepositories = async () => {
    setReposLoading(true);
    try {
      const data = await apiListRepositories();
      setRepositories(data);
      setSelectedRepo((curr) => {
        if (!curr) return data.length > 0 ? data[0] : null;
        return data.find((r) => r.id === curr.id) || (data.length > 0 ? data[0] : null);
      });
    } catch (err: any) {
      console.warn("Failed to load repositories:", err);
    } finally {
      setReposLoading(false);
    }
  };

  const handleAuthSuccess = (authenticatedUser: User) => {
    setUser(authenticatedUser);
    showNotification("success", `Welcome back, ${authenticatedUser.username || authenticatedUser.email}!`);
    loadRepositories();
  };

  const handleLogout = () => {
    clearAuthToken();
    setUser(null);
    setSelectedRepo(null);
    setRepositories([]);
    setCurrentView("overview");
    showNotification("success", "You have been logged out.");
  };

  const handleSyncRepo = async (repo: Repository) => {
    setSyncingRepoId(repo.id);
    try {
      const accepted = await apiSyncRepository(repo.id);
      showNotification(
        "success",
        `Sync job started for ${repo.full_name}. Background ingestion active...`
      );
      let job = await apiGetJobStatus(accepted.job_id);
      setActiveSyncJob(job);
      while (job.status === "pending" || job.status === "running") {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        job = await apiGetJobStatus(accepted.job_id);
        setActiveSyncJob(job);
      }
      if (job.status !== "completed") {
        throw new Error(job.error_message || `Sync for ${repo.full_name} did not complete.`);
      }

      const [latestRepo] = await Promise.all([
        apiGetRepository(repo.id),
        loadRepositories(),
      ]);
      setSelectedRepo((current) => (current?.id === repo.id ? latestRepo : current));
      showNotification("success", `Sync completed for ${repo.full_name}.`);
    } catch (err: any) {
      showNotification("error", err.message || "Repository sync failed.");
    } finally {
      setSyncingRepoId(null);
      setActiveSyncJob(null);
    }
  };

  const handleDeleteRepo = async (repo: Repository) => {
    try {
      await apiDeleteRepository(repo.id);
      showNotification("success", `Repository ${repo.full_name} removed.`);
      if (selectedRepo?.id === repo.id) {
        setSelectedRepo(null);
      }
      loadRepositories();
    } catch (err: any) {
      showNotification("error", err.message || "Failed to delete repository.");
    }
  };

  const handleOpenAddRepo = (prefill?: string) => {
    if (!user) {
      setAuthMode("login");
      setAuthModalOpen(true);
      return;
    }
    setPrefillRepoInput(prefill || "");
    setAddRepoModalOpen(true);
  };

  const handleNavigate = (view: AppView) => {
    if ((view === "issues" || view === "pulls") && !selectedRepo && repositories.length > 0) {
      setSelectedRepo(repositories[0]);
    }
    setCurrentView(view);
  };

  const handleSelectSearchResultRepo = async (repoResult: SearchResultRepository) => {
    const existing = repositories.find((r) => r.id === repoResult.id);
    if (existing) {
      setSelectedRepo(existing);
    } else {
      try {
        const fullRepo = await apiGetRepository(repoResult.id);
        setSelectedRepo(fullRepo);
      } catch {
        setSelectedRepo({
          id: repoResult.id,
          github_repo_id: 0,
          full_name: repoResult.full_name,
          name: repoResult.name,
          owner: repoResult.owner,
          description: repoResult.description,
          html_url: `https://github.com/${repoResult.full_name}`,
          language: repoResult.language,
          stargazers_count: repoResult.stargazers_count,
          forks_count: 0,
          open_issues_count: repoResult.open_issues_count,
          last_synced_at: null,
          created_at: new Date().toISOString(),
        });
      }
    }
    setCurrentView("issues");
    setSearchPaletteOpen(false);
  };

  const handleSelectSearchResultIssue = async (issueResult: SearchResultIssue) => {
    try {
      const parentRepo =
        repositories.find((r) => r.id === issueResult.repository_id) ||
        (await apiGetRepository(issueResult.repository_id));
      setSelectedRepo(parentRepo);
      setCurrentView("issues");

      const fullIssue = await apiGetIssueDetails(issueResult.id);
      setSelectedIssue(fullIssue);
    } catch (err) {
      console.warn("Failed to load issue destination:", err);
      showNotification("error", "Failed to navigate to issue.");
    }
    setSearchPaletteOpen(false);
  };

  const handleSelectSearchResultPR = async (prResult: SearchResultPullRequest) => {
    try {
      const parentRepo =
        repositories.find((r) => r.id === prResult.repository_id) ||
        (await apiGetRepository(prResult.repository_id));
      setSelectedRepo(parentRepo);
      setCurrentView("pulls");
    } catch (err) {
      console.warn("Failed to load PR destination:", err);
      showNotification("error", "Failed to navigate to pull request.");
    }
    setSearchPaletteOpen(false);
  };

  const handleSelectInvestigation = async (invResult: SearchResultInvestigation) => {
    try {
      const parentRepo =
        repositories.find((r) => r.id === invResult.repository_id) ||
        (await apiGetRepository(invResult.repository_id));
      setSelectedRepo(parentRepo);
      setCurrentView("issues");

      const fullIssue = await apiGetIssueDetails(invResult.issue_id);
      setSelectedIssue(fullIssue);
    } catch (err) {
      console.warn("Failed to load investigation issue:", err);
      showNotification("error", "Failed to navigate to investigated issue.");
    }
    setSearchPaletteOpen(false);
  };

  const activeWorkspaceRepo = selectedRepo || repositories[0] || null;

  return (
    <div className="lisso-outer-canvas">
      <div className="lisso-workspace-shell">
        <Navbar
          user={user}
          currentView={currentView}
          repositoriesCount={repositories.length}
          activeRepo={activeWorkspaceRepo}
          activeSyncJob={activeSyncJob}
          notifications={notificationHistory}
          onNavigate={handleNavigate}
          onOpenAuth={(mode) => {
            setAuthMode(mode);
            setAuthModalOpen(true);
          }}
          onLogout={handleLogout}
          onOpenSearch={() => {
            if (!user) {
              setAuthMode("login");
              setAuthModalOpen(true);
            } else {
              setSearchPaletteOpen(true);
            }
          }}
          onClearNotifications={() => setNotificationHistory([])}
        />

        <main className="main-content" key={currentView}>
          {/* Global Floating Toast Notification */}
          {notification && (
            <div
              style={{
                position: "fixed",
                bottom: "1.5rem",
                right: "1.5rem",
                zIndex: 100,
                maxWidth: "420px",
                boxShadow: "var(--shadow-lg)",
                animation: "fadeIn 0.2s ease-out",
              }}
            >
              <div
                className={`alert ${
                  notification.type === "success" ? "alert-success" : "alert-danger"
                }`}
                style={{
                  margin: 0,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  padding: "0.85rem 1.15rem",
                  borderRadius: "var(--radius-md)",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: "0.6rem" }}>
                  {notification.type === "success" ? (
                    <CheckCircle2 size={18} style={{ flexShrink: 0 }} />
                  ) : (
                    <AlertCircle size={18} style={{ flexShrink: 0 }} />
                  )}
                  <span style={{ fontSize: "0.84rem", fontWeight: 600 }}>
                    {notification.message}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setNotification(null)}
                  style={{
                    background: "none",
                    border: "none",
                    color: "inherit",
                    cursor: "pointer",
                    padding: "2px",
                    marginLeft: "0.75rem",
                    display: "flex",
                    alignItems: "center",
                    opacity: 0.75,
                  }}
                  aria-label="Dismiss notification"
                >
                  <X size={14} />
                </button>
              </div>
            </div>
          )}

          {currentView === "overview" ? (
            <OverviewDashboard
              user={user}
              repositories={repositories}
              selectedRepo={activeWorkspaceRepo}
              activeSyncJob={activeSyncJob}
              syncingRepoId={syncingRepoId}
              onSelectRepo={(repo) => setSelectedRepo(repo)}
              onOpenAddRepo={() => handleOpenAddRepo()}
              onOpenAuth={() => {
                setAuthMode("login");
                setAuthModalOpen(true);
              }}
              onSyncRepo={handleSyncRepo}
              onNavigateView={(view, nextAiTab) => {
                if (nextAiTab) setAiSubTab(nextAiTab);
                handleNavigate(view);
              }}
              onOpenSearch={() => {
                if (!user) {
                  setAuthMode("login");
                  setAuthModalOpen(true);
                } else {
                  setSearchPaletteOpen(true);
                }
              }}
              onSelectIssue={(issue) => setSelectedIssue(issue)}
              onRefreshRepositories={loadRepositories}
            />
          ) : currentView === "ai" ? (
            <AIIntelligenceHub
              user={user}
              repositories={repositories}
              selectedRepo={activeWorkspaceRepo}
              initialSubTab={aiSubTab}
              onSelectRepo={(repo) => setSelectedRepo(repo)}
              onOpenAuth={(mode) => {
                setAuthMode(mode);
                setAuthModalOpen(true);
              }}
            />
          ) : (currentView === "issues" || currentView === "pulls") && activeWorkspaceRepo ? (
            <IssueExplorer
              repository={activeWorkspaceRepo}
              repositories={repositories}
              onSelectRepository={(repo) => setSelectedRepo(repo)}
              onBack={() => setCurrentView("repositories")}
              onSelectIssue={(issue) => setSelectedIssue(issue)}
              onSyncRepo={() => handleSyncRepo(activeWorkspaceRepo)}
              initialTab={currentView === "pulls" ? "pulls" : "issues"}
              onTabChange={(tab) => setCurrentView(tab)}
            />
          ) : (
            <RepositoryList
              repositories={repositories}
              loading={reposLoading}
              onSelectRepo={(repo) => {
                setSelectedRepo(repo);
                setCurrentView("issues");
              }}
              onDeleteRepo={handleDeleteRepo}
              onSyncRepo={handleSyncRepo}
              onOpenAddRepo={() => handleOpenAddRepo()}
              onQuickIngest={(repoStr) => handleOpenAddRepo(repoStr)}
            />
          )}
        </main>
      </div>

      {/* Modals */}
      <AuthModal
        initialMode={authMode}
        isOpen={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        onSuccess={handleAuthSuccess}
      />

      <AddRepositoryModal
        isOpen={addRepoModalOpen}
        initialInput={prefillRepoInput}
        onClose={() => {
          setAddRepoModalOpen(false);
          setPrefillRepoInput("");
        }}
        onSuccess={() => {
          showNotification("success", "Repository successfully ingested!");
          loadRepositories();
        }}
      />

      <IssueDetailModal
        issue={selectedIssue}
        onClose={() => setSelectedIssue(null)}
        onSelectIssue={(iss) => setSelectedIssue(iss)}
      />

      <CommandPalette
        isOpen={searchPaletteOpen}
        onClose={() => setSearchPaletteOpen(false)}
        onSelectRepository={handleSelectSearchResultRepo}
        onSelectIssue={handleSelectSearchResultIssue}
        onSelectPullRequest={handleSelectSearchResultPR}
        onSelectInvestigation={handleSelectInvestigation}
        repositories={repositories}
        activeRepo={activeWorkspaceRepo}
      />
    </div>
  );
};
