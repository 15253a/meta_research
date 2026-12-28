import { fileURLToPath, URL } from "node:url";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const SPECIMEN_HTML = `<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <meta name="color-scheme" content="light" />
    <meta name="theme-color" content="#F6F6F3" />
    <link rel="icon" type="image/svg+xml" href="/assets/favicon.svg" />
    <title>Meta Research · 品牌视觉与专属元素库标本页（Dev Only）</title>
  </head>
  <body>
    <div id="specimen-root"></div>
    <script type="module" src="/src/design-system/specimen/main.tsx"></script>
  </body>
</html>`;

const PREVIEW_HTML = `<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <meta name="color-scheme" content="light" />
    <meta name="theme-color" content="#F4F6FB" />
    <link rel="icon" type="image/svg+xml" href="/assets/favicon.svg" />
    <title>Meta Research · 工作台主页预览（P1 + M1 · Dev Only）</title>
  </head>
  <body>
    <div id="workbench-preview-root"></div>
    <script type="module" src="/src/design-system/workbench-preview/main.tsx"></script>
  </body>
</html>`;

/** Dev-only virtual routes serving the element specimen and P1+M1 workbench preview without entering production builds. */
function devOnlySpecimenPlugin(): Plugin {
  return {
    name: "mr-dev-only-specimen",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        const rawUrl = req.url ?? "";
        const pathname = rawUrl.split("?")[0];
        if (pathname === "/specimen" || pathname === "/specimen/" || pathname === "/specimen.html") {
          try {
            const transformed = await server.transformIndexHtml(rawUrl, SPECIMEN_HTML);
            res.statusCode = 200;
            res.setHeader("Content-Type", "text/html; charset=utf-8");
            res.end(transformed);
            return;
          } catch (error) {
            next(error);
            return;
          }
        }
        if (pathname === "/preview" || pathname === "/preview/" || pathname === "/preview.html") {
          try {
            const transformed = await server.transformIndexHtml(rawUrl, PREVIEW_HTML);
            res.statusCode = 200;
            res.setHeader("Content-Type", "text/html; charset=utf-8");
            res.end(transformed);
            return;
          } catch (error) {
            next(error);
            return;
          }
        }
        next();
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), devOnlySpecimenPlugin()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  base: "/",
  build: {
    outDir: "../src/meta_research/web_dist",
    emptyOutDir: true,
    sourcemap: false,
    assetsDir: "assets",
  },
});
