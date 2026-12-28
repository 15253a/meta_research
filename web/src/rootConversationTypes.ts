import type {
  AuthoritativeBlock,
  HealthAlert,
  HealthCheckItem,
  SubmissionRevisionInfo,
} from "./runtimeAlerts";

export type RootConversationContext = {
  questRef?: string | null;
  revisionDomain?: string;
  foreground: {
    quest_ref: string;
    cycle_ref: string;
    question_ref: string;
    stage: string;
    status?: string;
    grant_status?: string;
  } | null;
  checks: readonly HealthCheckItem[];
  healthAlerts?: readonly HealthAlert[];
  authoritativeBlocks?: readonly AuthoritativeBlock[];
  submissionRevision?: SubmissionRevisionInfo | null;
  stale: boolean;
};
