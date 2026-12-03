import { ChaosExperiment, ExperimentRun } from '../../types';
import { apiClient } from './apiClient';

export interface CreateExperimentPayload {
  projectId: string;
  name: string;
  description?: string;
  faultType: string;
  durationSeconds: number;
  configuration: Record<string, unknown>;
}

export const chaosService = {
  async listExperiments(projectId?: string): Promise<ChaosExperiment[]> {
    const url = projectId ? `/experiments?project_id=${projectId}` : '/experiments';
    const response = await apiClient.get<ChaosExperiment[] | { items: ChaosExperiment[] }>(url);
    return Array.isArray(response) ? response : (response.items ?? []);
  },

  async getExperiment(id: string): Promise<ChaosExperiment> {
    return apiClient.get<ChaosExperiment>(`/experiments/${id}`);
  },

  async createExperiment(payload: CreateExperimentPayload): Promise<ChaosExperiment> {
    return apiClient.post<ChaosExperiment>('/experiments', {
      project_id: payload.projectId,
      name: payload.name,
      description: payload.description,
      fault_type: payload.faultType,
      duration_seconds: payload.durationSeconds,
      configuration: payload.configuration,
    });
  },

  async runExperiment(experimentId: string, sandboxId?: string, proxyId?: string): Promise<ExperimentRun> {
    return apiClient.post<ExperimentRun>(`/experiments/${experimentId}/run`, {
      sandbox_id: sandboxId || null,
      proxy_id: proxyId || null,
    });
  },

  async stopExperiment(experimentId: string): Promise<{ run_id: string; status: string; message: string }> {
    return apiClient.post<{ run_id: string; status: string; message: string }>(`/experiments/${experimentId}/stop`);
  },

  async generateRunPostmortem(experimentId: string, runId: string): Promise<Record<string, unknown>> {
    return apiClient.post<Record<string, unknown>>(`/experiments/${experimentId}/runs/${runId}/postmortem`, {});
  },
};
