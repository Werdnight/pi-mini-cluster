import { defineConfig } from "orval";

/**
 * Генерация API-клиента из OpenAPI-спецификации backend.
 *
 *   npm run gen          — перегенерировать из ./openapi.json
 *   just gen             — то же самое через Justfile
 *
 * Спецификацию можно получить из работающего backend:
 *   curl -s localhost:8000/openapi.json > openapi.json
 */
export default defineConfig({
  cluster: {
    input: {
      target: "./openapi.json",
    },
    output: {
      target: "./src/api/generated.ts",
      schemas: "./src/api/model",
      client: "react-query",
      clean: true,
      override: {
        query: { useQuery: true },
      },
    },
  },
});
