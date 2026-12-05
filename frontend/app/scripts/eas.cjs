// Keep EAS archives inside this app; never clone/upload the parent repository.
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const appRoot = path.resolve(__dirname, '..');
const env = { ...process.env };
for (const key of Object.keys(env)) {
  if (/^(DB_|MYSQL_|MARIADB_|JWT_|OPENAI_|WORKER_|MLOPS_|TRAINING_)/.test(key)) delete env[key];
}
Object.assign(env, { EAS_NO_VCS: '1', EAS_PROJECT_ROOT: appRoot, EXPO_NO_DOTENV: '1' });
const result = spawnSync(process.platform === 'win32' ? 'npx.cmd' : 'npx',
  ['--yes', 'eas-cli@28.1.1', ...process.argv.slice(2)], { cwd: appRoot, env, stdio: 'inherit' });
if (result.error) {
  console.error('EAS CLI could not start. Load Node.js with nvm and try again.');
  process.exit(1);
}
process.exit(result.status ?? 1);
