import { defineConfig } from "orval";
export default defineConfig({
  orbit: {
    input: "./openapi.json",
    output: { target: "./api.ts", client: "fetch" },
  },
});
