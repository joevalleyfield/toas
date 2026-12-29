"use strict";

const assert = require("assert");
const Module = require("module");

const registeredCommands = new Map();
const notificationHandlers = new Map();
const executedLspCommands = [];
const openedDocs = [];
const warnings = [];
let activeEditor = null;
let mockRunning = true;
let mockSnapshot = null;
let createdTreeView = null;
let refreshEvents = 0;

class MockEventEmitter {
  constructor() {
    this._listeners = [];
    this.event = (fn) => {
      this._listeners.push(fn);
      return { dispose: () => {} };
    };
  }
  fire(val) {
    for (const fn of this._listeners) {
      fn(val);
    }
  }
}

class MockTreeItem {
  constructor(label, collapsibleState) {
    this.label = label;
    this.collapsibleState = collapsibleState;
  }
}

class MockThemeIcon {
  constructor(id, color) {
    this.id = id;
    this.color = color;
  }
}

class MockThemeColor {
  constructor(id) {
    this.id = id;
  }
}

const mockVscode = {
  EventEmitter: MockEventEmitter,
  TreeItem: MockTreeItem,
  TreeItemCollapsibleState: { None: 0 },
  ThemeIcon: MockThemeIcon,
  ThemeColor: MockThemeColor,
  Uri: {
    parse: (raw) => ({ toString: () => raw, fsPath: raw.replace("file://", "") }),
    file: (p) => ({ toString: () => `file://${p}`, fsPath: p }),
  },
  window: {
    get activeTextEditor() {
      return activeEditor;
    },
    createOutputChannel: () => ({ appendLine: () => {}, dispose: () => {} }),
    createTreeView: (id, opts) => {
      createdTreeView = { id, opts, description: "", dispose: () => {} };
      return createdTreeView;
    },
    showWarningMessage: (message) => warnings.push(message),
    showInformationMessage: () => {},
    showErrorMessage: () => {},
    showTextDocument: async (doc, opts) => {
      openedDocs.push({ doc, opts });
    },
  },
  workspace: {
    getConfiguration: () => ({
      get: (_k, dflt) => dflt,
    }),
    openTextDocument: async (uri) => ({ uri }),
    onDidChangeConfiguration: () => ({ dispose: () => {} }),
  },
  commands: {
    registerCommand: (id, fn) => {
      registeredCommands.set(id, fn);
      return { dispose: () => {} };
    },
  },
};

class MockLanguageClient {
  constructor() {
    this.code2ProtocolConverter = {
      asUri: (u) => u.toString(),
    };
  }
  isRunning() {
    return mockRunning;
  }
  async start() {}
  async stop() {}
  onNotification(method, handler) {
    notificationHandlers.set(method, handler);
  }
  async sendRequest(method, params) {
    if (method === "toas/controlPlaneSnapshot") {
      return mockSnapshot;
    }
    if (method === "workspace/executeCommand") {
      executedLspCommands.push(params);
      return { ok: true };
    }
    return null;
  }
}

const origLoad = Module._load;
Module._load = function patchedLoad(request, parent, isMain) {
  if (request === "vscode") {
    return mockVscode;
  }
  if (request === "vscode-languageclient/node") {
    return { LanguageClient: MockLanguageClient };
  }
  return origLoad.call(this, request, parent, isMain);
};

const ext = require("./extension.js");

async function runTests() {
  const context = { subscriptions: [] };
  ext.activate(context);
  await new Promise((r) => setTimeout(r, 10));

  assert.strictEqual(createdTreeView.id, "toasControlPlane");
  const provider = createdTreeView.opts.treeDataProvider;
  provider.onDidChangeTreeData(() => {
    refreshEvents += 1;
  });

  mockSnapshot = {
    workdir: "/ws/repo",
    counts: { attention: 1, active: 1, ready: 1, idle: 0 },
    workspaces: [{ workdir: "/ws/repo" }],
    surfaces: [
      {
        session_path: ".toas/auth.md",
        surface_id: "auth",
        tier: "attention",
        workdir: "/ws/repo",
        uri: "file:///ws/repo/.toas/auth.md",
        run: { run_id: "r_fail", status: "failed", elapsed_s: 12 },
        coordination: { status: "blocked" },
        detail: "boom",
      },
      {
        session_path: ".toas/billing.md",
        surface_id: null,
        tier: "active",
        workdir: "/ws/repo",
        uri: "file:///ws/repo/.toas/billing.md",
        run: { run_id: "r_live", status: "running", elapsed_s: 65 },
        coordination: null,
        detail: "streaming",
      },
      {
        session_path: ".toas/notes.md",
        surface_id: null,
        tier: "ready",
        workdir: "/ws/repo",
        uri: "file:///ws/repo/.toas/notes.md",
        run: { run_id: "r_ok", status: "succeeded", elapsed_s: 4 },
        coordination: null,
        detail: "updated 4s ago",
      },
    ],
  };

  const children = await provider.getChildren();
  assert.strictEqual(children.length, 3);
  assert.strictEqual(createdTreeView.description, "[1 active | 1 attn | 1 ready]");

  const items = children.map((c) => provider.getTreeItem(c));
  assert.strictEqual(items[0].label, ".toas/auth.md (auth)");
  assert.strictEqual(items[0].contextValue, "toasSurface:attention:terminal");
  assert.ok(items[0].description.includes("failed 12s"));
  assert.ok(items[0].description.includes("[blocked] boom"));

  assert.strictEqual(items[1].label, ".toas/billing.md");
  assert.strictEqual(items[1].contextValue, "toasSurface:active");
  assert.strictEqual(items[1].iconPath.id, "sync~spin");
  assert.ok(items[1].description.includes("running 1m"));

  const waitingItem = provider.getTreeItem({
    ...children[1],
    row: {
      ...children[1].row,
      session_path: ".toas/queued.md",
      run: {
        run_id: "r_wait",
        status: "running",
        execution_state: "waiting",
        elapsed_s: 7,
      },
      detail: "waiting for .toas/billing.md [r_live]",
    },
  });
  assert.strictEqual(waitingItem.contextValue, "toasSurface:active");
  assert.strictEqual(waitingItem.iconPath.id, "clock");
  assert.ok(waitingItem.description.includes("waiting 7s"));
  assert.ok(waitingItem.description.includes("waiting for .toas/billing.md [r_live]"));

  assert.strictEqual(items[2].contextValue, "toasSurface:ready:terminal");
  assert.ok(items[2].description.includes("ready 4s"));

  const limited = provider.getTreeItem({
    ...children[2],
    row: {
      ...children[2].row,
      tier: "attention",
      run: { run_id: "r_limit", status: "turn_limit", elapsed_s: 2 },
      detail: "turn_limit (2 turn(s))",
    },
  });
  assert.strictEqual(limited.contextValue, "toasSurface:attention:terminal");
  assert.ok(limited.description.includes("turn_limit (2 turn(s))"));

  // Open auto-marks terminal run as locally seen without touching disk
  await registeredCommands.get("toas.board.open")(children[0]);
  assert.strictEqual(openedDocs.length, 1);
  assert.strictEqual(openedDocs[0].doc.uri.toString(), "file:///ws/repo/.toas/auth.md");
  assert.ok(provider.isSeen("r_fail"));
  const seenItem = provider.getTreeItem(children[0]);
  assert.ok(seenItem.description.includes("(seen)"));

  // Dismiss marks terminal run seen
  await registeredCommands.get("toas.board.dismiss")(children[2]);
  assert.ok(provider.isSeen("r_ok"));

  // Step and Cancel from sidebar target the row's URI
  await registeredCommands.get("toas.board.step")(children[2]);
  await registeredCommands.get("toas.board.cancel")(children[1]);
  assert.deepStrictEqual(executedLspCommands.slice(0, 2), [
    { command: "toas.boardStep", arguments: ["file:///ws/repo/.toas/notes.md"] },
    { command: "toas.cancel", arguments: ["file:///ws/repo/.toas/billing.md", "r_live"] },
  ]);

  // toas.editor.cancel requires an active editor
  activeEditor = { document: { uri: mockVscode.Uri.parse("file:///ws/repo/.toas/billing.md") } };
  await registeredCommands.get("toas.editor.cancel")();
  await registeredCommands.get("toas.editor.recover")();
  activeEditor = null;
  await registeredCommands.get("toas.editor.cancel")();
  assert.deepStrictEqual(executedLspCommands.slice(2), [
    { command: "toas.cancel", arguments: ["file:///ws/repo/.toas/billing.md"] },
    { command: "toas.recover", arguments: ["file:///ws/repo/.toas/billing.md"] },
  ]);
  assert.deepStrictEqual(warnings, ["TOAS: No active editor."]);

  // Server notification triggers tree refresh
  const beforeRefreshes = refreshEvents;
  notificationHandlers.get("toas/controlPlaneChanged")({ uri: "file:///ws/repo/.toas/billing.md" });
  assert.strictEqual(refreshEvents, beforeRefreshes + 1);

  await ext.deactivate();
  console.log("vscode extension tests passed");
}

runTests().catch((err) => {
  console.error(err);
  process.exit(1);
});
