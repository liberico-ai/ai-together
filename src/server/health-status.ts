import { readFile } from 'node:fs/promises';
import { parseBridgeConfig } from './bridge-config';
import { requireDemoHost } from './auth';
import type { Database } from './db';
import { failure, success } from './http';
import type { BridgeWriteFlow } from './integration-status';
import { APP_VERSION } from './version';

export type BotIntegrationLabel = 'not-configured' | 'configured-not-runtime-verified' | 'config-error';

export type HealthIntegrations = {
  bot: BotIntegrationLabel;
  botWriteFlow: Exclude<BridgeWriteFlow, 'not-connected'>;
  reminders: 'external-timer-see-ops-status';
  github: 'read-only-snapshot';
  factory: 'not-connected';
};

export type HealthOptions = {
  demo?: boolean;
  databaseConfigured?: boolean;
  bridgeConfigPath?: string | null;
  intakeDatabaseConfigured?: boolean;
  buildDigest?: string | null;
  sourceSha?: string | null;
};

/**
 * Inspects the web process's own configuration honestly without hardcoding stale labels.
 * Self-reported configuration ONLY — never evidence of observed runtime state (AGENTS.md).
 * Never logs or returns file paths, tokens, keys, or chat IDs.
 */
export async function readHealthIntegrations(opts: {
  demo?: boolean;
  bridgeConfigPath?: string | null;
  intakeDatabaseConfigured?: boolean;
} = {}): Promise<HealthIntegrations> {
  const demo = opts.demo ?? (process.env.LIBETECH_DEMO === '1');
  const configPath = opts.bridgeConfigPath !== undefined ? opts.bridgeConfigPath : (process.env.LIBETECH_BRIDGE_CONFIG ?? null);
  const intakeDbSet = opts.intakeDatabaseConfigured ?? Boolean(process.env.INTAKE_DATABASE_URL);

  let bot: BotIntegrationLabel = 'not-configured';
  let hasIntakeConfig = false;
  let configError = false;

  if (configPath) {
    try {
      const parsed = parseBridgeConfig(JSON.parse(await readFile(configPath, 'utf8')));
      bot = 'configured-not-runtime-verified';
      hasIntakeConfig = Boolean(parsed.intake);
    } catch {
      bot = 'config-error';
      configError = true;
    }
  }

  let botWriteFlow: Exclude<BridgeWriteFlow, 'not-connected'>;
  if (demo) {
    botWriteFlow = 'disabled-in-demo';
  } else if (configError) {
    botWriteFlow = 'config-error';
  } else if (hasIntakeConfig && intakeDbSet) {
    botWriteFlow = 'configured-not-runtime-verified';
  } else if (hasIntakeConfig || intakeDbSet) {
    botWriteFlow = 'partial-config';
  } else {
    botWriteFlow = 'not-configured';
  }

  return {
    bot,
    botWriteFlow,
    reminders: 'external-timer-see-ops-status',
    github: 'read-only-snapshot',
    factory: 'not-connected',
  };
}

export async function handleHealth(
  request: Request,
  dbOrFactory: Database | (() => Promise<Database>),
  opts: HealthOptions = {},
): Promise<Response> {
  try {
    const demo = opts.demo ?? (process.env.LIBETECH_DEMO === '1');
    if (demo) requireDemoHost(request.headers.get('host') ?? new URL(request.url).host);
    const db = typeof dbOrFactory === 'function' ? await dbOrFactory() : dbOrFactory;
    const rows = (await db.query<{ version: string }>('SELECT version FROM schema_migrations ORDER BY version')).rows;
    const integrations = await readHealthIntegrations({
      demo,
      bridgeConfigPath: opts.bridgeConfigPath,
      intakeDatabaseConfigured: opts.intakeDatabaseConfigured,
    });
    const rawSha = opts.sourceSha !== undefined ? opts.sourceSha : (process.env.SOURCE_SHA ?? null);
    const sourceSha = rawSha && /^[a-f0-9]{40}$/.test(rawSha) ? rawSha : null;
    const buildDigest = opts.buildDigest !== undefined ? opts.buildDigest : (process.env.LIBETECH_BUILD_DIGEST ?? null);
    const dbConfigured = opts.databaseConfigured ?? Boolean(process.env.DATABASE_URL);

    return success({
      status: 'ready',
      selfReported: true,
      runtimeObserved: false,
      observedStatusPath: '/ops/status',
      version: APP_VERSION,
      buildDigest,
      sourceSha,
      schema: rows.map(r => r.version),
      storage: dbConfigured ? 'postgresql-server' : 'local-persistent-pglite',
      synthetic: demo,
      integrations,
    });
  } catch (error) {
    return failure(error);
  }
}
