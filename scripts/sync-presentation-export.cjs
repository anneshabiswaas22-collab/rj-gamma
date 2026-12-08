/**
 * Install the architecture-independent @presenton/export-core open-source
 * release into repo-root `presentation-export/`.
 *
 * CLI: --force       reinstall even when the pinned package is already valid
 *      --check-only  verify the installed package and runner
 *      --allow-version-override  honor EXPORT_RUNTIME_VERSION
 */
const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");
const { createRequire } = require("node:module");

const repoRoot = path.join(__dirname, "..");
const targetRoot = path.join(repoRoot, "presentation-export");
const targetRunner = path.join(targetRoot, "runner.mjs");
const installedPackageJson = path.join(
  targetRoot,
  "node_modules",
  "@presenton",
  "export-core",
  "package.json",
);
const sourceRunner = path.join(repoRoot, "scripts", "run-presentation-export.mjs");
const sourcePermissions = path.join(repoRoot, "scripts", "export-permissions.cjs");
const targetPermissions = path.join(targetRoot, "export-permissions.cjs");
const versionManifestPath = path.join(targetRoot, "presenton-export-version.json");
const packageJsonFile = path.join(repoRoot, "package.json");
const cacheDir = path.join(repoRoot, ".cache", "presentation-export");
const vendorDir = path.join(repoRoot, "vendor", "presenton-export");

const cliArgs = new Set(process.argv.slice(2));
const forceInstall = cliArgs.has("--force");
const checkOnly = cliArgs.has("--check-only");
const allowVersionOverride = cliArgs.has("--allow-version-override");

function getRuntimePlatformArch(
  platform = process.platform,
  arch = process.arch,
  report = process.report,
) {
  if (platform !== "linux") {
    return `${platform}-${arch}`;
  }

  const glibcVersion = report?.getReport?.().header?.glibcVersionRuntime;
  return `linux${glibcVersion ? "" : "musl"}-${arch}`;
}

function readJsonFile(filePath) {
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

function packagePath(root, packageName) {
  return path.join(root, "node_modules", ...packageName.split("/"), "package.json");
}

function resolvedPackagePath(root, packageName, fromPackage = packagePath(root, "@presenton/export-core")) {
  // Check the copy Node will load, including dependencies nested below the engine.
  const boundary = path.resolve(root) + path.sep;
  for (const directory of createRequire(fromPackage).resolve.paths(packageName) || []) {
    const candidate = path.join(directory, ...packageName.split("/"), "package.json");
    if (candidate.startsWith(boundary) && fs.existsSync(candidate)) return candidate;
  }
  return packagePath(root, packageName);
}

function versionAtLeast(version, minimum) {
  if (!/^\d+\.\d+\.\d+$/.test(version || "")) return false;
  const actual = version.split(".").map(Number);
  const expected = minimum.split(".").map(Number);
  for (let index = 0; index < 3; index++) {
    if (actual[index] !== expected[index]) return actual[index] > expected[index];
  }
  return true;
}

function validateSharpRuntime(root, platformArch = getRuntimePlatformArch()) {
  const sharpPackagePath = resolvedPackagePath(root, "sharp");
  if (!fs.existsSync(sharpPackagePath)) {
    return { ok: false, reason: `Missing Sharp package: ${sharpPackagePath}` };
  }

  try {
    const sharpPackage = readJsonFile(sharpPackagePath);
    if (!versionAtLeast(sharpPackage.version, "0.35.5")) {
      return { ok: false, reason: `Sharp ${sharpPackage.version || "unknown"} requires security update to 0.35.5 or newer.` };
    }
    const optionalDependencies = sharpPackage.optionalDependencies || {};
    const nativePackageName = `@img/sharp-${platformArch}`;
    const nativePackageVersion = optionalDependencies[nativePackageName];
    const requiredPackages = [
      { name: nativePackageName, version: nativePackageVersion },
    ];
    const libvipsPackageName = `@img/sharp-libvips-${platformArch}`;
    if (optionalDependencies[libvipsPackageName]) {
      requiredPackages.push({
        name: libvipsPackageName,
        version: optionalDependencies[libvipsPackageName],
      });
    }

    if (!nativePackageVersion) {
      return {
        ok: false,
        reason: `Sharp ${sharpPackage.version || "runtime"} does not support ${platformArch}.`,
      };
    }

    for (const dependency of requiredPackages) {
      const dependencyPath = resolvedPackagePath(root, dependency.name, sharpPackagePath);
      if (!fs.existsSync(dependencyPath)) {
        return {
          ok: false,
          reason: `Missing ${dependency.name} ${dependency.version} for ${platformArch}.`,
        };
      }
      const installedDependency = readJsonFile(dependencyPath);
      if (installedDependency.version !== dependency.version) {
        return {
          ok: false,
          reason: `Expected ${dependency.name} ${dependency.version}, found ${installedDependency.version || "an unknown version"}.`,
        };
      }
    }

    return { ok: true, sharpVersion: sharpPackage.version };
  } catch (error) {
    return { ok: false, reason: `Invalid Sharp runtime: ${error.message}` };
  }
}

function validateExportRuntime(root, platformArch = getRuntimePlatformArch()) {
  const sharp = validateSharpRuntime(root, platformArch);
  if (!sharp.ok) return sharp;
  try {
    const katex = readJsonFile(resolvedPackagePath(root, "katex"));
    if (!versionAtLeast(katex.version, "0.18.2")) {
      return { ok: false, reason: `KaTeX ${katex.version || "unknown"} requires security update to 0.18.2 or newer.` };
    }
    return { ...sharp, katexVersion: katex.version };
  } catch (error) {
    return { ok: false, reason: `Invalid KaTeX runtime: ${error.message}` };
  }
}

function normalizeVersion(version) {
  const value = String(version || "").trim();
  return value.startsWith("v") ? value.slice(1) : value;
}

function readPinnedVersion() {
  const raw = JSON.parse(fs.readFileSync(packageJsonFile, "utf8"));
  const version = String(raw.presentationExportVersion || "").trim();
  if (!version) {
    throw new Error('package.json must set "presentationExportVersion".');
  }
  return version;
}

function getTargetVersion() {
  const override = String(process.env.EXPORT_RUNTIME_VERSION || "").trim();
  return allowVersionOverride && override ? override : readPinnedVersion();
}

function assetNameForVersion(version) {
  const normalized = normalizeVersion(version);
  if (!/^\d+\.\d+\.\d+$/.test(normalized)) {
    throw new Error(`A concrete vendored export version is required, received: ${version}`);
  }
  return `presenton-export-core-opensource-${normalized}.tgz`;
}

function validateExistingRuntime(expectedVersion) {
  if (!fs.existsSync(targetRunner)) {
    return { ok: false, reason: `Missing export runner: ${targetRunner}` };
  }
  if (!fs.existsSync(installedPackageJson)) {
    return { ok: false, reason: `Missing export package: ${installedPackageJson}` };
  }
  if (!fs.existsSync(versionManifestPath)) {
    return { ok: false, reason: `Missing export version manifest: ${versionManifestPath}` };
  }
  try {
    const installedPackage = readJsonFile(installedPackageJson);
    const manifest = readJsonFile(versionManifestPath);
    if (installedPackage.version !== normalizeVersion(expectedVersion)) {
      return {
        ok: false,
        reason: `Expected export-core ${normalizeVersion(expectedVersion)}, found ${installedPackage.version}.`,
      };
    }
    if (manifest.package !== assetNameForVersion(expectedVersion)) {
      return {
        ok: false,
        reason: `Expected ${assetNameForVersion(expectedVersion)}, found ${manifest.package || "an unknown package"}.`,
      };
    }
    const sharpRuntime = validateExportRuntime(targetRoot);
    if (!sharpRuntime.ok) {
      return sharpRuntime;
    }
    return { ok: true, packageVersion: installedPackage.version };
  } catch (error) {
    return { ok: false, reason: `Invalid installed export package: ${error.message}` };
  }
}

function clearDirectoryContents(directory) {
  fs.mkdirSync(directory, { recursive: true });
  for (const entry of fs.readdirSync(directory)) {
    fs.rmSync(path.join(directory, entry), { recursive: true, force: true });
  }
}

function installRuntime(version, archivePath) {
  // Keep the root directory because Docker may mount a named volume here.
  // Removing a mount point fails with EBUSY; clearing its contents is portable.
  clearDirectoryContents(targetRoot);
  fs.copyFileSync(sourceRunner, targetRunner);
  fs.copyFileSync(sourcePermissions, targetPermissions);
  fs.writeFileSync(
    path.join(targetRoot, "package.json"),
    `${JSON.stringify(
      {
        private: true,
        type: "module",
        dependencies: { "@presenton/export-core": `file:${path.relative(targetRoot, archivePath).split(path.sep).join("/")}` },
        overrides: { sharp: "0.35.5", katex: "0.18.10" },
      },
      null,
      2,
    )}\n`,
  );
  const npmArgs = [
    "install",
    "--omit=dev",
    "--ignore-scripts",
    "--no-package-lock",
    "--no-fund",
    "--no-audit",
  ];
  const npmEnv = Object.fromEntries(
    Object.entries(process.env).filter(([name]) => name.toLowerCase() !== "npm_config_cache"),
  );
  npmEnv.npm_config_cache = path.join(cacheDir, "npm");
  const npmOptions = {
    cwd: targetRoot,
    stdio: "inherit",
    // Keep filesystem paths out of cmd.exe's command text on Windows.
    env: npmEnv,
  };
  const npmCli = String(process.env.npm_execpath || "");
  if (
    process.platform === "win32" &&
    /^npm-cli\.(?:c?js)$/i.test(path.basename(npmCli)) &&
    fs.existsSync(npmCli)
  ) {
    // Recent Node.js releases reject direct execution of .cmd shims with EINVAL.
    execFileSync(process.execPath, [npmCli, ...npmArgs], npmOptions);
  } else if (process.platform === "win32") {
    execFileSync(
      process.env.ComSpec || "cmd.exe",
      ["/d", "/s", "/c", "npm", ...npmArgs],
      npmOptions,
    );
  } else {
    execFileSync("npm", npmArgs, npmOptions);
  }
  fs.writeFileSync(
    versionManifestPath,
    `${JSON.stringify(
      { version, package: assetNameForVersion(version) },
      null,
      2,
    )}\n`,
  );
}

async function main() {
  const version = getTargetVersion();
  const existing = validateExistingRuntime(version);
  if (checkOnly) {
    if (!existing.ok) throw new Error(existing.reason);
    if (!fs.existsSync(targetPermissions)) throw new Error(`Missing export permissions helper: ${targetPermissions}`);
    console.log(`[presentation-export] OK (${existing.packageVersion})`);
    return;
  }
  if (existing.ok && !forceInstall) {
    // The package pin can stay unchanged while the application's auth/export
    // bridge changes. Refresh that bridge before Electron copies the runtime.
    fs.copyFileSync(sourceRunner, targetRunner);
    fs.copyFileSync(sourcePermissions, targetPermissions);
    console.log(`[presentation-export] Using export-core ${existing.packageVersion}`);
    return;
  }

  const assetName = assetNameForVersion(version);
  const archivePath = path.join(vendorDir, assetName);
  if (!fs.existsSync(archivePath)) {
    throw new Error(`Missing vendored export package: ${assetName}`);
  }
  console.log(`[presentation-export] Using vendored package ${assetName}`);
  installRuntime(version, archivePath);

  const installed = validateExistingRuntime(version);
  if (!installed.ok) throw new Error(installed.reason);
  console.log(`[presentation-export] Installed export-core ${installed.packageVersion}`);
}

if (require.main === module) {
  main().catch((error) => {
    console.error(`[presentation-export] ${error.message}`);
    process.exit(1);
  });
}

module.exports = {
  clearDirectoryContents,
  getRuntimePlatformArch,
  validateSharpRuntime,
  validateExportRuntime,
};
