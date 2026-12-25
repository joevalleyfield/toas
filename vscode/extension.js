"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const vscode = require("vscode");
const { LanguageClient, TransportKind } = require("vscode-languageclient/node");

let client = null;
let outputChannel = null;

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

async function startClient() {
  const config = vscode.workspace.getConfiguration("toas");
  const command = resolveCommand(config.get("command", "toas"));
  const args = config.get("args", ["lsp"]);
  const patterns = config.get("documentPatterns", ["**/session*.md"]);

  const serverOptions = {
    command,
    args,
    transport: TransportKind.stdio,
  };

  const clientOptions = {
    documentSelector: buildDocumentSelector(patterns),
    outputChannel,
  };

  client = new LanguageClient("toas-lsp", "TOAS Language Server", serverOptions, clientOptions);
  await client.start();
}

async function stopClient() {
  if (!client) {
    return;
  }
  const current = client;
  client = null;
  await current.stop();
}

async function restartClient() {
  await stopClient();
  await startClient();
}

async function executeLspCommand(command, args) {
  if (!client) {
    await startClient();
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
  return editor.document.uri.toString();
}

function activate(context) {
  outputChannel = vscode.window.createOutputChannel("TOAS Language Server");
  context.subscriptions.push(outputChannel);

  context.subscriptions.push(
    vscode.commands.registerCommand("toas.editor.step", async () => {
      const uri = activeSessionUri();
      if (uri) {
        await executeLspCommand("toas.step", [uri]);
      }
    }),
    vscode.commands.registerCommand("toas.editor.stepHere", async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor) {
        vscode.window.showWarningMessage("TOAS: No active editor.");
        return;
      }
      await executeLspCommand("toas.stepHere", [
        editor.document.uri.toString(),
        editor.selection.active.line,
      ]);
    }),
    vscode.commands.registerCommand("toas.editor.cancel", async () => {
      await executeLspCommand("toas.cancel", []);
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
    vscode.workspace.onDidChangeConfiguration(async (event) => {
      if (event.affectsConfiguration("toas")) {
        await restartClient();
      }
    }),
  );

  startClient().catch((err) => {
    outputChannel.appendLine(`Failed to start toas lsp: ${err && err.stack ? err.stack : err}`);
    vscode.window.showErrorMessage(`TOAS: Failed to start language server (${err.message || err}).`);
  });
}

async function deactivate() {
  await stopClient();
}

module.exports = { activate, deactivate };
