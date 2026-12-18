# Install Agent Memory for Codex and Claude Code

Agent Memory is optional. The starter ships two launchers and a [setup helper](../scripts/install). **You need access to a separate, complete Agent Memory distribution.** This starter has no public download for that backend. If you lack access, ask its maintainer for a trusted release or use the repository documents without memory.

Run the examples from the project root. Either host can perform setup once for both.

## 1. Locate the external skill

Use Python 3.11 or newer, Bash and Git. Get the full skill from an authorized checkout or unpack a reviewed release outside this repository. Keep that directory in place. Point to the folder containing `SKILL.md`, `requirements.txt`, `scripts/am` and the Python package `agent_memory/`. The global `am` command may redirect to the current checkout.

If the maintainer supplies a Git URL and release tag, set `AM_REPO` and `AM_TAG` to those values. For a distribution that stores the skill under `.claude/skills/agent-memory`, use the following example. Skip the clone if you already have a trusted copy.

```bash
git clone --branch "${AM_TAG:?Set the approved release tag}" --single-branch \
  "${AM_REPO:?Set the authorized repository URL}" "$HOME/agent-memory-source"
export AGENT_MEMORY_SKILL_DIR="$HOME/agent-memory-source/.claude/skills/agent-memory"
```

For an existing installation, set `AGENT_MEMORY_SKILL_DIR` to its absolute skill path. Then run these checks.

```bash
SKILL=.codex/skills/agent-memory
AM="$SKILL/scripts/am"
"$SKILL/scripts/install" --check
"$AM" install --help
```

For Claude Code, set `SKILL=.claude/skills/agent-memory` before assigning `AM`. The default check inspects local paths, file layout, launcher permissions and the setup interpreter. It does not execute the external CLI, contact PostgreSQL or download dependencies. The help command runs the external code.

Keep the export in the local environment of each host. Restart a host that was launched before the variable was set. Keep runtime configuration, credentials and model inputs outside the checkout, including its tracked `.runtime/` tree.

**Already installed?** Skip to [project verification](#4-verify-or-register-the-project). A missing registration alone is no reason to reinstall.

## 2. Prepare a new database

Use a dedicated PostgreSQL server. The tested setup uses PostgreSQL 17 with [pgvector](https://github.com/pgvector/pgvector#installation) and [Apache AGE](https://github.com/apache/age#installation). Follow the [PostgreSQL setup instructions](https://www.postgresql.org/download/) and install both extensions on the server for that PostgreSQL major version. The Python installer cannot add missing server binaries.

The reference installer uses these defaults. To change the target, create or edit the DB section of `$HOME/.agent-memory/config.toml` before installing. Preserve existing sections. A custom `AGENT_MEMORY_HOME` must be an absolute directory outside the checkout and must be exported for both hosts. Changing this directory alone still targets the same database.

```toml
[db]
host = "localhost"
port = 5432
dbname = "agent_memory"
user = "agent_memory_app"
superuser = "postgres"
```

The installer needs a PostgreSQL superuser for setup and connects as the application role for verification. On a password-authenticated server, have the administrator provision a dedicated, unprivileged login for the application role first. The installer can create the role but does not set its password. Use a private [PostgreSQL password file](https://www.postgresql.org/docs/current/libpq-pgpass.html) with mode `0600` for both roles. The admin needs access to the maintenance database and the target database. Leave passwords out of TOML, shell commands and `PGPASSWORD`.

Check the selected server before making changes. Substitute your configured host, port and superuser. Expect both `age` and `vector` in the result.

```bash
psql -X -h localhost -p 5432 -U postgres -d postgres \
  -c "SELECT name, default_version FROM pg_available_extensions WHERE name IN ('age', 'vector');"
```

## 3. Install only with administrator approval

Review the external release, its dependency pins and the target database. Back up existing data before an upgrade. The installer creates or updates the runtime virtual environment, installs Python dependencies, writes local configuration, and can change database roles, extensions, schema, grants and graph objects. Review any existing `[edit]` list because installation can synchronize permissions.

```bash
"$SKILL/scripts/install" --apply
```

This runs the external `am install --json`. Check for a successful exit, `ok: true`, both extensions in `check.extensions` and `check.app_role_age_preloaded: true`. A failed setup can leave partial changes. Inspect the target and fix the reported cause before retrying. This step does not register a project, ingest sessions or schedule jobs.

## 4. Verify or register the project

```bash
"$AM" map --json
```

Check `project`, `root` and `domains`. If you see `workspace_unresolved`, check existing registrations and the main checkout path. For a **new, approved** registration, choose a unique slug and run from the main checkout. This writes the slug and absolute repository root to the database.

```bash
PROJECT=my-project
"$AM" register --slug "$PROJECT" --root "$(git rev-parse --show-toplevel)" --json
.codex/skills/agent-memory/scripts/am map --json
.claude/skills/agent-memory/scripts/am map --json
```

Both maps should show the same project and root. Review each source's write permission in the [domain map](domains.md) before following the [decision and experiment examples](../SKILL.md). Embedding operations may send data to an external provider. Configure an approved key separately using the external manual. No embedding key is needed for setup or project discovery.

## Troubleshooting

- **Exit 69** — Check the absolute skill path, executable bit on `scripts/am`, package files and runtime location. The starter's own skill directories only provide wrappers.
- **Authentication failed** — Check the configured roles, database names and password file permissions. If only the app login fails, check its credentials before retrying.
- **Missing extension** — Verify the extensions on the exact server and port used by the installer.
- **Disable locally** — Run `unset AGENT_MEMORY_SKILL_DIR` and remove its persistent export from the host environment. This leaves the database intact.
