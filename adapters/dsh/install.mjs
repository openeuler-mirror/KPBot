#!/usr/bin/env node
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import { randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { discoverSkills, listPlugins, readSkill, assertSafeTree, lstatOptional, validateDirectoryName } from './catalog.mjs';

const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const MANIFEST = 'kpbot-manifest.json';
const OWNER = '.kpbot-dsh-owner.json';

export function configRoot({ level = 'project', installPath, cwd = process.cwd(), env = process.env } = {}) {
  if (!['project', 'global'].includes(level)) throw new Error(`Unknown installation level: ${level}`);
  if (level === 'project') return path.resolve(installPath || cwd, '.dsh');
  // A supplied global path is the DSH home, just like DSH_HOME.
  return path.resolve(installPath || env.DSH_HOME || path.join(env.HOME || os.homedir(), '.dsh'));
}

async function checkAncestors(target) {
  const absolute = path.resolve(target);
  let current = path.parse(absolute).root;
  for (const component of absolute.slice(current.length).split(path.sep).filter(Boolean)) {
    current = path.join(current, component);
    const stat = await lstatOptional(current);
    if (stat?.isSymbolicLink()) throw new Error(`Symlink not allowed: ${current}`);
    if (stat && !stat.isDirectory()) throw new Error(`Expected directory: ${current}`);
  }
}

async function readJson(target) {
  const stat = await fs.lstat(target);
  if (!stat.isFile() || stat.isSymbolicLink()) throw new Error(`Expected regular metadata file: ${target}`);
  try { return JSON.parse(await fs.readFile(target, 'utf8')); }
  catch (error) { throw new Error(`Invalid metadata ${target}: ${error.message}`); }
}

async function managedState(root) {
  await checkAncestors(path.join(root, 'skills'));
  const manifestPath = path.join(root, MANIFEST);
  if (!(await lstatOptional(manifestPath))) return null;
  const manifest = await readJson(manifestPath);
  if (manifest?.schemaVersion !== 1 || manifest.brand !== 'KPBot' || manifest.tool !== 'dsh' ||
      typeof manifest.owner !== 'string' || !/^[0-9a-f-]{36}$/.test(manifest.owner) ||
      !Array.isArray(manifest.installed_skills)) {
    throw new Error(`Invalid DSH installation manifest: ${manifestPath}`);
  }
  const names = manifest.installed_skills;
  names.forEach(validateDirectoryName);
  if (new Set(names).size !== names.length) throw new Error(`Duplicate directories in manifest: ${manifestPath}`);
  // Validate every deletion candidate before performing any writes/deletions.
  // A manifest alone cannot claim a pre-existing user directory.
  for (const name of names) {
    const target = path.join(root, 'skills', name);
    const stat = await lstatOptional(target);
    if (!stat) continue;
    if (!stat.isDirectory() || stat.isSymbolicLink()) throw new Error(`Unsafe managed directory: ${target}`);
    await assertSafeTree(target);
    const marker = await readJson(path.join(target, OWNER));
    if (marker?.owner !== manifest.owner || marker.skillDir !== name) {
      throw new Error(`Skill ownership mismatch: ${target}`);
    }
  }
  return manifest;
}

async function copySharedScript(repositoryRoot, destination, content) {
  if (!content.includes('print_logo.sh')) return;
  const source = path.join(repositoryRoot, 'skills', 'shared', 'core', 'print_logo.sh');
  if (!(await lstatOptional(source))) throw new Error(`Missing shared script: ${source}`);
  // Check all source ancestors as well as the file itself.
  await checkAncestors(path.dirname(source));
  await assertSafeTree(source);
  const target = path.join(destination, 'scripts', 'print_logo.sh');
  if (!(await lstatOptional(target))) {
    await fs.mkdir(path.dirname(target), { recursive: true });
    await fs.copyFile(source, target);
  }
  await fs.chmod(target, 0o755);
}

function containsPath(parent, child) {
  const relative = path.relative(parent, child);
  return relative === '' || (relative !== '..' && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative));
}

export async function installSkills({ repositoryRoot = repository, plugins = null, ...options } = {}) {
  const entries = await discoverSkills(repositoryRoot, { plugins });
  if (!entries.length) throw new Error('No plugins declare DSH skills; use uninstall to remove an existing installation');
  const root = configRoot(options);
  const realRepositoryRoot = await fs.realpath(repositoryRoot);
  const resourceRoots = new Set(entries.flatMap(entry => [
    path.join(entry.pluginRoot, 'skills'),
    path.join(entry.pluginRoot, 'dsh'),
    ...(entry.overlayDir ? [entry.overlayDir] : []),
  ]));
  // Include common scripts, adapter overlays and other plugin resources, not only opted-in skills.
  resourceRoots.add(path.join(realRepositoryRoot, 'skills'));
  resourceRoots.add(path.resolve(repositoryRoot, 'skills'));
  resourceRoots.add(path.join(realRepositoryRoot, 'adapters', 'dsh', 'overlays'));
  resourceRoots.add(path.resolve(repositoryRoot, 'adapters', 'dsh', 'overlays'));
  for (const source of resourceRoots) {
    if (containsPath(source, root) || containsPath(root, source)) {
      throw new Error(`Installation directory overlaps skill resources: ${root}`);
    }
  }
  const prepared = await Promise.all(entries.map(async entry => {
    await assertSafeTree(entry.resourceDir);
    if (entry.overlayDir && await lstatOptional(entry.overlayDir)) await assertSafeTree(entry.overlayDir);
    return { entry, skill: await readSkill(entry, repositoryRoot) };
  }));
  const previous = await managedState(root);
  const previousNames = new Set(previous?.installed_skills || []);
  for (const { entry } of prepared) {
    const target = path.join(root, 'skills', entry.skillDir);
    if ((await lstatOptional(target)) && !previousNames.has(entry.skillDir)) {
      throw new Error(`Unmanaged skill directory conflict: ${target}`);
    }
  }
  // Build the complete result before replacing a managed directory. Discovery,
  // metadata, ownership and collision failures above have no installation writes.
  await fs.mkdir(root, { recursive: true });
  const stage = await fs.mkdtemp(path.join(root, '.kpbot-dsh-stage-'));
  const owner = previous?.owner || randomUUID();
  const fresh = path.join(stage, 'new');
  const backup = path.join(stage, 'old');
  let preserveStage = false;
  try {
    await fs.mkdir(fresh);
    await fs.mkdir(backup);
    for (const { entry, skill } of prepared) {
      const target = path.join(fresh, entry.skillDir);
      await fs.cp(entry.resourceDir, target, { recursive: true });
      if (entry.overlayDir && await lstatOptional(entry.overlayDir)) {
        await fs.cp(entry.overlayDir, target, { recursive: true, force: true });
      }
      const original = (await fs.readFile(entry.path, 'utf8')).replace(/^\uFEFF/, '').replace(/\r\n/g, '\n');
      const header = /^---\n[\s\S]*?\n---(?:\n|$)/.exec(original)[0].trimEnd();
      await fs.writeFile(path.join(target, 'SKILL.md'), `${header}\n\n${skill.content}\n`);
      await copySharedScript(repositoryRoot, target, skill.content);
      await fs.writeFile(path.join(target, OWNER), JSON.stringify({ owner, skillDir: entry.skillDir }) + '\n');
    }
    const requested_plugins = Array.isArray(plugins) && plugins.length
      ? [...new Set(plugins.flatMap(value => String(value).split(',').map(part => part.trim()).filter(Boolean)))].sort()
      : (typeof plugins === 'string' && plugins.trim()
          ? [...new Set(plugins.split(',').map(part => part.trim()).filter(Boolean))].sort()
          : ['*']);
    const installed_plugins = [...new Set(entries.map(entry => entry.packageName).filter(Boolean))].sort();
    const manifest = {
      schemaVersion: 1,
      brand: 'KPBot',
      tool: 'dsh',
      owner,
      requested_plugins,
      installed_plugins,
      installed_skills: entries.map(entry => entry.skillDir),
    };
    const stagedManifest = path.join(stage, MANIFEST);
    await fs.writeFile(stagedManifest, JSON.stringify(manifest, null, 2) + '\n');
    await fs.mkdir(path.join(root, 'skills'), { recursive: true });
    if (JSON.stringify(await managedState(root)) !== JSON.stringify(previous)) {
      throw new Error('DSH installation changed during preparation');
    }
    for (const { entry } of prepared) {
      const target = path.join(root, 'skills', entry.skillDir);
      if ((await lstatOptional(target)) && !previousNames.has(entry.skillDir)) {
        throw new Error(`Unmanaged skill directory conflict: ${target}`);
      }
    }
    const saved = [];
    const published = [];
    try {
      for (const name of previousNames) {
        const target = path.join(root, 'skills', name);
        if (await lstatOptional(target)) {
          await fs.rename(target, path.join(backup, name));
          saved.push(name);
        }
      }
      for (const { entry } of prepared) {
        await fs.rename(path.join(fresh, entry.skillDir), path.join(root, 'skills', entry.skillDir));
        published.push(entry.skillDir);
      }
      await fs.rename(stagedManifest, path.join(root, MANIFEST));
    } catch (error) {
      const failures = [];
      for (const name of published) {
        try { await fs.rm(path.join(root, 'skills', name), { recursive: true, force: true }); }
        catch (failure) { failures.push(failure); }
      }
      for (const name of saved) {
        try { await fs.rename(path.join(backup, name), path.join(root, 'skills', name)); }
        catch (failure) { failures.push(failure); }
      }
      if (failures.length) {
        preserveStage = true;
        throw new AggregateError([error, ...failures], `DSH rollback incomplete; recovery files preserved in ${stage}`);
      }
      throw error;
    }
    return { root, installed: manifest.installed_skills };
  } finally {
    // stage is created by mkdtemp under the validated root, never from a manifest.
    if (!preserveStage) await fs.rm(stage, { recursive: true, force: true });
  }
}

export async function uninstallSkills(options = {}) {
  const root = configRoot(options);
  const manifest = await managedState(root);
  if (!manifest) return { root, removed: [] };
  for (const name of manifest.installed_skills) {
    await fs.rm(path.join(root, 'skills', name), { recursive: true, force: true });
  }
  await fs.unlink(path.join(root, MANIFEST));
  return { root, removed: manifest.installed_skills };
}

const HELP = `Usage: node adapters/dsh/install.mjs <install|uninstall> [project|global] [dsh] [path] [--plugins <a,b,...>] [--list-plugins]
  project path: project root (default: current directory), installs .dsh/skills
  global path: DSH home (default: DSH_HOME or ~/.dsh), installs skills/
  --plugins <a,b,...>: install only these plugins and their dependencies
  --list-plugins: list DSH-supported plugins and exit
Examples:
  kpbot install project dsh "/path/with spaces"
  kpbot install project dsh --plugins kpbot-tools-profiling
  kpbot install global dsh --list-plugins
  kpbot uninstall project dsh "/path/with spaces"`;

function extractPluginFlags(args) {
  const positional = [];
  const pluginValues = [];
  let hasPlugins = false;
  let listOnly = false;
  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg === '--list-plugins') {
      listOnly = true;
    } else if (arg === '--plugins') {
      hasPlugins = true;
      if (i + 1 >= args.length) throw new Error('--plugins needs a comma-separated list of plugin names (see --list-plugins)');
      pluginValues.push(args[++i]);
    } else if (arg.startsWith('--plugins=')) {
      hasPlugins = true;
      pluginValues.push(arg.slice('--plugins='.length));
    } else {
      positional.push(arg);
    }
  }
  const plugins = hasPlugins
    ? pluginValues.flatMap(value => value.split(',').map(part => part.trim()).filter(Boolean))
    : null;
  if (hasPlugins && !plugins.length) {
    throw new Error('--plugins needs a comma-separated list of plugin names (see --list-plugins)');
  }
  return { positional, plugins, listOnly };
}

export async function main(args = process.argv.slice(2), { repositoryRoot = repository } = {}) {
  if (args.includes('--help') || args.includes('-h')) { console.log(HELP); return; }
  const { positional, plugins, listOnly } = extractPluginFlags(args);
  const [command, ...rest] = positional;
  if (!['install', 'uninstall'].includes(command)) throw new Error(HELP);
  if (command === 'uninstall' && (plugins || listOnly)) {
    throw new Error('--plugins/--list-plugins only apply to install');
  }
  let level = 'project';
  if (['project', 'global'].includes(rest[0])) level = rest.shift();
  const explicitPlatform = rest[0] === 'dsh';
  if (explicitPlatform) rest.shift();
  // A platform-looking token is an error, not a path or a Claude fallback.
  if (!explicitPlatform && rest[0] && !rest[0].includes('/') && !rest[0].includes('\\') && !rest[0].startsWith('.')) {
    throw new Error(`Unknown platform or ambiguous path: ${rest[0]}; use dsh followed by an absolute or ./relative path`);
  }
  if (rest.length > 1) throw new Error(HELP);
  if (listOnly) {
    for (const row of await listPlugins(repositoryRoot)) {
      console.log(`${row.name}\t${row.kind}\t${row.count}\t${row.dependencies.join(',')}`);
    }
    return;
  }
  const options = { repositoryRoot, level, installPath: rest[0], ...(plugins ? { plugins } : {}) };
  const result = command === 'install' ? await installSkills(options) : await uninstallSkills(options);
  console.log(`DSH ${command}: ${(result.installed || result.removed).length} skill(s), ${result.root}`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(error => { console.error(`DSH: ${error.message}`); process.exitCode = 1; });
}
