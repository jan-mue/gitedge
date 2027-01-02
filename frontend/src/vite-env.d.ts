/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly SENTRY_DSN?: string
  readonly SENTRY_RELEASE?: string
  readonly VERCEL_GIT_COMMIT_SHA?: string
  readonly VITE_API_URL?: string
  readonly VITE_SENTRY_SAMPLE_RATE?: string
  readonly VITE_SIGNUPS_ENABLED?: string
  readonly VITE_VERCEL_ENV?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
