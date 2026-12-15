#!/usr/bin/env node
// Launcher for TrumanBox, published on npm so `npx trumanbox install` works.
// TrumanBox is a container, so npm cannot install it: this downloads the official installer from
// GitHub and runs it, and forwards any other command into the TrumanBox container.
"use strict";
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const VERSION = require("../package.json").version;
const REPO = "https://github.com/NicolasCarrasco/trumanbox";
const RAW = "https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main";

const HELP = `TrumanBox launcher ${VERSION}: give every AI agent its own computer.

  trumanbox install [options]   install or update TrumanBox (runs the official installer)
  trumanbox install --help      the installer's options
  trumanbox <command>           run a TrumanBox command in the container, for example:
                                  trumanbox status
                                  trumanbox secret list personal

TrumanBox runs in Docker; this package only starts the installer and forwards commands.
Container name: TRUMANBOX_CONTAINER (default trumanbox).
Source and docs: ${REPO}
`;

function run(cmd, args) {
  const r = spawnSync(cmd, args, { stdio: "inherit" });
  if (r.error) {
    console.error(r.error.code === "ENOENT" ? `${cmd} was not found.` : r.error.message);
    return 1;
  }
  return r.status ?? 1;
}

async function install(args) {
  const win = process.platform === "win32";
  const name = win ? "install.ps1" : "install.sh";
  const url = `${RAW}/${name}`;
  console.error(`Downloading ${url}`);
  const res = await fetch(url);
  if (!res.ok) throw new Error(`download failed: HTTP ${res.status}`);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "trumanbox-"));
  const file = path.join(dir, name);
  fs.writeFileSync(file, Buffer.from(await res.arrayBuffer()), { mode: 0o600 });
  try {
    return win
      ? run("powershell", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", file, ...args])
      : run("sh", [file, ...args]);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

function forward(args) {
  const container = process.env.TRUMANBOX_CONTAINER || "trumanbox";
  const tty = process.stdin.isTTY && process.stdout.isTTY ? "-it" : "-i";
  const code = run("docker", ["exec", tty, container, "trumanbox", ...args]);
  return code;
}

(async () => {
  const args = process.argv.slice(2);
  if (!args.length || ["-h", "--help", "help"].includes(args[0])) { console.log(HELP); return 0; }
  if (["-V", "--version"].includes(args[0])) { console.log(`trumanbox launcher ${VERSION}`); return 0; }
  if (args[0] === "install") return install(args.slice(1));
  return forward(args);
})().then((code) => process.exit(code), (err) => { console.error(err.message); process.exit(1); });
