type HostResourceMetric = {
  status: "ready" | "unavailable";
  source: string;
  reason_code: string | null;
};

type HostResourceGpuDevice = {
  uuid: string;
  name: string;
  utilization_percent: number | null;
  memory_used_mib: number | null;
  memory_total_mib: number | null;
  reason_code?: string | null;
};

export type HostResourceSample = {
  schema_ref: "meta-research/runtime-resources/v1";
  scope: "execution_host";
  host: { hostname: string };
  observed_at: number;
  sampled_from: number;
  sampled_to: number;
  refresh_interval_seconds: number;
  cpu: HostResourceMetric & {
    utilization_percent: number | null;
    sampled_from: number;
    sampled_to: number;
  };
  memory: HostResourceMetric & {
    used_bytes: number | null;
    total_bytes: number | null;
    observed_at: number;
  };
  gpu: {
    status: "ready" | "no_devices" | "unavailable";
    source: string;
    reason_code: string | null;
    devices: HostResourceGpuDevice[];
    observed_at: number;
  };
};
