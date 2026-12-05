// Restore the sources shared by the optional Electron and mobile builds.
import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../', import.meta.url))
const target = join(root, 'ds-bot')
const revision = '5af851bb634f97f6db3c12bc08d0bd68204ec292'
const repository = 'https://github.com/Fei-Craft/DS-Bot.git'
const stamp = '.agentteam-upstream'

function prepare() {
  if (existsSync(target)) {
    const marker = join(target, stamp)
    if (existsSync(marker) && readFileSync(marker, 'utf8').trim() === revision) {
      console.log('DS Bot v0.4.6 sources already installed.')
      return
    }
    throw new Error('ds-bot already exists. Use your existing sources, or move them aside before installing the pinned version.')
  }
  const staging = mkdtempSync(join(root, '.ds-bot-install-'))
  const git = (...args) => execFileSync('git', args, { cwd: staging, encoding: 'utf8' })
  try {
    git('init', '--quiet')
    git('fetch', '--quiet', '--depth=1', repository, revision)
    if (git('rev-parse', 'FETCH_HEAD^{commit}').trim() !== revision) {
      throw new Error('The fetched DS Bot commit differs from the pinned revision.')
    }
    git('checkout', '--quiet', 'FETCH_HEAD', '--', 'ds-bot')
    const source = join(staging, 'ds-bot')
    writeFileSync(join(source, stamp), revision + '\n')
    renameSync(source, target)
    console.log('Installed DS Bot v0.4.6 in ' + target)
  } finally {
    rmSync(staging, { recursive: true, force: true })
  }
}

try {
  prepare()
} catch (error) {
  console.error(error.message)
  process.exitCode = 1
}
