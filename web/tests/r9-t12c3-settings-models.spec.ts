import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { extname, resolve } from "node:path";

const WEB_ROOT =
  process.env.META_RESEARCH_WEB_DIST ??
  resolve(import.meta.dirname, "../../src/meta_research/web_dist");

function contentTypeFor(filePath: string): string {
  switch (extname(filePath)) {
    case ".js":
      return "application/javascript; charset=utf-8";
    case ".css":
      return "text/css; charset=utf-8";
    case ".svg":
      return "image/svg+xml";
    case ".html":
      return "text/html; charset=utf-8";
    default:
      return "application/octet-stream";
  }
}

function attachErrorGuards(
  page: Page,
  options?: { allowConsoleError?: RegExp[] },
) {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      const text = msg.text();
      if (options?.allowConsoleError?.some((pat) => pat.test(text))) return;
      consoleErrors.push(text);
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(String(err));
  });
  return {
    assertClean(label: string) {
      expect(consoleErrors, `${label} console errors`).toEqual([]);
      expect(pageErrors, `${label} page errors`).toEqual([]);
    },
  };
}

interface MockRuntimeConditions {
  quest_ref: string;
  text: string;
  revision: string;
  research_style: string;
  literature_configuration: {
    mode: string;
    library_entry_url: string;
    institution_required: boolean;
  };
  stage_models: Record<string, string>;
  available_stage_models: string[];
  model_catalog: Record<string, unknown>;
}

async function mountSettingsMock(
  page: Page,
  options: {
    initialConditions: Omit<MockRuntimeConditions, "quest_ref">;
    refreshCatalogResponse?: { status: number; body: Record<string, unknown> };
  },
) {
  const snapshot = JSON.parse(
    await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"),
  );
  snapshot.human_collaboration.human_requests.items = [];
  const questRef: string = snapshot.research_space.current_quest.quest_ref;

  let currentConditions: MockRuntimeConditions = {
    quest_ref: questRef,
    ...options.initialConditions,
  };
  const savedPayloads: Array<Record<string, unknown>> = [];
  const refreshRequests: string[] = [];

  await page.context().addCookies([
    {
      name: "meta_research_csrf",
      value: "test-csrf",
      domain: "r9-t12c3.test",
      path: "/",
    },
  ]);

  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://r9-t12c3.test") return route.abort();
    const json = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });

    if (url.pathname === "/api/v1/snapshot") return json(snapshot);
    if (url.pathname === "/api/v1/status") {
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: snapshot.revision ?? 30,
        revision_domain: snapshot.revision_domain,
        observed_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        state: "running",
        current_task: null,
        waiting_reason: null,
        pending_requests: 0,
        foreground: snapshot.research_control.foreground,
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname === "/api/v1/preferences") {
      return json({ output_language: "zh", codex_fast_mode: false });
    }
    if (url.pathname === "/api/v1/codex/account") {
      return json({
        status: "authenticated",
        account: { email: "researcher@example.edu", plan: "pro" },
        login: null,
        quota: null,
      });
    }
    if (url.pathname === "/api/v1/runtime/models") {
      refreshRequests.push(url.search);
      const resp = options.refreshCatalogResponse ?? {
        status: 200,
        body: currentConditions.model_catalog,
      };
      if (resp.status === 200) {
        currentConditions = {
          ...currentConditions,
          model_catalog: resp.body,
          available_stage_models: Array.isArray(resp.body.models)
            ? (resp.body.models as Array<{ model_id: string }>).map((m) => m.model_id)
            : currentConditions.available_stage_models,
        };
      }
      return json(resp.body, resp.status);
    }
    if (url.pathname.endsWith("/runtime-conditions")) {
      if (req.method() === "GET") return json(currentConditions);
      if (req.method() === "PUT") {
        const body = req.postDataJSON() as Record<string, unknown>;
        savedPayloads.push(body);
        currentConditions = {
          ...currentConditions,
          text: String(body.text ?? currentConditions.text),
          revision: `rev-${savedPayloads.length + 1}`,
          stage_models:
            (body.stage_models as Record<string, string>) ??
            currentConditions.stage_models,
        };
        return json(currentConditions);
      }
    }
    if (url.pathname.endsWith("/research-time")) {
      return json({
        quest_ref: questRef,
        budget_revision: "budget-1",
        budget_kind: "finite",
        approved_seconds: 86400,
        used_seconds: 1200,
        confirmed_used_seconds: 1200,
        remaining_seconds: 85200,
        overrun_seconds: 0,
        observed_at: 1794232800,
        accuracy: "exact",
        status: "running",
        unknown_intervals: [],
        shared: true,
      });
    }
    if (url.pathname === "/api/v1/events") {
      return route.fulfill({ contentType: "text/event-stream", body: ": ok\n\n" });
    }
    if (url.pathname.startsWith("/api/")) {
      return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });
    }
    const file = resolve(
      WEB_ROOT,
      url.pathname === "/" ? "index.html" : `.${url.pathname}`,
    );
    return route.fulfill({
      contentType: contentTypeFor(file),
      body: await readFile(file),
    });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-t12c3.test/?workspace=1", {
    waitUntil: "domcontentloaded",
  });
  await page.getByRole("button", { name: "修改配置", exact: true }).click();
  const modal = page.getByTestId("settings-center-modal");
  await expect(modal).toBeVisible();
  return { modal, savedPayloads, refreshRequests };
}

test("#12c-3 Settings Center supports engine-agnostic model discovery, live refresh, and custom model input", async ({
  page,
}) => {
  const errors = attachErrorGuards(page);
  const { modal, savedPayloads, refreshRequests } = await mountSettingsMock(page, {
    initialConditions: {
      text: JSON.stringify({ time_budget: "24h", literature: { mode: "oa_only" } }, null, 2),
      revision: "rev-1",
      research_style: "balanced",
      literature_configuration: {
        mode: "oa_only",
        library_entry_url: "",
        institution_required: false,
      },
      stage_models: {
        idea: "claude-opus-4-6",
        plan: "claude-opus-4-6",
        bundle: "claude-sonnet-4-5",
        target: "claude-sonnet-4-5",
        reasoning: "claude-opus-4-6",
      },
      available_stage_models: ["claude-opus-4-6", "claude-sonnet-4-5"],
      model_catalog: {
        engine_id: "claude",
        engine_display_name: "Claude Code",
        engine_status: "ready",
        observed_version: "2.4.0",
        source: "live",
        degraded: false,
        degraded_reason: null,
        observed_at: 1794232800,
        default_model: "claude-opus-4-6",
        models: [
          {
            model_id: "claude-opus-4-6",
            display_name: "Claude Opus 4.6",
            supported_reasoning_levels: ["low", "high", "max"],
          },
          {
            model_id: "claude-sonnet-4-5",
            display_name: "Claude Sonnet 4.5",
            supported_reasoning_levels: ["low", "high"],
          },
        ],
      },
    },
    refreshCatalogResponse: {
      status: 200,
      body: {
        engine_id: "claude",
        engine_display_name: "Claude Code",
        engine_status: "ready",
        observed_version: "2.5.0",
        source: "live",
        degraded: false,
        degraded_reason: null,
        observed_at: 1794232900,
        default_model: "claude-opus-5-0",
        models: [
          {
            model_id: "claude-opus-5-0",
            display_name: "Claude Opus 5.0",
            supported_reasoning_levels: ["low", "high", "max"],
          },
          {
            model_id: "claude-opus-4-6",
            display_name: "Claude Opus 4.6",
            supported_reasoning_levels: ["low", "high", "max"],
          },
          {
            model_id: "claude-sonnet-4-5",
            display_name: "Claude Sonnet 4.5",
            supported_reasoning_levels: ["low", "high"],
          },
        ],
      },
    },
  });

  const section = modal.getByRole("region", { name: "研究阶段模型" });
  await expect(section).toContainText("Claude Code · v2.4.0");
  await expect(section).toContainText("自动匹配最高可用推理强度");
  await expect(section).not.toContainText("固定为最高档");

  // Refresh discovers new model & version on demand
  await section.getByRole("button", { name: "刷新模型列表" }).click();
  expect(refreshRequests).toEqual(["?refresh=true"]);
  await expect(section).toContainText("Claude Code · v2.5.0");

  // Select newly discovered model for Idea
  const ideaSelect = section.getByLabel("研究构想（Idea）");
  await ideaSelect.selectOption("claude-opus-5-0");

  // Switch Plan into custom model input mode, verify invalid blank blocks save, then enter unseen model
  const planSelect = section.getByLabel("研究计划（Plan）");
  await planSelect.selectOption("__custom__");
  const planInput = section.getByRole("textbox", { name: "研究计划（Plan）" });
  await expect(planInput).toBeVisible();
  await planInput.fill("   ");
  await expect(section.getByRole("alert")).toContainText("请输入有效的模型标识");
  await expect(modal.getByRole("button", { name: "保存运行条件" })).toBeDisabled();

  await planInput.fill("claude-preview-2027");
  await expect(modal.getByRole("button", { name: "保存运行条件" })).toBeEnabled();
  await modal.getByRole("button", { name: "保存运行条件" }).click();
  await expect(modal.getByText("已保存，将用于后续新调用。")).toBeVisible();

  expect(savedPayloads).toHaveLength(1);
  expect(savedPayloads[0].stage_models).toEqual({
    idea: "claude-opus-5-0",
    plan: "claude-preview-2027",
    bundle: "claude-sonnet-4-5",
    target: "claude-sonnet-4-5",
    reasoning: "claude-opus-4-6",
  });

  // Custom unlisted saved model offers "从列表选择" switch back
  await section
    .getByTestId("stage-model-field-plan")
    .getByRole("button", { name: /从列表选择/ })
    .click();
  await expect(section.getByRole("combobox", { name: "研究计划（Plan）" })).toBeVisible();

  errors.assertClean("#12c-3 engine-agnostic discovery + custom model");
});

test("#12c-3 Settings Center degrades gracefully offline without locking custom model edits", async ({
  page,
}) => {
  const errors = attachErrorGuards(page, {
    allowConsoleError: [/status of 503 \(Service Unavailable\)/],
  });
  const { modal, savedPayloads, refreshRequests } = await mountSettingsMock(page, {
    initialConditions: {
      text: JSON.stringify({ time_budget: "24h", literature: { mode: "oa_only" } }, null, 2),
      revision: "rev-1",
      research_style: "balanced",
      literature_configuration: {
        mode: "oa_only",
        library_entry_url: "",
        institution_required: false,
      },
      stage_models: {
        idea: "gpt-9.0-aurora",
        plan: "gpt-9.0-aurora",
        bundle: "gpt-9.0-aurora",
        target: "gpt-9.0-aurora",
        reasoning: "gpt-9.0-aurora",
      },
      available_stage_models: [],
      model_catalog: {
        engine_id: "codex",
        engine_display_name: "Codex CLI",
        engine_status: "unavailable",
        observed_version: null,
        source: "fallback",
        degraded: true,
        degraded_reason: "offline",
        observed_at: null,
        default_model: null,
        models: [],
      },
    },
    refreshCatalogResponse: {
      status: 503,
      body: { detail: { code: "engine_unavailable" } },
    },
  });

  const section = modal.getByRole("region", { name: "研究阶段模型" });
  await expect(section).toContainText("Codex CLI");
  await expect(section.getByRole("status")).toContainText("自定义模型标识");
  await expect(section).not.toContainText("暂不可选");

  // All 5 stages stay editable textboxes even when offline
  const targetInput = section.getByRole("textbox", { name: "任务执行（Target）" });
  await expect(targetInput).toBeEnabled();
  await expect(targetInput).toHaveValue("gpt-9.0-aurora");

  // Failed refresh displays calm message without losing or locking user input
  await section.getByRole("button", { name: "刷新模型列表" }).click();
  expect(refreshRequests).toEqual(["?refresh=true"]);
  await expect(section.getByRole("status")).toContainText("在线刷新模型列表失败");
  await expect(targetInput).toBeEnabled();

  await targetInput.fill("gpt-9.5-custom-preview");
  await modal.getByRole("button", { name: "保存运行条件" }).click();
  await expect(modal.getByText("已保存，将用于后续新调用。")).toBeVisible();

  expect(savedPayloads).toHaveLength(1);
  expect((savedPayloads[0].stage_models as Record<string, string>).target).toBe(
    "gpt-9.5-custom-preview",
  );

  errors.assertClean("#12c-3 offline degraded fallback");
});
