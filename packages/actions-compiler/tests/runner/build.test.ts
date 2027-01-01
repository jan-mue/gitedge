import assert from "node:assert/strict"
import { execFile } from "node:child_process"
import { chmod, mkdtemp, readFile, rm, stat } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import { promisify } from "node:util"
import { gunzipSync } from "node:zlib"
import { test } from "vitest"
import { manifestFixture } from "./test-helpers.ts"

test("distributed Bun bytecode launcher executes a job and keeps launch controls out of steps", async () => {
  const directory = await mkdtemp(join(tmpdir(), "gitedge-bundle-"))
  const execute = promisify(execFile)
  const envelopes: string[] = []
  const sentry = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(request) {
      const body = await request.bytes()
      envelopes.push(
        request.headers.get("content-encoding") === "gzip"
          ? gunzipSync(body).toString()
          : new TextDecoder().decode(body),
      )
      return new Response(null, { status: 200 })
    },
  })
  try {
    await execute("bun", ["build.ts"], {
      cwd: fileURLToPath(new URL("../../../actions-runner/", import.meta.url)),
      env: { ...process.env, GITEDGE_RUNNER_BUILD_OUTDIR: directory },
      timeout: 10000,
    })
    assert.ok((await stat(join(directory, "gitedge-launch.jsc"))).size > 0)
    const root = join(directory, "job")
    await chmod(join(directory, "gitedge-launch"), 0o755)
    await execute(join(directory, "gitedge-launch"), [], {
      env: {
        ...process.env,
        GITEDGE_JOB_ROOT: root,
        GITEDGE_RUNNER_SENTRY_ENVIRONMENT: "test",
        GITEDGE_RUNNER_SENTRY_DSN: `http://public@127.0.0.1:${sentry.port}/1`,
        GITEDGE_JOB: JSON.stringify(
          await manifestFixture({
            workflow: `on: workflow_dispatch
defaults:
  run:
    shell: bun {0}
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - run: |
          if (Object.keys(process.env).some((key) => /^(GITEDGE_JOB|GITEDGE_RUNNER_SENTRY_)/.test(key))) throw new Error("Launch controls leaked")
          console.log("Bytecode launcher executed")
`,
            job: "test",
            env: { GITHUB_RUN_ID: "1" },
          }),
        ),
      },
      timeout: 10000,
    })
    assert.equal(await readFile(join(root, "exit-code"), "utf8"), "0")
    assert.match(await readFile(join(root, "log.jsonl"), "utf8"), /Bytecode launcher executed/)
    assert.match(envelopes.join("\n"), /Run Actions job/)
    assert.match(envelopes.join("\n"), /Execute Actions step/)
    assert.doesNotMatch(envelopes.join("\n"), /Bytecode launcher executed/)
  } finally {
    await sentry.stop(true)
    await rm(directory, { recursive: true, force: true })
  }
})

test("the agent bundle excludes the workflow compiler and cloud authentication", async () => {
  const result = await Bun.build({
    entrypoints: [fileURLToPath(new URL("../../../actions-runner/src/main.ts", import.meta.url))],
    target: "bun",
    metafile: true,
  })
  assert.ok(result.success, result.logs.map(String).join("\n"))
  assert.ok(result.metafile)
  assert.deepEqual(
    Object.keys(result.metafile.inputs).filter((path) => /actions-compiler|workflow-parser|@vercel[/+]oidc/.test(path)),
    [],
  )
})
