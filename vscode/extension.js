"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const vscode = require("vscode");
const { LanguageClient } = require("vscode-languageclient/node");

let client = null;
let outputChannel = null;
let treeProvider = null;
let treeView = null;

const TERMINAL_RUN_STATUSES = new Set(["succeeded", "failed", "cancelled", "turn_limit"]);

function resolveCommand(configured) {
  const cmd = (configured || "toas").trim();
  if (cmd !== "toas" || process.platform === "win32") {
    return cmd;
  }
  const pathDirs = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  for (const dir of pathDirs) {
    const candidate = path.join(dir, "toas");
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  const localBin = path.join(os.homedir(), ".local", "bin", "toas");
  if (fs.existsSync(localBin)) {
    return localBin;
  }
  return cmd;
}

function buildDocumentSelector(patterns) {
  const list = Array.isArray(patterns) && patterns.length > 0 ? patterns : ["**/session*.md"];
  return list.map((pattern) => ({
    scheme: "file",
    language: "markdown",
    pattern,
  }));
}

function formatDuration(seconds) {
  const whole = Math.max(0, Math.floor(Number(seconds) || 0));
  if (whole < 60) {
    return `${whole}s`;
  }
  if (whole < 3600) {
    return `${Math.floor(whole / 60)}m`;
  }
  return `${Math.floor(whole / 3600)}h`;
}

function isTerminalRun(run) {
  return Boolean(run && typeof run.run_id === "string" && run.run_id && TERMINAL_RUN_STATUSES.has(run.status));
}

function stateLabel(row) {
  const run = row && row.run;
  if (!run) {
    return "idle";
  }
  let status = run.status === "succeeded" ? "ready" : String(run.status || "");
  if (status === "running" && run.execution_state === "waiting") {
    status = "waiting";
  }
  return `${status} ${formatDuration(run.elapsed_s)}`;
}

function contextValueForRow(row) {
  const tier = String((row && row.tier) || "idle");
  if (tier === "active") {
    return "toasSurface:active";
  }
  if (isTerminalRun(row && row.run)) {
    return `toasSurface:${tier}:terminal`;
  }
  return `toasSurface:${tier}`;
}

function iconForTier(tier, seen, run) {
  if (tier === "attention") {
    return seen
      ? new vscode.ThemeIcon("warning")
      : new vscode.ThemeIcon("warning", new vscode.ThemeColor("list.errorForeground"));
  }
  if (tier === "active") {
    if (run && run.execution_state === "waiting") {
      return new vscode.ThemeIcon("clock");
    }
    return new vscode.ThemeIcon("sync~spin");
  }
  if (tier === "ready") {
    return new vscode.ThemeIcon("pass");
  }
  return new vscode.ThemeIcon("circle-outline");
}

function uriForDocument(docUri) {
  return client ? client.code2ProtocolConverter.asUri(docUri) : docUri.toString();
}

function resolveItemUri(item) {
  if (!item) {
    return null;
  }
  if (typeof item.uri === "string" && item.uri) {
    return item.uri;
  }
  if (item.row && item.row.session_path) {
    const full = path.resolve(item.workdir || ".", item.row.session_path);
    return vscode.Uri.file(full).toString();
  }
  return null;
}

class ControlPlaneTreeProvider {
  constructor(getClient, logError, setDescription) {
    this._getClient = getClient;
    this._logError = logError || (() => {});
    this._setDescription = setDescription || (() => {});
    this._seenRunIds = new Set();
    this._onDidChangeTreeData = new vscode.EventEmitter();
    this.onDidChangeTreeData = this._onDidChangeTreeData.event;
  }

  refresh() {
    this._onDidChangeTreeData.fire(undefined);
  }

  markSeen(runId) {
    if (typeof runId === "string" && runId) {
      this._seenRunIds.add(runId);
      this.refresh();
    }
  }

  isSeen(runId) {
    return typeof runId === "string" && runId !== "" && this._seenRunIds.has(runId);
  }

  async getChildren(element) {
    if (element) {
      return [];
    }
    const activeClient = this._getClient();
    if (!activeClient || !activeClient.isRunning()) {
      this._setDescription("");
      return [{ kind: "info", message: "TOAS language server starting..." }];
    }
    let snapshot;
    try {
      snapshot = await activeClient.sendRequest("toas/controlPlaneSnapshot", {});
    } catch (err) {
      this._logError(`controlPlaneSnapshot failed: ${err && err.message ? err.message : err}`);
      this._setDescription("error");
      return [{ kind: "info", message: "Failed to load control-plane snapshot" }];
    }
    const counts = (snapshot && snapshot.counts) || {};
    this._setDescription(
      `[${counts.active || 0} active | ${counts.attention || 0} attn | ${counts.ready || 0} ready]`
    );
    const surfaces = (snapshot && Array.isArray(snapshot.surfaces) && snapshot.surfaces) || [];
    if (surfaces.length === 0) {
      return [{ kind: "info", message: "No active or bound surfaces" }];
    }
    const multiWorkspace = Array.isArray(snapshot.workspaces) && snapshot.workspaces.length > 1;
    return surfaces.map((row) => ({
      kind: "surface",
      row,
      uri: row.uri || "",
      workdir: row.workdir || snapshot.workdir || "",
      multiWorkspace,
    }));
  }

  getTreeItem(element) {
    if (!element || element.kind === "info") {
      const infoItem = new vscode.TreeItem(
        (element && element.message) || "",
        vscode.TreeItemCollapsibleState.None
      );
      infoItem.contextValue = "toasInfo";
      return infoItem;
    }
    const row = element.row;
    const baseLabel = row.surface_id ? `${row.session_path} (${row.surface_id})` : String(row.session_path || "");
    const label =
      element.multiWorkspace && element.workdir
        ? `${path.basename(element.workdir)}/${baseLabel}`
        : baseLabel;
    const seen = Boolean(row.run && this.isSeen(row.run.run_id));
    const coord = row.coordination;
    const coordTag = coord && coord.status ? `[${coord.status}] ` : "";
    const seenTag = seen ? "(seen) " : "";
    const detail = `${seenTag}${coordTag}${row.detail || ""}`.trim();
    const state = stateLabel(row);

    const item = new vscode.TreeItem(label, vscode.TreeItemCollapsibleState.None);
    item.description = detail ? `${state} · ${detail}` : state;
    item.iconPath = iconForTier(row.tier, seen, row.run);
    item.contextValue = contextValueForRow(row);
    item.tooltip = [
      element.workdir ? `Workspace: ${element.workdir}` : "",
      `Surface: ${baseLabel}`,
      `Tier: ${row.tier || "idle"} (${state})`,
      row.run && row.run.run_id ? `Run: ${row.run.run_id}` : "",
      detail ? `Detail: ${detail}` : "",
    ]
      .filter(Boolean)
      .join("\n");
    item.command = {
      command: "toas.board.open",
      title: "Open Transcript",
      arguments: [element],
    };
    return item;
  }
}

async function startClient() {
  const config = vscode.workspace.getConfiguration("toas");
  const command = resolveCommand(config.get("command", "toas"));
  const args = config.get("args", ["lsp"]);
  const patterns = config.get("documentPatterns", ["**/session*.md"]);

  const serverOptions = {
    command,
    args,
  };

  const clientOptions = {
    documentSelector: buildDocumentSelector(patterns),
    outputChannel,
  };

  const nextClient = new LanguageClient("toas-lsp", "TOAS Language Server", serverOptions, clientOptions);
  client = nextClient;
  try {
    await nextClient.start();
    nextClient.onNotification("toas/controlPlaneChanged", () => {
      if (treeProvider) {
        treeProvider.refresh();
      }
    });
    if (treeProvider) {
      treeProvider.refresh();
    }
  } catch (err) {
    if (client === nextClient) {
      client = null;
    }
    throw err;
  }
}

async function stopClient() {
  if (!client) {
    return;
  }
  const current = client;
  client = null;
  if (current.isRunning()) {
    await current.stop();
  }
  if (treeProvider) {
    treeProvider.refresh();
  }
}

async function restartClient() {
  await stopClient();
  await startClient();
}

async function executeLspCommand(command, args) {
  if (!client || !client.isRunning()) {
    await restartClient();
  }
  await client.sendRequest("workspace/executeCommand", {
    command,
    arguments: args,
  });
}

function activeSessionUri() {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    vscode.window.showWarningMessage("TOAS: No active editor.");
    return null;
  }
  return uriForDocument(editor.document.uri);
}

function activate(context) {
  outputChannel = vscode.window.createOutputChannel("TOAS Language Server");
  context.subscriptions.push(outputChannel);

  treeProvider = new ControlPlaneTreeProvider(
    () => client,
    (msg) => outputChannel && outputChannel.appendLine(msg),
    (desc) => {
      if (treeView) {
        treeView.description = desc;
      }
    }
  );
  treeView = vscode.window.createTreeView("toasControlPlane", {
    treeDataProvider: treeProvider,
  });
  context.subscriptions.push(treeView);

  context.subscriptions.push(
    vscode.commands.registerCommand("toas.editor.step", async () => {
      const uri = activeSessionUri();
      if (uri) {
        await executeLspCommand("toas.step", [uri]);
      }
    }),
    vscode.commands.registerCommand("toas.editor.recover", async () => {
      const uri = activeSessionUri();
      if (uri) {
        await executeLspCommand("toas.recover", [uri]);
      }
    }),
    vscode.commands.registerCommand("toas.editor.stepHere", async () => {
      const editor = vscode.window.activeTextEditor;
      const uri = activeSessionUri();
      if (!editor || !uri) {
        return;
      }
      await executeLspCommand("toas.stepHere", [uri, editor.selection.active.line]);
    }),
    vscode.commands.registerCommand("toas.editor.cancel", async () => {
      const uri = activeSessionUri();
      if (uri) {
        await executeLspCommand("toas.cancel", [uri]);
      }
    }),
    vscode.commands.registerCommand("toas.editor.continue", async () => {
      const uri = activeSessionUri();
      if (uri) {
        await executeLspCommand("toas.continue", [uri]);
      }
    }),
    vscode.commands.registerCommand("toas.editor.restart", async () => {
      await restartClient();
      vscode.window.showInformationMessage("TOAS: Language server restarted.");
    }),
    vscode.commands.registerCommand("toas.board.refresh", async () => {
      if (treeProvider) {
        treeProvider.refresh();
      }
    }),
    vscode.commands.registerCommand("toas.board.open", async (item) => {
      if (item && item.row && isTerminalRun(item.row.run) && treeProvider) {
        treeProvider.markSeen(item.row.run.run_id);
      }
      const target = resolveItemUri(item);
      if (!target) {
        return;
      }
      const doc = await vscode.workspace.openTextDocument(vscode.Uri.parse(target));
      await vscode.window.showTextDocument(doc, { preview: false });
    }),
    vscode.commands.registerCommand("toas.board.step", async (item) => {
      const target = resolveItemUri(item);
      if (target) {
        await executeLspCommand("toas.boardStep", [target]);
      }
    }),
    vscode.commands.registerCommand("toas.board.cancel", async (item) => {
      const target = resolveItemUri(item);
      if (target) {
        const runId = item.row?.run?.run_id;
        await executeLspCommand("toas.cancel", runId ? [target, runId] : [target]);
      }
    }),
    vscode.commands.registerCommand("toas.board.dismiss", async (item) => {
      if (item && item.row && item.row.run && item.row.run.run_id && treeProvider) {
        treeProvider.markSeen(item.row.run.run_id);
      }
    }),
    vscode.workspace.onDidChangeConfiguration(async (event) => {
      if (event.affectsConfiguration("toas")) {
        await restartClient();
      }
    })
  );

  startClient().catch((err) => {
    outputChannel.appendLine(`Failed to start toas lsp: ${err && err.stack ? err.stack : err}`);
    vscode.window.showErrorMessage(`TOAS: Failed to start language server (${err.message || err}).`);
  });
}

async function deactivate() {
  treeView = null;
  treeProvider = null;
  await stopClient();
}

module.exports = {
  activate,
  deactivate,
  ControlPlaneTreeProvider,
  contextValueForRow,
  formatDuration,
  isTerminalRun,
  stateLabel,
};
