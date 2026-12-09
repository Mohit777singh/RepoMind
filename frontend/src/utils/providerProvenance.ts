import type { IssueAnalysis } from "../types";

export interface ArtifactProviderBadge {
  key: "diagnosis" | "solution" | "patch";
  label: string;
  provider: string;
  model?: string | null;
  isFallback: boolean;
}

export interface FallbackBadgeInfo {
  label: string;
  title: string;
  isExternal: boolean;
}

export function formatProviderSummary(analysis: Pick<IssueAnalysis, "llm_provider" | "llm_model" | "provider_info">): string | null {
  if (!analysis.llm_provider) {
    return null;
  }
  const providersUsed = analysis.provider_info?.summary?.providers_used;
  if (analysis.llm_provider === "mixed" && providersUsed && providersUsed.length > 0) {
    return `Mixed (${providersUsed.join(" + ")})`;
  }
  return `${analysis.llm_provider}${analysis.llm_model ? ` (${analysis.llm_model})` : ""}`;
}

export function getFallbackBadgeInfo(
  analysis: Pick<IssueAnalysis, "llm_provider" | "provider_failover" | "fallback_used" | "execution_status" | "provider_info">
): FallbackBadgeInfo | null {
  const failover = Boolean(analysis.provider_failover || analysis.provider_info?.summary?.provider_failover);
  const fallbackUsed = Boolean(analysis.fallback_used || analysis.provider_info?.summary?.fallback_used);
  if (!failover && !fallbackUsed) {
    return null;
  }

  const providersUsed = analysis.provider_info?.summary?.providers_used || [];
  if (failover) {
    const usedOllama = providersUsed.includes("ollama");
    const usedGemini = providersUsed.includes("gemini");
    if (usedOllama && (!usedGemini || analysis.llm_provider === "ollama" || analysis.llm_provider === "mixed")) {
      return {
        label: "Ollama Fallback",
        title: "Primary Gemini provider was unavailable or failed; local Ollama fallback completed one or more stages.",
        isExternal: false,
      };
    }
    if (usedGemini && analysis.llm_provider !== "gemini") {
      return {
        label: "External Fallback (Gemini)",
        title: "External Gemini fallback handled one or more stages.",
        isExternal: true,
      };
    }
    return {
      label: "Provider Failover",
      title: "Provider failover occurred during investigation.",
      isExternal: usedGemini,
    };
  }

  return {
    label: analysis.execution_status === "partial_fallback" ? "Partial Deterministic Fallback" : "Deterministic Fallback",
    title: "One or more workflow stages used deterministic fallback logic instead of an LLM response.",
    isExternal: false,
  };
}

export function getArtifactProviderBadges(
  analysis: Pick<IssueAnalysis, "provider_info">
): ArtifactProviderBadge[] {
  const artifactProviders = analysis.provider_info?.summary?.artifact_providers;
  if (!artifactProviders) {
    return [];
  }

  const ordered: Array<{ key: "diagnosis" | "solution" | "patch"; label: string }> = [
    { key: "diagnosis", label: "Diagnosis" },
    { key: "solution", label: "Solution" },
    { key: "patch", label: "Patch" },
  ];

  const badges: ArtifactProviderBadge[] = [];
  for (const item of ordered) {
    const entry = artifactProviders[item.key];
    if (entry?.provider) {
      badges.push({
        key: item.key,
        label: item.label,
        provider: entry.provider,
        model: entry.model,
        isFallback: Boolean(entry.provider_failover || entry.fallback_used),
      });
    }
  }
  return badges;
}
