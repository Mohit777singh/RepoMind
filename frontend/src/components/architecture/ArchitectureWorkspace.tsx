import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  GitCompare,
  Layers,
  Network,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import {
  apiAnalyzeArchitecture,
  apiDeleteDiagram,
  apiGenerateCustomDiagram,
  apiGetSnapshotGraph,
  apiListArchitectureDiagrams,
  apiListArchitectureSnapshots,
  apiUpdateDiagram,
} from "../../api";
import {
  ArchitectureDiagram,
  ArchitectureNode,
  ArchitectureSnapshot,
  DiagramType,
  Repository,
} from "../../types";
import { ArchitectureChangesView } from "./ArchitectureChangesView";
import { ComponentInspectorPanel } from "./ComponentInspectorPanel";
import { CustomDiagramModal } from "./CustomDiagramModal";
import { MermaidViewer } from "./MermaidViewer";

interface ArchitectureWorkspaceProps {
  repositories: Repository[];
  selectedRepo: Repository | null;
  onSelectRepo: (repo: Repository) => void;
}

export const ArchitectureWorkspace: React.FC<ArchitectureWorkspaceProps> = ({
  repositories,
  selectedRepo,
  onSelectRepo,
}) => {
  const [snapshots, setSnapshots] = useState<ArchitectureSnapshot[]>([]);
  const [activeSnapshotId, setActiveSnapshotId] = useState<number | null>(null);
  const [graphNodes, setGraphNodes] = useState<ArchitectureNode[]>([]);
  const [diagrams, setDiagrams] = useState<ArchitectureDiagram[]>([]);
  const [activeDiagramId, setActiveDiagramId] = useState<number | null>(null);

  const [mode, setMode] = useState<"diagrams" | "changes">("diagrams");
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [inspectorSnapshotId, setInspectorSnapshotId] = useState<number | null>(null);
  const [highlightedNodeIds, setHighlightedNodeIds] = useState<Set<string>>(new Set());

  const [analyzing, setAnalyzing] = useState(false);
  const [loading, setLoading] = useState(false);
  const [customModalOpen, setCustomModalOpen] = useState(false);
  const [generatingCustom, setGeneratingCustom] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadSnapshotData = useCallback(async (repoId: number, snapId: number) => {
    const [diags, graph] = await Promise.all([
      apiListArchitectureDiagrams(repoId, snapId),
      apiGetSnapshotGraph(repoId, snapId),
    ]);
    setDiagrams(diags);
    setGraphNodes(graph.nodes);
    setActiveDiagramId((prev) =>
      prev && diags.some((d) => d.id === prev) ? prev : diags[0]?.id ?? null
    );
  }, []);

  const loadRepoArchitecture = useCallback(
    async (repoId: number) => {
      setLoading(true);
      setError(null);
      setSelectedNodeId(null);
      setHighlightedNodeIds(new Set());
      try {
        const snaps = await apiListArchitectureSnapshots(repoId);
        setSnapshots(snaps);
        const latestCompleted = snaps.find((s) => s.status === "completed") || snaps[0];
        if (latestCompleted) {
          setActiveSnapshotId(latestCompleted.id);
          await loadSnapshotData(repoId, latestCompleted.id);
        } else {
          setActiveSnapshotId(null);
          setDiagrams([]);
          setGraphNodes([]);
          setActiveDiagramId(null);
        }
      } catch (err: any) {
        setError(err?.message || "Unable to load architecture snapshots.");
      } finally {
        setLoading(false);
      }
    },
    [loadSnapshotData]
  );

  useEffect(() => {
    if (selectedRepo?.id) {
      loadRepoArchitecture(selectedRepo.id);
    }
  }, [selectedRepo?.id, loadRepoArchitecture]);

  const handleAnalyze = async (forceRefresh: boolean = false) => {
    if (!selectedRepo) return;
    setAnalyzing(true);
    setError(null);
    try {
      const snap = await apiAnalyzeArchitecture(selectedRepo.id, {
        force_refresh: forceRefresh,
        generate_diagrams: true,
      });
      const snaps = await apiListArchitectureSnapshots(selectedRepo.id);
      setSnapshots(snaps);
      setActiveSnapshotId(snap.id);
      await loadSnapshotData(selectedRepo.id, snap.id);
      setMode("diagrams");
    } catch (err: any) {
      setError(err?.message || "Architecture analysis failed.");
    } finally {
      setAnalyzing(false);
    }
  };

  const handleSwitchSnapshot = async (snapId: number) => {
    if (!selectedRepo) return;
    setActiveSnapshotId(snapId);
    setSelectedNodeId(null);
    setInspectorSnapshotId(null);
    setHighlightedNodeIds(new Set());
    await loadSnapshotData(selectedRepo.id, snapId);
  };

  const handleGenerateCustom = async (payload: {
    diagram_type: DiagramType;
    prompt: string;
    scope_type: "entire_repository" | "module" | "files" | "api_layer" | "database_layer";
    selected_modules: string[];
    selected_files: string[];
    provider_mode: "auto" | "gemini" | "ollama";
  }) => {
    if (!selectedRepo) return;
    setGeneratingCustom(true);
    try {
      const created = await apiGenerateCustomDiagram(
        selectedRepo.id,
        payload,
        activeSnapshotId ?? undefined
      );
      setDiagrams((prev) => [...prev, created]);
      setActiveDiagramId(created.id);
      setMode("diagrams");
    } finally {
      setGeneratingCustom(false);
    }
  };

  const handleSaveDiagramCode = async (diagramId: number, newCode: string) => {
    if (!selectedRepo) return;
    const updated = await apiUpdateDiagram(selectedRepo.id, diagramId, { mermaid_code: newCode });
    setDiagrams((prev) => prev.map((d) => (d.id === diagramId ? updated : d)));
  };

  const handleDeleteDiagram = async (diagramId: number, e: React.MouseEvent) => {
    e.stopPropagation();
    if (!selectedRepo) return;
    await apiDeleteDiagram(selectedRepo.id, diagramId);
    setDiagrams((prev) => {
      const next = prev.filter((d) => d.id !== diagramId);
      if (activeDiagramId === diagramId) setActiveDiagramId(next[0]?.id ?? null);
      return next;
    });
  };

  const activeSnapshot = useMemo(
    () => snapshots.find((s) => s.id === activeSnapshotId) || null,
    [snapshots, activeSnapshotId]
  );

  const activeDiagram = useMemo(
    () => diagrams.find((d) => d.id === activeDiagramId) || null,
    [diagrams, activeDiagramId]
  );

  const systemDiagrams = useMemo(() => diagrams.filter((d) => !d.is_custom), [diagrams]);
  const customDiagrams = useMemo(() => diagrams.filter((d) => d.is_custom), [diagrams]);

  if (!selectedRepo) {
    return (
      <div className="arch-empty-workspace">
        <Network size={40} style={{ color: "var(--accent-color)" }} />
        <h2>Repository Architecture Intelligence</h2>
        <p>Select or ingest a repository to extract its codebase structure, diagrams, change history, and AI explanations.</p>
        {repositories.length > 0 && (
          <div className="arch-repo-picker">
            {repositories.slice(0, 6).map((repo) => (
              <button key={repo.id} className="arch-btn-secondary" onClick={() => onSelectRepo(repo)}>
                {repo.full_name}
              </button>
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="arch-workspace">
      {/* Top Workspace Header */}
      <div className="arch-topbar">
        <div className="arch-topbar-left">
          <div className="arch-topbar-title">
            <Network size={18} style={{ color: "var(--accent-color)" }} />
            <h2>Architecture Intelligence</h2>
            <select
              className="arch-select-sm"
              value={selectedRepo.id}
              onChange={(e) => {
                const found = repositories.find((r) => r.id === Number(e.target.value));
                if (found) onSelectRepo(found);
              }}
            >
              {repositories.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.full_name}
                </option>
              ))}
            </select>
          </div>

          {activeSnapshot && (
            <div className="arch-snapshot-pills">
              <span className="arch-badge arch-badge-accent">Snapshot v{activeSnapshot.version}</span>
              {activeSnapshot.commit_sha && (
                <span className="arch-badge arch-badge-neutral">{activeSnapshot.commit_sha.slice(0, 7)}</span>
              )}
              <span className="arch-stat-text">
                {activeSnapshot.files_analyzed} files • {graphNodes.length} nodes
                {activeSnapshot.files_unparsed > 0 ? ` • ${activeSnapshot.files_unparsed} unparsed` : ""}
              </span>
            </div>
          )}
        </div>

        <div className="arch-topbar-actions">
          <div className="arch-btn-group">
            <button
              className={`arch-mini-btn ${mode === "diagrams" ? "arch-mini-btn-primary" : ""}`}
              onClick={() => setMode("diagrams")}
            >
              <Layers size={14} /> Diagrams ({diagrams.length})
            </button>
            <button
              className={`arch-mini-btn ${mode === "changes" ? "arch-mini-btn-primary" : ""}`}
              onClick={() => setMode("changes")}
            >
              <GitCompare size={14} /> Changes & Diff
            </button>
          </div>

          {activeSnapshot && (
            <button className="arch-btn-secondary arch-btn-sm" onClick={() => setCustomModalOpen(true)}>
              <Plus size={14} /> Custom Diagram
            </button>
          )}

          <button
            className="arch-btn-primary arch-btn-sm"
            disabled={analyzing}
            onClick={() => handleAnalyze(Boolean(activeSnapshot))}
          >
            <RefreshCw size={14} className={analyzing ? "spin" : ""} />
            {analyzing
              ? "Analyzing Repo..."
              : activeSnapshot
              ? "Re-Analyze"
              : "Generate Complete Architecture"}
          </button>
        </div>
      </div>

      {error && <div className="arch-error-banner">{error}</div>}

      {/* Main Three-Pane Body */}
      {!activeSnapshot && !loading ? (
        <div className="arch-empty-workspace">
          <Activity size={38} style={{ color: "var(--accent-color)" }} />
          <h3>No Architecture Snapshot for {selectedRepo.full_name}</h3>
          <p>
            Generate a deterministic AST & graph-backed architecture map of modules, APIs, classes, and database models
            with clickable Mermaid diagrams and AI inspection.
          </p>
          <button className="arch-btn-primary" onClick={() => handleAnalyze(false)} disabled={analyzing}>
            {analyzing ? "Analyzing..." : "Generate Complete Architecture"}
          </button>
        </div>
      ) : (
        <div className="arch-body-grid">
          {/* Left Diagram & Snapshot Collection Navigator */}
          <aside className="arch-left-nav">
            <div className="arch-nav-section">
              <div className="arch-nav-heading">Generated Diagrams</div>
              {systemDiagrams.map((d) => (
                <button
                  key={d.id}
                  className={`arch-nav-item ${mode === "diagrams" && activeDiagramId === d.id ? "active" : ""}`}
                  onClick={() => {
                    setActiveDiagramId(d.id);
                    setMode("diagrams");
                  }}
                >
                  <span className="arch-nav-item-title">{d.title}</span>
                  <span className="arch-nav-item-type">{d.diagram_type.replace("_", " ")}</span>
                </button>
              ))}
            </div>

            {customDiagrams.length > 0 && (
              <div className="arch-nav-section">
                <div className="arch-nav-heading">Custom Diagrams</div>
                {customDiagrams.map((d) => (
                  <div
                    key={d.id}
                    className={`arch-nav-item ${mode === "diagrams" && activeDiagramId === d.id ? "active" : ""}`}
                    onClick={() => {
                      setActiveDiagramId(d.id);
                      setMode("diagrams");
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.35rem" }}>
                      <span className="arch-nav-item-title">{d.title}</span>
                      <button
                        className="arch-icon-btn"
                        title="Delete custom diagram"
                        onClick={(e) => handleDeleteDiagram(d.id, e)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                    <span className="arch-nav-item-type">{d.diagram_type.replace("_", " ")}</span>
                  </div>
                ))}
              </div>
            )}

            <div className="arch-nav-section">
              <div className="arch-nav-heading">Snapshot History</div>
              {snapshots.map((s) => (
                <button
                  key={s.id}
                  className={`arch-nav-item ${s.id === activeSnapshotId ? "active" : ""}`}
                  onClick={() => handleSwitchSnapshot(s.id)}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", width: "100%" }}>
                    <span>v{s.version}</span>
                    <span className={`arch-badge arch-badge-${s.status === "completed" ? "valid" : "invalid"}`}>
                      {s.status}
                    </span>
                  </div>
                  <span className="arch-nav-item-type">
                    {s.files_analyzed} files • {new Date(s.created_at).toLocaleDateString()}
                  </span>
                </button>
              ))}
            </div>
          </aside>

          {/* Center Diagram / Diff Viewport */}
          <main className="arch-center-pane">
            {mode === "changes" ? (
              <ArchitectureChangesView
                repoId={selectedRepo.id}
                snapshots={snapshots}
                onSelectNode={(sid, snapshotOverride) => {
                  setSelectedNodeId(sid);
                  setInspectorSnapshotId(snapshotOverride ?? null);
                }}
              />
            ) : activeDiagram ? (
              <MermaidViewer
                diagram={activeDiagram}
                selectedNodeId={selectedNodeId}
                highlightedNodeIds={highlightedNodeIds}
                onSelectNode={(sid) => {
                  setSelectedNodeId(sid);
                  setInspectorSnapshotId(null);
                }}
                onSaveCode={handleSaveDiagramCode}
              />
            ) : (
              <div className="arch-empty-inline">Select a diagram or click Re-Analyze.</div>
            )}
          </main>

          {/* Right Component Inspector & Ask AI */}
          {activeSnapshot && (
            <aside className="arch-right-pane">
              <ComponentInspectorPanel
                repoId={selectedRepo.id}
                snapshotId={inspectorSnapshotId ?? activeSnapshot.id}
                diagramId={activeDiagram?.id ?? null}
                selectedNodeId={selectedNodeId}
                onSelectNode={(sid) => setSelectedNodeId(sid)}
                onSelectDiagram={async (did) => {
                  if (inspectorSnapshotId && inspectorSnapshotId !== activeSnapshot.id) {
                    setActiveSnapshotId(inspectorSnapshotId);
                    await loadSnapshotData(selectedRepo.id, inspectorSnapshotId);
                  }
                  setInspectorSnapshotId(null);
                  setActiveDiagramId(did);
                  setMode("diagrams");
                }}
                onHighlightNodes={setHighlightedNodeIds}
                onClose={() => {
                  setSelectedNodeId(null);
                  setInspectorSnapshotId(null);
                  setHighlightedNodeIds(new Set());
                }}
              />
            </aside>
          )}
        </div>
      )}

      <CustomDiagramModal
        isOpen={customModalOpen}
        nodes={graphNodes}
        submitting={generatingCustom}
        onClose={() => setCustomModalOpen(false)}
        onGenerate={handleGenerateCustom}
      />
    </div>
  );
};
