#!/usr/bin/env node
/**
 * NeuroTrade Semantic Version & Release Automation
 *
 * Keeps VERSION, package.json, frontend/package.json, and backend/server.py
 * strictly synchronized, generates Keep-a-Changelog release notes from
 * Conventional Commits since the last tag, and optionally creates an annotated
 * Git release commit + tag (vX.Y.Z).
 *
 * Usage:
 *   node scripts/release.mjs --check
 *   node scripts/release.mjs patch --dry-run
 *   node scripts/release.mjs minor --tag
 *   node scripts/release.mjs major --tag
 *   node scripts/release.mjs prerelease --preid=rc --tag
 *   node scripts/release.mjs 2.4.0 --tag
 */
import { execSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

const FILES = {
  version: path.join(ROOT, "VERSION"),
  rootPkg: path.join(ROOT, "package.json"),
  frontendPkg: path.join(ROOT, "frontend", "package.json"),
  serverPy: path.join(ROOT, "backend", "server.py"),
  changelog: path.join(ROOT, "CHANGELOG.md"),
};

const SEMVER_RE = /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$/;

function run(cmd) {
  return execSync(cmd, { cwd: ROOT, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
}

function readVersions() {
  const versionFile = fs.existsSync(FILES.version)
    ? fs.readFileSync(FILES.version, "utf8").trim()
    : null;
  const rootPkg = JSON.parse(fs.readFileSync(FILES.rootPkg, "utf8")).version;
  const frontendPkg = JSON.parse(fs.readFileSync(FILES.frontendPkg, "utf8")).version;
  const serverContent = fs.readFileSync(FILES.serverPy, "utf8");
  const serverMatch = /version\s*=\s*["']([^"']+)["']/.exec(serverContent);
  const serverPy = serverMatch ? serverMatch[1] : null;
  return { versionFile, rootPkg, frontendPkg, serverPy };
}

function checkVersionSync() {
  const v = readVersions();
  const vals = Object.entries(v);
  const canonical = v.versionFile || v.rootPkg;
  const mismatches = vals.filter(([, val]) => val !== canonical);

  if (!canonical || !SEMVER_RE.test(canonical)) {
    console.error(`ERROR: Invalid SemVer in VERSION: "${canonical}"`);
    process.exit(1);
  }
  if (mismatches.length > 0) {
    console.error("ERROR: Version mismatch detected across repository files:");
    for (const [k, val] of vals) {
      console.error(`  ${k.padEnd(14)}: ${val}`);
    }
    console.error(`\nRun: node scripts/release.mjs ${canonical}   (to synchronize all files)`);
    process.exit(1);
  }
  console.log(`OK: All version manifests synchronized at v${canonical}`);
  return canonical;
}

function bumpVersion(current, target, preid = "rc") {
  if (SEMVER_RE.test(target)) return target;
  const m = SEMVER_RE.exec(current);
  if (!m) throw new Error(`Invalid current SemVer: ${current}`);
  let [major, minor, patch] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const pre = m[4] || "";

  switch (target) {
    case "major":
      return `${major + 1}.0.0`;
    case "minor":
      return `${major}.${minor + 1}.0`;
    case "patch":
      return pre ? `${major}.${minor}.${patch}` : `${major}.${minor}.${patch + 1}`;
    case "prerelease": {
      if (pre.startsWith(`${preid}.`)) {
        const num = Number(pre.split(".")[1] || 0) + 1;
        return `${major}.${minor}.${patch}-${preid}.${num}`;
      }
      return `${major}.${minor}.${patch + 1}-${preid}.1`;
    }
    default:
      throw new Error(`Unknown release bump "${target}". Use patch | minor | major | prerelease | X.Y.Z`);
  }
}

function getLastTag() {
  try {
    return run("git describe --tags --abbrev=0 --match \"v*\"");
  } catch {
    return null;
  }
}

function collectConventionalNotes(sinceTag) {
  const range = sinceTag ? `${sinceTag}..HEAD` : "HEAD";
  let raw = "";
  try {
    raw = run(`git log ${range} --pretty=format:"%h|%s" --no-merges`);
  } catch {
    return "";
  }
  if (!raw) return "";

  const groups = {
    breaking: [],
    feat: [],
    fix: [],
    perf: [],
    refactor: [],
    docs: [],
    ci: [],
    other: [],
  };

  for (const line of raw.split(/\r?\n/)) {
    if (!line.includes("|")) continue;
    const [hash, ...rest] = line.split("|");
    const subject = rest.join("|").trim();
    if (!subject || subject.startsWith("chore(release):")) continue;

    const cc = /^([a-z]+)(?:\(([^)]+)\))?(!)?:\s*(.+)$/i.exec(subject);
    if (cc) {
      const [, typeRaw, scope, bang, desc] = cc;
      const type = typeRaw.toLowerCase();
      const entry = `- ${scope ? `**${scope}:** ` : ""}${desc} (\`${hash}\`)`;
      if (bang) groups.breaking.push(entry);
      else if (type === "feat") groups.feat.push(entry);
      else if (type === "fix") groups.fix.push(entry);
      else if (type === "perf") groups.perf.push(entry);
      else if (type === "refactor") groups.refactor.push(entry);
      else if (type === "docs") groups.docs.push(entry);
      else if (type === "ci" || type === "build") groups.ci.push(entry);
      else groups.other.push(entry);
    } else {
      groups.other.push(`- ${subject} (\`${hash}\`)`);
    }
  }

  const sections = [
    ["Breaking Changes", groups.breaking],
    ["Added", groups.feat],
    ["Fixed", groups.fix],
    ["Performance", groups.perf],
    ["Changed", groups.refactor],
    ["Documentation", groups.docs],
    ["CI / Build", groups.ci],
    ["Other Changes", groups.other],
  ];

  const md = [];
  for (const [heading, items] of sections) {
    if (items.length > 0) {
      md.push(`### ${heading}\n${items.join("\n")}`);
    }
  }
  return md.join("\n\n");
}

function updateFiles(nextVersion, notes) {
  // 1. VERSION
  fs.writeFileSync(FILES.version, `${nextVersion}\n`, "utf8");

  // 2. package.json & frontend/package.json
  for (const pkgPath of [FILES.rootPkg, FILES.frontendPkg]) {
    const pkg = JSON.parse(fs.readFileSync(pkgPath, "utf8"));
    pkg.version = nextVersion;
    fs.writeFileSync(pkgPath, `${JSON.stringify(pkg, null, 2)}\n`, "utf8");
  }

  // 3. backend/server.py
  const srv = fs.readFileSync(FILES.serverPy, "utf8");
  const updatedSrv = srv.replace(/(version\s*=\s*["'])([^"']+)(["'])/, `$1${nextVersion}$3`);
  fs.writeFileSync(FILES.serverPy, updatedSrv, "utf8");

  // 4. CHANGELOG.md (prepend release entry under ## [Unreleased])
  if (fs.existsSync(FILES.changelog)) {
    const today = new Date().toISOString().slice(0, 10);
    const cl = fs.readFileSync(FILES.changelog, "utf8");
    const heading = `## [${nextVersion}] - ${today}`;
    if (!cl.includes(`## [${nextVersion}]`)) {
      const body = notes || "### Changed\n- Maintenance release and dependency updates.";
      const insertion = `## [Unreleased]\n\n${heading}\n\n${body}`;
      const nextCl = cl.includes("## [Unreleased]")
        ? cl.replace(/## \[Unreleased\]/, insertion)
        : `# Changelog\n\n${insertion}\n\n${cl}`;
      fs.writeFileSync(FILES.changelog, nextCl, "utf8");
    }
  }
}

function main() {
  const args = process.argv.slice(2);
  const dryRun = args.includes("--dry-run");
  const createTag = args.includes("--tag");
  const checkOnly = args.includes("--check");
  const preidArg = args.find((a) => a.startsWith("--preid="));
  const preid = preidArg ? preidArg.split("=")[1] : "rc";
  const target = args.find((a) => !a.startsWith("--"));

  if (checkOnly) {
    checkVersionSync();
    return;
  }

  if (!target) {
    console.log("Usage: node scripts/release.mjs <patch|minor|major|prerelease|X.Y.Z> [--dry-run] [--tag] [--preid=rc]");
    console.log("       node scripts/release.mjs --check");
    process.exit(1);
  }

  const current = readVersions().versionFile || readVersions().rootPkg;
  const nextVersion = bumpVersion(current, target, preid);
  const lastTag = getLastTag();
  const notes = collectConventionalNotes(lastTag);

  console.log(`Release plan: v${current} -> v${nextVersion}${dryRun ? " (DRY RUN)" : ""}`);
  console.log(`Last tag    : ${lastTag || "(none — initial release)"}`);
  if (notes) {
    console.log("\nGenerated Changelog Notes:\n" + notes + "\n");
  }

  if (dryRun) {
    console.log("Dry run complete — no files modified.");
    return;
  }

  updateFiles(nextVersion, notes);
  console.log(`Updated VERSION, package.json, frontend/package.json, backend/server.py, CHANGELOG.md -> ${nextVersion}`);

  if (createTag) {
    const tag = `v${nextVersion}`;
    run("git add VERSION package.json frontend/package.json backend/server.py CHANGELOG.md");
    run(`git commit -m "chore(release): ${tag}"`);
    run(`git tag -a ${tag} -m "NeuroTrade ${tag}"`);
    console.log(`\nCreated release commit and annotated tag ${tag}.`);
    console.log(`Push when ready: git push origin main --follow-tags`);
  }
}

main();
