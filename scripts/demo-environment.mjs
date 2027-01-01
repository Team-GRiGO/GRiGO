import { randomUUID } from "node:crypto";

// Explicit values also prevent dotenv/Next from filling these keys from local
// .env files. This is publication isolation, not an OS/network sandbox.
export function demoEnvironment() {
  return {
    GRIGO_DATA: ".local-data/demo-" + randomUUID(),
    GRIGO_STORAGE: "sqlite",
    GRIGO_SPLIT_DB_TEST: "0",
    GRIGO_AI_MODE: "mock",
    GRIGO_SECTIONS: "0",
    GRIGO_FOUNDER_AUTH_MODE: "mock",
    GRIGO_AUTH_MODE: "mock",
    GRIGO_ADMIN_AUTH_MODE: "",
    GRIGO_ADMIN_ACCOUNTS: "",
    GRIGO_OAUTH_SECRET_ARN: "",
    GRIGO_ENABLE_NAVER: "0",
    GRIGO_STUDIO_ORIGIN: "http://127.0.0.1:3000",
    GRIGO_PUBLIC_ORIGIN: "http://127.0.0.1:3001",
    GRIGO_CONTROL_ORIGIN: "http://127.0.0.1:8000",
    GRIGO_RUNTIME_ORIGIN: "http://127.0.0.1:8001",
    GRIGO_FORMS_API_ORIGIN: "http://127.0.0.1:8001",
    GRIGO_PUBLISH_STACK: "",
    GRIGO_PUBLISH_ACCOUNT: "",
    GRIGO_PUBLISH_DIR: "",
    GRIGO_PUBLISH_LOCAL: "0",
    GRIGO_PUBLISH_DOMAIN: "",
    NEXT_PUBLIC_STATIC_PUBLISH: "0",
    NEXT_PUBLIC_DOMAIN_PUBLISH: "0",
    NEXT_PUBLIC_LOCAL_DEMO: "1",
    NEXT_PUBLIC_ENABLE_NAVER: "0",
    NEXT_PUBLIC_FOUNDER_AUTH_MODE: "mock",
    NEXT_PUBLIC_AUTH_MODE: "mock",
    NEXT_PUBLIC_CONTROL_API: "http://127.0.0.1:8000",
    NEXT_PUBLIC_RUNTIME_API: "http://127.0.0.1:8001",
    NEXT_PUBLIC_GRIGO_PUBLIC_ORIGIN: "http://127.0.0.1:3001",
  };
}
