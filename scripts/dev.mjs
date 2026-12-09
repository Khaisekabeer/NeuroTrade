import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");
const isWin = process.platform === "win32";
const dryRun = process.argv.includes("--dry-run");

// 1. Resolve Python inside backend/.venv (fallback to system python)
const venvPython = isWin
  ? path.join(rootDir, "backend", ".venv", "Scripts", "python.exe")
  : path.join(rootDir, "backend", ".venv", "bin", "python");
const pythonBin = fs.existsSync(venvPython)
  ? venvPython
  : isWin
    ? "python"
    : "python3";

const backendCmd = pythonBin;
const backendArgs = ["-u", path.join("backend", "server.py")];

// Avoid shell: true warning on Node 20+/22+ Windows by invoking cmd.exe directly
const frontendCmd = isWin ? "cmd.exe" : "npm";
const frontendArgs = isWin
  ? ["/d", "/s", "/c", "npm --prefix frontend run dev"]
  : ["--prefix", "frontend", "run", "dev"];

if (dryRun) {
  console.log("Dry run — commands that `npm run dev` will launch:");
  console.log(`  [BACKEND ] ${backendCmd} ${backendArgs.join(" ")}`);
  console.log(`  [FRONTEND] ${frontendCmd} ${frontendArgs.join(" ")}`);
  process.exit(0);
}

const children = [];
let shuttingDown = false;

function prefixStream(stream, tag, colorCode, target) {
  let buf = "";
  stream.on("data", (chunk) => {
    buf += chunk.toString();
    const lines = buf.split(/\r?\n/);
    buf = lines.pop() ?? "";
    for (const line of lines) {
      if (line.length > 0) {
        target.write(`\x1b[${colorCode}m[${tag}]\x1b[0m ${line}\n`);
      }
    }
  });
}

function startProcess(tag, colorCode, cmd, args, extraEnv = {}) {
  const child = spawn(cmd, args, {
    cwd: rootDir,
    env: { ...process.env, ...extraEnv },
    stdio: ["ignore", "pipe", "pipe"],
  });

  prefixStream(child.stdout, tag, colorCode, process.stdout);
  prefixStream(child.stderr, tag, colorCode, process.stderr);

  child.on("error", (err) => {
    console.error(`\x1b[${colorCode}m[${tag}]\x1b[0m failed to start: ${err.message}`);
    shutdown(1);
  });

  child.on("exit", (code) => {
    if (!shuttingDown) {
      console.log(`\x1b[${colorCode}m[${tag}]\x1b[0m exited with code ${code ?? 0}`);
      shutdown(code ?? 0);
    }
  });

  children.push(child);
  return child;
}

function shutdown(exitCode = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  console.log("\nShutting down NeuroTrade...");

  for (const child of children) {
    if (!child.pid) continue;
    try {
      if (isWin) {
        // Kill the full Windows process tree so uvicorn/next don't hold ports 8000/3000
        spawn("taskkill", ["/pid", String(child.pid), "/T", "/F"], { stdio: "ignore" });
      } else {
        child.kill("SIGTERM");
      }
    } catch {
      // Process already exited
    }
  }
  setTimeout(() => process.exit(exitCode), 300);
}

process.on("SIGINT", () => shutdown(0));
process.on("SIGTERM", () => shutdown(0));

console.log("Starting NeuroTrade (Backend :8000 + Frontend :3000)...");
console.log(`  Python   : ${pythonBin}`);
console.log("  UI       : http://localhost:3000");
console.log("  API Docs : http://localhost:8000/docs\n");

startProcess("BACKEND ", "32", backendCmd, backendArgs, {
  OPENBLAS_NUM_THREADS: "1",
});
startProcess("FRONTEND", "36", frontendCmd, frontendArgs);
