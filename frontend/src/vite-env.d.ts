/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_ENABLE_MOCK_API?: string;
  readonly VITE_AUTH_MODE?: string;
  readonly VITE_ENABLE_ACCESS_TEST_MODE?: string;
  readonly VITE_ENTRA_CLIENT_ID?: string;
  readonly VITE_ENTRA_TENANT_ID?: string;
  readonly VITE_ENTRA_API_SCOPE?: string;
  readonly VITE_TOKEN_LOGIN_URL?: string;
  readonly VITE_RAG_API_BASE_URL?: string;
  readonly VITE_RABBITMQ_STREAM_URL?: string;
  readonly VITE_RABBITMQ_RECEIVE_URL?: string;
  readonly VITE_RUN_EVENTS_PATH?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
