import { execFileSync } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import { parseDocument } from 'yaml';

const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);

// Directory names are kept verbatim (not the frontmatter name), but never used
// as paths until validated. This also applies to untrusted install manifests.
export function validateDirectoryName(name) {
  if (typeof name !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]*$/.test(name)) {
    throw new Error(`Unsafe skill directory name: ${JSON.stringify(name)}`);
  }
  return name;
}

export async function lstatOptional(target) {
  try { return await fs.lstat(target); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}

// Do not follow links, even internal links: copying dereferenced links can turn
// an otherwise safe resource tree into a write outside the destination later.
export async function assertSafeTree(target) {
  const stat = await fs.lstat(target);
  if (stat.isSymbolicLink()) throw new Error(`Symlink not allowed: ${target}`);
  if (stat.isDirectory()) {
    for (const name of (await fs.readdir(target)).sort()) await assertSafeTree(path.join(target, name));
  } else if (!stat.isFile()) {
    throw new Error(`Unsupported file type: ${target}`);
  }
}

async function checkedPath(root, target) {
  const relative = path.relative(root, path.resolve(target));
  if (relative === '..' || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) {
    throw new Error(`Path escapes repository: ${target}`);
  }
  let current = root;
  for (const part of relative.split(path.sep).filter(Boolean)) {
    current = path.join(current, part);
    if ((await fs.lstat(current)).isSymbolicLink()) throw new Error(`Symlink not allowed: ${current}`);
  }
  return current;
}

function parseMarkdown(text, source, required = true) {
  text = text.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n');
  const match = /^---\n([\s\S]*?)\n---(?:\n|$)/.exec(text);
  if (!match) {
    if (required) throw new Error(`Missing or malformed frontmatter: ${source}`);
    return { data: {}, body: text.trim() };
  }

  const document = parseDocument(match[1], { uniqueKeys: true });
  if (document.errors.length) throw new Error(`Invalid frontmatter in ${source}: ${document.errors[0].message}`);
  const data = document.toJS({ maxAliasCount: 100 });
  if (!isObject(data)) throw new Error(`Frontmatter must be a mapping: ${source}`);
  return { data, body: text.slice(match[0].length).trim() };
}

export function parseSkill(text, source) {
  const parsed = parseMarkdown(text, source);
  const { data } = parsed;
  if (typeof data.name !== 'string' || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(data.name)) {
    throw new Error(`Invalid skill name in ${source}`);
  }
  if (typeof data.description !== 'string' || !data.description.trim()) {
    throw new Error(`Invalid skill description in ${source}`);
  }
  for (const flag of ['disable-model-invocation', 'user-invocable', 'model-invocable']) {
    if (flag in data && typeof data[flag] !== 'boolean') throw new Error(`Invalid ${flag} in ${source}: expected boolean`);
  }
  return {
    ...parsed,
    name: data.name,
    description: data.description.trim(),
    invocation: {
      modelInvocable: data['disable-model-invocation'] !== true && data['model-invocable'] !== false,
      userInvocable: data['user-invocable'] !== false,
    },
  };
}

export function resolvePlugins(packages, names) {
  if (!isObject(packages)) {
    throw new Error('Invalid catalog: skills must be an array and packages an object; run tools/build_catalog.py');
  }
  const wanted = (names || []).map(name => String(name).trim()).filter(Boolean);
  if (!wanted.length) throw new Error('--plugins needs at least one plugin name');
  const closure = new Set();
  const stack = [...wanted];
  while (stack.length) {
    const name = stack.pop();
    if (closure.has(name)) continue;
    const pkg = packages[name];
    if (!isObject(pkg)) {
      throw new Error(`unknown plugin '${name}'; known plugins: ${Object.keys(packages).sort().join(', ')}`);
    }
    closure.add(name);
    const deps = pkg.dependencies ?? [];
    if (!Array.isArray(deps)) {
      throw new Error(`Invalid catalog: ${name}.dependencies must be an array; run tools/build_catalog.py`);
    }
    stack.push(...deps);
  }
  return closure;
}

function findPython3() {
  const candidates = [];
  if (process.env.KPBOT_PYTHON) candidates.push(process.env.KPBOT_PYTHON);
  candidates.push('python3', 'python');
  for (const candidate of candidates) {
    try {
      execFileSync(candidate, ['-c', 'import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)'], { stdio: 'ignore' });
      return candidate;
    } catch {
      // Try next Python 3 candidate.
    }
  }
  return null;
}

async function readCatalogFiles(root) {
  const skillsPath = path.join(root, 'catalog', 'skills.json');
  const packagesPath = path.join(root, 'catalog', 'packages.json');
  const builderPath = path.join(root, 'tools', 'build_catalog.py');
  const hasSkills = Boolean(await lstatOptional(skillsPath));
  const hasPackages = Boolean(await lstatOptional(packagesPath));
  const allowAuto = process.env.KPBOT_NO_AUTOBUILD_CATALOG !== '1';
  const hasBuilder = Boolean(await lstatOptional(builderPath));
  if (!hasSkills && !hasPackages && allowAuto && hasBuilder) {
    const py = findPython3();
    if (py) {
      let raw;
      try {
        raw = execFileSync(py, [builderPath, '--json-stdout'], {
          cwd: root,
          encoding: 'utf8',
          maxBuffer: 64 * 1024 * 1024,
        });
      } catch (error) {
        throw new Error(`Catalog unreadable: failed to derive catalog via ${py}: ${error.message}; run tools/build_catalog.py`);
      }
      let derived;
      try {
        derived = JSON.parse(raw);
      } catch (error) {
        throw new Error(`Catalog unreadable: ${error.message}; run tools/build_catalog.py`);
      }
      const skills = derived?.skills?.skills;
      const packages = derived?.packages?.packages;
      if (!Array.isArray(skills) || !isObject(packages)) {
        throw new Error('Invalid catalog: skills must be an array and packages an object; run tools/build_catalog.py');
      }
      return { skills, packages };
    }
  }
  for (const [present, file] of [[hasSkills, skillsPath], [hasPackages, packagesPath]]) {
    if (!present) throw new Error(`Catalog file missing: ${file}; run tools/build_catalog.py`);
  }
  let skills, packages;
  try {
    skills = JSON.parse(await fs.readFile(skillsPath, 'utf8')).skills;
    packages = JSON.parse(await fs.readFile(packagesPath, 'utf8')).packages;
  } catch (error) {
    throw new Error(`Catalog unreadable: ${error.message}; run tools/build_catalog.py`);
  }
  if (!Array.isArray(skills) || !isObject(packages)) {
    throw new Error('Invalid catalog: skills must be an array and packages an object; run tools/build_catalog.py');
  }
  if (allowAuto && hasBuilder) {
    const py = findPython3();
    if (!py) {
      throw new Error(
        'Catalog freshness check failed: Python 3 is required to verify materialized catalog/*.json in source checkouts (set KPBOT_PYTHON or KPBOT_NO_AUTOBUILD_CATALOG=1)',
      );
    }
    try {
      execFileSync(py, [builderPath, '--check', '--require-files'], { cwd: root, stdio: 'ignore' });
    } catch {
      throw new Error('Catalog is stale, rerun tools/build_catalog.py (or remove materialized catalog/*.json in source checkouts)');
    }
  }
  return { skills, packages };
}

/** Skills selected by catalog/*.json for the DSH tool.
 *
 * Same three rules as tools/catalog_select.py: the package declares 'dsh', the
 * skill is not in the package's dsh.exclude, and the skill's platforms include
 * 'dsh'. When plugins is provided, only skills in the transitive dependency
 * closure of those plugins are selected.
 * Returns [{skillDir, resourceDir, pluginRoot, packageName}] in skill directory order.
 */
async function catalogSkills(root, plugins = null) {
  const { skills, packages } = await readCatalogFiles(root);
  const allowed = plugins ? resolvePlugins(packages, plugins) : null;
  const rows = [];
  for (const skill of skills) {
    if (allowed && !allowed.has(skill.package)) continue;
    const pkg = packages[skill.package];
    if (!pkg || !Array.isArray(pkg.platforms) || !pkg.platforms.includes('dsh')) continue;
    const excluded = pkg.skills?.exclude?.dsh ?? [];
    if (!Array.isArray(excluded)) {
      throw new Error(`Invalid catalog: ${skill.package}.skills.exclude.dsh must be an array; run tools/build_catalog.py`);
    }
    if (excluded.includes(skill.id)) continue;
    if (!Array.isArray(skill.platforms) || !skill.platforms.includes('dsh')) continue;
    const resourceDir = path.join(root, ...skill.source.replace(/\/$/, '').split('/'));
    const pluginRoot = path.join(root, ...pkg.source.replace(/\/$/, '').split('/'));
    if (!(await lstatOptional(resourceDir))) {
      throw new Error(`Catalog is stale, rerun tools/build_catalog.py: missing skill directory ${resourceDir}`);
    }
    // Overlays and install paths are keyed by the source DIRECTORY name, not by
    // the catalog id (they differ for a few skills, e.g. kunpeng_microarch).
    rows.push({ skillDir: validateDirectoryName(path.basename(resourceDir)), resourceDir, pluginRoot, packageName: skill.package });
  }
  rows.sort((a, b) => a.skillDir.localeCompare(b.skillDir));
  return rows;
}

/** List plugins available on DSH: [{name, kind, count, dependencies}]. */
export async function listPlugins(repositoryRoot) {
  const root = await fs.realpath(repositoryRoot);
  const { packages } = await readCatalogFiles(root);
  const counts = new Map();
  for (const row of await catalogSkills(root)) {
    counts.set(row.packageName, (counts.get(row.packageName) || 0) + 1);
  }
  const result = [];
  for (const name of Object.keys(packages).sort()) {
    const pkg = packages[name];
    if (!pkg || !Array.isArray(pkg.platforms) || !pkg.platforms.includes('dsh')) continue;
    const kind = pkg.kind || 'plugin';
    const count = counts.get(name) || 0;
    if (kind !== 'bundle' && count === 0) continue;
    result.push({ name, kind, count, dependencies: Array.isArray(pkg.dependencies) ? [...pkg.dependencies] : [] });
  }
  return result;
}

/** Discover the DSH skills that catalog/*.json selects below repositoryRoot. */
export async function discoverSkills(repositoryRoot, { plugins = null } = {}) {
  const root = await fs.realpath(repositoryRoot);
  const entries = [];
  const names = new Set();
  const directories = new Set();
  for (const { skillDir, resourceDir, pluginRoot, packageName } of await catalogSkills(root, plugins)) {
    await checkedPath(root, resourceDir);
    const adapterOverlayDir = path.join(root, 'adapters', 'dsh', 'overlays', skillDir);
    const pluginOverlayDir = path.join(pluginRoot, 'dsh', skillDir);
    const overlayDirectory = (await lstatOptional(adapterOverlayDir))
      ? adapterOverlayDir
      : ((await lstatOptional(pluginOverlayDir)) ? pluginOverlayDir : null);
    if (overlayDirectory) {
      await checkedPath(root, overlayDirectory);
      for (const file of await fs.readdir(overlayDirectory, { withFileTypes: true })) {
        if (file.isSymbolicLink()) throw new Error(`Symlink not allowed: ${path.join(overlayDirectory, file.name)}`);
        if (file.name !== 'SKILL.md' || !file.isFile()) {
          throw new Error(`Only SKILL.md overlays are supported: ${overlayDirectory}`);
        }
      }
    }
    const base = path.join(resourceDir, 'SKILL.md');
    const overlay = overlayDirectory ? path.join(overlayDirectory, 'SKILL.md') : null;
    const hasOverlay = Boolean(overlay && await lstatOptional(overlay));
    const skillPath = await checkedPath(root, hasOverlay ? overlay : base);
    const skill = parseSkill(await fs.readFile(skillPath, 'utf8'), skillPath);
    if (names.has(skill.name)) throw new Error(`Duplicate skill name: ${skill.name}`);
    if (directories.has(skillDir)) throw new Error(`Duplicate skill directory: ${skillDir}`);
    names.add(skill.name);
    directories.add(skillDir);
    entries.push({
      name: skill.name,
      description: skill.description,
      invocation: skill.invocation,
      path: skillPath,
      resourceDir,
      skillDir,
      pluginRoot,
      packageName,
      overlayDir: hasOverlay ? overlayDirectory : null,
    });
  }
  return entries;
}

/** Read body and invocation semantics shared by native and installed skills. */
export async function readSkill(entry, repositoryRoot) {
  const root = await fs.realpath(repositoryRoot);
  const source = await checkedPath(root, entry.path);
  const runtime = await checkedPath(root, path.join(root, 'adapters', 'dsh', 'runtime.md'));
  const skill = parseSkill(await fs.readFile(source, 'utf8'), source);
  const runtimeBody = parseMarkdown(await fs.readFile(runtime, 'utf8'), runtime, false).body;
  return {
    content: [runtimeBody, skill.body].filter(Boolean).join('\n\n'),
    name: skill.name,
    description: skill.description,
    invocation: skill.invocation,
  };
}
