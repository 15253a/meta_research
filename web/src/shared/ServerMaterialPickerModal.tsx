import * as React from "react";
import {
  AlertCircle,
  ArrowUp,
  ChevronRight,
  FileText,
  Folder,
  FolderOpen,
  HardDrive,
  Loader2,
  Server,
} from "lucide-react";
import {
  browseServerMaterials,
  cancelServerMaterialCursor,
  inspectServerMaterial,
  workMaterialErrorMessage,
  type ServerMaterialEntry,
  type ServerMaterialPage,
  type ServerMaterialSelection,
} from "@/workMaterialApi";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Textarea,
} from "@/design-system/ui";
import { cn } from "@/design-system/lib/cn";

export type ServerMaterialPickerModalProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirmSelection: (selection: ServerMaterialSelection) => void;
  initialPath?: string;
  initialDescription?: string;
  title?: string;
};

function parentDirectoryOf(absPath: string): string | null {
  const trimmed = absPath.trim().replace(/\/+$/, "");
  if (!trimmed || trimmed === "/") return null;
  const idx = trimmed.lastIndexOf("/");
  if (idx <= 0) return "/";
  return trimmed.slice(0, idx);
}

export function ServerMaterialPickerModal({
  open,
  onOpenChange,
  onConfirmSelection,
  initialPath = "/",
  initialDescription = "",
  title = "选择服务器上的原始材料",
}: ServerMaterialPickerModalProps) {
  const [pathInput, setPathInput] = React.useState(initialPath);
  const [description, setDescription] = React.useState(initialDescription);
  const [page, setPage] = React.useState<ServerMaterialPage | null>(null);
  const [entries, setEntries] = React.useState<ServerMaterialEntry[]>([]);
  const [selectedPath, setSelectedPath] = React.useState<string>("");
  const [browsing, setBrowsing] = React.useState(false);
  const [loadingMore, setLoadingMore] = React.useState(false);
  const [inspecting, setInspecting] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const activeCursorRef = React.useRef<string | null>(null);

  const releaseCursor = React.useCallback((cursor: string | null) => {
    if (!cursor) return;
    void cancelServerMaterialCursor(cursor).catch(() => undefined);
  }, []);

  const openDirectory = React.useCallback(
    async (targetPath: string) => {
      const normalized = targetPath.trim();
      if (!normalized) {
        setError("请输入服务器上的完整绝对路径。");
        return;
      }
      releaseCursor(activeCursorRef.current);
      activeCursorRef.current = null;
      setBrowsing(true);
      setError(null);
      try {
        const next = await browseServerMaterials(normalized);
        setPage(next);
        setEntries(next.entries);
        setPathInput(next.absolute_path);
        setSelectedPath(next.absolute_path);
        activeCursorRef.current = next.next_cursor;
      } catch (err) {
        setError(workMaterialErrorMessage(err));
      } finally {
        setBrowsing(false);
      }
    },
    [releaseCursor],
  );

  React.useEffect(() => {
    if (!open) {
      releaseCursor(activeCursorRef.current);
      activeCursorRef.current = null;
      return;
    }
    setDescription(initialDescription);
    void openDirectory(initialPath || "/");
    return () => {
      releaseCursor(activeCursorRef.current);
      activeCursorRef.current = null;
    };
  }, [open, initialPath, initialDescription, openDirectory, releaseCursor]);

  const handleLoadMore = async () => {
    if (!page?.next_cursor || loadingMore) return;
    setLoadingMore(true);
    setError(null);
    try {
      const next = await browseServerMaterials(page.absolute_path, page.next_cursor);
      setPage(next);
      setEntries((prev) => [...prev, ...next.entries]);
      activeCursorRef.current = next.next_cursor;
    } catch (err) {
      setError(workMaterialErrorMessage(err));
    } finally {
      setLoadingMore(false);
    }
  };

  const handleConfirm = async () => {
    const candidatePath = (selectedPath || pathInput).trim();
    if (!candidatePath) {
      setError("请先输入或选择服务器上的文件或目录路径。");
      return;
    }
    setInspecting(true);
    setError(null);
    try {
      const selection = await inspectServerMaterial(candidatePath, description.trim());
      releaseCursor(activeCursorRef.current);
      activeCursorRef.current = null;
      onConfirmSelection(selection);
      onOpenChange(false);
    } catch (err) {
      setError(workMaterialErrorMessage(err));
    } finally {
      setInspecting(false);
    }
  };

  const parentPath = page ? parentDirectoryOf(page.absolute_path) : parentDirectoryOf(pathInput);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="server-material-picker-dialog"
        className="max-w-[min(700px,calc(100vw-2rem))]"
      >
        <DialogHeader>
          <div className="flex items-center gap-2 text-[12px] font-semibold text-mr-accent-fg-soft">
            <Server className="h-3.5 w-3.5" aria-hidden="true" />
            <span>服务器只读材料浏览</span>
          </div>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            选择仅检查来源元数据，不复制原始大文件；确认提交后才会关联到当前工作。
          </DialogDescription>
        </DialogHeader>

        <div className="mt-3 space-y-3 text-[12px]">
          {page?.server ? (
            <dl className="m-0 grid grid-cols-1 sm:grid-cols-3 gap-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle p-2.5">
              <div>
                <dt className="text-mr-ink-muted">服务器</dt>
                <dd className="m-0 font-mono font-semibold text-mr-ink truncate" title={page.server.hostname}>
                  {page.server.hostname}
                </dd>
              </div>
              <div>
                <dt className="text-mr-ink-muted">系统</dt>
                <dd className="m-0 font-mono text-mr-ink truncate">{page.server.platform}</dd>
              </div>
              <div>
                <dt className="text-mr-ink-muted">运行账户</dt>
                <dd className="m-0 font-mono text-mr-ink truncate">{page.server.permission_context}</dd>
              </div>
            </dl>
          ) : null}

          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="mr-server-path-input" className="sr-only">
              服务器绝对路径
            </label>
            <Input
              id="mr-server-path-input"
              aria-label="服务器绝对路径"
              value={pathInput}
              onChange={(e) => {
                setPathInput(e.target.value);
                setSelectedPath(e.target.value);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void openDirectory(pathInput);
                }
              }}
              placeholder="/data/..."
              className="h-9 flex-1 min-w-[200px] font-mono text-[12px]"
            />
            <Button
              variant="outline"
              size="sm"
              disabled={browsing}
              onClick={() => void openDirectory(pathInput)}
            >
              {browsing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>打开目录</span>
            </Button>
            {parentPath ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={browsing}
                onClick={() => void openDirectory(parentPath)}
              >
                <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
                <span>上级目录</span>
              </Button>
            ) : null}
          </div>

          {error ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg px-3 py-2 text-mr-blocker-fg"
            >
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{error}</span>
            </div>
          ) : null}

          <div className="rounded-[11px] border border-mr-divider overflow-hidden">
            <div className="flex items-center justify-between bg-mr-surface-subtle px-3 py-1.5 text-mr-ink-muted border-b border-mr-divider">
              <span>原生顺序 · 子目录按需进入（不递归展开）</span>
              <span className="font-mono">
                {browsing ? "读取中…" : `已加载 ${entries.length} 项`}
              </span>
            </div>
            <ul className="server-material-dialog__listing m-0 p-0 list-none max-h-[260px] overflow-y-auto divide-y divide-mr-divider mr-pane-scroll">
              {page ? (
                <li>
                  <label
                    className={cn(
                      "server-material-picker__candidate flex items-center justify-between gap-3 px-3 py-2 cursor-pointer transition-colors",
                      selectedPath === page.absolute_path
                        ? "bg-mr-accent-soft/45"
                        : "bg-white hover:bg-mr-surface-subtle",
                    )}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <input
                        type="radio"
                        name="server-material-choice"
                        checked={selectedPath === page.absolute_path}
                        onChange={() => setSelectedPath(page.absolute_path)}
                        className="h-3.5 w-3.5 accent-[#5349D6] cursor-pointer"
                      />
                      <Folder className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                      <div className="min-w-0">
                        <div className="font-mono font-semibold text-mr-ink truncate">
                          {page.absolute_path}
                        </div>
                        <div className="text-mr-ink-muted">当前目录本身（按目录关联）</div>
                      </div>
                    </div>
                  </label>
                </li>
              ) : null}

              {entries.map((entry) => {
                const selectable = entry.kind === "file" || entry.kind === "directory";
                const checked = selectedPath === entry.absolute_path;
                return (
                  <li key={entry.absolute_path} className="bg-white">
                    <div
                      className={cn(
                        "server-material-picker__candidate flex items-center justify-between gap-2 px-3 py-2 transition-colors",
                        checked ? "bg-mr-accent-soft/45" : "hover:bg-mr-surface-subtle",
                      )}
                    >
                      <label
                        className={cn(
                          "flex items-center gap-2.5 min-w-0 flex-1",
                          selectable ? "cursor-pointer" : "opacity-60 cursor-not-allowed",
                        )}
                      >
                        <input
                          type="radio"
                          name="server-material-choice"
                          disabled={!selectable}
                          checked={checked}
                          onChange={() => {
                            if (selectable) setSelectedPath(entry.absolute_path);
                          }}
                          className="h-3.5 w-3.5 accent-[#5349D6] cursor-pointer disabled:cursor-not-allowed"
                        />
                        {entry.kind === "directory" ? (
                          <Folder className="h-4 w-4 text-mr-accent-fg-soft shrink-0" aria-hidden="true" />
                        ) : (
                          <FileText className="h-4 w-4 text-mr-ink-secondary shrink-0" aria-hidden="true" />
                        )}
                        <div className="min-w-0">
                          <div className="font-mono font-semibold text-mr-ink truncate" title={entry.absolute_path}>
                            {entry.name}
                          </div>
                          <div className="text-mr-ink-muted truncate">
                            {entry.kind === "directory"
                              ? "目录"
                              : entry.kind === "file"
                                ? `文件${entry.observation?.size ? ` · ${entry.observation.size} B` : ""}`
                                : `不可选（${entry.availability}）`}
                          </div>
                        </div>
                      </label>

                      {entry.kind === "directory" ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-[12px]"
                          disabled={browsing}
                          onClick={() => void openDirectory(entry.absolute_path)}
                        >
                          <span>进入</span>
                          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      ) : null}
                    </div>
                  </li>
                );
              })}

              {!browsing && entries.length === 0 ? (
                <li className="px-3 py-4 text-center text-mr-ink-muted">
                  当前目录下没有可列出的条目，可直接输入绝对路径并点击“选择此路径”。
                </li>
              ) : null}
            </ul>

            {page?.next_cursor ? (
              <div className="border-t border-mr-divider bg-mr-surface-subtle px-3 py-2 text-center">
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2.5 text-[12px]"
                  disabled={loadingMore}
                  onClick={() => void handleLoadMore()}
                >
                  {loadingMore ? "加载更多中…" : "加载更多目录项"}
                </Button>
              </div>
            ) : null}
          </div>

          <label className="block space-y-1">
            <span className="font-semibold text-mr-ink-secondary">
              原始材料说明（提交时保留原文）
            </span>
            <Textarea
              aria-label="原始材料说明"
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="说明材料的内容、用途或背景，供后续研究阶段参考。"
            />
          </label>
        </div>

        <DialogFooter className="mt-4">
          <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            variant="primary"
            size="sm"
            disabled={inspecting || !(selectedPath || pathInput).trim()}
            data-testid="confirm-server-material-btn"
            onClick={() => void handleConfirm()}
          >
            {inspecting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <HardDrive className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>{inspecting ? "检查路径中…" : "选择此路径"}</span>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
