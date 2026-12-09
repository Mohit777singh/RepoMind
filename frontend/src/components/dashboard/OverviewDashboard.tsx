import React, { useEffect, useMemo, useState } from "react";
import {
  apiGetArchitectureStatus,
  apiGetIssueDetails,
  apiGetReadiness,
  apiGetRepoIndexStatus,
  apiGetRepositoryIssues,
  apiGetRepositoryPullRequests,
  apiIndexRepoCode,
  apiListArchitectureDiagrams,
  apiListArchitectureSnapshots,
  apiListConversations,
  apiSearchInvestigations,
} from "../../api";
import {
  ArchitectureDiagram,
  ArchitectureSnapshot,
  CodeIndexStatus,
  ConversationSummary,
  IngestionJob,
  Issue,
  PullRequest,
  Repository,
  SearchResultInvestigation,
  SystemReadiness,
  User,
} from "../../types";
import { ActivityFeed } from "./ActivityFeed";
import { ArchitecturePreviewSection } from "./ArchitecturePreviewSection";
import { DashboardHeader } from "./DashboardHeader";
import { IntelligenceOverview } from "./IntelligenceOverview";
import { QuickActions } from "./QuickActions";
import { RecentActivityTimeline } from "./RecentActivityTimeline";
import { RepoMindCapabilitiesFooter } from "./RepoMindCapabilitiesFooter";
import { RepositoryActivityCard } from "./RepositoryActivityCard";
import { RepositoryAnalyticsSection } from "./RepositoryAnalyticsSection";
import { RepositoryHealthCard } from "./RepositoryHealthCard";

interface OverviewDashboardProps {
  user: User | null;
  repositories: Repository[];
  selectedRepo: Repository | null;
  activeSyncJob: IngestionJob | null;
  syncingRepoId: number | null;
  onSelectRepo: (repo: Repository | null) => void;
  onOpenAddRepo: () => void;
  onOpenAuth: () => void;
  onSyncRepo: (repo: Repository) => void;
  onNavigateView: (view: "repositories" | "issues" | "pulls" | "ai", aiSubTab?: "chat" | "architecture" | "search") => void;
  onOpenSearch: () => void;
  onSelectIssue: (issue: Issue) => void;
  onRefreshRepositories: () => void;
}

export const OverviewDashboard: React.FC<OverviewDashboardProps> = ({
  user,
  repositories,
  selectedRepo,
  activeSyncJob,
  syncingRepoId,
  onSelectRepo,
  onOpenAddRepo,
  onOpenAuth,
  onSyncRepo,
  onNavigateView,
  onOpenSearch,
  onSelectIssue,
  onRefreshRepositories,
}) => {
  const activeRepo = useMemo(
    () => selectedRepo || (repositories.length > 0 ? repositories[0] : null),
    [selectedRepo, repositories]
  );

  const [indexStatus, setIndexStatus] = useState<CodeIndexStatus | null>(null);
  const [indexingRepoId, setIndexingRepoId] = useState<number | null>(null);
  const [latestInvestigation, setLatestInvestigation] = useState<SearchResultInvestigation | null>(null);
  const [latestIssue, setLatestIssue] = useState<Issue | null>(null);
  const [recentIssues, setRecentIssues] = useState<Issue[]>([]);
  const [recentPRs, setRecentPRs] = useState<PullRequest[]>([]);
  const [readiness, setReadiness] = useState<SystemReadiness | null>(null);
  const [architectureEnabled, setArchitectureEnabled] = useState<boolean | null>(null);
  const [latestSnapshot, setLatestSnapshot] = useState<ArchitectureSnapshot | null>(null);
  const [latestDiagram, setLatestDiagram] = useState<ArchitectureDiagram | null>(null);
  const [recentConversations, setRecentConversations] = useState<ConversationSummary[]>([]);
  const [loadingInsights, setLoadingInsights] = useState(false);

  // Load real system readiness & architecture availability
  useEffect(() => {
    let cancelled = false;
    apiGetReadiness()
      .then((res) => {
        if (!cancelled) setReadiness(res);
      })
      .catch(() => {
        if (!cancelled) setReadiness(null);
      });

    if (user) {
      apiGetArchitectureStatus()
        .then((res) => {
          if (!cancelled) setArchitectureEnabled(res.enabled);
        })
        .catch(() => {
          if (!cancelled) setArchitectureEnabled(null);
        });
    }
    return () => {
      cancelled = true;
    };
  }, [user]);

  // Load real repo-scoped telemetry when activeRepo changes
  useEffect(() => {
    if (!user || !activeRepo) {
      setIndexStatus(null);
      setLatestInvestigation(null);
      setLatestIssue(null);
      setRecentIssues([]);
      setRecentPRs([]);
      setLatestSnapshot(null);
      setLatestDiagram(null);
      return;
    }

    let cancelled = false;
    setLoadingInsights(true);

    Promise.all([
      apiGetRepoIndexStatus(activeRepo.id).catch(() => null),
      apiGetRepositoryIssues(activeRepo.id, { page: 1, per_page: 5 }).catch(() => null),
      apiGetRepositoryPullRequests(activeRepo.id, { page: 1, per_page: 5 }).catch(() => null),
      apiSearchInvestigations("e", 3, activeRepo.id).catch(() => []),
      apiListArchitectureSnapshots(activeRepo.id).catch(() => []),
      apiListConversations(activeRepo.id, 5, 0).catch(() => ({ items: [] })),
    ])
      .then(async ([idx, issuesPage, prsPage, invs, snaps, convs]) => {
        if (cancelled) return;
        setIndexStatus(idx);
        const items = issuesPage?.items || [];
        setRecentIssues(items);
        setRecentPRs(prsPage?.items || []);
        setLatestIssue(items.find((i) => i.state.toLowerCase() === "open") || items[0] || null);

        let chosenInv = invs && invs.length > 0 ? invs[0] : null;
        if (!chosenInv) {
          const fallbackInvs = await apiSearchInvestigations("a", 3, activeRepo.id).catch(() => []);
          if (!cancelled && fallbackInvs.length > 0) {
            chosenInv = fallbackInvs[0];
          }
        }

        const chosenSnap = snaps.find((s) => s.status === "completed") || snaps[0] || null;
        let chosenDiagram: ArchitectureDiagram | null = null;
        if (chosenSnap) {
          const diags = await apiListArchitectureDiagrams(activeRepo.id, chosenSnap.id).catch(() => []);
          if (!cancelled && diags.length > 0) {
            chosenDiagram = diags[0];
          }
        }

        if (!cancelled) {
          setLatestInvestigation(chosenInv);
          setLatestSnapshot(chosenSnap);
          setLatestDiagram(chosenDiagram);
          setRecentConversations(convs.items || []);
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingInsights(false);
      });

    return () => {
      cancelled = true;
    };
  }, [user, activeRepo?.id, activeRepo?.last_synced_at]);

  const handleIndexCode = async (repo: Repository) => {
    setIndexingRepoId(repo.id);
    try {
      const res = await apiIndexRepoCode(repo.id);
      setIndexStatus({
        repository_id: res.repository_id,
        status: res.status,
        total_files: res.total_files_discovered,
        indexed_chunks: res.total_chunks_indexed,
        last_indexed_at: new Date().toISOString(),
        error_message: null,
      });
      onRefreshRepositories();
    } catch (err) {
      console.warn("Failed to index repository code:", err);
    } finally {
      setIndexingRepoId(null);
    }
  };

  const handleInspectIssueById = async (issueId: number, repo: Repository) => {
    onSelectRepo(repo);
    try {
      const fullIssue = await apiGetIssueDetails(issueId);
      onSelectIssue(fullIssue);
    } catch {
      onNavigateView("issues");
    }
  };

  const contributors = useMemo(() => {
    return recentIssues
      .map((i) => i.author)
      .filter((a): a is string => Boolean(a));
  }, [recentIssues]);

  return (
    <div>
      <DashboardHeader
        user={user}
        repositories={repositories}
        activeRepo={activeRepo}
        contributors={contributors}
        onOpenAddRepo={onOpenAddRepo}
        onOpenAuth={onOpenAuth}
      />

      <div className="dashboard-grid">
        {/* LEFT COLUMN — Repository Overview & Productivity */}
        <div className="dashboard-column">
          <RepositoryHealthCard
            repositories={repositories}
            activeRepo={activeRepo}
            indexStatus={indexStatus}
            onOpenRepositories={() => onNavigateView("repositories")}
          />

          <RepositoryActivityCard
            repositories={repositories}
            activeRepo={activeRepo}
            indexStatus={indexStatus}
            onSelectRepo={(repo) => onSelectRepo(repo)}
            onOpenRepoIssues={(repo) => {
              onSelectRepo(repo);
              onNavigateView("issues");
            }}
          />
        </div>

        {/* CENTER COLUMN — Important Repository Activity & AI Insights */}
        <div className="dashboard-column">
          <IntelligenceOverview
            activeRepo={activeRepo}
            latestInvestigation={latestInvestigation}
            latestIssue={latestIssue}
            indexStatus={indexStatus}
            activeSyncJob={activeSyncJob}
            syncingRepoId={syncingRepoId}
            indexingRepoId={indexingRepoId}
            loadingInsights={loadingInsights}
            onOpenAddRepo={onOpenAddRepo}
            onOpenIssues={(repo) => {
              onSelectRepo(repo);
              onNavigateView("issues");
            }}
            onOpenPulls={(repo) => {
              onSelectRepo(repo);
              onNavigateView("pulls");
            }}
            onOpenArchitecture={(repo) => {
              onSelectRepo(repo);
              onNavigateView("ai", "architecture");
            }}
            onInspectIssueById={handleInspectIssueById}
            onInspectIssue={(issue) => {
              if (activeRepo) onSelectRepo(activeRepo);
              onSelectIssue(issue);
            }}
            onSyncRepo={onSyncRepo}
            onIndexCode={handleIndexCode}
          />
        </div>

        {/* RIGHT COLUMN — Quick Actions & AI Intelligence Summary */}
        <div className="dashboard-column dashboard-column-right">
          <QuickActions
            activeRepo={activeRepo}
            isSyncing={Boolean(activeRepo && syncingRepoId === activeRepo.id)}
            onConnectRepo={onOpenAddRepo}
            onSyncRepo={() => {
              if (activeRepo) onSyncRepo(activeRepo);
            }}
            onAnalyzeIssue={() => {
              if (activeRepo) {
                onSelectRepo(activeRepo);
                onNavigateView("issues");
              }
            }}
            onSearchCodebase={onOpenSearch}
            onExplorePulls={() => {
              if (activeRepo) {
                onSelectRepo(activeRepo);
                onNavigateView("pulls");
              }
            }}
            onOpenAIChat={() => onNavigateView("ai", "chat")}
            onOpenArchitecture={() => onNavigateView("ai", "architecture")}
          />

          <ActivityFeed
            activeRepo={activeRepo}
            readiness={readiness}
            architectureEnabled={architectureEnabled}
            latestSnapshot={latestSnapshot}
            indexStatus={indexStatus}
            recentConversations={recentConversations}
            onOpenAIWorkspace={() => onNavigateView("ai", "chat")}
          />
        </div>
      </div>

      {/* EXTENDED SCROLLABLE SECTIONS: Charts, Pipeline Diagram, Activity Timeline, Platform Guide */}
      <div className="dashboard-section-stack">
        <RepositoryAnalyticsSection
          repositories={repositories}
          activeRepo={activeRepo}
          onSelectRepo={(repo) => onSelectRepo(repo)}
        />

        <ArchitecturePreviewSection
          activeRepo={activeRepo}
          latestSnapshot={latestSnapshot}
          latestDiagram={latestDiagram}
          onNavigateView={onNavigateView}
          onOpenSearch={onOpenSearch}
        />

        <RecentActivityTimeline
          activeRepo={activeRepo}
          recentIssues={recentIssues}
          recentPRs={recentPRs}
          onInspectIssue={(issue) => {
            if (activeRepo) onSelectRepo(activeRepo);
            onSelectIssue(issue);
          }}
          onOpenIssues={(repo) => {
            onSelectRepo(repo);
            onNavigateView("issues");
          }}
          onOpenPulls={(repo) => {
            onSelectRepo(repo);
            onNavigateView("pulls");
          }}
        />

        <RepoMindCapabilitiesFooter
          onNavigateView={onNavigateView}
          onOpenSearch={onOpenSearch}
        />
      </div>
    </div>
  );
};
